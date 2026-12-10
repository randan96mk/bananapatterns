"""💡 Tracking and the record.

  instruments  the option contracts a hint resolves to, from the market-data instruments dumps (NFO for NSE indices
               and stocks, BFO for SENSEX / BANKEX, MCX for CRUDE and the other commodities), loaded once a day per
               exchange into tips_instruments (only the names the hints need; history kept, the latest as_of wins).
               The expiry: the post's own date line wins, else the nearest listed expiry (weekly for indices that
               have one, monthly for stocks and CRUDE); with no instrument table the computed date is stored and the
               tradingsymbol stays empty (untracked: "no instrument").
  quotes       every 5 s while a hint is open or waiting (60 s otherwise): one quote call for the options and their
               underlyings -> tips_quotes; the record run and the paper position step through the plan on each quote.
               📡 With tips.quote_stream on, backend/tips/stream.py feeds the same step (step_hint) from the Kite
               WebSocket and the poll skips the hints it covers (it takes them back within one pass when ticks stop).
               Without a market-data login the hints are tracked=false, untracked_why "log in".
  record       every hint, taken or not: entry reached, the first of T1 / stop / time, minutes to it, best and worst
               move, P&L per lot at the plan, R; per channel by instrument and by hour; your takes vs all hints."""

import json
import threading
from dataclasses import asdict
from datetime import date, datetime, timedelta
from typing import Optional

from backend.config import IST
from backend.database.models import get_db, get_setting, now_ist
from backend.logging_config.logger import setup_logger
from backend.tips import book as bk
from backend.tips import decode as dc
from backend.tips import plan as pl

logger = setup_logger("tips")

POLL_FAST_S, POLL_SLOW_S = 5, 60
QUOTE_CHUNK = 400
SPOT_KEYS = {"NIFTY": "NSE:NIFTY 50", "BANKNIFTY": "NSE:NIFTY BANK", "FINNIFTY": "NSE:NIFTY FIN SERVICE",
             "MIDCPNIFTY": "NSE:NIFTY MID SELECT", "SENSEX": "BSE:SENSEX", "BANKEX": "BSE:BANKEX"}
OPT_EXCH = {"SENSEX": "BFO", "BANKEX": "BFO"}
WEEKLY = {"NIFTY": 1, "SENSEX": 3}                 # weekday of the weekly expiry (Tue / Thu) where a weekly exists


def _expiry_iso(v) -> str:
    if isinstance(v, datetime):
        return v.date().isoformat()
    if isinstance(v, date):
        return v.isoformat()
    return str(v)[:10]


def exchange_of(h: dict) -> Optional[str]:
    sym, inst = h.get("symbol"), h.get("instrument")
    if inst == "commodity":
        return "MCX"
    if inst == "crypto" or not sym:
        return None
    if inst == "cash":
        return "BSE" if sym in ("SENSEX", "BANKEX") else "NSE"
    return OPT_EXCH.get(sym, "NFO")


def dump_name(sym: str) -> str:
    """The instruments dump's `name` for a hint symbol (CRUDE -> CRUDEOIL)."""
    return dc.COMMODITIES.get(sym, sym)


# --- instruments (NFO / BFO / MCX) ---------------------------------------------------------------------------------------

def pick(dump: list[dict], names: set, exchange: str, today: date) -> list[dict]:
    """Rows of `names` from a raw instruments dump: options (CE / PE) and futures on or after `today`."""
    out = []
    for i in dump:
        name = (i.get("name") or "").upper()
        if name not in names:
            continue
        typ = i.get("instrument_type")
        if typ not in ("CE", "PE", "FUT"):
            continue
        exp = _expiry_iso(i.get("expiry"))
        if not exp or exp < today.isoformat():
            continue
        out.append({"exchange": exchange, "tradingsymbol": i["tradingsymbol"], "name": name, "expiry": exp,
                    "strike": float(i.get("strike") or 0), "type": typ, "token": int(i.get("instrument_token") or 0),
                    "lot_size": int(i.get("lot_size") or 1)})
    return out


def refresh_instruments(client, exchange: str, names: set, today: Optional[date] = None, force: bool = False) -> dict:
    """Load one exchange's dump once a day and keep the rows of `names` (MCX: CRUDEOIL and the other commodities the
    hints name). {exchange, as_of, rows, skipped}."""
    today = today or date.fromisoformat(now_ist()[:10])
    as_of = today.isoformat()
    names = {dump_name(n) for n in names}
    with get_db() as conn:
        have = {r[0] for r in conn.execute("SELECT DISTINCT name FROM tips_instruments WHERE as_of = ? AND exchange = ?", (as_of, exchange))}
    if not force and names <= (have | _asked_today(exchange, as_of)):
        return {"exchange": exchange, "as_of": as_of, "rows": None, "skipped": True}
    names = names | have
    rows = pick(client.instruments(exchange), names, exchange, today)
    with get_db() as conn:
        conn.executemany("INSERT OR REPLACE INTO tips_instruments (as_of, exchange, tradingsymbol, name, expiry, strike, type, token, lot_size) "
                         "VALUES (?,?,?,?,?,?,?,?,?)", [(as_of, r["exchange"], r["tradingsymbol"], r["name"], r["expiry"], r["strike"],
                                                         r["type"], r["token"], r["lot_size"]) for r in rows])
        from backend.database.models import set_setting
        set_setting(conn, f"tips.instr.{exchange}", as_of)
        set_setting(conn, f"tips.instr.{exchange}.names", json.dumps(sorted(names)))
    logger.info("Tips instruments %s %s: %d rows for %s", exchange, as_of, len(rows), sorted(names))
    return {"exchange": exchange, "as_of": as_of, "rows": len(rows), "skipped": False}


def _asked_today(exchange: str, as_of: str) -> set:
    """Names already looked up today (one that the dump did not have is not asked again the same day)."""
    with get_db() as conn:
        if get_setting(conn, f"tips.instr.{exchange}") != as_of:
            return set()
        return set(json.loads(get_setting(conn, f"tips.instr.{exchange}.names") or "[]"))


def contracts(name: str, exchange: str) -> list[dict]:
    with get_db() as conn:
        as_of = conn.execute("SELECT MAX(as_of) FROM tips_instruments WHERE name = ? AND exchange = ?", (name, exchange)).fetchone()[0]
        if not as_of:
            return []
        return [dict(r) for r in conn.execute("SELECT * FROM tips_instruments WHERE name = ? AND exchange = ? AND as_of = ? "
                                              "ORDER BY expiry, strike", (name, exchange, as_of))]


def computed_expiry(sym: str, instrument: str, day: date) -> date:
    """The expiry when no instrument table has it: the weekly (NIFTY Tuesday, SENSEX Thursday) on or after `day`,
    else the monthly (the last Tuesday; BSE the last Thursday; MCX crude options about the 17th), moved back over
    holidays."""
    from backend.tips.plan import trading_day

    def back(d: date, exch: Optional[str] = None) -> date:
        while not trading_day(d, exch):
            d -= timedelta(days=1)
        return d

    if instrument == "commodity":
        d = date(day.year, day.month, 17)
        d = back(d, "MCX")
        if d < day:
            m = day.month % 12 + 1
            d = back(date(day.year + (day.month == 12), m, 17), "MCX")
        return d
    if sym in WEEKLY:
        d = day + timedelta(days=(WEEKLY[sym] - day.weekday()) % 7)
        e = back(d)
        if e < day:
            e = back(d + timedelta(days=7))
        return e
    wd = 3 if sym in ("BANKEX",) else 1

    def last_wd(y: int, m: int) -> date:
        nxt = date(y + (m == 12), m % 12 + 1, 1)
        d = nxt - timedelta(days=1)
        while d.weekday() != wd:
            d -= timedelta(days=1)
        return back(d)

    e = last_wd(day.year, day.month)
    if e < day:
        e = last_wd(day.year + (day.month == 12), day.month % 12 + 1)
    return e


def monthly_expiry(sym: str, instrument: str, first: date) -> date:
    """The monthly expiry of `first`'s month with no instrument table: the last Tuesday (SENSEX / BANKEX the last
    Thursday), moved back over holidays; MCX about the 17th."""
    from backend.tips.plan import trading_day
    if instrument == "commodity":
        d = date(first.year, first.month, 17)
        while not trading_day(d, "MCX"):
            d -= timedelta(days=1)
        return d
    wd = 3 if sym in ("SENSEX", "BANKEX") else 1
    d = date(first.year + (first.month == 12), first.month % 12 + 1, 1) - timedelta(days=1)
    while d.weekday() != wd:
        d -= timedelta(days=1)
    while not trading_day(d):
        d -= timedelta(days=1)
    return d


def resolve(h: dict, client=None, today: Optional[date] = None) -> dict:
    """Exchange, expiry, tradingsymbol and lot size of a decoded hint (in place). Loads the exchange's dump once a day
    when a logged-in client is given."""
    today = today or date.fromisoformat((h.get("plan") or {}).get("day") or now_ist()[:10])
    sym, inst = h.get("symbol"), h.get("instrument")
    exch = exchange_of(h)
    h["exchange"] = exch
    if not sym:
        h["tradingsymbol"], h["tracked"], h["untracked_why"] = None, False, "no symbol"
        return h
    if inst == "crypto" or exch is None:
        h["tradingsymbol"], h["tracked"], h["untracked_why"] = None, False, "not covered"
        return h
    if inst == "cash":
        h.update(tradingsymbol=sym, lot_size=1, expiry=None, expiry_src=None, untracked_why=None)
        return h
    name = dump_name(sym)
    if client is not None and getattr(client, "has_token", False):
        try:
            refresh_instruments(client, exch, {sym}, today)
        except Exception as exc:
            logger.warning("Tips instruments %s failed: %s", exch, str(exc)[:120])
    rows = contracts(name, exch)
    is_opt = h.get("strike") is not None and h.get("opt_type")
    if is_opt:
        cands = [r for r in rows if r["type"] == h["opt_type"] and abs(r["strike"] - float(h["strike"])) < 1e-6]
    else:
        cands = [r for r in rows if r["type"] == "FUT"]
    explicit = h.get("expiry") if h.get("expiry_src") == "post" else None
    pick_row = None
    if h.get("expiry_src") == "series" and h.get("expiry"):     # "NOV SERIES": the LAST listed expiry of that month
        month = str(h["expiry"])[:7]
        ins = sorted({r["expiry"] for r in rows if str(r["expiry"])[:7] == month})
        if ins:
            explicit = ins[-1]
        else:
            mo = monthly_expiry(sym, inst, date.fromisoformat(month + "-01")).isoformat()
            h["expiry"] = mo
            explicit = mo
    if explicit:
        pick_row = next((r for r in cands if r["expiry"] == explicit), None)
    else:
        pick_row = next((r for r in cands if r["expiry"] >= today.isoformat()), None)
    if pick_row:
        h.update(tradingsymbol=pick_row["tradingsymbol"], lot_size=pick_row["lot_size"], expiry=pick_row["expiry"],
                 expiry_src=h.get("expiry_src") or "listed", untracked_why=None)
        return h
    if not explicit:
        h["expiry"], h["expiry_src"] = computed_expiry(sym, inst, today).isoformat(), "computed"
    elif h.get("expiry_src") == "series":
        h["expiry"] = explicit
    h.update(tradingsymbol=None, tracked=False, untracked_why="no instrument")
    if not h.get("lot_size"):
        any_row = next((r for r in rows), None)
        h["lot_size"] = any_row["lot_size"] if any_row else None
    return h


def spot_key(h: dict) -> Optional[str]:
    sym = h.get("symbol")
    if sym in SPOT_KEYS:
        return SPOT_KEYS[sym]
    if h.get("instrument") == "commodity":
        fut = next((r for r in contracts(dump_name(sym), "MCX") if r["type"] == "FUT"), None)
        return f"MCX:{fut['tradingsymbol']}" if fut else None
    if h.get("instrument") in ("option", "future", "cash") and sym:
        return f"NSE:{sym}"
    return None


def quote_key(h: dict) -> Optional[str]:
    if not h.get("tradingsymbol") or not h.get("exchange"):
        return None
    return f"{h['exchange']}:{h['tradingsymbol']}"


def session_open(exchange: Optional[str], now: datetime) -> bool:
    o, c = pl.session(exchange)
    return pl.trading_day(now.date(), exchange) and o <= now.time() < c


# --- the poll -------------------------------------------------------------------------------------------------------------

def tracked_hints(conn=None) -> list[dict]:
    """Hints the poll looks at: open / waiting ones, skipped ones whose record still runs, open paper positions."""
    return bk.rows("status IN ('new', 'waiting', 'active', 'paused') OR (status = 'skipped' AND json_extract(run, '$.state') != 'closed') "
                   "OR (taken = 1 AND json_extract(pos, '$.state') IN ('armed', 'open'))", order="id", conn=conn)


def kite_tick_hints(now: datetime, conn=None) -> list[dict]:
    """Hints with something on Kite (armed / open) or closed there in the last 10 minutes (the tick store's)."""
    since = (now - timedelta(minutes=10)).isoformat(timespec="seconds")
    return bk.rows("json_extract(kite, '$.state') IN ('armed', 'armed_watch', 'armed_wait', 'entered') "
                   "OR (json_extract(kite, '$.state') = 'closed' AND json_extract(kite, '$.closed_at') >= ?)", (since,), order="id", conn=conn)


def _spot_samples(conn, hid: int, day: str) -> list:
    return [(r[0], r[1]) for r in conn.execute("SELECT t, spot FROM tips_quotes WHERE hint_id = ? AND t >= ? ORDER BY t", (hid, day))]


_STEP_LOCK = threading.RLock()            # 📡 one stepper of a hint at a time: the poll's loop and the quote stream's drain
STREAM_FRESH_S = 5                        # 📡 a hint the quote stream evaluated this recently is skipped by the poll
RESOLVE_KEYS = ("exchange", "tradingsymbol", "lot_size", "expiry", "expiry_src", "untracked_why", "tracked")
QUOTE_TOKENS: dict = {}                   # 📡 quote key -> instrument_token from the last REST quote (the stream's fallback)
PENDING_OTHER: list = []                  # 📡 either-or fills seen by the stream: the poll closes the other call (it may lock)


def _stream():
    """📡 The running quote stream (tips.quote_stream on), else None: the poll is then exactly the 5 s poll."""
    try:
        from backend.tips import stream as qs
        s = qs.STREAM
        return s if s is not None and s.enabled() else None
    except Exception:
        return None


def step_hint(conn, config, h: dict, ltp: Optional[float], spot: Optional[float], now: datetime, bid: Optional[float] = None,
              ask: Optional[float] = None, tick: bool = False, has_token: bool = True, write: bool = True,
              t: Optional[str] = None, s15=None) -> dict:
    """One quote through one hint with a plan (the poll's body, shared with the quote stream): the tips_quotes row (and
    the tick when `tick`), the record run, the paper position, the events, refresh / thin / save on `conn`.
    {events, quoted, lines [(key, html)], paper_filled}. `s15`: a callable (conn, h, plan, now) for the 15-minute spot
    close; None reads it from tips_quotes as the poll always did."""
    from backend.tips import facts as fx
    t = t or now.isoformat(timespec="seconds")
    out = {"events": 0, "quoted": 0, "lines": [], "paper_filled": False}
    lines = out["lines"]
    plan = h.get("plan")
    if not h.get("tradingsymbol"):
        h["tracked"] = False
    elif not has_token:
        h["tracked"], h["untracked_why"] = False, "log in"
    else:
        h["tracked"], h["untracked_why"] = True, None
    if ltp is not None:
        if write:
            conn.execute("INSERT OR REPLACE INTO tips_quotes (hint_id, t, ltp, spot) VALUES (?,?,?,?)", (h["id"], t, ltp, spot))
            if tick:
                fx.write_tick(conn, h["id"], t, ltp, spot, bid, ask, bool((h.get("kite") or {}).get("dry")))
        out["quoted"] = 1
    if ltp is not None and _suspect_now(config, h, ltp, now):
        plan = h["plan"]                # 🔎 the first premium seen says the level cannot be right: it waits
    run = h.get("run") or pl.new_run(plan)
    run["seen"] = True
    h["run"] = run
    if (plan.get("stop") or {}).get("kind") == "spot":
        s15v = s15(conn, h, plan, now) if s15 is not None else pl.spot_close15(_spot_samples(conn, h["id"], now.date().isoformat()), now)
    else:
        s15v = None
    was = run["state"]
    evs = pl.step(run, plan, ltp, now, s15v, spot)
    for e in evs:
        out["events"] += 1
        if e["kind"] == "fill":
            bk.event(h, now, f"entry reached · {pl.fmt(e['px'])} on the quote", "code")
            if not h.get("taken") and h.get("status") not in ("skipped",):
                lines.append((f"tips|reach|{h['id']}|{pl.fmt((plan.get('entry') or {}).get('lo'))}", _line(h, f"entry reached · now {pl.fmt(e['px'])} · <b>take {h['id']}</b>", now)))
        elif e["kind"] == "no_fill":
            bk.event(h, now, "no fill · the entry never came", "code")
        elif e["kind"] in ("stop", "trail", "time", "expired") or e["kind"].startswith("t"):
            bk.event(h, now, f"record: {e['kind'].upper() if e['kind'].startswith('t') and e['kind'][1:].isdigit() else e['kind']}"
                             + (f" at {pl.fmt(e['px'])}" if e.get("px") is not None else ""), "code")
    pos = h.get("pos") if h.get("taken") else None
    if pos and pos.get("state") in ("armed", "open"):
        pos["run"]["last_ltp"] = ltp if ltp is not None else pos["run"].get("last_ltp")
        pevs = pl.step(pos["run"], plan, ltp, now, s15v, spot)
        if h.get("either") and any(e["kind"] == "fill" for e in pevs):
            out["paper_filled"] = True          # ↔ the first of an either-or pair filled: the other closed after
        for ln in bk._apply(h, pevs, now, "code", conn):
            lines.append((f"tips|pos|{h['id']}|{len(h['events'])}", _line(h, ln, now)))
    bk.refresh(h)
    if was != "closed" and run["state"] == "closed" and not (pos and pos.get("state") in ("armed", "open")):
        thin(conn, h["id"])
    bk.save(h, conn)
    return out


def step_extra(conn, h: dict, ltp: Optional[float], spot: Optional[float], t: str, bid: Optional[float] = None,
               ask: Optional[float] = None) -> int:
    """A Kite position whose record is over: the quote row and the tick only. 1 when written."""
    from backend.tips import facts as fx
    if ltp is None:
        return 0
    conn.execute("INSERT OR REPLACE INTO tips_quotes (hint_id, t, ltp, spot) VALUES (?,?,?,?)", (h["id"], t, ltp, spot))
    fx.write_tick(conn, h["id"], t, ltp, spot, bid, ask, bool((h.get("kite") or {}).get("dry")))
    return 1


def poll(config, client, now: Optional[datetime] = None) -> dict:
    """One pass: quotes for every tracked hint (one call), the record runs and the paper positions stepped, the lines
    pushed. {hints, quoted, events, lines}. 📡 With the quote stream on, a hint it evaluated in the last
    STREAM_FRESH_S is skipped (no quote, no step) and each other hint is reloaded under _STEP_LOCK before its step."""
    from backend.tips import facts as fx
    from backend.tips import kite_orders as ko
    now = now or datetime.now(IST)
    hs = tracked_hints()
    kmode = ko.mode(config)
    seen = {h["id"] for h in hs}
    # 💡 the tick store: hints armed / open on Kite (and 10 min after the close) are quoted even when their record is over
    kh = [h for h in kite_tick_hints(now) if fx.wants_ticks(h, kmode, now)]
    extra = [h for h in kh if h["id"] not in seen]
    tick_ids = {h["id"] for h in kh}
    if not hs and not extra:
        return {"hints": 0, "quoted": 0, "events": 0, "lines": []}
    qs = _stream()

    def streamed(hid: int) -> bool:
        return qs is not None and qs.fresh(hid) < STREAM_FRESH_S

    has_token = client is not None and bool(getattr(client, "has_token", False))
    keys = set()
    resolved: dict = {}
    for h in hs + extra:
        if streamed(h["id"]):
            continue
        if h.get("plan") and not h.get("tradingsymbol") and h.get("untracked_why") in ("no instrument", "log in", None) and has_token:
            try:
                resolve(h, client, now.date())
                resolved[h["id"]] = {k: h.get(k) for k in RESOLVE_KEYS}
            except Exception as exc:
                logger.warning("Tips resolve #%s failed: %s", h["id"], str(exc)[:120])
        if has_token and quote_key(h) and session_open(h.get("exchange"), now):
            keys.add(quote_key(h))
            if spot_key(h):
                keys.add(spot_key(h))
    q = {}
    if keys:
        try:
            ks = sorted(keys)
            for k in range(0, len(ks), QUOTE_CHUNK):
                q.update(client.quote(ks[k:k + QUOTE_CHUNK]) or {})
        except Exception as exc:
            logger.warning("Tips quotes failed: %s", str(exc)[:160])
            q = {}
    if qs is not None:
        for k, v in q.items():
            if isinstance(v, dict) and v.get("instrument_token"):
                QUOTE_TOKENS[k] = int(v["instrument_token"])
    t = now.isoformat(timespec="seconds")
    n_ev, quoted, lines = 0, 0, []
    paper_filled: list = []
    with _STEP_LOCK, get_db() as conn:
        for h in hs:
            if not h.get("plan") or streamed(h["id"]):
                continue
            if qs is not None:                  # 📡 the stream may have stepped it since the poll read it
                cur = bk.load(h["id"], conn)
                if not cur or not cur.get("plan"):
                    continue
                cur.update(resolved.get(h["id"]) or {})
                h = cur
            ltp = spot = bid = ask = None
            qk = quote_key(h)
            if qk and qk in q:
                ltp = float(q[qk].get("last_price") or 0) or None
                sk = spot_key(h)
                spot = float((q.get(sk) or {}).get("last_price") or 0) or None if sk else None
                if ltp is not None and h["id"] in tick_ids:
                    bid, ask = fx.depth(q[qk])
            r = step_hint(conn, config, h, ltp, spot, now, bid, ask, tick=h["id"] in tick_ids, has_token=has_token, t=t)
            n_ev += r["events"]
            quoted += r["quoted"]
            lines += r["lines"]
            if r["paper_filled"]:
                paper_filled.append(h["id"])
        for h in extra:                         # a Kite position whose record is over: the quote and the tick only
            if streamed(h["id"]):
                continue
            qk, sk = quote_key(h), spot_key(h)
            if not qk or qk not in q:
                continue
            ltp = float(q[qk].get("last_price") or 0) or None
            if ltp is None:
                continue
            spot = (float((q.get(sk) or {}).get("last_price") or 0) or None) if sk else None
            bid, ask = fx.depth(q[qk])
            quoted += step_extra(conn, h, ltp, spot, t, bid, ask)
    while PENDING_OTHER:                        # 📡 either-or fills the stream saw (it never takes the order lock)
        hid = PENDING_OTHER.pop(0)
        if hid not in paper_filled:
            paper_filled.append(hid)
    for hid in paper_filled:
        from backend.tips import kite_auto as ka
        ka.close_other(config, client, hid, now)
    for h in kh:                                # the trade facts, live while open, final at the close
        try:
            fx.refresh(bk.load(h["id"]) or h, now)
        except Exception:
            logger.exception("Tips facts #%s failed", h["id"])
    for key, html in lines:                     # the book's steps always; "entry reached" with push_hints
        if key.startswith("tips|reach|") and not config.tips.push_hints:
            continue
        bk.push(config, key, html)
    try:
        bk.snapshot_equity(config, now)
    except Exception:
        logger.exception("Tips equity snapshot failed")
    with get_db() as conn:
        from backend.database.models import set_setting
        set_setting(conn, "tips.quotes_at", t if quoted else (get_setting(conn, "tips.quotes_at") or ""))
    return {"hints": len(hs), "quoted": quoted, "events": n_ev, "lines": [ln for _, ln in lines]}


def _suspect_now(config, h: dict, ltp: float, now: datetime) -> bool:
    """🔎 tips.kite_level_check on the FIRST premium the poll sees for a waiting hint nothing has taken or armed: a level
    under ¼ or over 4× it is marked suspect (plan.level_suspect), a provisional stop built from it dropped, the plan
    rebuilt (no plan: waiting for a correction) and the record run restarted. True when it marked it."""
    e = h.get("entry") or {}
    if "checked_ltp" in e or e.get("suspect") or e.get("corrected_from") is not None or (e.get("mode") or "market") == "market":
        return False
    e["checked_ltp"] = float(ltp)
    h["entry"] = e
    run = h.get("run") or {}
    k = h.get("kite") if isinstance(h.get("kite"), dict) else {}
    if h.get("taken") or run.get("state") not in (None, "waiting") or (k.get("state") or "none") != "none":
        return False
    why = pl.level_suspect(e, ltp, None, config.tips)
    if not why:
        return False
    e["suspect"] = why
    if pl.stop_src(h.get("stop")) == "provisional":
        h["stop"] = {"kind": "none", "value": None}
    h["plan"] = pl.build(h, config.tips, datetime.fromisoformat(h["posted_at"]))
    nr = pl.new_run(h["plan"])
    for key in ("allowed", "paused"):
        nr[key] = bool(run.get(key))
    h["run"] = nr
    bk.event(h, now, f"⚠ {why} · waiting for the channel's correction · nothing arms", "code")
    return True


def _line(h: dict, text: str, now: datetime) -> str:
    from backend.alerts import messages as msg
    return msg.tips_line(h["id"], text, now)


def thin(conn, hid: int) -> int:
    """After a hint closes its 5-second quotes are thinned to the last one of each minute."""
    n = conn.execute("DELETE FROM tips_quotes WHERE hint_id = ? AND t NOT IN (SELECT MAX(t) FROM tips_quotes WHERE hint_id = ? "
                     "GROUP BY substr(t, 1, 16))", (hid, hid)).rowcount
    return n


class Tracker:
    """The quotes poll in its own thread (like the options book's minute, but every 5 s while a hint is open or
    waiting, every 60 s otherwise). Never raises out of its loop."""

    def __init__(self, state):
        self.state = state
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.last: Optional[dict] = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="tips-tracker", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            wait = POLL_SLOW_S
            try:
                self.last = poll(self.state.config, self.state.client)
                if self.last["hints"]:
                    wait = POLL_FAST_S
            except Exception:
                logger.exception("Tips tracker pass failed")
            self._stop.wait(wait)


# --- the record -----------------------------------------------------------------------------------------------------------

def group_of(h: dict) -> tuple[str, str]:
    side = (h.get("side") or "?").lower()
    sym, inst = h.get("symbol"), h.get("instrument")
    if inst == "commodity":
        return f"{sym}:{side}", f"{sym} · {side}"
    if inst == "option":
        if sym in dc.INDEX_NAMES:
            return f"index_opt:{side}", f"Index options · {side}"
        return f"stock_opt:{side}", f"Stock options · {side}"
    if inst == "future":
        return f"fut:{side}", f"Futures · {side}"
    if inst == "cash":
        return f"cash:{side}", f"Stocks · {side}"
    return f"other:{side}", f"Other · {side}"


def hour_of(h: dict) -> tuple[str, str]:
    t = datetime.fromisoformat(h["posted_at"])
    if t.hour < 9:
        return "h0", "before 9 AM"
    if t.hour == 9:
        return "h9", "9–10 AM posts"
    if t.hour == 10:
        return "h10", "10–11 AM posts"
    return "h11", "after 11 AM"


def _agg(hs: list[dict]) -> dict:
    sc = [h.get("score") or {} for h in hs]
    rs = [s["r"] for s in sc if s.get("r") is not None and not s.get("open")]
    return {"hints": len(hs), "t1_first": sum(1 for s in sc if s.get("first") == "t1"),
            "stop_first": sum(1 for s in sc if s.get("first") in ("stop", "trail")),
            "time_first": sum(1 for s in sc if s.get("first") in ("time", "expired")),
            "no_fill": sum(1 for s in sc if s.get("first") == "no_fill"),
            "open": sum(1 for h in hs if h.get("status") in bk.OPEN_STATUSES),
            "avg_r": round(sum(rs) / len(rs), 2) if rs else None,
            "pnl_lot": round(sum(s.get("pnl_lot") or 0 for s in sc if not s.get("open")), 2)}


def record(days: int = 30, channel: Optional[str] = None, now: Optional[datetime] = None) -> dict:
    """The channel's record over `days`: {by_instrument, by_hour, totals, untracked, you_vs_all, days, channel}."""
    now = now or datetime.now(IST)
    since = (now - timedelta(days=days)).isoformat(timespec="seconds")
    hs = bk.rows("posted_at >= ? AND channel != 'rehearsal'" + (" AND channel = ?" if channel else ""), (since, channel) if channel else (since,), order="id")
    with get_db() as conn:
        quoted = {r[0] for r in conn.execute("SELECT DISTINCT hint_id FROM tips_quotes q JOIN tips_hints h ON h.id = q.hint_id "
                                             "WHERE h.posted_at >= ?", (since,))}
    scored = [h for h in hs if h.get("plan") and h.get("tradingsymbol") and (h["id"] in quoted or (h.get("score") or {}).get("entry_reached"))]
    untracked = [h for h in hs if h not in scored]
    why: dict = {}
    for h in untracked:
        k = h.get("untracked_why") or ("not decoded" if not h.get("plan") else "no quotes yet")
        why[k] = why.get(k, 0) + 1

    def table(keyf) -> list[dict]:
        groups: dict = {}
        for h in scored:
            k, label = keyf(h)
            groups.setdefault(k, {"key": k, "label": label, "items": []})["items"].append(h)
        return [{"key": g["key"], "label": g["label"], **_agg(g["items"])} for g in sorted(groups.values(), key=lambda g: g["key"])]

    by_hour = table(hour_of)
    tot = _agg(scored)
    best = max((r for r in by_hour if r["avg_r"] is not None), key=lambda r: r["avg_r"], default=None)
    times = [datetime.fromisoformat(h["posted_at"]) for h in scored if (h.get("score") or {}).get("first") == "t1"]
    tot["best_hour"] = best["label"] if best else None
    tot["best_time"] = None
    if times:
        from backend.timefmt import ampm
        best_t = max(scored, key=lambda h: (h.get("score") or {}).get("r") or -99)
        tot["best_time"] = ampm(datetime.fromisoformat(best_t["posted_at"]))
    paper_taken = [h for h in hs if h.get("taken") and (h.get("pos") or {}).get("entry_px") is not None]
    skipped = [h for h in scored if h.get("status") == "skipped" and not (h.get("score") or {}).get("open")]
    # ⚡ a hint closed on Kite (real, never a dry run) counts its real net from the Kite ledger; its paper position (if
    # any) is not counted again
    from backend.tips import kite_book as kb
    ledger = kb.by_hint("kite")
    on_kite = [h for h in hs if isinstance(h.get("kite"), dict) and h["kite"].get("state") == "closed" and not h["kite"].get("dry")
               and h["id"] in ledger]
    kite_ids = {h["id"] for h in on_kite}
    taken = [h for h in paper_taken if h["id"] not in kite_ids]
    you = round(sum(h.get("pnl") or 0 for h in taken) + sum(ledger[i]["net"] or 0 for i in kite_ids), 2)
    return {"days": days, "channel": channel, "by_instrument": table(group_of), "by_hour": by_hour, "totals": tot,
            "untracked": {"count": len(untracked), "why": why},
            "you_vs_all": {"you": you, "all": tot["pnl_lot"], "took": len(taken) + len(kite_ids), "of": len(scored),
                           "on_kite": len(kite_ids), "paper": len(taken), "kite_net": round(sum(ledger[i]["net"] or 0 for i in kite_ids), 2),
                           "skips_right": sum(1 for h in skipped if ((h.get("score") or {}).get("pnl_lot") or 0) <= 0), "skips": len(skipped)},
            "kite_days": kb.days_view("kite", days, now)}


def first_call(days: int = 30, now: Optional[datetime] = None) -> Optional[str]:
    """The channel's usual first call: the median of each day's first hint time (IST) over `days`, 12-hour ('9:58 AM');
    None without a hint. Stored rows only (Home › Today)."""
    from statistics import median
    from backend.timefmt import ampm
    now = now or datetime.now(IST)
    since = (now - timedelta(days=days)).isoformat(timespec="seconds")
    first: dict = {}
    for h in bk.rows("posted_at >= ? AND posted_at < ? AND channel != 'rehearsal'", (since, now.isoformat(timespec="seconds")), order="id"):
        try:
            t = datetime.fromisoformat(h["posted_at"])
        except (TypeError, ValueError):
            continue
        t = t.astimezone(IST) if t.tzinfo else t
        m = t.hour * 60 + t.minute
        d = t.date().isoformat()
        first[d] = min(first.get(d, m), m)
    if not first:
        return None
    m = int(round(median(first.values())))
    return ampm(f"{m // 60:02d}:{m % 60:02d}")


# --- the page's views ---------------------------------------------------------------------------------------------------------

ACTIONS = {"new": ["take", "take_half", "skip", "pause"], "waiting": ["take", "take_half", "skip", "pause"],
           "paused": ["take", "skip", "resume"], "active": ["take", "take_half", "skip"]}


def _app_config():
    """The running app's config (the page's views), else the defaults (Kite orders off)."""
    try:
        from backend.api import routes
        if routes._state is not None:
            return routes._state.config
    except Exception:
        pass
    from backend.config import AppConfig
    return AppConfig()


def _was_text(w: Optional[dict], at: bool = True) -> str:
    """"510 yours (9:31:05 AM)" / "499 provisional (−25 %)" / "530 the channel's"."""
    from backend.tips import kite_orders as ko
    if not w or w.get("value") is None:
        return ""
    src = w.get("src")
    word = {"provisional": "provisional", "owner": "yours", "channel": "the channel's"}.get(src, src or "")
    tail = f" (−{w['pct']} %)" if src == "provisional" and w.get("pct") else (f" ({ko.t12(w['at'], seconds=True)})" if at and w.get("at") else "")
    return f"{pl.fmt(w['value'])} {word}{tail}".strip()


def stop_tile(h: dict) -> Optional[dict]:
    """🛑 The stop tile and the header chip, by code: {value_text, sub, cls (prov | mine | ""), src, chip, chip_tone, rev,
    settable}. None for no stop at all (the page keeps "no usable stop")."""
    from backend.tips import kite_orders as ko
    st = h.get("stop") or {}
    src = pl.stop_src(st)
    k = ko.kstate(dict(h))
    closed = h.get("status") in ("closed", "expired") or k.get("state") == "closed"
    settable = not closed and h.get("instrument") != "cash" and bool(h.get("side"))
    rev = bk.stop_rev(h)
    if not src:
        return {"value_text": None, "sub": None, "cls": "", "src": None, "chip": None, "chip_tone": None, "rev": rev, "settable": settable}
    if st.get("index"):                                   # 🛑 the channel's index stop: the premium figure struck beside it
        ix = st["index"]
        bs = (k.get("idx") or {}).get("backstop")
        sub = f"the app exits on any {ix.get('index') or 'index'} trade {'at or above' if ix.get('dir') == 'above' else 'at or below'} {pl.fmt(ix.get('value'))}" \
            + (f" · backstop {pl.fmt(bs)} on Kite" if bs is not None else "")
        return {"value_text": pl.idx_text(ix), "was_text": pl.fmt(st.get("value")) if st.get("value") is not None else None, "sub": sub,
                "cls": "", "src": src, "chip": None, "chip_tone": None, "rev": rev, "settable": settable}
    if st.get("kind") == "spot":
        return {"value_text": None, "sub": None, "cls": "", "src": src, "chip": None, "chip_tone": None, "rev": rev, "settable": settable}
    hist = [x for x in (st.get("hist") or []) if x.get("value") is not None]
    v = pl.fmt(st.get("value"))
    if src == "provisional":
        return {"value_text": f"{v} · provisional", "cls": "prov", "src": src, "rev": rev, "settable": settable,
                "sub": f"−{st.get('pct')} % of the entry level · replaced by the channel's SL when it comes · the risk guard uses it",
                "chip": f"stop provisional −{st.get('pct')} % · waiting for the channel's SL", "chip_tone": "w"}
    prev = list(reversed(hist[:-1]))                      # the stops before this one, newest first
    sub = ""
    if prev:
        sub = "was " + _was_text(prev[0]) + (" · before that " + _was_text(prev[1]) if len(prev) > 1 else "")
    if src == "owner":
        return {"value_text": f"{v} · yours", "cls": "mine", "src": src, "rev": rev, "settable": settable,
                "sub": (sub + " · " if sub else "") + "the channel's SL replaces it when it comes",
                "chip": f"stop {v} · yours · set {ko.t12(st.get('at'), seconds=True)}" if st.get("at") else f"stop {v} · yours", "chip_tone": "b"}
    chip = f"stop {v} · the channel's SL at {ko.t12(st.get('at'), seconds=True)}" if st.get("at") and prev else None
    return {"value_text": v, "cls": "", "src": src, "rev": rev, "settable": settable, "sub": sub or None,
            "chip": chip, "chip_tone": "ok" if chip else None}


def hint_view(h: dict, now: Optional[datetime] = None, config=None) -> dict:
    """One hint for the page (the keys the frontend reads). `kite`: the hint's Kite legs (⚡ Tips → Kite orders)."""
    from backend.timefmt import ampm
    from backend.tips import kite_orders as ko
    from backend.tips import vision as vs
    now = now or datetime.now(IST)
    run, pos = h.get("run") or {}, h.get("pos") if h.get("taken") else None
    posted = datetime.fromisoformat(h["posted_at"])
    st = h.get("status")
    acts = list(ACTIONS.get(st, []))
    if pos and pos.get("state") in ("armed", "open"):
        acts = ["exit", "trail"] + (["pause"] if run.get("state") == "waiting" else [])
    elif h.get("taken"):
        acts = []
    if not (h.get("plan") or {}).get("ok") or not h.get("tradingsymbol"):
        acts = [a for a in acts if a not in ("take", "take_half")]
    tg = (h.get("plan") or {}).get("targets") or h.get("targets") or []
    hits = len(((pos or {}).get("run") or run).get("hits") or [])
    exp = h.get("expiry")
    from backend.tips import card as cd
    cfg = config or _app_config()
    kv = ko.hint_kite(cfg, h)
    try:                                              # 💡 the card's Kite blocks (P&L strip, NOW tile, bar, chips, facts)
        cb = cd.blocks(cfg, h, now)
        kv["legs"] = cd.adjust_legs(h, kv["legs"], cb["trade_facts"])
    except Exception:
        logger.exception("Tips card #%s failed", h.get("id"))
        cb = {"pnl_strip": None, "now_tile": None, "dist": None, "said_next": [], "facts": None, "trade_facts": None,
              "log_open": False}
    try:                                              # 🤖 AI on Tips: the grade, the evening review, the pre-flight read
        from backend.tips import ai4
        cb["ai4"] = ai4.card_view(cfg, h)
    except Exception:
        logger.exception("Tips AI blocks #%s failed", h.get("id"))
        cb["ai4"] = None
    try:                                              # 📈 the market read: code tiles, the candle model (gated), [AI] lines
        from backend.market import view as mv
        cb["market"] = mv.card(cfg, h, now)
    except Exception:
        logger.exception("Market read block #%s failed", h.get("id"))
        cb["market"] = None
    try:                                              # 📏 the size cell: the lots by kite_size_mode, the reasoning, the risk guard
        from backend.tips import sizing
        kst = h.get("kite") if isinstance(h.get("kite"), dict) else {}
        live = kst.get("state") not in (None, "none")
        cb["sizing"] = sizing.cell(cfg, h, bk.last_ltp(h) if h.get("id") else None, lots=int(kst.get("lots") or 0) or None if live else None)
        if live and isinstance(kst.get("sizing"), dict) and cb["sizing"]:     # armed / on Kite: the reasoning as armed, the lots now
            cb["sizing"] = {**cb["sizing"], **{x: kst["sizing"][x] for x in ("line2", "line3", "mode") if kst["sizing"].get(x)}, "held": False,
                            "held_text": None}
    except Exception:
        logger.exception("Tips sizing #%s failed", h.get("id"))
        cb["sizing"] = None
    kv["taken"] = (h.get("kite") or {}).get("taken") if isinstance(h.get("kite"), dict) else None
    kv["footer"] = bk.kite_taken_text(h)
    tile, nowc = stop_tile(h), ko.now_cell(h)
    v = {**cb, "id": h["id"], "channel": h["channel"], "post_id": h["post_id"], "posted_at": h["posted_at"],
            "time": ampm(posted), "day": posted.date().isoformat(), "day_label": "today" if posted.date() == now.date() else f"{posted:%a %d %b}",
            "raw": h.get("raw") or "", "title": dc.title(h), "symbol": h.get("symbol"), "side": h.get("side"),
            "instrument": h.get("instrument"), "strike": h.get("strike"), "opt_type": h.get("opt_type"), "expiry": exp,
            "expiry_label": (f"{date.fromisoformat(exp):%a} {date.fromisoformat(exp).day} {date.fromisoformat(exp):%b}" if exp else None),
            "expiry_src": h.get("expiry_src"), "tradingsymbol": h.get("tradingsymbol"), "exchange": h.get("exchange"),
            "lot_size": h.get("lot_size"), "entry": h.get("entry"), "entry_text": pl.entry_text(h.get("entry") or {}),
            "stop": h.get("stop"), "stop_text": pl.stop_text(h.get("stop") or {}), "stop_tile": tile, "targets": h.get("targets") or [],
            "targets_hit": hits, "targets_text": pl.targets_text(tg, bool(h.get("open_ended"))), "open_ended": bool(h.get("open_ended")),
            "size_hint": h.get("size_hint"), "decoded": h.get("decoded") or {}, "plan": h.get("plan"), "status": st, "ended": h.get("ended"),
            "taken": bool(h.get("taken")), "lots": h.get("lots"), "entry_px": h.get("entry_px"), "exit_px": h.get("exit_px"),
            "pnl": h.get("pnl"), "ltp": run.get("last_ltp"), "events": h.get("events") or [], "tracked": bool(h.get("tracked")),
            "untracked_why": h.get("untracked_why"), "score": h.get("score"),
            "position": ({"state": pos.get("state"), "lots": pos.get("lots"), "half": pos.get("half"), "qty": pos.get("qty"),
                          "qty_open": bk.open_qty(pos), "entry_px": pos.get("entry_px"), "stop": pos["run"].get("stop"),
                          "spot_stop": pos["run"].get("spot_stop"), "trail": pos["run"].get("trail"), "realised": pos.get("realised"),
                          "charges": pos.get("charges"), "ended": pos.get("ended"), "override": pos.get("override"),
                          "booked": pos.get("booked") or [], "who": pos.get("who"), "size_src": pos.get("size_src")} if pos else None),
            "actions": acts, "telegram": f"take {h['id']} · take {h['id']} 2 · skip {h['id']}", "source": h.get("source"),
            "kite": kv, "shot": vs.shot_view(h), "now": nowc}
    qv = _quotes_view(h)
    if qv is not None:                                # 📡 only while the quote stream exists (off: the keys as before)
        v["quotes"] = qv
    try:                                              # 💡 card v2: the state badge, the story row, the fold counts, the footer
        from backend.tips import card2
        v.update(card2.card(h, kv, {**cb, "now": nowc}, now, cfg, tile))
    except Exception:
        logger.exception("Tips card v2 #%s failed", h.get("id"))
        v.update(state=None, story=None, fold_counts=None, foot=None)
    return v


def _quotes_view(h: dict) -> Optional[dict]:
    """📡 Where the card's quotes come from while the quote stream exists: {via stream | poll, age_s, text}; None with
    tips.quote_stream off (the card as before)."""
    try:
        from backend.tips import stream as qs
        return qs.STREAM.hint_view(h["id"]) if qs.STREAM is not None else None
    except Exception:
        return None


def feed_rows(kind: Optional[str] = None, limit: int = 50, channel: Optional[str] = None) -> list[dict]:
    from backend.timefmt import ampm
    from backend.tips import vision as vs
    where, args = [], []
    if kind:
        ks = [k.strip() for k in kind.split(",") if k.strip()]
        where.append(f"kind IN ({','.join('?' * len(ks))})")
        args += ks
    if channel:
        where.append("channel = ?")
        args.append(channel.lower())
    q = "SELECT * FROM tips_posts" + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY posted_at DESC, id DESC LIMIT ?"
    with get_db() as conn:
        rs = [dict(r) for r in conn.execute(q, (*args, int(limit)))]
    out = []
    for r in rs:
        k = r["kind"]
        label = {"hint": f"hint #{r['hint_id']}" if r["hint_id"] else "hint", "follow_up": f"follow-up #{r['hint_id']}" if r["hint_id"] else "follow-up",
                 "image": "image", "promo": "promo", "chatter": "chatter"}[k]
        if k == "follow_up":
            a = pl.followup_action(r["text"]).get("action")
            if a == "avoid":
                label = "follow-up · avoid"
        try:                                                 # 📷 the screenshot's read (kept forever; the file goes after 2 days)
            ocr = json.loads(r.get("ocr") or "null") or {}
        except (TypeError, ValueError):
            ocr = {}
        if k == "image" and r["hint_id"]:
            label = f"screenshot #{r['hint_id']}"
        out.append({"id": r["id"], "channel": r["channel"], "post_id": r["post_id"], "posted_at": r["posted_at"],
                    "time": ampm(datetime.fromisoformat(r["posted_at"])), "text": r["text"] if r["text"] or not r["has_media"] else "",
                    "has_media": bool(r["has_media"]), "kind": k, "hint_id": r["hint_id"], "classified_by": r["classified_by"],
                    "ai": r["classified_by"] == "ai", "label": label, "edited": bool(r["edited_at"]), "deleted": bool(r["deleted_at"]),
                    "source": r["source"], "ocr_line": vs.first_line(ocr) if not ocr.get("error") else None,
                    "ocr_error": ocr.get("error"), "ocr_facts": ocr.get("facts") or None})
    return out


def hints_list(status: Optional[str] = None, days: Optional[int] = None, channel: Optional[str] = None, now: Optional[datetime] = None,
               limit: int = 200) -> list[dict]:
    now = now or datetime.now(IST)
    where, args = [], []
    if status:
        ss = [s.strip() for s in status.split(",") if s.strip()]
        where.append(f"status IN ({','.join('?' * len(ss))})")
        args += ss
    if days:
        where.append("posted_at >= ?")
        args.append((now - timedelta(days=int(days))).isoformat(timespec="seconds"))
    if channel:
        where.append("channel = ?")
        args.append(channel.lower())
    return [hint_view(h, now) for h in bk.rows(" AND ".join(where), tuple(args), limit=limit)]


def summary(config, now: Optional[datetime] = None) -> dict:
    """GET /api/tips: {enabled, reader, channels, cards {open, book, channel30, you_vs_all, kite}, hints, feed, record, book,
    settings, quotes_at, any_open, at, kite (⚡ Tips → Kite orders: mode, kill, caps, open), kite_book (the Kite ledger), groups (the page groups: live / waiting / closed / not_taken ids)}."""
    from backend.tips import kite_orders as ko
    from backend.tips import reader as rd
    now = now or datetime.now(IST)
    today = now.date().isoformat()
    open_h = bk.rows("status IN ('new', 'waiting', 'active', 'paused') OR (taken = 1 AND json_extract(pos, '$.state') IN ('armed', 'open'))")
    today_h = bk.rows("posted_at >= ? AND channel != 'rehearsal'", (today,))
    last = bk.rows(limit=20)
    seen, hs = set(), []
    for h in open_h + today_h + last:
        if h["id"] not in seen:
            seen.add(h["id"])
            hs.append(h)
    views = [hint_view(h, now, config) for h in hs]
    rec = record(30, None, now)
    book = bk.view(config, now)
    with get_db() as conn:
        posts_today = conn.execute("SELECT kind, COUNT(*) FROM tips_posts WHERE posted_at >= ? GROUP BY kind", (today,)).fetchall()
        quotes_at = get_setting(conn, "tips.quotes_at") or None
    kinds = {r[0]: r[1] for r in posts_today}
    active = [v for v in views if v["status"] == "active"]
    waiting = [v for v in views if v["status"] in ("new", "waiting")]
    paused = [v for v in views if v["status"] == "paused"]
    first = active[0] if active else (waiting[0] if waiting else None)
    today_real = sum(t["net"] or 0 for t in book["trades"] if (t.get("closed_at") or "")[:10] == today)
    from backend.tips import kite_book as kb
    kbook = kb.view(config, now=now)
    cards = {
        "open": {"active": len(active), "new": len(waiting), "paused": len(paused),
                 "line": " · ".join([f"#{v['id']} {v['title'].split(' ', 1)[1]}" for v in active[:1]] + [f"#{v['id']} waiting" for v in waiting[:2]]),
                 "first": first["id"] if first else None,
                 "today": {"hints": kinds.get("hint", 0), "posts": sum(kinds.values()), "chatter": kinds.get("chatter", 0)}},
        "book": {"equity": book["equity"], "today": round(today_real + book["open_pnl"], 2), "lots_open": sum(p["lots"] for p in book["positions"]),
                 "since": book["since"], "taken": book["taken"], "won": book["won"], "capital": book["capital"]},
        "channel30": {**{k: rec["totals"][k] for k in ("hints", "t1_first", "stop_first", "no_fill", "avg_r", "best_hour", "best_time")}},
        "you_vs_all": rec["you_vs_all"],
        "kite": kb.card(config, kbook, now),
    }
    reader = rd.status()
    reader["channels"] = rd.channels_of(config)
    from backend.tips import card2
    return {"enabled": bool(config.tips.enabled), "reader": reader, "channels": rd.channels_of(config), "cards": cards, "hints": views,
            "groups": card2.groups(views),
            "feed": feed_rows(limit=50), "record": rec, "book": book, "settings": asdict(config.tips),
            "quotes_at": quotes_at, "any_open": bool(open_h), "at": now.isoformat(timespec="seconds"), "kite": ko.lite(config, now),
            "kite_book": kbook, **({"quote_stream": qs} if (qs := _stream_status()) is not None else {})}


def _stream_status() -> Optional[dict]:
    """📡 The quote stream's status for the Tips bar ({state stream | poll, last_tick_age, subscribed, reconnects, ...});
    None with tips.quote_stream off."""
    try:
        from backend.tips import stream as qs
        return qs.STREAM.status() if qs.STREAM is not None else None
    except Exception:
        return None


def health_rows(config) -> list[dict]:
    """🩺 tips_reader (live / preview / down / logged out) and tips_quotes (the last quote while a hint is open)."""
    from backend.tips import reader as rd
    on = bool(config.tips.enabled)
    st = rd.status()
    s = st["state"]
    with get_db() as conn:
        qat = get_setting(conn, "tips.quotes_at") or None
        n_open = conn.execute("SELECT COUNT(*) FROM tips_hints WHERE status IN ('new', 'waiting', 'active', 'paused')").fetchone()[0]
    off = "" if on else "Tips off · "
    rows = [{"key": "tips_reader", "name": "Tips reader", "ok": (not on) or s in ("live", "preview"), "warn": on and s == "preview" or (on and s == "logged_out"),
             "state": off + s + (f" · {st['reason']}" if st.get("reason") and s != "live" else ""),
             "detail": (f"{st.get('account_masked') or 'your account'} · " if s == "live" else "") + "channels: " + ", ".join(rd.channels_of(config)),
             "at": st.get("last_post_at")}]
    age = None
    if qat:
        try:
            age = (datetime.now(IST) - datetime.fromisoformat(qat)).total_seconds()
        except ValueError:
            age = None
    from backend.engine.overview import market_open
    stale = bool(n_open and market_open() and (age is None or age > 120))
    rows.append({"key": "tips_quotes", "name": "Tips quotes", "ok": True, "warn": stale,
                 "state": f"{n_open} open · last quote {round(age)} s ago" if age is not None and n_open else (f"{n_open} open · no quote yet" if n_open else "nothing open"),
                 "detail": "every 5 s while a hint is open or waiting · needs the market-data login", "at": qat})
    from backend.tips import kite_orders as ko
    rows.append(ko.health_row(config))                         # ⚡ tips_kite: mode, open orders, last sync, kill switch
    try:                                                       # 📡 tips_stream: only while the quote stream exists
        from backend.tips import stream as qs
        if qs.STREAM is not None:
            rows.append(qs.STREAM.health_row())
    except Exception:
        logger.exception("Tips stream health row failed")
    return rows
