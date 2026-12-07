"""🧩 The NIFTY weekly options book, paper only: directional option BUYING on the opening-range bias (three trades a day
at most), confirmed by the option chain, out by 15:10 at the latest. A bullish bias buys the ATM CE, a bearish one the
ATM PE; the hedge switch (off by default) also sells the same type hedge_points further out, and the exits then work on
the pair's value (bought - sold). The scheduler ticks it every minute 9:15-15:40 on trading days (`due` -> options_tick
-> `tick`); `steps` says what the minute does:

  first tick       contracts: the NIFTY weekly chain from the NFO dump (once a day), the near expiry, the lot size
  9:30             range: the index 9:15-9:30 high / low, the open's gap, the previous day's levels, the 9:30 chain
                   snapshot (the OI baseline)
  9:45-15:10       bias: on each 5-minute close the range / VWAP (futures) / previous-day test and a chain fetch
                   (snapshot); a bias -> the 0-3 chain score -> size -> the ATM strike -> the paper buy at mid + Rs 1.
                   After a stop the same bias once more (reentry_same_bias: a 5-minute close back over the range and
                   VWAP, the chain still >= 1) or a flipped bias; no bias by 15:10 = no trade today
  every minute     while a position is open: MTM from the quotes' mids, the exits (premium stop -stop_pct %, at
                   +be_after_pct % the stop moves to cost and trails trail_pts under the highest value, target
                   +target_pct %, the time stop: not +time_stop_gain_pct % within time_stop_min minutes, VWAP on
                   5-minute closes), the daily loss limit; a snapshot of the legs +-3 strikes
  15:10            the time exit; 15:20 the hard exit (nothing is ever held overnight)
  15:30            the close snapshot (the next day's OI baseline)        15:35  the day summary -> options_days
Guards (no new entry): kill switch, enable switch off, hold-today, event day, gap over max_gap_pct, daily loss limit,
max_trades_day done, outside the window, no Kite login ("no data"). The Real switch cannot be turned on: no webhook yet.
Rows recorded by the credit-spread book before (options_trades / options_days with `sold` / `credit`) are kept and stay
readable. Nothing here reads broker positions; Kite is used for quotes and candles only."""

import json
import threading
from datetime import date, datetime, time, timedelta
from typing import Optional

from backend.config import IST, AppConfig
from backend.database.models import get_candles, get_db, get_setting, now_ist, set_setting
from backend.logging_config.logger import setup_logger
from backend.options import bias as bs
from backend.options import candles_util
from backend.options import chain as ch
from backend.options import instruments as oi
from backend.options.bias import BULLISH
from backend.timefmt import ampm

logger = setup_logger("options")

_lock = threading.Lock()

TAG = "paper"
REAL_NOTE = "no webhook yet · stays off"
NOT_WIRED = "not wired"
TICK_START, TICK_END = time(9, 15), time(15, 40)
RANGE_AT, HARD_EXIT_AT, CLOSE_SNAP_AT, SUMMARY_AT = time(9, 30), time(15, 20), time(15, 30), time(15, 35)
MARKET_CLOSE = time(15, 30)
STEPS = ("contracts", "range", "bias", "mtm", "kill_exit", "time_exit", "hard_exit", "no_trade", "close_snap", "summary")
STOP_WHYS = ("premium stop", "trail stop", "time stop", "vwap stop")      # a same-bias re-entry only after one of these
BUY_TYPE = {bs.BULLISH: "CE", bs.BEARISH: "PE"}
KIND_WORD = {"first": "first entry", "flip": "re-entry · flipped bias", "same": "re-entry · same bias"}
LIVE_SNAP_EXTRA = 3                        # the live snapshot: the legs' strikes +-3
EXIT_LABEL = {"premium stop": "premium stop", "trail stop": "trail stop", "time stop": "time stop", "vwap stop": "VWAP stop", "target": "target",
              "time exit": "time exit", "hard exit": "hard exit", "kill": "kill switch", "closed by you": "closed by you",
              "breakeven stop": "breakeven stop"}          # (the last one: rows of the old credit-spread book)


def exits_text(stop_pct: float, target_pct: float, vwap: bool) -> str:
    """'exits: −25% / +50% · VWAP on': on the entry line, the timeline and the open footer."""
    return f"exits: −{float(stop_pct):g}% / +{float(target_pct):g}% · VWAP {'on' if vwap else 'off'}"


def entries_text(c) -> str:
    """'entries: any time 9:45 AM–3:10 PM · same bias once after a stop'."""
    return f"entries: any time {ampm(c.window_start)}–{ampm(c.time_exit)}" + (" · same bias once after a stop" if c.reentry_same_bias else " · a flipped bias only after a trade")


def hedge_text(c) -> str:
    return f"on · sell {c.hedge_points:g} pts further out" if c.hedge else f"off · plain buy · on = sell {c.hedge_points:g} pts further out"


def vwap_rule_text(c) -> str:
    """'2 5-minute closes back through VWAP in a row, or one 10 pts through' (the VWAP stop's two settings)."""
    n, m = max(1, int(c.vwap_stop_closes)), float(c.vwap_stop_margin_pts)
    first = "a 5-minute close back through VWAP" if n == 1 else f"{n} 5-minute closes back through VWAP in a row"
    return first + (f", or one {m:g} pts through" if m > 0 and n > 1 else "")


def exits_rule(c) -> str:
    return (f"Exits: premium −{c.stop_pct:g}% · to cost at +{c.be_after_pct:g}%, then trail {c.trail_pts:g} pts · target +{c.target_pct:g}% · "
            f"time stop {c.time_stop_min:g} min / +{c.time_stop_gain_pct:g}% · " + (vwap_rule_text(c) if c.vwap_exit else "VWAP exit off")
            + f" · {ampm(c.time_exit)} time exit · {ampm('15:20')} hard exit")


def rules_text(c) -> list[str]:
    """The Rules panel (Book / Bias / Chain / Strikes / Size / Exits / No entry / Fills / Entries) from the saved settings."""
    win = f"{ampm(c.window_start)}–{ampm(c.time_exit)}"
    return [
        f"NIFTY weekly options only · paper only · BUY the ATM CE on a bullish bias, the ATM PE on a bearish one · hedge switch: also sell one "
        f"{c.hedge_points:g} points further out ({'on' if c.hedge else 'off'})",
        f"Bias {win} on 5-minute closes: above the 9:15–9:30 range high, above the futures VWAP and over the previous day's high = BULLISH (mirror = BEARISH)",
        "Chain score 0-3 at the bias: walls, OI change since 9:30 (else the previous close), PCR · 2-3 full size · 1 half · 0 no trade",
        f"Bought strike: ATM (nearest 50) · hedge (when on): {c.hedge_points:g} points further out",
        "Size: 1 lot per ₹1,50,000, 2 lots at most · VIX > 20 or a crowded PCR halves it",
        exits_rule(c),
        f"No entry: event day, gap > {c.max_gap_pct:g}%, daily loss {c.daily_loss_pct:g}% of capital, kill switch, hold-today, {c.max_trades_day} trades done, outside the window",
        "Paper fills at the mid ± ₹1 a leg, never at the last price · charges per order like a real account · nothing is held overnight",
        f"Entries: any time {win} on the bias signal · " + ("after a stop the same bias once more · " if c.reentry_same_bias else "after a trade a flipped bias only · ")
        + f"max {c.max_trades_day} trades a day",
    ]


# --- switches -------------------------------------------------------------------------------------------------

def killed() -> bool:
    with get_db() as conn:
        return get_setting(conn, "options.killed") == "1"


def set_killed(on: bool, config: AppConfig, client=None, now: Optional[datetime] = None) -> dict:
    """The kill switch: on, an open position is closed at once (at the quotes when there are any, else at the last mids)."""
    with get_db() as conn:
        set_setting(conn, "options.killed", "1" if on else "0")
    closed = None
    if on:
        with _lock:
            st = _state()
            if st and st.get("open"):
                now = now or datetime.now(IST)
                closed = _exit(st, config, client, now, "kill", force=True)
                _note(st, now, "kill switch ON · position closed")
                _save(st)
            elif st:
                _note(st, now or datetime.now(IST), "kill switch ON")
                _save(st)
    return {"killed": on, "closed": closed}


def switches(config: AppConfig) -> dict:
    c = config.options
    return {"paper": bool(c.paper), "real": False, "enabled": bool(c.enabled), "vwap_exit": bool(c.vwap_exit), "reentry_same_bias": bool(c.reentry_same_bias),
            "hedge": bool(c.hedge), "killed": killed(), "real_allowed": False, "real_note": REAL_NOTE}


SWITCH_KEYS = ("paper", "enabled", "vwap_exit", "reentry_same_bias", "hedge")


def set_switches(config: AppConfig, **flags) -> dict:
    """paper / enabled / vwap_exit / reentry_same_bias / hedge; real=True is refused (ValueError "not wired"). Saved
    with the settings; the hedge switch applies to the next entry."""
    from backend.config import save_config
    if flags.get("real"):
        raise ValueError(NOT_WIRED)
    start(config)
    for k in SWITCH_KEYS:
        if flags.get(k) is not None:
            setattr(config.options, k, bool(flags[k]))
    config.options.real = False
    save_config(config)
    return switches(config)


# --- state ------------------------------------------------------------------------------------------------------

def _state() -> Optional[dict]:
    with get_db() as conn:
        r = conn.execute("SELECT payload FROM options_state WHERE id = 1").fetchone()
    return json.loads(r[0]) if r else None


def has_account() -> bool:
    with get_db() as conn:
        return conn.execute("SELECT 1 FROM options_state WHERE id = 1").fetchone() is not None


def _save(st: dict) -> None:
    st["updated_at"] = now_ist()
    with get_db() as conn:
        conn.execute("INSERT OR REPLACE INTO options_state (id, payload) VALUES (1, ?)", (json.dumps(st),))


def _new(config: AppConfig, day: str) -> dict:
    cap = float(config.options.capital)
    return {"started": day, "started_at": now_ist(), "capital": cap, "cash": cap, "charges": 0.0, "deposits": [], "day": None,
            "open": None, "last_day": None, "notes": [], "alerts": [], "alerted": {}}


def _new_day(st: dict, today: str) -> dict:
    return {"date": today, "done": [], "checked": [], "checks": [], "timeline": [], "status": "waiting", "why": None, "range": None,
            "prev": None, "open_px": None, "gap_pct": None, "vwap": None, "vix": None, "bias": None, "bias_at": None, "biases": [],
            "steps": None, "chain": None, "score": None, "chain_line": None, "trades": 0, "realised": 0.0, "charges": 0.0, "hold": False,
            "no_data": False, "expiry": None, "sessions": None, "lot_size": None, "size_note": None, "day_start": round(_equity(st), 2),
            "skipped": [], "closed": [], "same_used": [], "kinds": []}


def reset() -> None:
    with _lock, get_db() as conn:
        conn.execute("DELETE FROM options_state")


def _tl(st: dict, now: datetime, text: str, key: Optional[str] = None) -> None:
    """A line on today's timeline (with its 12-hour time), once per key."""
    d = st["day"]
    if key and any(x.get("key") == key for x in d["timeline"]):
        return
    d["timeline"].append({"t": ampm(now), "hm": now.strftime("%H:%M"), "text": text, "key": key})


def _alert(st: dict, now: datetime, kind: str, text: str, key: Optional[str] = None, data: Optional[dict] = None) -> None:
    """An alert the API lists and the scheduler sends to Telegram (alerts/jobs.py `run_options_tick`, once per key):
    `data` carries what the message builder needs (the position, the trade, the day row); `key` is unique for the day."""
    day = now.date().isoformat()
    k = f"{day}|{key or kind}"
    if k in st.setdefault("alerted", {}):
        return
    st["alerted"][k] = now_ist()
    st.setdefault("alerts", []).append({"at": now.isoformat(timespec="seconds"), "t": ampm(now), "day": day, "kind": kind, "text": text, "tag": TAG,
                                        "key": key or kind, "data": data})
    st["alerts"] = st["alerts"][-60:]
    if len(st["alerted"]) > 400:                              # the once-a-day keys: keep the last week's
        keep = (date.fromisoformat(day) - timedelta(days=7)).isoformat()
        st["alerted"] = {k: v for k, v in st["alerted"].items() if k[:10] >= keep}


def _note(st: dict, now: datetime, text: str) -> None:
    st.setdefault("notes", []).append({"at": now.isoformat(timespec="seconds"), "text": text})
    st["notes"] = st["notes"][-100:]


# --- money ------------------------------------------------------------------------------------------------------

def charges(premium: float, sell: bool) -> float:
    """Charges of one option order on `premium` rupees of premium (price x quantity): brokerage Rs 20, STT 0.1% on the
    sell side, exchange 0.0495%, SEBI Rs 10 a crore, GST 18% on brokerage + exchange, stamp 0.003% on the buy side."""
    brokerage = 20.0
    stt = 0.001 * premium if sell else 0.0
    exch = 0.000495 * premium
    sebi = premium / 1e7 * 10
    gst = 0.18 * (brokerage + exch)
    stamp = 0.00003 * premium if not sell else 0.0
    return round(brokerage + stt + exch + sebi + gst + stamp, 2)


def _qty(o: dict) -> int:
    return int(o["lots"]) * int(o["lot_size"])


def _value(o: dict) -> float:
    """The position's value per unit now: the bought premium (hedge on: bought - sold), else the entry."""
    return o.get("value") if o.get("value") is not None else o["entry"]


def _open_pnl(o: Optional[dict]) -> float:
    if not o:
        return 0.0
    return round((_value(o) - o["entry"]) * _qty(o) - o["charges_in"], 2)


def _equity(st: dict) -> float:
    """Cash plus what the open position is worth now (the premium paid already left the cash)."""
    o = st.get("open")
    return st["cash"] + (_value(o) * _qty(o) if o else 0.0)


def _daily_loss(st: dict, cfg) -> dict:
    d = st.get("day") or {}
    used = -min(0.0, float(d.get("realised") or 0.0) + _open_pnl(st.get("open")))
    limit = round(cfg.daily_loss_pct / 100 * st["capital"], 2)
    return {"used": round(used, 2), "limit": limit, "hit": used >= limit > 0}


def lots_for(cfg, capital: float, vix: Optional[float], score: int, crowded: bool) -> tuple[int, list[str]]:
    """The size: 1 lot per capital_per_lot up to max_lots; VIX over vix_half halves (1 at least); score 1 halves (may
    reach 0 = no trade); a crowded PCR halves (1 at least). (lots, notes)."""
    notes = []
    lots = min(int(cfg.max_lots), int(capital // cfg.capital_per_lot))
    if vix is not None and vix > cfg.vix_half:
        lots = max(1, lots // 2)
        notes.append(f"VIX {vix:.1f} > {cfg.vix_half:g} · half size")
    if score == 1:
        lots //= 2
        notes.append("chain score 1 · half size")
    if crowded:
        lots = max(1, lots // 2)
        notes.append("PCR crowded · half size")
    return lots, notes


# --- data (Kite: quotes and 1-minute candles only) ---------------------------------------------------------------

def _has_token(client) -> bool:
    return client is not None and bool(getattr(client, "has_token", False))


def _bars(client, token: int, day: str) -> list[dict]:
    """Today's 1-minute bars of a token from Kite's minute history ({t, o, h, l, c, v})."""
    d = date.fromisoformat(day)
    rows = client.historical_minute(token, d, d)
    return candles_util.from_kite(rows).get(day, [])


def _daily_nifty() -> list[dict]:
    with get_db() as conn:
        return get_candles(conn, oi.INDEX_TOKEN, limit=10)


def _contracts(st: dict) -> list[dict]:
    exp = st["day"].get("expiry")
    return oi.chain(exp) if exp else []


def _fetch_chain(client, st: dict, now: datetime, spot_hint: Optional[float], with_vix: bool = False, strikes: Optional[list] = None) -> Optional[dict]:
    """One quote call for the chain rows around the spot hint (or the given strikes); None without a login / quotes."""
    if not _has_token(client):
        return None
    d = st["day"]
    rows = ch.pick_rows(_contracts(st), spot_hint or 0, strikes=strikes)
    if not rows:
        return None
    try:
        res = ch.fetch(client, rows, now.time(), int(d.get("sessions") or 0), spot_hint, with_vix)
    except Exception as exc:
        logger.warning("Options chain quote failed: %s", exc)
        return None
    return res if res["rows"] else None


def _chain_block(res: dict, base: Optional[dict], sc: Optional[dict], expiry: str) -> dict:
    """The chain as the page shows it: per strike CE / PE {oi, oi_chg, iv, ltp, delta}, the walls, PCR, IV sides."""
    spot = res["spot"]
    chg = ch.per_strike_change(res["rows"], base["rows"] if base else None)
    by = {}
    for r in res["rows"]:
        k = by.setdefault(r["strike"], {"strike": r["strike"]})
        k[r["type"].lower()] = {"oi": r["oi"], "oi_chg": chg.get((r["strike"], r["type"])), "iv": round(r["iv"] * 100, 1) if r["iv"] else None,
                                "ltp": r["ltp"], "mid": r["mid"], "delta": r["delta"]}
    w = (sc or {}).get("walls") or ch.walls(res["rows"], spot)
    return {"at": res["at"], "expiry": expiry, "spot": spot, "vix": res.get("vix"), "atm": ch.grid(spot),
            "strikes": [by[k] for k in sorted(by)], "walls": {"support": w["support"], "resistance": w["resistance"]},
            "pcr": (sc or {}).get("pcr") if sc else ch.pcr(res["rows"], spot), "score": (sc or {}).get("score"), "line": (sc or {}).get("line"),
            "oi_chg": (sc or {}).get("oi_chg") if sc else ch.oi_change(res["rows"], base["rows"] if base else None, spot),
            "iv": ch.iv_sides(res["rows"], spot), "baseline": base["kind"] if base else None, "crowded": (sc or {}).get("crowded")}


# --- the steps ---------------------------------------------------------------------------------------------------

def _entries_open(c, t: time) -> bool:
    """Inside the entry window: window_start up to (not at) the time exit."""
    return bs.hm(c.window_start) <= t < bs.hm(c.time_exit)


def steps(now: datetime, config: AppConfig, st: dict, is_killed: bool = False) -> list[str]:
    """Which steps this minute runs (pure): see the module docstring."""
    c, d, t, out = config.options, st["day"], now.time(), []
    done, o = d["done"], st.get("open")
    if is_killed and o:
        out.append("kill_exit")
    if "contracts" not in done and t < MARKET_CLOSE:
        out.append("contracts")
    if "range" not in done and RANGE_AT <= t < MARKET_CLOSE and not d["no_data"]:
        out.append("range")
    slot = bs.slot_of(t)
    if ("range" in done or "range" in out) and _entries_open(c, bs.hm(slot)) and slot not in d["checked"] \
            and not d["no_data"] and d["status"] not in ("done",):
        out.append("bias")
    if o and not is_killed:
        out.append("mtm")
        if t >= bs.hm(c.time_exit) and "time_exit" not in done:
            out.append("time_exit")
        if t >= HARD_EXIT_AT:
            out.append("hard_exit")
    if t >= bs.hm(c.time_exit) and d["status"] == "waiting" and "no_trade" not in done:
        out.append("no_trade")
    if t >= CLOSE_SNAP_AT and "close_snap" not in done:
        out.append("close_snap")
    if t >= SUMMARY_AT and "summary" not in done and not o:
        out.append("summary")
    return out


def tick(config: AppConfig, client, now: Optional[datetime] = None) -> dict:
    """The minute's work: starts the book on the first tick, rolls the day, runs `steps`. {ran, status, open}."""
    now = now or datetime.now(IST)
    today = now.date().isoformat()
    with _lock:
        st = _state() or _new(config, today)
        if st.get("day") is None or st["day"]["date"] != today:
            if st.get("day") and "summary" not in st["day"]["done"]:
                _summarise(st, config, datetime.combine(date.fromisoformat(st["day"]["date"]), SUMMARY_AT, tzinfo=IST))
            st["day"] = _new_day(st, today)
        ran = steps(now, config, st, killed())
        for s in ran:
            try:
                getattr(_Steps, s)(st, config, client, now)
            except Exception as exc:
                logger.exception("Options step %s failed", s)
                _tl(st, now, f"{s} failed · {str(exc)[:80]}", key=f"fail|{s}|{now.strftime('%H:%M')}")
        if st["day"]["status"] == "closed" and now.time() >= bs.hm(config.options.time_exit):
            st["day"]["status"] = "done"                          # the window shut: no re-entry possible any more
        _save(st)
        return {"ran": ran, "status": st["day"]["status"], "open": bool(st.get("open")), "day": today}


def _no_data(st: dict, now: datetime, why: str) -> None:
    d = st["day"]
    d["no_data"], d["status"], d["why"] = True, "no_data", f"no data · {why}"
    _tl(st, now, f"no data · {why}", key="no_data")
    _alert(st, now, "no_data", f"no data · {why}", key="no_data", data={"why": why})


def _no_trade_data(d: dict, config: AppConfig, now: datetime) -> dict:
    """What the "no trade today" message says: the range, where VWAP sits against it, the next look."""
    from backend.ingest.holidays import is_trading_day
    rng, vw = d.get("range") or {}, d.get("vwap")
    where = None
    if rng and vw:
        where = "in the middle" if rng["low"] <= vw <= rng["high"] else ("over the range" if vw > rng["high"] else "under the range")
    nxt = now.date() + timedelta(days=1)
    for _ in range(10):
        if is_trading_day(nxt):
            break
        nxt += timedelta(days=1)
    c = config.options
    return {"range": rng or None, "vwap": vw, "vwap_where": where, "window_end": c.time_exit, "window_start": c.window_start,
            "next": nxt.isoformat(), "checks": len(d.get("checked") or [])}


class _Steps:
    """One static method per step; each takes (st, config, client, now) and records itself in st['day']['done']."""

    @staticmethod
    def contracts(st, config, client, now):
        d = st["day"]
        today = now.date()
        if _has_token(client):
            try:
                oi.refresh(client, today)
            except Exception as exc:
                logger.warning("Options contracts refresh failed: %s", exc)
        exp = oi.near_expiry(today.isoformat())
        if not exp:
            if not _has_token(client):
                _no_data(st, now, "Kite login missing")
            else:
                _no_data(st, now, "no NIFTY option contracts")
            d["done"].append("contracts")
            return
        d["expiry"], d["lot_size"] = exp, oi.lot_size(exp)
        d["sessions"] = oi.sessions_to_expiry(exp, today)
        d["done"].append("contracts")
        _tl(st, now, f"expiry {exp} · {d['sessions']} session{'s' if d['sessions'] != 1 else ''} to expiry · lot {d['lot_size']}", key="contracts")

    @staticmethod
    def range(st, config, client, now):
        d = st["day"]
        today = now.date().isoformat()
        if not _has_token(client):
            _no_data(st, now, "Kite login missing")
            return
        try:
            idx = _bars(client, oi.INDEX_TOKEN, today)
        except Exception as exc:
            logger.warning("Options index bars failed: %s", exc)
            idx = []
        rng = bs.opening_range(idx)
        if not rng:
            if now.time() >= time(9, 45):
                _no_data(st, now, "no index candles")
            return                                              # try again next minute
        d["range"] = rng
        d["open_px"] = idx[0]["o"]
        d["prev"] = bs.prev_day_levels(_daily_nifty(), today)
        d["gap_pct"] = bs.gap_pct(d["open_px"], d["prev"]["close"]) if d["prev"] else None
        d["done"].append("range")
        _tl(st, now, f"range {rng['low']:,.0f}-{rng['high']:,.0f}" + (f" · gap {d['gap_pct']:+.2f}%" if d["gap_pct"] is not None else "")
            + (f" · prev day {d['prev']['low']:,.0f}-{d['prev']['high']:,.0f}" if d["prev"] else " · no previous-day candle"), key="range")
        spot = idx[-1]["c"]
        res = _fetch_chain(client, st, now, spot, with_vix=True)
        if res and d.get("expiry"):
            ch.snapshot(today, "open", d["expiry"], res["rows"], res["spot"], now.isoformat(timespec="seconds"))
            d["vix"] = res.get("vix")
            d["chain"] = _chain_block(res, None, None, d["expiry"])
            _tl(st, now, f"9:30 chain snapshot · spot {res['spot']:,.0f}" + (f" · VIX {res['vix']:.1f}" if res.get("vix") else ""), key="open_snap")

    @staticmethod
    def bias(st, config, client, now):
        c, d = config.options, st["day"]
        today, slot = now.date().isoformat(), bs.slot_of(now.time())
        d["checked"].append(slot)
        if not _has_token(client):
            _no_data(st, now, "Kite login missing")
            return
        fut = oi.future()
        try:
            idx = _bars(client, oi.INDEX_TOKEN, today)
            futb = _bars(client, fut["token"], today) if fut else []
        except Exception as exc:
            logger.warning("Options minute bars failed: %s", exc)
            return
        bar = bs.last_closed_5m(idx, slot)
        if not bar or not d["range"]:
            return
        vw = bs.vwap(futb, until=slot)
        res = bs.test_bias(bar["c"], d["range"], vw, d["prev"])
        same = _same_bias_candidate(d, c, res, slot)
        if same and res["bias"] in (None, same):                  # the same bias again: range + VWAP only (the previous day not needed)
            res = {**res, "bias": same, "same": True}
        d["vwap"] = vw
        d["checks"].append({"t": slot, "close": bar["c"], "vwap": vw, "bias": res["bias"], **res["checks"], **({"same": True} if res.get("same") else {})})
        d["checks"] = d["checks"][-20:]
        spot = idx[-1]["c"]
        q = _fetch_chain(client, st, now, spot, with_vix=True)
        base = ch.baseline(today, d["expiry"]) if d.get("expiry") else None
        sc = None
        if q:
            ch.snapshot(today, "bias", d["expiry"], q["rows"], q["spot"], now.isoformat(timespec="seconds"))
            d["vix"] = q.get("vix") or d.get("vix")
            if res["bias"]:
                sc = ch.score(res["bias"], q["rows"], q["spot"], base["rows"] if base else None, c.pcr_bull, c.pcr_bear)
            d["chain"] = _chain_block(q, base, sc, d["expiry"])
        if not res["bias"]:
            return
        _bias_found(st, config, client, now, slot, res, bar, vw, q, sc)

    @staticmethod
    def mtm(st, config, client, now):
        why = _mark(st, config, client, now)
        if why:
            _exit(st, config, client, now, why)
        elif st.get("open") is not None and _daily_loss(st, config.options)["hit"]:
            dl = _daily_loss(st, config.options)
            _alert(st, now, "daily_loss", f"daily loss limit reached · {dl['used']:,.0f} of {dl['limit']:,.0f} · no new entries today · "
                   "the open position keeps its stops", key="daily_loss", data=dl)

    @staticmethod
    def kill_exit(st, config, client, now):
        _exit(st, config, client, now, "kill", force=True)

    @staticmethod
    def time_exit(st, config, client, now):
        st["day"]["done"].append("time_exit")
        _exit(st, config, client, now, "time exit")

    @staticmethod
    def hard_exit(st, config, client, now):
        _exit(st, config, client, now, "hard exit", force=True)

    @staticmethod
    def no_trade(st, config, client, now):
        d, c = st["day"], config.options
        d["done"].append("no_trade")
        d["status"], d["why"] = "no_trade", f"no break by {ampm(c.time_exit)}"
        _tl(st, now, "no trade today · no bias by " + ampm(c.time_exit), key="no_trade")
        _alert(st, now, "no_trade", f"no trade today · no bias by {ampm(c.time_exit)}", key="no_trade", data=_no_trade_data(d, config, now))

    @staticmethod
    def close_snap(st, config, client, now):
        d = st["day"]
        d["done"].append("close_snap")
        if not _has_token(client) or not d.get("expiry"):
            return
        spot = (d.get("chain") or {}).get("spot")
        res = _fetch_chain(client, st, now, spot, with_vix=True)
        if res:
            ch.snapshot(now.date().isoformat(), "close", d["expiry"], res["rows"], res["spot"], now.isoformat(timespec="seconds"))
            d["chain"] = _chain_block(res, ch.baseline(now.date().isoformat(), d["expiry"]), None, d["expiry"])
            _tl(st, now, f"close snapshot · spot {res['spot']:,.0f}", key="close_snap")

    @staticmethod
    def summary(st, config, client, now):
        _summarise(st, config, now)


# --- the bias found: score, size, strike, entry --------------------------------------------------------------------

def _same_bias_candidate(d: dict, c, res: dict, slot: str) -> Optional[str]:
    """reentry_same_bias: the bias to re-enter on the same side, or None. Only after a trade stopped out (premium /
    trail / time / VWAP stop), once per bias a day, on a LATER 5-minute close back over the range and the VWAP
    (bullish: close > range high and > VWAP; bearish: the mirror)."""
    if not c.reentry_same_bias or not d.get("biases") or not d.get("closed"):
        return None
    last, lastx = d["biases"][-1], d["closed"][-1]
    if lastx["why"] not in STOP_WHYS or last in (d.get("same_used") or []):
        return None
    if lastx.get("hm") and slot <= lastx["hm"]:
        return None
    sign = 1 if last == BULLISH else -1
    return last if res["checks"]["range"] == sign and res["checks"]["vwap"] == sign else None


def _guard_reasons(st: dict, config: AppConfig, now: datetime, bias: str, same: bool = False) -> list[str]:
    c, d = config.options, st["day"]
    today = now.date().isoformat()
    out = []
    if killed():
        out.append("kill switch")
    if not c.enabled:
        out.append("switched off")
    if not c.paper:
        out.append("paper off")
    if d.get("hold"):
        out.append("hold today")
    if bs.is_event_day(today, c.event_days):
        out.append("event day")
    if d.get("gap_pct") is not None and abs(d["gap_pct"]) > c.max_gap_pct:
        out.append(f"gap {d['gap_pct']:+.2f}% > {c.max_gap_pct:g}%")
    if _daily_loss(st, c)["hit"]:
        out.append("daily loss limit")
    if d["trades"] >= c.max_trades_day:
        out.append(f"{c.max_trades_day} trades done")
    if d["trades"] >= 1 and d["biases"] and d["biases"][-1] == bias and not same:
        lastx = (d.get("closed") or [{}])[-1]
        if not c.reentry_same_bias:
            out.append("re-entry only on a flipped bias")
        elif bias in (d.get("same_used") or []):
            out.append("same-bias re-entry used")
        elif lastx.get("why") and lastx["why"] not in STOP_WHYS:
            out.append(f"same bias · the last exit was a {EXIT_LABEL.get(lastx['why'], lastx['why'])}, not a stop")
        else:
            out.append("re-entry only on a flipped bias")
    if not _entries_open(c, now.time()):
        out.append(f"entries end at {ampm(c.time_exit)}")
    if st.get("open"):
        out.append("a position is open")
    return out


def _bias_found(st, config, client, now, slot, res, bar, vw, q, sc) -> None:
    c, d = config.options, st["day"]
    bias = res["bias"]
    prev = d["prev"] or {}
    level = prev.get("high") if bias == bs.BULLISH else prev.get("low")
    word = "over" if bias == bs.BULLISH else "under"
    steps_ = [{"n": 1, "name": "Opening range", "ok": True, "text": f"5-min close {bar['c']:,.2f} {word} the range {'high' if bias == bs.BULLISH else 'low'} "
               f"{(d['range']['high'] if bias == bs.BULLISH else d['range']['low']):,.0f}", "close": bar["c"], "range": d["range"]},
              {"n": 2, "name": "VWAP (futures)", "ok": True, "text": f"close {bar['c']:,.2f} {word} VWAP {vw:,.2f}" if vw else "VWAP unknown", "vwap": vw},
              {"n": 3, "name": "Previous day", "ok": True, "text": f"close {bar['c']:,.2f} {'≥' if bias == bs.BULLISH else '≤'} prev {'high' if bias == bs.BULLISH else 'low'} {level:,.0f}" if level else "no previous-day level", "level": level},
              {"n": 4, "name": "Option chain", "ok": bool(sc and sc["score"] >= 1), "text": sc["line"] if sc else "chain not available", "score": sc["score"] if sc else None}]
    same = bool(res.get("same"))
    if same:
        steps_[2] = {**steps_[2], "ok": res["checks"]["prev"] == (1 if bias == bs.BULLISH else -1),
                     "text": steps_[2]["text"] + " · not needed for a same-bias re-entry"}
    if bias != d.get("bias"):
        _tl(st, now, f"{bias} · close {bar['c']:,.0f} · VWAP {vw:,.0f}" if vw else f"{bias} · close {bar['c']:,.0f}", key=f"bias|{bias}|{slot}")
    if bias != d.get("bias") or not d["biases"] or d["biases"][-1] != bias or (same and not st.get("open")):   # the record freezes once this bias was traded
        d["bias"], d["bias_at"], d["steps"] = bias, ampm(now), steps_
        d["score"], d["chain_line"] = (sc["score"] if sc else None), (sc["line"] if sc else None)
    reasons = _guard_reasons(st, config, now, bias, same)
    if reasons:
        if "a position is open" not in reasons:
            key = "skip|" + "|".join(reasons)
            if key not in d["skipped"]:
                d["skipped"].append(key)
                _tl(st, now, f"{bias} · no entry · {' · '.join(reasons)}", key=key)
                loud = [r for r in reasons if not r.startswith(("re-entry only", f"{c.max_trades_day} trades", "same-bias", "same bias", "entries end"))]
                if loud:                                           # the day's own limits are not news; the guards are
                    kind = "event_day" if "event day" in reasons else "skipped"
                    _alert(st, now, kind, f"{bias} found · no entry · {' · '.join(reasons)}", key=key, data={"bias": bias, "reasons": reasons})
        return
    if not q or not sc:
        _tl(st, now, f"{bias} · chain not available · no entry", key=f"nochain|{slot}")
        return
    if sc["score"] == 0:
        _tl(st, now, f"{bias} · chain disagrees ({sc['line']})", key=f"disagree|{bias}")
        _alert(st, now, "chain_disagrees", f"bias found · chain disagrees · {bias} · {sc['line']}", key=f"disagree|{bias}", data={"bias": bias, "line": sc["line"], "score": 0})
        return
    lots, notes = lots_for(c, st["capital"], q.get("vix"), sc["score"], sc["crowded"])
    d["size_note"] = " · ".join(notes) if notes else None
    for n in notes:
        if n.startswith("VIX"):
            _alert(st, now, "vix_half", n, key="vix_half", data={"vix": q.get("vix"), "half_at": c.vix_half, "lots": lots})
    if lots < 1:
        _tl(st, now, f"{bias} · no trade · " + (" · ".join(notes) or "0 lots"), key=f"nolots|{bias}")
        _alert(st, now, "no_trade_size", f"{bias} · no trade · " + (" · ".join(notes) or "0 lots"), key=f"nolots|{bias}", data={"bias": bias, "notes": notes})
        return
    sel = pick_strikes(bias, q["rows"], q["spot"], c.hedge, c.hedge_points)
    if not sel["ok"]:
        _tl(st, now, f"{bias} · no trade · {sel['why']}", key=f"nostrike|{bias}")
        _alert(st, now, "no_trade_strikes", f"{bias} · no trade · {sel['why']}", key=f"nostrike|{bias}", data={"bias": bias, "why": sel["why"]})
        return
    kind = "first" if d["trades"] == 0 else ("same" if same else "flip")
    why = None
    if kind == "same":
        last = d["closed"][-1]
        side = "over" if bias == bs.BULLISH else "under"
        why = (f"after the {EXIT_LABEL.get(last['why'], last['why'])} at {last['t']}: close {bar['c']:,.0f} back {side} the range "
               f"{'high' if bias == bs.BULLISH else 'low'} {(d['range']['high'] if bias == bs.BULLISH else d['range']['low']):,.0f}" + (f" and VWAP {vw:,.0f}" if vw else ""))
    _enter(st, config, now, bias, q, sc, sel, lots, kind=kind, why=why)


def pick_strikes(bias: str, rows: list[dict], spot: float, hedge: bool, hedge_points: float) -> dict:
    """The bought leg = the ATM strike (nearest 50) of the CE (bullish) / PE (bearish); with the hedge on, the sold leg =
    the same type hedge_points further out of the money. {ok, bought, hedge (None when off), why}."""
    kind = BUY_TYPE[bias]
    atm = ch.grid(spot)
    b = ch.row(rows, atm, kind)
    if b is None or not b.get("mid"):
        return {"ok": False, "why": f"strike {atm:,.0f} {kind} not quoted"}
    h = None
    if hedge:
        hk = atm + hedge_points if kind == "CE" else atm - hedge_points
        h = ch.row(rows, hk, kind)
        if h is None or h.get("mid") is None:
            return {"ok": False, "why": f"hedge {hk:,.0f} {kind} not quoted"}
    return {"ok": True, "bought": b, "hedge": h, "why": ""}


def _position(c, d: dict, now: datetime, bias: str, q: dict, sel: dict, lots: int) -> tuple[dict, float]:
    """One paper position: buy at mid + 1 (the hedge, when on, sold at mid - 1). (position, entry charges)."""
    lot = int(d["lot_size"] or 0)
    qty = lots * lot
    leg = lambda r, px, side: {"strike": r["strike"], "type": r["type"], "tradingsymbol": r["tradingsymbol"], "token": r["token"], "side": side,
                               "entry": px, "mid_at_entry": r["mid"], "last": r["mid"], "iv": r["iv"], "delta": r["delta"]}
    bought_px = round(sel["bought"]["mid"] + 1.0, 2)
    hedge = leg(sel["hedge"], round(max(0.05, sel["hedge"]["mid"] - 1.0), 2), "SELL") if sel.get("hedge") else None
    entry = round(bought_px - (hedge["entry"] if hedge else 0.0), 2)
    ch_in = charges(bought_px * qty, sell=False) + (charges(hedge["entry"] * qty, sell=True) if hedge else 0.0)
    o = {"bias": bias, "expiry": d["expiry"], "sessions": d.get("sessions"), "expiry_day": (d.get("sessions") or 0) == 0, "lots": lots, "lot_size": lot, "qty": qty,
         "bought": leg(sel["bought"], bought_px, "BUY"), "hedge": hedge, "entry": entry, "debit_rs": round(entry * qty, 2),
         "stop_pct": float(c.stop_pct), "target_pct": float(c.target_pct), "stop_premium": round(entry * (1 - c.stop_pct / 100), 2),
         "be_at": round(entry * (1 + c.be_after_pct / 100), 2), "be_active": False, "trail_pts": float(c.trail_pts), "high": entry,
         "target_value": round(entry * (1 + c.target_pct / 100), 2), "time_stop_min": int(c.time_stop_min),
         "time_stop_at": round(entry * (1 + c.time_stop_gain_pct / 100), 2), "gained": False,
         "worst_case": round(entry * qty, 2), "charges_in": round(ch_in, 2),
         "opened_at": now.isoformat(timespec="seconds"), "opened_t": ampm(now), "spot_at_entry": q["spot"], "vwap_at_entry": d.get("vwap"),
         "value": entry, "pnl": round(-ch_in, 2), "spot": q["spot"], "vwap_checked": [], "n": d["trades"] + 1, "vwap_exit": bool(c.vwap_exit),
         "vwap_closes": int(c.vwap_stop_closes), "vwap_margin": float(c.vwap_stop_margin_pts), "vwap_through": 0,
         "exits": exits_text(c.stop_pct, c.target_pct, c.vwap_exit)}
    return o, ch_in


def legs_text(o: dict) -> str:
    """'bought 24,000 CE @ 120.00' (+ ' · sold hedge 24,200 CE @ 40.00 · net 80.00' with the hedge on)."""
    b, h = o["bought"], o.get("hedge")
    out = f"bought {b['strike']:,.0f} {b['type']} @ {b['entry']:.2f}"
    return out + (f" · sold hedge {h['strike']:,.0f} {h['type']} @ {h['entry']:.2f} · net {o['entry']:.2f}" if h else "")


def _enter(st: dict, config: AppConfig, now: datetime, bias: str, q: dict, sc: dict, sel: dict, lots: int, kind: str = "first",
           why: Optional[str] = None) -> dict:
    """The paper entry: buy at mid + 1 (the hedge sold at mid - 1); charges per order; the state's open position.
    `kind` first / flip (a re-entry on the flipped bias) / same (a same-bias re-entry after a stop; `why` says what brought it)."""
    c, d = config.options, st["day"]
    o, ch_in = _position(c, d, now, bias, q, sel, lots)
    st["cash"] -= o["entry"] * o["qty"] + ch_in
    st["charges"] += ch_in
    d["charges"] += ch_in
    o.update({"score": sc["score"], "chain_line": sc["line"], "kind": kind, "entry_why": why, "max_trades": c.max_trades_day})
    st["open"] = o
    d["biases"].append(bias)
    if kind == "same":
        d.setdefault("same_used", []).append(bias)
    d.setdefault("kinds", []).append(kind)
    d["trades"] += 1
    d["status"] = "open"
    head = {"first": "", "flip": "re-entry · flipped bias · ", "same": f"re-entry · same bias · {why} · " if why else "re-entry · same bias · "}[kind]
    _tl(st, now, f"{head}{legs_text(o)} · {lots} lot{'s' if lots != 1 else ''} · paid ₹{o['debit_rs']:,.0f} · stop {o['stop_premium']:.2f} · "
        f"target {o['target_value']:.2f} · {o['exits']}", key=f"entry|{o['n']}")
    _alert(st, now, "entry", f"{bias} · {KIND_WORD[kind] + ' · ' if kind != 'first' else ''}{legs_text(o)} · stop {o['stop_premium']:.2f} · "
           f"target {o['target_value']:.2f} · worst case ₹{o['worst_case']:,.0f} · {sc['line']}", key=f"entry|{o['n']}",
           data={**o, "range": d.get("range"), "prev": d.get("prev"), "vix": d.get("vix"), "close": (d.get("checks") or [{}])[-1].get("close") if d.get("checks") else None,
                 "window": {"start": c.window_start, "end": c.time_exit}})
    return o


# --- the open position: MTM, stops, exits ---------------------------------------------------------------------------

def _leg_quotes(client, st: dict, now: datetime, o: Optional[dict] = None) -> Optional[dict]:
    """The legs' quotes (+-3 strikes of the bought type) in one call; snapshot 'live'. {rows: {tradingsymbol: row}, spot}."""
    o = o or st["open"]
    ks = [o["bought"]["strike"]] + ([o["hedge"]["strike"]] if o.get("hedge") else [])
    lo, hi = min(ks), max(ks)
    strikes = [lo + i * ch.STRIKE_STEP for i in range(-LIVE_SNAP_EXTRA, int((hi - lo) / ch.STRIKE_STEP) + LIVE_SNAP_EXTRA + 1)]
    res = _fetch_chain(client, st, now, o.get("spot"), strikes=strikes)
    if not res:
        return None
    rows = [r for r in res["rows"] if r["type"] == o["bought"]["type"]]
    ch.snapshot(now.date().isoformat(), "live", o["expiry"], rows, res["spot"], now.isoformat(timespec="seconds"))
    return {"rows": {r["tradingsymbol"]: r for r in rows}, "spot": res["spot"]}


def price_exit(o: dict, value: float, minutes: float) -> Optional[str]:
    """One mark of the position's value (per unit) `minutes` after the entry: updates the high, arms the to-cost / trail
    stop, and returns the exit that fires (premium stop / trail stop / target / time stop) or None. Pure on `o`."""
    o["value"] = value
    o["high"] = max(float(o.get("high") or o["entry"]), value)
    if value >= o["time_stop_at"]:
        o["gained"] = True
    if not o["be_active"] and o["high"] >= o["be_at"]:
        o["be_active"] = True
    if o["be_active"]:
        o["stop_premium"] = round(max(o["stop_premium"], o["entry"], o["high"] - o["trail_pts"]), 2)
    if value <= o["stop_premium"]:
        return "trail stop" if o["be_active"] else "premium stop"
    if value >= o["target_value"]:
        return "target"
    if not o["gained"] and minutes >= o["time_stop_min"] > 0:
        return "time stop"
    return None


def _mark(st: dict, config: AppConfig, client, now: datetime) -> Optional[str]:
    """MTM the open position from the quotes' mids and return the exit reason when one fires (None otherwise)."""
    o, c = st["open"], config.options
    q = _leg_quotes(client, st, now) if _has_token(client) else None
    if not q:
        return None
    b = q["rows"].get(o["bought"]["tradingsymbol"])
    h = q["rows"].get(o["hedge"]["tradingsymbol"]) if o.get("hedge") else None
    if not b or not b.get("mid") or (o.get("hedge") and (not h or h.get("mid") is None)):
        return None
    o["bought"]["last"], o["bought"]["iv"], o["bought"]["delta"] = b["mid"], b["iv"], b["delta"]
    if h:
        o["hedge"]["last"], o["hedge"]["iv"], o["hedge"]["delta"] = h["mid"], h["iv"], h["delta"]
    o["spot"] = q["spot"]
    o["marked_at"] = now.isoformat(timespec="seconds")
    was_be = o["be_active"]
    minutes = (now - datetime.fromisoformat(o["opened_at"])).total_seconds() / 60
    why = price_exit(o, round(b["mid"] - (h["mid"] if h else 0.0), 2), minutes)
    o["pnl"] = _open_pnl(o)
    if o["be_active"] and not was_be:
        o["be_t"] = ampm(now)
        _tl(st, now, f"premium {o['value']:.2f} · up {c.be_after_pct:g}% · stop to cost, trailing {o['trail_pts']:g} pts", key=f"be|{o['n']}")
    if why:
        return why
    t = now.time()
    slot = bs.slot_of(t)
    if c.vwap_exit and bs.is_5m_close(t) and slot not in o["vwap_checked"] and t < bs.hm(c.time_exit):     # the vwap_exit switch
        o["vwap_checked"].append(slot)
        try:
            today = now.date().isoformat()
            fut = oi.future()
            idx = _bars(client, oi.INDEX_TOKEN, today)
            futb = _bars(client, fut["token"], today) if fut else []
        except Exception as exc:
            logger.warning("Options VWAP check failed: %s", exc)
            return None
        bar = bs.last_closed_5m(idx, slot)
        vw = bs.vwap(futb, until=slot)
        if bar and vw:
            st["day"]["vwap"] = vw
            o["vwap"] = vw
            if vwap_stop_fires(o, c, bar["c"], vw):
                return "vwap stop"
    return None


def vwap_stop_fires(o: dict, c, close: float, vw: float) -> bool:
    """The VWAP stop on one 5-minute close: through VWAP against the bias counts (o["vwap_through"], reset by a close
    on the bias side); it fires on vwap_stop_closes such closes in a row, or on one close through by at least
    vwap_stop_margin_pts NIFTY points (0 = no margin rule). closes 1 + margin 0 = the first close through (the old rule)."""
    dist = (vw - close) if o["bias"] == bs.BULLISH else (close - vw) if o["bias"] == bs.BEARISH else 0.0
    if dist <= 0:
        o["vwap_through"] = 0
        return False
    o["vwap_through"] = int(o.get("vwap_through") or 0) + 1
    margin = float(getattr(c, "vwap_stop_margin_pts", 0) or 0)
    return o["vwap_through"] >= max(1, int(getattr(c, "vwap_stop_closes", 1) or 1)) or (margin > 0 and dist >= margin)


def _exit(st: dict, config: AppConfig, client, now: datetime, why: str, force: bool = False) -> Optional[dict]:
    """Close the open position at the quotes (sell the bought leg at mid - 1, buy the hedge back at mid + 1): a row in
    options_trades. Without quotes the exit waits (the hard exit at 15:20 and the kill switch close at the last known
    mids instead: nothing is held overnight). Returns the trade row or None."""
    o = st.get("open")
    if not o:
        return None
    d = st["day"]
    hg = o.get("hedge")
    q = _leg_quotes(client, st, now, o) if _has_token(client) else None
    b = q["rows"].get(o["bought"]["tradingsymbol"]) if q else None
    h = q["rows"].get(hg["tradingsymbol"]) if q and hg else None
    est = not (b and b.get("mid") and (not hg or (h and h.get("mid") is not None)))
    if est and not force:
        _tl(st, now, f"{EXIT_LABEL.get(why, why)} · no quote · retrying", key=f"noquote|{why}|{now.strftime('%H:%M')}")
        return None
    b_mid = b["mid"] if not est else o["bought"]["last"]
    b_px = round(max(0.05, b_mid - 1.0), 2)
    h_px = round((h["mid"] if not est else hg["last"]) + 1.0, 2) if hg else None
    qty = _qty(o)
    value = round(b_px - (h_px or 0.0), 2)
    ch_out = charges(b_px * qty, sell=True) + (charges(h_px * qty, sell=False) if hg else 0.0)
    st["cash"] += value * qty - ch_out
    st["charges"] += ch_out
    d["charges"] += ch_out
    net = round((value - o["entry"]) * qty - o["charges_in"] - ch_out, 2)
    t = {"day": d["date"], "n": o["n"], "bias": o["bias"], "strategy": "buy", "expiry": o["expiry"], "sessions": o.get("sessions"), "lots": o["lots"],
         "lot_size": o["lot_size"], "qty": qty, "bought": {**o["bought"], "exit": b_px}, "hedge": {**hg, "exit": h_px} if hg else None,
         "entry": o["entry"], "exit": value, "debit_rs": o["debit_rs"], "high": o.get("high"), "stop_pct": o.get("stop_pct"), "target_pct": o.get("target_pct"),
         "gross": round((value - o["entry"]) * qty, 2), "charges": round(o["charges_in"] + ch_out, 2), "net": net,
         "in": o["opened_t"], "out": ampm(now), "opened_at": o["opened_at"], "closed_at": now.isoformat(timespec="seconds"), "why": why,
         "label": EXIT_LABEL.get(why, why), "est": est, "score": o["score"], "chain_line": o["chain_line"], "be_active": o["be_active"], "be_t": o.get("be_t"),
         "spot_in": o.get("spot_at_entry"), "spot_out": q["spot"] if q else o.get("spot"), "book": TAG, "kind": o.get("kind") or "first",
         "entry_why": o.get("entry_why"), "vwap_exit": bool(o.get("vwap_exit", True))}
    with get_db() as conn:
        conn.execute("INSERT INTO options_trades (day, payload) VALUES (?, ?)", (d["date"], json.dumps(t)))
    d["realised"] = round(d["realised"] + net, 2)
    d["closed"].append({"n": o["n"], "why": why, "net": net, "t": ampm(now), "hm": now.strftime("%H:%M"), "kind": o.get("kind") or "first"})
    st["open"] = None
    c = config.options
    d["status"] = "done" if d["trades"] >= c.max_trades_day or now.time() >= bs.hm(c.time_exit) else "closed"
    label = EXIT_LABEL.get(why, why)
    d["why"] = label
    _tl(st, now, f"{label} · sold {o['bought']['strike']:,.0f} {o['bought']['type']} @ {b_px:.2f}" + (f" · bought hedge back @ {h_px:.2f}" if hg else "")
        + f" · net {net:+,.0f}" + (" · at the last known mid" if est else ""), key=f"exit|{o['n']}")
    _alert(st, now, "exit", f"{label} · {o['bias']} {o['bought']['strike']:,.0f} {o['bought']['type']} · net ₹{net:+,.0f}"
           + (" · closed at the last known mid (no quote)" if est else ""), key=f"exit|{o['n']}", data=t)
    return t


def strikes_of(t: dict) -> Optional[str]:
    """'24,000 CE' / '24,000 CE / 24,200 CE hedge' (a buy row) or '24,800 PE / 24,550 PE' (a credit-spread row of before)."""
    if t.get("bought"):
        b, h = t["bought"], t.get("hedge")
        return f"{b['strike']:,.0f} {b['type']}" + (f" / {h['strike']:,.0f} {h['type']} hedge" if h else "")
    if t.get("sold") and t.get("hedge"):
        return f"{t['sold']['strike']:,.0f} {t['sold']['type']} / {t['hedge']['strike']:,.0f} {t['hedge']['type']}"
    return None


def _summarise(st: dict, config: AppConfig, now: datetime) -> dict:
    """The 15:35 day summary: one row in options_days (rewritten if the day is summarised again), the equity row."""
    d = st["day"]
    if "summary" in d["done"]:
        return d
    d["done"].append("summary")
    if d["status"] == "waiting":
        d["status"], d["why"] = "no_trade", d["why"] or "no bias"
    eq = round(_equity(st), 2)
    trades = _trades_of(d["date"])
    first = trades[0] if trades else None
    row = {"day": d["date"], "status": d["status"], "why": d["why"], "range": d["range"], "gap_pct": d["gap_pct"], "prev": d["prev"], "vwap": d["vwap"],
           "vix": d["vix"], "bias": d["bias"], "bias_at": d["bias_at"], "score": d["score"], "chain_line": d["chain_line"], "expiry": d["expiry"],
           "sessions": d["sessions"], "trades": d["trades"], "pnl": round(d["realised"], 2), "charges": round(d["charges"], 2), "equity": eq,
           "mtm": round(eq - (d.get("day_start") or eq), 2), "size_note": d["size_note"], "strategy": "buy",
           "strikes": strikes_of(first) if first else None, "entry": first.get("entry") if first else None, "lots": first["lots"] if first else None,
           "result": _result(trades) if trades else d["why"], "notes": d["timeline"], "closed": d["closed"], "no_data": d["no_data"],
           "kinds": d.get("kinds") or [], "rows": len(trades), "entries": entries_text(config.options)}
    with get_db() as conn:
        conn.execute("INSERT OR REPLACE INTO options_days (day, payload) VALUES (?, ?)", (d["date"], json.dumps(row)))
        conn.execute("INSERT OR REPLACE INTO options_equity (day, equity, gross, nifty) VALUES (?, ?, ?, ?)",
                     (d["date"], eq, round(eq + st["charges"], 2), (d.get("chain") or {}).get("spot")))
    st["last_day"] = row
    _tl(st, now, f"day summary · {row['result']} · P&L {row['pnl']:+,.0f}", key="summary")
    dl = days(10000)
    traded = [x for x in dl if x.get("trades")]
    _alert(st, now, "summary", f"day summary · {row['result']} · P&L ₹{row['pnl']:+,.0f} · equity ₹{eq:,.0f}", key="summary",
           data={"row": row, "book": {"equity": eq, "capital": st["capital"], "started": st.get("started"), "days": len(dl), "traded": len(traded),
                                      "won": sum(1 for x in traded if (x.get("pnl") or 0) > 0), "return": round((eq - st["capital"]) / st["capital"] * 100, 2) if st["capital"] else 0.0}})
    return row


def _result(trades: list[dict]) -> str:
    """The day's result line: each trade's exit label, a re-entry marked ('re-entry premium stop')."""
    out = [("re-entry " if t.get("kind") in ("flip", "same") else "") + t["label"] for t in trades]
    return out[0] if len(out) == 1 else " · ".join(out)


# --- by hand: close, hold, capital ---------------------------------------------------------------------------------

def close_now(config: AppConfig, client, now: Optional[datetime] = None) -> dict:
    """Close the open position now (the UI confirms first). ValueError when nothing is open."""
    now = now or datetime.now(IST)
    with _lock:
        st = _state()
        if not st or not st.get("open"):
            raise ValueError("no position is open")
        t = _exit(st, config, client, now, "closed by you", force=True)
        _save(st)
        return {"status": "ok", "trade": t}


def hold_today(config: AppConfig, now: Optional[datetime] = None, note: str = "hold today") -> dict:
    """No entries today (an open position keeps its exits)."""
    now = now or datetime.now(IST)
    today = now.date().isoformat()
    with _lock:
        st = _state() or _new(config, today)
        if st.get("day") is None or st["day"]["date"] != today:
            st["day"] = _new_day(st, today)
        st["day"]["hold"] = True
        _tl(st, now, f"hold today · {note}", key="hold")
        _save(st)
    return {"status": "ok", "hold": True, "day": today}


def set_capital(config: AppConfig, capital: float) -> dict:
    """A new capital: before the start it is the setting; afterwards the difference is money added / withdrawn."""
    from backend.config import save_config
    capital = float(capital)
    with _lock:
        st = _state()
        config.options.capital = capital
        delta = None
        if st and st.get("cash") == st["capital"] and not st.get("day") and not st.get("deposits"):
            st["capital"] = st["cash"] = capital                  # untouched book: the setting simply changes
            _save(st)
        elif st:
            delta = round(capital - st["capital"], 2)
            if st["cash"] + delta < 0:
                raise ValueError(f"withdrawing {-delta:,.0f} is more than the cash ({st['cash']:,.0f})")
            st["cash"] += delta
            st["capital"] = capital
            if st.get("day"):
                st["day"]["day_start"] = (st["day"].get("day_start") or capital) + delta
            st.setdefault("deposits", []).append({"at": now_ist(), "amount": delta, "capital": capital})
            _save(st)
        save_config(config)
        return {"status": "ok", "capital": capital, "delta": delta}


# --- views -----------------------------------------------------------------------------------------------------------

def _trades_of(day: str) -> list[dict]:
    with get_db() as conn:
        return [json.loads(r[0]) for r in conn.execute("SELECT payload FROM options_trades WHERE day = ? ORDER BY id", (day,))]


def trades(limit: int = 100) -> list[dict]:
    with get_db() as conn:
        return [{**json.loads(r[1]), "id": r[0]} for r in conn.execute("SELECT id, payload FROM options_trades ORDER BY id DESC LIMIT ?", (limit,))]


def _ai_why(rows: list) -> list:
    """🤖 why: the AI's "likely cause" line on the closed trades (ai_why: {id, text, at} | None)."""
    from backend.ai import why
    return why.attach(rows, "options")


def days(limit: int = 30) -> list[dict]:
    with get_db() as conn:
        return [json.loads(r[0]) for r in conn.execute("SELECT payload FROM options_days ORDER BY day DESC LIMIT ?", (limit,))]


def _curve() -> dict:
    with get_db() as conn:
        rows = conn.execute("SELECT day, equity FROM options_equity ORDER BY day").fetchall()
    return {"dates": [r[0] for r in rows], "net": [r[1] for r in rows]}


def chain_view(st: Optional[dict] = None, today: Optional[str] = None) -> dict:
    """GET /api/options/chain: today's chain block (else the last snapshot, read back)."""
    st = st or _state()
    today = today or now_ist()[:10]
    d = (st or {}).get("day") or {}
    if d.get("chain") and d.get("date") == today:
        return d["chain"]
    snap = ch.last_snapshot()
    if not snap:
        return {"strikes": [], "at": None}
    spot = snap["spot"] or 0
    by = {}
    for r in snap["rows"]:
        k = by.setdefault(r["strike"], {"strike": r["strike"]})
        k[r["type"].lower()] = {"oi": r["oi"], "oi_chg": None, "iv": round(r["iv"] * 100, 1) if r["iv"] else None, "ltp": r["ltp"], "mid": None, "delta": r["delta"]}
    w = ch.walls(snap["rows"], spot) if spot else {"support": None, "resistance": None}
    return {"at": snap["ts"], "expiry": snap["expiry"], "spot": spot, "vix": None, "atm": ch.grid(spot) if spot else None, "strikes": [by[k] for k in sorted(by)],
            "walls": {"support": w["support"], "resistance": w["resistance"]}, "pcr": ch.pcr(snap["rows"], spot) if spot else None, "score": None, "line": None,
            "oi_chg": None, "iv": ch.iv_sides(snap["rows"], spot) if spot else {"put": None, "call": None}, "baseline": None, "kind": snap["kind"]}


def _open_view(o: Optional[dict], c) -> Optional[dict]:
    """The open position as the page shows it: the bought leg (with the stop) and the hedge when on."""
    if not o:
        return None
    value = _value(o)
    near_stop = value <= o["stop_premium"] * 1.1
    legs = [{"leg": "bought", "side": "BUY", "strike": o["bought"]["strike"], "type": o["bought"]["type"], "tradingsymbol": o["bought"]["tradingsymbol"],
             "entry": o["bought"]["entry"], "last": o["bought"]["last"], "iv": round(o["bought"]["iv"] * 100, 1) if o["bought"].get("iv") else None,
             "delta": o["bought"].get("delta"), "qty": o["qty"], "stop": o["stop_premium"], "near_stop": near_stop, "be_active": o["be_active"],
             "pnl": round((o["bought"]["last"] - o["bought"]["entry"]) * o["qty"], 2)}]
    h = o.get("hedge")
    if h:
        legs.append({"leg": "hedge", "side": "SELL", "strike": h["strike"], "type": h["type"], "tradingsymbol": h["tradingsymbol"], "entry": h["entry"], "last": h["last"],
                     "iv": round(h["iv"] * 100, 1) if h.get("iv") else None, "delta": h.get("delta"), "qty": o["qty"], "stop": None,
                     "pnl": round((h["entry"] - h["last"]) * o["qty"], 2)})
    paid = "net debit" if h else "premium paid"
    stop_note = "to cost · trailing" if o["be_active"] else f"−{o['stop_pct']:g}%"
    return {**{k: o.get(k) for k in ("bias", "expiry", "sessions", "expiry_day", "lots", "lot_size", "qty", "entry", "debit_rs", "stop_pct", "target_pct", "stop_premium",
                                     "be_at", "be_active", "high", "trail_pts", "target_value", "worst_case", "charges_in", "opened_at", "opened_t", "score", "chain_line", "n")},
            "kind": o.get("kind") or "first", "entry_why": o.get("entry_why"), "hedged": bool(h),
            "legs": legs, "value": value, "value_rs": round(value * o["qty"], 2), "pnl": _open_pnl(o), "spot": o.get("spot"), "vwap": o.get("vwap") or o.get("vwap_at_entry"),
            "marked_at": o.get("marked_at"), "near_stop": near_stop, "gain_pct": round((value / o["entry"] - 1) * 100, 1) if o["entry"] else None,
            "footer": f"{paid} ₹{o['debit_rs']:,.0f} · value ₹{value * o['qty']:,.0f} · stop {o['stop_premium']:.2f} ({stop_note}) · "
                      f"target {o['target_value']:.2f} · time exit {ampm(c.time_exit)} · {exits_text(o['stop_pct'], o['target_pct'], c.vwap_exit)}"}


def _cards(st: Optional[dict], cfg, dl: list, eq: float, open_pnl: float) -> list[dict]:
    cap = st["capital"] if st else float(cfg.capital)
    traded = [d for d in dl if d.get("trades")]
    won = [d for d in traded if (d.get("pnl") or 0) > 0]
    today = (st or {}).get("day") or {}
    mtm = round(eq - (today.get("day_start") or cap), 2) if st else 0.0
    return [{"key": "capital", "label": "Capital", "value": cap, "sub": f"{len((st or {}).get('deposits') or [])} deposits" if st else "not started", "fmt": "rs"},
            {"key": "equity", "label": "Equity", "value": round(eq, 2), "sub": f"net {eq - cap:+,.0f} · {((eq - cap) / cap * 100 if cap else 0):+.2f}%", "fmt": "rs"},
            {"key": "today", "label": "Today", "value": mtm, "sub": f"realised {today.get('realised', 0.0):+,.0f} · open {open_pnl:+,.0f}", "fmt": "rs_signed"},
            {"key": "win", "label": "Win rate", "value": round(len(won) / len(traded) * 100, 0) if traded else None, "sub": f"{len(won)} of {len(traded)} days traded", "fmt": "pct"},
            {"key": "days", "label": "Days", "value": len(dl), "sub": f"{sum(1 for d in dl if d.get('status') == 'no_trade')} no trade · {sum(1 for d in dl if d.get('no_data'))} no data", "fmt": "n"},
            {"key": "charges", "label": "Charges", "value": round((st or {}).get("charges") or 0.0, 2), "sub": "paper · per order like a real account", "fmt": "rs"}]


def _bias_steps(d: dict, c) -> dict:
    steps_ = d.get("steps")
    if not steps_:
        rng = d.get("range")
        prev = d.get("prev") or {}
        last = (d.get("checks") or [{}])[-1] if d.get("checks") else {}
        steps_ = [{"n": 1, "name": "Opening range", "ok": None, "text": f"range {rng['low']:,.0f}-{rng['high']:,.0f}" + (f" · last 5-min close {last['close']:,.0f}" if last.get("close") else "") if rng else "waiting for 9:30"},
                  {"n": 2, "name": "VWAP (futures)", "ok": None, "text": f"VWAP {last['vwap']:,.0f}" if last.get("vwap") else "from the first 5-minute close"},
                  {"n": 3, "name": "Previous day", "ok": None, "text": f"prev day {prev['low']:,.0f}-{prev['high']:,.0f}" if prev else "no previous-day candle"},
                  {"n": 4, "name": "Option chain", "ok": None, "text": (d.get("chain") or {}).get("line") or "scored when a bias is found"}]
    return {"state": d.get("bias"), "at": d.get("bias_at"), "score": d.get("score"), "line": d.get("chain_line"), "steps": steps_, "checks": d.get("checks") or [],
            "window": {"start": ampm(c.window_start), "end": ampm(c.time_exit)}}


def _entry_hint(d: dict, c, now: datetime, o: Optional[dict]) -> Optional[str]:
    """What can still open today, in one line ('re-entry possible until 3:10 PM · bullish again on a close back over
    the range and VWAP · or a bearish flip'); None when nothing can."""
    if not d or o or d.get("no_data") or d.get("hold"):
        return None
    used = d.get("trades") or 0
    if not (used and used < c.max_trades_day and d.get("status") == "closed" and now.time() < bs.hm(c.time_exit)):
        return None
    b = f"re-entry possible until {ampm(c.time_exit)}"
    lastx = (d.get("closed") or [{}])[-1]
    last = (d.get("biases") or [None])[-1]
    if c.reentry_same_bias and last and last not in (d.get("same_used") or []) and lastx.get("why") in STOP_WHYS:
        b += f" · {last.lower()} again on a close back {'over' if last == BULLISH else 'under'} the range and VWAP"
    if last:
        b += f" · or a {'bearish' if last == BULLISH else 'bullish'} flip"
    return b


def _atm_premium(chain: dict) -> Optional[float]:
    """The ATM premium from the chain block (the CE / PE mids, else the last prices, averaged): the planned buy's size."""
    row = next((x for x in chain.get("strikes") or [] if x.get("strike") == chain.get("atm")), None)
    pxs = [(row.get(k) or {}).get("mid") or (row.get(k) or {}).get("ltp") for k in ("ce", "pe")] if row else []
    pxs = [p for p in pxs if p]
    return round(sum(pxs) / len(pxs), 2) if pxs else None


def summary(config: AppConfig, now: Optional[datetime] = None) -> dict:
    """Everything the Options page needs: switches, today's timeline, guards, the premium at risk, cards, the open
    position, the bias steps, the chain block, the rules, recent days, trades, alerts."""
    c = config.options
    now = now or datetime.now(IST)
    today = now.date().isoformat()
    st = _state()
    d = (st or {}).get("day") or {}
    if d and d.get("date") != today:
        d = {}
    o = (st or {}).get("open")
    eq = _equity(st) if st else float(c.capital)
    cap = st["capital"] if st else float(c.capital)
    dl = days(30)
    dloss = _daily_loss(st, c) if st else {"used": 0.0, "limit": round(c.daily_loss_pct / 100 * c.capital, 2), "hit": False}
    from backend.ingest.holidays import is_trading_day
    exp = d.get("expiry") or oi.near_expiry(today)
    sessions = d.get("sessions") if d.get("sessions") is not None else (oi.sessions_to_expiry(exp, now.date()) if exp else None)
    lot = d.get("lot_size") or oi.lot_size()
    lots_plan = min(int(c.max_lots), int(cap // c.capital_per_lot)) if c.capital_per_lot else 0
    open_pnl = _open_pnl(o)
    t = now.time()
    chain = chain_view(st, today)
    guards = {"kill": killed(), "enabled": bool(c.enabled), "paper": bool(c.paper), "hold": bool(d.get("hold")), "event_day": bs.is_event_day(today, c.event_days),
              "event_days": bs.event_days(c.event_days), "gap": {"pct": d.get("gap_pct"), "max": c.max_gap_pct, "ok": d.get("gap_pct") is None or abs(d["gap_pct"]) <= c.max_gap_pct},
              "daily_loss": dloss, "window": {"start": ampm(c.window_start), "end": ampm(c.time_exit), "open": _entries_open(c, t)},
              "entries": {"same_bias": bool(c.reentry_same_bias), "text": entries_text(c)},
              "trades": {"used": d.get("trades", 0), "max": c.max_trades_day}, "no_data": bool(d.get("no_data")), "trading_day": is_trading_day(now.date()),
              "vix": {"value": d.get("vix"), "half_at": c.vix_half, "half": bool(d.get("vix") and d["vix"] > c.vix_half)}}
    px = o["entry"] if o else _atm_premium(chain)
    margin = {"premium": px, "est": o["debit_rs"] if o else (round(px * (lot or 0) * lots_plan, 2) if px and lot else None), "planned": not o,
              "lots": o["lots"] if o else lots_plan, "worst_case": o["worst_case"] if o else (round(px * lot * lots_plan, 2) if px and lot else None),
              "hedged": bool(o.get("hedge")) if o else bool(c.hedge), "expiry": exp, "sessions_to_expiry": sessions,
              "expiry_day": sessions == 0 if sessions is not None else None, "lot_size": lot, "capital_per_lot": c.capital_per_lot, "max_lots": c.max_lots}
    base = {"started": bool(st), "start_date": (st or {}).get("started"), "capital": cap, "cash": round((st or {}).get("cash", cap), 2), "equity": round(eq, 2),
            "net": round(eq - cap, 2), "return": round((eq - cap) / cap * 100, 2) if cap else 0.0, "mtm_today": round(eq - (d.get("day_start") or cap), 2) if st and d else 0.0,
            "realised_today": round(d.get("realised", 0.0), 2), "open_pnl": open_pnl, "charges": round((st or {}).get("charges", 0.0), 2),
            "switches": switches(config), "settings": {f: getattr(c, f) for f in c.__dataclass_fields__}, "tag": TAG, "hedge_text": hedge_text(c),
            "today": {"date": today, "status": d.get("status") or ("waiting" if is_trading_day(now.date()) else "holiday"), "why": d.get("why"), "timeline": d.get("timeline") or [],
                      "range": d.get("range"), "prev": d.get("prev"), "open_px": d.get("open_px"), "gap_pct": d.get("gap_pct"), "vwap": d.get("vwap"), "vix": d.get("vix"),
                      "trades": d.get("trades", 0), "realised": round(d.get("realised", 0.0), 2), "hold": bool(d.get("hold")), "no_data": bool(d.get("no_data")),
                      "size_note": d.get("size_note"), "closed": d.get("closed") or [], "done": d.get("done") or [],
                      "kinds": d.get("kinds") or [], "entries": entries_text(c), "hint": _entry_hint(d, c, now, o), "schedule": _schedule(c)},
            "guards": guards, "margin": margin, "cards": _cards(st, c, dl, eq, open_pnl), "open": _open_view(o, c), "bias": _bias_steps(d, c),
            "chain": chain, "rules": rules_text(c), "entries": entries_text(c), "days": dl, "trades": _ai_why(trades(50)), "alerts": [{k: v for k, v in a.items() if k != "data"} for a in reversed((st or {}).get("alerts") or [])][:30],
            "deposits": (st or {}).get("deposits") or [], "curve": _curve(), "notes": (st or {}).get("notes") or [], "last_day": (st or {}).get("last_day"),
            "contracts": oi.status(), "updated_at": (st or {}).get("updated_at"), "now": now.isoformat(timespec="seconds")}
    return base


def _schedule(c) -> list[dict]:
    """Today's clock for the page's strip (12-hour), in time order."""
    return [{"t": ampm("09:30"), "text": "range + 9:30 chain snapshot"}, {"t": f"{ampm(c.window_start)}–{ampm(c.time_exit)}", "text": "bias on 5-minute closes"},
            {"t": ampm(c.time_exit), "text": "time exit"}, {"t": ampm("15:20"), "text": "hard exit"},
            {"t": ampm("15:30"), "text": "close snapshot"}, {"t": ampm("15:35"), "text": "day summary"}]


# --- the page's own reading (any day, holidays included) --------------------------------------------------

VIEW_EVERY_S = 600                      # one "view" chain snapshot per 10 minutes at most when the page is open
_view: dict = {"at": None}


def _ts(ts: str) -> datetime:
    t = datetime.fromisoformat(ts)
    return t if t.tzinfo else t.replace(tzinfo=IST)


def refresh_view(config: AppConfig, client, now: Optional[datetime] = None) -> bool:
    """Opening the Options page reads the week's contracts and takes one "view" snapshot of the chain (OI, IV, walls,
    PCR) whenever Kite is logged in, on holidays and weekends too, so the page always shows the current week. Throttled
    to VIEW_EVERY_S; on a trading day the tick's own snapshots make this a no-op. Returns True when a snapshot was taken."""
    now = now or datetime.now(IST)
    if not _has_token(client):
        return False
    last = _view["at"]
    if last and (now - last).total_seconds() < VIEW_EVERY_S:
        return False
    _view["at"] = now
    today = now.date()
    try:
        oi.refresh(client, today)
    except Exception as exc:
        logger.warning("Options contracts refresh failed: %s", exc)
    exp = oi.near_expiry(today.isoformat())
    if not exp:
        return False
    snap = ch.last_snapshot()
    if snap and snap.get("ts") and (now - _ts(snap["ts"])).total_seconds() < VIEW_EVERY_S:
        return False
    spot = (snap or {}).get("spot")
    if not spot:
        try:
            spot = ((client.quote([ch.INDEX_KEY]) or {}).get(ch.INDEX_KEY) or {}).get("last_price")
        except Exception as exc:
            logger.warning("Options index quote failed: %s", exc)
            return False
    rows = ch.pick_rows(oi.chain(exp), spot or 0)
    if not rows:
        return False
    try:
        res = ch.fetch(client, rows, now.time(), int(oi.sessions_to_expiry(exp, today) or 0), spot, with_vix=True)
    except Exception as exc:
        logger.warning("Options chain quote failed: %s", exc)
        return False
    if not res["rows"]:
        return False
    ch.snapshot(today.isoformat(), "view", exp, res["rows"], res["spot"], now.isoformat(timespec="seconds"))
    logger.info("Options chain view snapshot %s: %d rows, spot %s", exp, len(res["rows"]), res["spot"])
    return True


# --- the scheduler's clock ---------------------------------------------------------------------------------------

def start(config: AppConfig, now: Optional[datetime] = None) -> dict:
    """Make sure the book exists (the Options page, a switch, a deposit or a hold starts it); from then on it ticks."""
    with _lock:
        st = _state()
        if not st:
            st = _new(config, (now or datetime.now(IST)).date().isoformat())
            _save(st)
        return st


def active(config: AppConfig) -> bool:
    """Does the book tick: it exists, and the paper switch is on or a position is still open (it must exit)."""
    st = _state()
    return bool(st) and (bool(config.options.paper) or bool(st.get("open")))


def due(now: datetime, config: AppConfig, done: set, trading: bool, last_tick: Optional[datetime]) -> list[str]:
    """['options_tick'] once a minute 9:15-15:40 on trading days while the book is active (pure)."""
    if not trading or not (TICK_START <= now.time() <= TICK_END) or not active(config):
        return []
    if last_tick is not None and last_tick.strftime("%Y-%m-%d %H:%M") == now.strftime("%Y-%m-%d %H:%M"):
        return []
    return ["options_tick"]

