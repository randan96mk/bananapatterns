"""🧩 NIFTY range breakout · buy CE / PE (Strategies → 🧩 Options; the guide block `guide-options`). Paper by default; Real
(Kite) places the entries itself once switched on with confirm "REAL" (the orders: rangebrk_kite.py, tag "bprange").

  range      at `range_at` (3:20 PM) the day's NIFTY high / low is saved as the NEXT trading day's range (auto). The owner
             can change the high and / or the low next morning, on the website or in Telegram; whatever is saved last is
             used. A change is refused unless low < high and each is within `sanity_pct` % of the current NIFTY, and
             refused once the day's first entry has happened (the range locks). Every change is kept (source, time,
             old → new). A day with no auto range uses the previous session's daily candle.
  9:15 AM    the Telegram range alert: the range in use, pre-open NIFTY, ✅ Keep · ⬆️ Edit high · ⬇️ Edit low · ⏸ Skip
             today · 🌐 Open on website (alerts/commands.py answers the buttons and the typed `high` / `low` / `range`).
  watch      from `watch_from`, every CLOSED `candle_min`-minute NIFTY candle (built from Kite's 1-minute index bars,
             aligned to 9:15): a close above the range high buys a CE, a close below the low a PE (only closes count,
             never a wick). The strike: delta closest to `delta` (CE) / −`delta` (PE) on the nearest weekly expiry
             (chain.py / greeks.py). Paper fill at the ask.
  exits      first one hit wins, on every Kite stream tick (NIFTY + the option) and on live quotes every ~30 s: target NIFTY +`target_pts` from the entry
             candle's close · stop NIFTY −`stop_pts` · premium stop: the option `prem_stop_pts` under the price paid ·
             `time_exit` · the kill switch · Exit now. Paper exit at the bid. Real: an SL SELL rests on Kite at the premium
             stop from the fill; the other exits cancel it and sell at MARKET (rangebrk_kite.py).
  entry 2    only after entry 1 was STOPPED (either stop) and NIFTY has closed back inside the range; then the next close
             outside it, either side. Done for the day after `entries_day` entries, a target, `last_entry` or the time exit.

The levels of an entry are fixed at the entry (a rule saved later applies from the next entry). Nothing reads broker
positions or holdings: Kite is used for quotes, 1-minute candles, the NFO dump and (Real) the app's own tagged orders.
Each open trade keeps a compact premium series (one point a minute) for the day chart (chart_data). Tables: nrange_days,
nrange_trades, nrange_orders."""

import csv
import io
import json
import threading
from datetime import date, datetime, time, timedelta
from typing import Optional

from backend.config import IST, AppConfig
from backend.database.models import get_candles, get_db, get_setting, now_ist, set_setting
from backend.logging_config.logger import setup_logger
from backend.options import candles_util
from backend.options import chain as ch
from backend.options import gaprange as gr
from backend.options import instruments as oi
from backend.options.bias import hm
from backend.timefmt import ampm

logger = setup_logger("options")

_lock = threading.RLock()

TAG = "paper"
REAL_WORD = "REAL"                # the confirm typed to turn Real (Kite) on
DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri")
SWITCHES = ("enabled", "paper", "real", "telegram", "kill")
RULE_KEYS = ("range_at", "alert_at", "watch_from", "candle_min", "last_entry", "delta", "expiry", "lots", "entries_day", "stop_pts",
             "prem_stop_pts", "target_pts", "time_exit", "days", "sanity_pct", "kite_lots_max", "day_loss_cap",
             "gap_mode", "gap_min_pts", "gap_level_min", "gap_level_max", "gap_fallback_pts", "gap_width_min", "gap_width_max",
             "gap_lookback", "gap_lv_days", "gap_lv_swings", "gap_lv_close", "gap_lv_pivots", "gap_lv_round", "gap_preopen",
             "gap_final_at", "gap_entry_from", "gap_ask")
TICK_START, TICK_END = time(9, 0), time(15, 40)
WHY = {"target": "target", "stop": "stop (NIFTY)", "prem_stop": "stop (premium)", "time": "time exit", "kill": "kill switch",
       "exit_now": "exit now"}
STOPS = ("stop", "prem_stop")
SOURCE_WORD = {"auto": "auto", "telegram": "Telegram", "web": "website", "reset": "reset to auto", "gap": "gap range",
               "saved": "kept the saved range", "no answer": "no answer · the saved range"}
ALERT_LATE_MIN = 45               # the 9:15 AM range alert is not sent later than this after its time
LATE_S = 90                       # a candle close seen later than one candle + this is recorded, not traded
PREVIEW_S = 300                   # "the option it would buy": one chain look per 5 minutes while watching
PENDING_TTL_S = 600               # a Telegram "Edit high / low" waits 10 minutes for the number
PENDING_KEY = "options.nrange_pending"


class RangeError(ValueError):
    """A range edit refused (the reason is shown as it is)."""


# --- small helpers -------------------------------------------------------------------------------------------------------

def _f(x) -> Optional[float]:
    try:
        return float(x) if x is not None and x != "" else None
    except (TypeError, ValueError):
        return None


def num(v: Optional[float], dp: int = 0) -> str:
    """25,640 · 25,640.50 (international grouping, the way NIFTY levels are written)."""
    return "—" if v is None else f"{v:,.{dp}f}"


def day_label(iso: Optional[str]) -> str:
    if not iso:
        return ""
    d = date.fromisoformat(iso[:10])
    return f"{d:%a} {d.day} {d:%b}"


def _hhmm(t: str, minutes: int) -> str:
    m = int(t[:2]) * 60 + int(t[3:5]) + minutes
    return f"{m // 60:02d}:{m % 60:02d}"


def _trading(d: date) -> bool:
    from backend.ingest.holidays import is_trading_day
    return is_trading_day(d)


def next_trading(d: date) -> date:
    for k in range(1, 15):
        x = d + timedelta(days=k)
        if _trading(x):
            return x
    return d + timedelta(days=1)


def prev_trading(d: date) -> date:
    for k in range(1, 15):
        x = d - timedelta(days=k)
        if _trading(x):
            return x
    return d - timedelta(days=1)


def day_on(config: AppConfig, d: date) -> bool:
    days = list(config.options.days or [])
    return d.weekday() < 5 and (bool(days[d.weekday()]) if d.weekday() < len(days) else True)


def range_day(config: AppConfig, now: datetime) -> date:
    """The day whose range an edit changes: today on a trading day before range_at, else the next trading day."""
    today = now.date()
    if _trading(today) and now.time() < hm(config.options.range_at):
        return today
    return next_trading(today)


def charges(premium: float, sell: bool) -> float:
    """Charges of one option order on `premium` rupees (price × quantity): brokerage ₹20, STT 0.1 % on the sell side,
    exchange 0.0495 %, SEBI ₹10 a crore, GST 18 % on brokerage + exchange, stamp 0.003 % on the buy side."""
    brokerage = 20.0
    stt = 0.001 * premium if sell else 0.0
    exch = 0.000495 * premium
    sebi = premium / 1e7 * 10
    gst = 0.18 * (brokerage + exch)
    stamp = 0.00003 * premium if not sell else 0.0
    return round(brokerage + stt + exch + sebi + gst + stamp, 2)


def _kx():
    from backend.options import rangebrk_kite as kx
    return kx


def _has_token(client) -> bool:
    return client is not None and bool(getattr(client, "has_token", False))


# --- storage ---------------------------------------------------------------------------------------------------------------

def day_row(day: str) -> Optional[dict]:
    with get_db() as conn:
        r = conn.execute("SELECT payload FROM nrange_days WHERE day = ?", (day,)).fetchone()
    return json.loads(r[0]) if r else None


def day_rows(since: str = "0000", until: str = "9999") -> list[dict]:
    with get_db() as conn:
        return [json.loads(r[0]) for r in conn.execute("SELECT payload FROM nrange_days WHERE day >= ? AND day <= ? ORDER BY day", (since, until))]


def _save_day(d: dict) -> None:
    with get_db() as conn:
        conn.execute("INSERT INTO nrange_days (day, payload) VALUES (?, ?) ON CONFLICT(day) DO UPDATE SET payload = excluded.payload",
                     (d["day"], json.dumps(d)))


def new_day(day: str) -> dict:
    return {"day": day, "range": None, "auto": None, "history": [], "locked": False, "locked_t": None, "skip": None, "seen": [],
            "candles": [], "last_close": None, "entries": 0, "back_inside": None, "exit_hm": None, "done": None, "no_trade": None,
            "alerts": [], "sent": [], "log": [], "last_spot": None, "pre_open": None, "preview": None, "day_hi": None, "day_lo": None,
            "auto_saved": None, "contracts": False}


def trades(where: str = "1", args: tuple = (), order: str = "id") -> list[dict]:
    with get_db() as conn:
        return [{**json.loads(r["payload"]), "id": r["id"], "day": r["day"], "n": r["n"], "mode": r["mode"], "state": r["state"]}
                for r in conn.execute(f"SELECT id, day, n, mode, state, payload FROM nrange_trades WHERE {where} ORDER BY {order}", args)]


def trade_by_id(tid: int) -> Optional[dict]:
    ts = trades("id = ?", (tid,))
    return ts[0] if ts else None


def open_trade() -> Optional[dict]:
    rows = trades("state = 'open'")
    return rows[-1] if rows else None


def _insert_trade(t: dict) -> int:
    body = {k: v for k, v in t.items() if k not in ("id", "day", "n", "mode", "state")}
    with get_db() as conn:
        cur = conn.execute("INSERT INTO nrange_trades (day, n, mode, state, payload) VALUES (?, ?, ?, ?, ?)",
                           (t["day"], t["n"], t["mode"], t["state"], json.dumps(body)))
        return cur.lastrowid


def _update_trade(t: dict) -> None:
    body = {k: v for k, v in t.items() if k not in ("id", "day", "n", "mode", "state")}
    with get_db() as conn:
        conn.execute("UPDATE nrange_trades SET state = ?, payload = ? WHERE id = ?", (t["state"], json.dumps(body), t["id"]))


def _log(d: dict, now: datetime, text: str) -> None:
    d.setdefault("log", []).append({"t": ampm(now), "text": text})
    d["log"] = d["log"][-80:]


def _alert(d: dict, key: str, kind: str, data: Optional[dict] = None) -> None:
    """An alert for Telegram (send_pending builds the text and sends it once per key)."""
    if any(a["key"] == key for a in d.setdefault("alerts", [])):
        return
    d["alerts"].append({"key": key, "kind": kind, "data": data or {}, "at": now_ist()})
    d["alerts"] = d["alerts"][-60:]


# --- the rules and switches -----------------------------------------------------------------------------------------------

def rules(config: AppConfig) -> dict:
    c = config.options
    return {k: (list(getattr(c, k)) if k == "days" else getattr(c, k)) for k in RULE_KEYS}


def switches(config: AppConfig) -> dict:
    c = config.options
    return {"enabled": bool(c.enabled), "paper": bool(c.paper), "real": bool(c.real), "telegram": bool(c.telegram), "kill": bool(c.kill),
            "kite_lots_max": int(c.kite_lots_max), "day_loss_cap": float(c.day_loss_cap), "kite_product": c.kite_product}


def save_rules(config: AppConfig, values: Optional[dict] = None, reset: bool = False) -> dict:
    """Rules from the tab (Save) or the defaults (Reset). Validated as a whole (config.check_options_times); a refused
    save changes nothing. Applies from the next entry: an open position keeps the levels it was entered with."""
    from backend.config import OptionsConfig, save_config
    if reset:
        fresh = OptionsConfig()
        vals = {k: (list(getattr(fresh, k)) if k == "days" else getattr(fresh, k)) for k in RULE_KEYS}
    else:
        vals = {k: v for k, v in (values or {}).items() if k in RULE_KEYS}
        if "days" in vals:
            vals["days"] = [bool(x) for x in (vals["days"] or [])]
    config.update_section("options", vals)
    save_config(config)
    return rules(config)


def set_switch(config: AppConfig, name: str, on: bool, client=None, now: Optional[datetime] = None, confirm: Optional[str] = None) -> dict:
    """enabled / paper / real / telegram / kill (on: an open position closes at once, a waiting Kite entry is cancelled).
    Real on needs confirm "REAL" and a Kite login; Real off: no new Kite entries, an open real position keeps its stop."""
    from backend.config import save_config
    if name not in SWITCHES:
        raise ValueError(f"unknown switch {name}")
    now = now or datetime.now(IST)
    if name == "real" and on:
        if str(confirm or "").strip() != REAL_WORD:
            raise ValueError(f'type {REAL_WORD} to turn on Real (Kite): real orders with real money')
        if not _has_token(client):
            raise ValueError("Kite is not logged in: log in first, then turn Real on")
    setattr(config.options, name, bool(on))
    save_config(config)
    if name == "real":
        with _lock:
            d = ensure_day(now.date().isoformat(), now)
            _log(d, now, f"Real (Kite) switched {'ON · new entries go to Kite' if on else 'off · no new Kite entries'}")
            _save_day(d)
    if name == "kill" and on:
        with _lock:
            d = ensure_day(now.date().isoformat(), now)
            if d.get("pending_entry"):
                _kx().cancel_pending(config, client, d, now)
                _save_day(d)
            t = open_trade()
            if t:
                _close(config, client, t, now, "kill")
    return switches(config)


# --- the range -------------------------------------------------------------------------------------------------------------

def _prev_daily(day: str) -> Optional[dict]:
    """The last stored NIFTY 50 daily candle before `day` (the fallback range when no auto range was saved)."""
    with get_db() as conn:
        rows = get_candles(conn, oi.INDEX_TOKEN, limit=10)
    rows = [r for r in rows if str(r["date"])[:10] < day]
    return rows[-1] if rows else None


def ensure_day(day: str, now: Optional[datetime] = None) -> dict:
    """The day's row, made when missing; a day without a range gets the previous session's daily candle (auto)."""
    d = day_row(day) or new_day(day)
    if not d.get("range"):
        prev = _prev_daily(day)
        if prev and prev["high"] and prev["low"]:
            frm = str(prev["date"])[:10]
            auto = {"high": round(float(prev["high"]), 2), "low": round(float(prev["low"]), 2), "from": frm, "at": None, "t": None,
                    "how": "daily candle"}
            d["auto"] = auto
            d["range"] = {"high": auto["high"], "low": auto["low"], "source": "auto", "at": None, "t": None}
            d["history"].append({"at": now_ist(), "t": ampm(now) if now else None, "source": "auto", "old": None,
                                 "new": {"high": auto["high"], "low": auto["low"]}, "note": f"{day_label(frm)} daily candle"})
            _save_day(d)
        elif day_row(day) is None:
            _save_day(d)
    return d


def _spot(client, d: Optional[dict] = None) -> Optional[float]:
    """NIFTY now: a quote when logged in, else the last price the strategy saw, else the last daily close."""
    if _has_token(client):
        try:
            v = (client.quote([ch.INDEX_KEY]) or {}).get(ch.INDEX_KEY) or {}
            if v.get("last_price"):
                return float(v["last_price"])
        except Exception as exc:
            logger.info("NIFTY quote failed: %s", exc)
    if d and d.get("last_spot"):
        return float(d["last_spot"])
    with get_db() as conn:
        rows = get_candles(conn, oi.INDEX_TOKEN, limit=1)
    return float(rows[-1]["close"]) if rows else None


def check_range(high: float, low: float, spot: Optional[float], pct: float) -> Optional[str]:
    """The sanity check of an edit: None when fine, else the reason."""
    if not low < high:
        return f"the high must be above the low ({num(low)} – {num(high)})"
    if spot:
        for name, v in (("high", high), ("low", low)):
            if abs(v - spot) / spot * 100 > pct:
                return f"the {name} {num(v)} is more than {pct:g} % from NIFTY {num(spot)}"
    return None


def set_range(config: AppConfig, high: Optional[float] = None, low: Optional[float] = None, source: str = "web",
              now: Optional[datetime] = None, client=None, spot: Optional[float] = None) -> dict:
    """Change the high and / or the low of the range in use (range_day). Refused (RangeError) once locked, or when the
    sanity check fails. Records the history; a website save also sends a Telegram line. Returns the day row."""
    now = now or datetime.now(IST)
    high, low = _f(high), _f(low)
    if high is None and low is None:
        raise RangeError("send a high, a low or both")
    with _lock:
        day = range_day(config, now).isoformat()
        d = ensure_day(day, now)
        if d.get("locked"):
            r = d.get("range") or {}
            raise RangeError(f"the range locked at the first entry ({d.get('locked_t') or 'today'}) · it stays {num(r.get('low'))} – {num(r.get('high'))} today")
        cur = d.get("range") or {}
        new_h = high if high is not None else _f(cur.get("high"))
        new_l = low if low is not None else _f(cur.get("low"))
        if new_h is None or new_l is None:
            raise RangeError("no range saved yet: send both, e.g. range 25650 25760")
        spot = spot if spot is not None else _spot(client, d)
        why = check_range(new_h, new_l, spot, float(config.options.sanity_pct))
        if why:
            raise RangeError(why)
        old = {"high": _f(cur.get("high")), "low": _f(cur.get("low"))} if cur else None
        fixed = sorted(set(cur.get("fixed") or []) | {k for k, v in (("high", high), ("low", low)) if v is not None})
        d["range"] = {"high": round(new_h, 2), "low": round(new_l, 2), "source": source, "at": now.isoformat(timespec="seconds"), "t": ampm(now),
                      "fixed": fixed}
        d["history"].append({"at": now.isoformat(timespec="seconds"), "t": ampm(now), "source": source, "old": old,
                             "new": {"high": round(new_h, 2), "low": round(new_l, 2)}})
        if source == "web":
            _alert(d, f"web|{len(d['history'])}", "web_range", {"range": d["range"], "old": old, "day": day})
        _save_day(d)
        return d


def reset_range(config: AppConfig, now: Optional[datetime] = None, source: str = "web") -> dict:
    """Back to the auto range (refused once locked)."""
    now = now or datetime.now(IST)
    with _lock:
        day = range_day(config, now).isoformat()
        d = ensure_day(day, now)
        a = d.get("auto")
        if not a:
            raise RangeError("no auto range for this day yet")
        if d.get("locked"):
            raise RangeError(f"the range locked at the first entry ({d.get('locked_t') or 'today'})")
        cur = d.get("range") or {}
        old = {"high": _f(cur.get("high")), "low": _f(cur.get("low"))}
        d["range"] = {"high": a["high"], "low": a["low"], "source": "auto", "at": now.isoformat(timespec="seconds"), "t": ampm(now), "reset": True}
        d["history"].append({"at": now.isoformat(timespec="seconds"), "t": ampm(now), "source": "reset", "old": old,
                             "new": {"high": a["high"], "low": a["low"]}, "by": source})
        if source == "web":
            _alert(d, f"web|{len(d['history'])}", "web_range", {"range": d["range"], "old": old, "day": day, "reset": True})
        _save_day(d)
        return d


def skip_today(config: AppConfig, on: bool = True, who: str = "web", now: Optional[datetime] = None) -> dict:
    """⏸ Skip today: no entries on the range day (an open position keeps its exits). Off undoes it."""
    now = now or datetime.now(IST)
    with _lock:
        day = range_day(config, now).isoformat()
        d = ensure_day(day, now)
        d["skip"] = {"by": who, "t": ampm(now)} if on else None
        _log(d, now, f"skip today {'on' if on else 'off'} ({SOURCE_WORD.get(who, who)})")
        _save_day(d)
        return d


# --- Telegram: the morning buttons and the typed edits (alerts/commands.py) ----------------------------------------------

def ask_edit(side: str, now: Optional[datetime] = None) -> None:
    """⬆️ Edit high / ⬇️ Edit low tapped: the next plain number in the chat is the new value (10 minutes)."""
    now = now or datetime.now(IST)
    with get_db() as conn:
        set_setting(conn, PENDING_KEY, json.dumps({"ask": side, "at": now.timestamp()}))


def pending(now: Optional[datetime] = None) -> Optional[dict]:
    now = now or datetime.now(IST)
    with get_db() as conn:
        raw = get_setting(conn, PENDING_KEY)
    p = json.loads(raw) if raw else None
    if not p or now.timestamp() - float(p.get("at") or 0) > PENDING_TTL_S:
        return None
    return p


def clear_pending() -> None:
    with get_db() as conn:
        set_setting(conn, PENDING_KEY, "")


def propose(config: AppConfig, value: float, now: Optional[datetime] = None, client=None) -> dict:
    """The number typed after Edit high / low: checked now (sanity, lock) and kept for Confirm. {side, old, new, day}."""
    now = now or datetime.now(IST)
    p = pending(now)
    if not p or p.get("ask") not in ("high", "low"):
        raise RangeError("nothing is waiting for a number: tap ⬆️ Edit high or ⬇️ Edit low first")
    side = p["ask"]
    d = ensure_day(range_day(config, now).isoformat(), now)
    if d.get("locked"):
        raise RangeError(f"the range locked at the first entry ({d.get('locked_t') or 'today'})")
    cur = d.get("range") or {}
    hi, lo = (_f(value), _f(cur.get("low"))) if side == "high" else (_f(cur.get("high")), _f(value))
    why = check_range(hi or 0, lo or 0, _spot(client, d), float(config.options.sanity_pct)) if hi and lo else "no range saved yet"
    if why:
        raise RangeError(why)
    out = {"side": side, "old": {"high": _f(cur.get("high")), "low": _f(cur.get("low"))}, "new": {"high": hi, "low": lo}, "day": d["day"]}
    with get_db() as conn:
        set_setting(conn, PENDING_KEY, json.dumps({"confirm": out, "at": now.timestamp()}))
    return out


def confirm(config: AppConfig, now: Optional[datetime] = None, client=None) -> dict:
    """✅ Confirm under a proposal: saved (source telegram). Returns the day row."""
    now = now or datetime.now(IST)
    p = pending(now)
    if not p or not p.get("confirm"):
        raise RangeError("nothing to confirm (it expires after 10 minutes): tap Edit high / Edit low again")
    c = p["confirm"]
    kw = {"high": c["new"]["high"]} if c["side"] == "high" else {"low": c["new"]["low"]}
    d = set_range(config, source="telegram", now=now, client=client, **kw)
    clear_pending()
    return d


def parse_typed(words: list[str]) -> Optional[dict]:
    """'high 25760' · 'low 25650' · 'range 25650 25760' (either order) -> {high?, low?}; None when it is not one."""
    if not words:
        return None
    w = [x.lower().strip(",") for x in words]
    vals = []
    for x in w[1:]:
        try:
            vals.append(float(x.replace(",", "")))
        except ValueError:
            return None
    if w[0] in ("high", "/high") and len(vals) == 1:
        return {"high": vals[0]}
    if w[0] in ("low", "/low") and len(vals) == 1:
        return {"low": vals[0]}
    if w[0] in ("range", "/range") and len(vals) == 2:
        return {"low": min(vals), "high": max(vals)}
    return None


# --- the candles --------------------------------------------------------------------------------------------------------------

def closed_candles(bars: list[dict], n: int, now_hm: str) -> list[dict]:
    """1-minute bars -> n-minute candles aligned to 9:15, only those closed by `now_hm` with their last minute's bar in
    (or 2 minutes past their close, the bar never came): [{t, e (close time), o, h, l, c}]."""
    out, have = [], {b["t"] for b in bars}
    for b in candles_util.resample(bars, int(n), "09:15"):
        e = _hhmm(b["t"], int(n))
        if e <= now_hm and (_hhmm(e, -1) in have or _hhmm(e, 2) <= now_hm):
            out.append({"t": b["t"], "e": e, "o": b["o"], "h": b["h"], "l": b["l"], "c": b["c"]})
    return out


def where(close: float, rng: dict) -> str:
    """above / below / inside the range, on the close only."""
    return "above" if close > rng["high"] else "below" if close < rng["low"] else "inside"


def _today_bars(client, day: str) -> list[dict]:
    d = date.fromisoformat(day)
    return candles_util.from_kite(client.historical_minute(oi.INDEX_TOKEN, d, d)).get(day, [])


# --- the option ----------------------------------------------------------------------------------------------------------------

def _expiry(config: AppConfig, today: date) -> Optional[str]:
    exps = [e for e in oi.expiries() if e >= today.isoformat()]
    if not exps:
        return None
    return exps[1] if config.options.expiry == "next" and len(exps) > 1 else exps[0]


def pick(rows: list[dict], side: str, target: float) -> Optional[dict]:
    """The quoted row of `side` whose |delta| is closest to `target` (ties: the lower strike for a CE, higher for a PE)."""
    cand = [r for r in rows if r["type"] == side and r.get("delta") is not None]
    if not cand:
        return None
    return min(cand, key=lambda r: (abs(abs(r["delta"]) - target), r["strike"] if side == "CE" else -r["strike"]))


def _chain(config: AppConfig, client, now: datetime, spot: float) -> Optional[dict]:
    exp = _expiry(config, now.date())
    if not exp or not _has_token(client):
        return None
    rows = ch.pick_rows(oi.chain(exp), spot)
    if not rows:
        return None
    res = ch.fetch(client, rows, now.time(), oi.sessions_to_expiry(exp, now.date()), spot)
    res["expiry"] = exp
    return res if res["rows"] else None


def _option_view(r: Optional[dict]) -> Optional[dict]:
    if not r:
        return None
    px = r.get("ask") or r.get("mid")
    return {"strike": r["strike"], "type": r["type"], "delta": r.get("delta"), "px": px, "tradingsymbol": r["tradingsymbol"]}


# --- the minute ------------------------------------------------------------------------------------------------------------------

def active(config: AppConfig) -> bool:
    return bool(config.options.enabled or open_trade() or _kx().live_rows())


def due(now: datetime, config: AppConfig, done: set, trading: bool, last_tick: Optional[datetime]) -> list[str]:
    """['options_tick'] on trading days 9:00 AM–3:40 PM, every scheduler pass (≥ 20 s apart) while the strategy is on
    or a position is open (pure, apart from the open-position read)."""
    if not trading or not (TICK_START <= now.time() <= TICK_END) or not active(config):
        return []
    if last_tick is not None and 0 <= (now - last_tick).total_seconds() < 20:
        return []
    return ["options_tick"]


def tick(config: AppConfig, client, now: Optional[datetime] = None) -> dict:
    """One pass: the morning alert, the exits on live quotes, the closed candles (entries), the time exit, the no-trade
    day, the auto range at range_at. {ran, status, open}."""
    now = now or datetime.now(IST)
    c = config.options
    today = now.date()
    if not _trading(today):
        return {"ran": [], "status": "holiday", "open": False}
    ran = []
    with _lock:
        d = ensure_day(today.isoformat(), now)
        t = now.time()
        if _has_token(client) and not d.get("contracts") and t < time(15, 30):
            try:
                oi.refresh(client, today)
                d["contracts"] = True
            except Exception as exc:
                logger.warning("Options contracts refresh failed: %s", exc)
        if _has_token(client) and _kx().live_rows():
            try:
                _kx().sync(config, client, now, d)         # the Kite order book, once a pass (our own ids only)
            except Exception:
                logger.exception("Options Kite sync failed")
        tr = open_trade()
        if tr and c.kill:
            _close(config, client, tr, now, "kill", d)
            ran.append("kill")
            tr = None
        if c.gap_mode != "off" and time(9, 8) <= t < hm(c.last_entry) and not tr:
            try:
                r = _gap(config, client, d, now)
                if r:
                    ran.append(r)
            except Exception as exc:
                logger.exception("Options gap range failed")
                _log(d, now, f"gap range failed · {str(exc)[:80]}")
        if t >= hm(c.alert_at) and t < hm(c.time_exit) and "range_alert" not in d.get("sent_kinds", []):
            d.setdefault("sent_kinds", []).append("range_alert")
            late = now.strftime("%H:%M") >= _hhmm(c.alert_at, ALERT_LATE_MIN)      # a server up late skips the morning alert
            if day_on(config, today) and c.enabled and not late:
                d["pre_open"] = _spot(client, None) if _has_token(client) else None
                _alert(d, "range", "range", {"day": d["day"], "range": d.get("range"), "spot": d.get("pre_open")})
                ran.append("range_alert")
        if tr:
            why = _watch(config, client, tr, now, d)
            ran.append("watch")
            if why:
                _close(config, client, tr, now, why, d)
                ran.append(f"exit:{why}")
                tr = None
        if t >= hm(c.watch_from) and _has_token(client) and t < time(15, 31):
            try:
                ran += _candles(config, client, d, now)
            except Exception as exc:
                logger.exception("Options candles failed")
                _log(d, now, f"candles failed · {str(exc)[:80]}")
            tr = open_trade()
        if not tr and t >= hm(c.time_exit) and not d.get("done"):
            _finish(config, d, now, "time exit" if d.get("entries") else None)
        if not tr and not d.get("done") and now.strftime("%H:%M") >= _hhmm(c.last_entry, 2):
            _finish(config, d, now, "last entry time" if d.get("entries") else None)
        if not tr and _has_token(client) and not d.get("done") and t >= hm(c.watch_from) and t < hm(c.last_entry) and c.enabled:
            p = d.get("preview") or {}
            if not p.get("ts") or now.timestamp() - float(p["ts"]) >= PREVIEW_S:
                _preview(config, client, d, now)
        if t >= hm(c.range_at) and not d.get("auto_saved"):
            if _auto_range(config, client, d, now):
                ran.append("auto_range")
        _save_day(d)
        return {"ran": ran, "status": status(config, d, open_trade(), now), "open": bool(open_trade()), "day": d["day"]}


def _preview(config: AppConfig, client, d: dict, now: datetime) -> None:
    spot = d.get("last_spot") or _spot(client, d)
    if not spot:
        return
    try:
        res = _chain(config, client, now, spot)
    except Exception as exc:
        logger.info("Options preview chain failed: %s", exc)
        res = None
    if not res:
        return
    target = float(config.options.delta)
    d["preview"] = {"ts": now.timestamp(), "t": ampm(now), "expiry": res["expiry"], "spot": res["spot"],
                    "ce": _option_view(pick(res["rows"], "CE", target)), "pe": _option_view(pick(res["rows"], "PE", target))}


def _candles(config: AppConfig, client, d: dict, now: datetime) -> list[str]:
    """The closed candles not seen yet, in order: the close against the range; entries; the back-inside mark."""
    c = config.options
    bars = _today_bars(client, d["day"])
    if bars:
        d["day_hi"] = max(b["h"] for b in bars)
        d["day_lo"] = min(b["l"] for b in bars)
        d["last_spot"] = bars[-1]["c"]
    ks = closed_candles(bars, c.candle_min, now.strftime("%H:%M"))
    d["candles"] = ks[-140:]
    seen = set(d.get("seen") or [])
    ran = []
    for k in ks:
        if k["e"] in seen or k["e"] < c.watch_from.zfill(5):
            continue
        d.setdefault("seen", []).append(k["e"])
        rng = d.get("range")
        if not rng:
            continue
        w = where(k["c"], rng)
        d["last_close"] = {"t": ampm(k["e"]), "e": k["e"], "c": k["c"], "where": w}
        end_dt = datetime.combine(now.date(), hm(k["e"]), tzinfo=IST)
        fresh = (now - end_dt).total_seconds() <= int(c.candle_min) * 60 + LATE_S
        r = _on_close(config, client, d, k, w, fresh, now)
        if r:
            ran.append(r)
    d["seen"] = d["seen"][-200:]
    return ran


def _on_close(config: AppConfig, client, d: dict, k: dict, w: str, fresh: bool, now: datetime) -> Optional[str]:
    c = config.options
    if d.get("done") or open_trade() or d.get("pending_entry"):
        return None
    n = int(d.get("entries") or 0)
    if n >= int(c.entries_day):
        return None
    if n >= 1:
        last = (trades("day = ? AND state = 'closed'", (d["day"],)) or [None])[-1]
        if not last or last.get("why") not in STOPS:
            return None
        if not d.get("back_inside"):
            if w == "inside" and k["e"] > (d.get("exit_hm") or "00:00"):
                d["back_inside"] = {"t": ampm(k["e"]), "e": k["e"], "c": k["c"]}
                _log(d, now, f"NIFTY closed back inside the range ({num(k['c'], 2)}) · entry {n + 1} armed")
                return "back_inside"
            return None
    if w == "inside":
        return None
    side = "CE" if w == "above" else "PE"
    if k["e"] > c.last_entry.zfill(5):
        return None
    g = d.get("gap") or {}
    if g.get("moved") and not g.get("keep"):
        if k["e"] < c.gap_entry_from.zfill(5):
            _log(d, now, f"{ampm(k['e'])} close {w} the range · gap day: entries from {ampm(c.gap_entry_from)}")
            return None
        if c.gap_ask and not g.get("ok"):
            _log(d, now, f"{ampm(k['e'])} close {w} the range · waiting for your OK on the moved range")
            return None
    gate = _gate(config, d, now, client)
    if gate:
        _log(d, now, f"{k['e']} close {num(k['c'], 2)} {w} the range · no entry: {gate}")
        return None
    if not fresh:
        _log(d, now, f"{ampm(k['e'])} close {w} the range seen late ({ampm(now)}) · not traded")
        return None
    return _enter(config, client, d, side, k, now)


def _gate(config: AppConfig, d: dict, now: datetime, client=None) -> Optional[str]:
    c = config.options
    if c.kill:
        return "kill switch on"
    if not c.enabled:
        return "switched off"
    if not c.paper and not c.real:
        return "paper and real both off"
    if not day_on(config, now.date()):
        return f"{DAYS[now.weekday()]} switched off"
    if d.get("skip"):
        return "skip today"
    if c.real:
        return _kx().gate(config, client, now)
    return None


def _enter(config: AppConfig, client, d: dict, side: str, k: dict, now: datetime) -> Optional[str]:
    c = config.options
    try:
        res = _chain(config, client, now, k["c"])
    except Exception as exc:
        logger.warning("Options entry chain failed: %s", exc)
        res = None
    row = pick(res["rows"], side, float(c.delta)) if res else None
    fill = (row.get("ask") or row.get("mid")) if row else None
    if not row or not fill:
        _log(d, now, f"{ampm(k['e'])} close {num(k['c'], 2)} → {side} · no option quote · not traded")
        return None
    exp = res["expiry"]
    lot = int(oi.lot_size(exp) or 0)
    if lot <= 0:
        _log(d, now, "no lot size in the NFO dump · not traded")
        return None
    try:
        ch.snapshot(d["day"], "entry", exp, res["rows"], res["spot"], now.isoformat(timespec="seconds"))
    except Exception:
        logger.exception("Options entry snapshot failed")
    sgn = 1 if side == "CE" else -1
    n = int(d.get("entries") or 0) + 1
    qty = int(c.lots) * lot
    rng = d["range"]
    t = {"day": d["day"], "n": n, "mode": "paper", "state": "open", "side": side, "strike": row["strike"], "expiry": exp,
         "tradingsymbol": row["tradingsymbol"], "token": row.get("token"), "lots": int(c.lots), "lot_size": lot, "qty": qty,
         "delta": row.get("delta"), "entry_px": round(float(fill), 2), "nifty_in": round(float(k["c"]), 2), "signal_e": k["e"],
         "entry_at": now.isoformat(timespec="seconds"), "entry_t": ampm(k["e"]), "range": {"high": rng["high"], "low": rng["low"]},
         "target_lvl": round(k["c"] + sgn * float(c.target_pts), 2), "stop_lvl": round(k["c"] - sgn * float(c.stop_pts), 2),
         "prem_stop": round(float(fill) - float(c.prem_stop_pts), 2), "target_pts": float(c.target_pts), "stop_pts": float(c.stop_pts),
         "prem_stop_pts": float(c.prem_stop_pts), "time_exit": c.time_exit, "last_spot": res.get("spot") or k["c"], "last_px": row.get("bid") or fill,
         "charges_in": charges(float(fill) * qty, False), "best": None,
         "series": [[k["e"], round(float(fill), 2), round(float(k["c"]), 2)]]}
    if c.real:                                             # Real: the MARKET BUY goes to Kite, booked at its fill
        return _kx().enter(config, client, d, t, now)
    t["id"] = _insert_trade(t)
    _entered(d, t, now)
    return f"entry:{side}"


def _entered(d: dict, t: dict, now: datetime) -> None:
    """The day's side of an entry (paper at once, real at the Kite fill): the count, the lock, the log, the alert."""
    n, side = int(t["n"]), t["side"]
    d["entries"] = n
    d["back_inside"] = None if n == 1 else d.get("back_inside")
    if not d.get("locked"):
        d["locked"], d["locked_t"] = True, t["entry_t"]
    d["preview"] = None
    _log(d, now, f"entry {n} · {t['entry_t']} close {num(t['nifty_in'], 2)} {'above' if side == 'CE' else 'below'} the range → bought "
                 f"{num(t['strike'])} {side} @ {t['entry_px']:.2f} (Δ {t.get('delta')})" + (" · REAL (Kite avg)" if t["mode"] == "real" else ""))
    _alert(d, f"entry|{n}", "entry", {"trade": t})


# --- 📡 the exits on every streamed tick (the Kite WebSocket of backend/tips/stream.py) ----------------------------------
# While a trade is open the stream carries NIFTY and the option. Each tick is checked against the stop / target at once
# (on_ticks), and the highest / lowest NIFTY and the lowest premium since the last pass are kept (_ext), so the ~30 s pass
# (_watch) still sees a touch that happened between its quotes.
_ext: dict = {}            # {tid, hi, lo, plo}: the extremes since the last _watch
_tcache: dict = {}         # {at, t}: the open trade, re-read at most every TCACHE_S
TCACHE_S = 2.0


def _cached_trade(mono: float) -> Optional[dict]:
    if mono - _tcache.get("at", -1e9) >= TCACHE_S:
        _tcache.update(at=mono, t=open_trade())
    return _tcache.get("t")


def stream_keys() -> list[str]:
    """The quote keys the stream should carry: NIFTY and the open trade's option (none with no open trade)."""
    t = open_trade()
    if not t or not t.get("tradingsymbol"):
        return []
    return [ch.INDEX_KEY, f"NFO:{t['tradingsymbol']}"]


def _hit(t: dict, hi: Optional[float], lo: Optional[float], plo: Optional[float], real: bool) -> Optional[str]:
    """The exit the extremes reach (stops before the target), else None."""
    sgn = 1 if t["side"] == "CE" else -1
    fav, adv = (hi, lo) if sgn > 0 else (lo, hi)
    if adv is not None and (adv - t["stop_lvl"]) * sgn <= 0:
        return "stop"
    if plo is not None and plo <= t["prem_stop"] and not (real and t.get("sl_mode") == "kite"):     # Real: the SL on Kite
        return "prem_stop"
    if fav is not None and (fav - t["target_lvl"]) * sgn >= 0:
        return "target"
    return None


def _keep(tid: int, spot: Optional[float], px: Optional[float]) -> dict:
    e = _ext if _ext.get("tid") == tid else {}
    if not e:
        _ext.clear()
        _ext.update(tid=tid, hi=None, lo=None, plo=None)
        e = _ext
    if spot:
        e["hi"] = spot if e["hi"] is None else max(e["hi"], spot)
        e["lo"] = spot if e["lo"] is None else min(e["lo"], spot)
    if px:
        e["plo"] = px if e["plo"] is None else min(e["plo"], px)
    return e


def on_ticks(state, prices: dict, mono: float, now: Optional[datetime] = None) -> Optional[str]:
    """The stream's ticks ({quote key: ltp}): a stop / target touched exits at once. The exit, or None."""
    t = _cached_trade(mono)
    if not t:
        return None
    spot, px = _f(prices.get(ch.INDEX_KEY)), _f(prices.get(f"NFO:{t.get('tradingsymbol')}"))
    if not spot and not px:
        return None
    real = t.get("mode") == "real"
    if real and (t.get("exiting") or t.get("hand")):
        return None
    why = _hit(t, spot, spot, px, real)
    _keep(t["id"], spot, px)
    if not why:
        return None
    now = now or datetime.now(IST)
    config = state.config
    with _lock:
        cur = open_trade()
        if not cur or cur["id"] != t["id"] or (cur.get("mode") == "real" and (cur.get("exiting") or cur.get("hand"))):
            _tcache.clear()
            return None
        if spot:
            cur["last_spot"] = spot
        d = ensure_day(now.date().isoformat(), now)
        _log(d, now, f"{why} touched on the live stream · NIFTY {num(spot, 2) if spot else '—'}")
        _close(config, getattr(state, "client", None), cur, now, why, d)
        _save_day(d)
        _tcache.clear()
        _ext.clear()
    return why


def _watch(config: AppConfig, client, t: dict, now: datetime, d: Optional[dict] = None) -> Optional[str]:
    """The exits on live quotes and on the stream's extremes since the last pass (first one hit wins; the stops are
    checked before the target): None while none hit."""
    spot = px = None
    if _has_token(client):
        try:
            key = f"NFO:{t['tradingsymbol']}"
            q = client.quote([ch.INDEX_KEY, key]) or {}
            spot = _f((q.get(ch.INDEX_KEY) or {}).get("last_price"))
            v = q.get(key)
            if v:
                bid, _, mid = ch._mid(v)
                px = _f(bid or mid or v.get("last_price"))
        except Exception as exc:
            logger.info("Options quote failed: %s", exc)
    if spot:
        t["last_spot"] = spot
        if d is not None:
            d["last_spot"] = spot
    if px:
        t["last_px"] = px
        _sample(t, now, px, spot)
    real = t.get("mode") == "real"
    if real and (t.get("exiting") or t.get("hand")):       # a sell waiting on Kite, or the owner exits by hand
        _update_trade(t)
        return None
    e = _keep(t["id"], spot, px)                   # this quote plus every streamed tick since the last pass
    why = _hit(t, e["hi"], e["lo"], e["plo"], real)
    _ext.clear()
    if why:
        return why
    if now.time() >= hm(t.get("time_exit") or config.options.time_exit):
        return "time"
    if spot or px:
        _update_trade(t)
    return None


def _sample(t: dict, now: datetime, px: float, spot: Optional[float]) -> None:
    """The premium series for the day chart: one point a minute [HH:MM, premium, NIFTY] (the minute's last price)."""
    s = t.setdefault("series", [])
    m = now.strftime("%H:%M")
    pt = [m, round(float(px), 2), round(float(spot), 2) if spot else None]
    if s and s[-1][0] == m:
        s[-1] = pt
    else:
        s.append(pt)
    del s[:-400]


def _close(config: AppConfig, client, t: dict, now: datetime, why: str, d: Optional[dict] = None, force: bool = False) -> dict:
    """Close the open trade: paper at the bid (the last price seen when there is no quote), booked at once; real through
    Kite (cancel the SL, MARKET sell), booked at the fill."""
    if t.get("mode") == "real":
        return _kx().exit_position(config, client, t, now, why, d, force=force)
    if why in ("kill", "exit_now") and _has_token(client):
        _watch(config, client, t, now)                     # a fresh price for the exit
    px = _f(t.get("last_px")) or t["entry_px"]
    return _book(config, t, px, now, why, d)


def _book(config: AppConfig, t: dict, px: float, now: datetime, why: str, d: Optional[dict] = None) -> dict:
    """Book the exit at `px` on its day (net after charges); the day ends unless it was a stop with entries left."""
    qty = int(t["qty"])
    t["last_px"] = px
    _sample(t, now, px, _f(t.get("last_spot")))
    gross = round((px - t["entry_px"]) * qty, 2)
    cost = round(float(t.get("charges_in") or 0) + charges(px * qty, True), 2)
    t.update(state="closed", exit_at=now.isoformat(timespec="seconds"), exit_t=ampm(now), exit_px=round(px, 2), nifty_out=t.get("last_spot"),
             why=why, gross=gross, charges=cost, net=round(gross - cost, 2))
    _update_trade(t)
    own = d is None
    with _lock:
        d = d if d is not None else ensure_day(t["day"], now)
        d["exit_hm"] = now.strftime("%H:%M")
        d["back_inside"] = None
        c = config.options
        _log(d, now, f"entry {t['n']} closed · {WHY[why]} · {t['side']} @ {px:.2f} · {'+' if t['net'] >= 0 else '−'}₹{abs(t['net']):,.0f}"
                     + (" · REAL" if t.get("mode") == "real" else ""))
        _alert(d, f"exit|{t['n']}", "exit", {"trade": t})
        if why not in STOPS:
            _finish(config, d, now, WHY[why])
        elif int(d.get("entries") or 0) >= int(c.entries_day):
            _finish(config, d, now, f"{c.entries_day} entries")
        if own:
            _save_day(d)
    return t


def _finish(config: AppConfig, d: dict, now: datetime, why: Optional[str]) -> None:
    """Done for the day; with no entry it is a no-trade day (recorded and sent)."""
    if d.get("done"):
        return
    c = config.options
    d["done"] = {"t": ampm(now), "why": why or "no entry"}
    if not d.get("entries"):
        rng = d.get("range") or {}
        if d.get("skip"):
            reason = f"skipped today ({SOURCE_WORD.get(d['skip'].get('by'), d['skip'].get('by'))})"
        elif not day_on(config, now.date()):
            reason = f"{DAYS[now.weekday()]} switched off"
        elif not c.enabled:
            reason = "switched off"
        elif not rng:
            reason = "no range"
        else:
            reason = f"no close outside {num(rng.get('low'))}–{num(rng.get('high'))} by {ampm(c.last_entry)}"
        d["no_trade"] = reason
        _log(d, now, f"no trade today · {reason}")
        if c.enabled and day_on(config, now.date()) and not d.get("skip"):
            _alert(d, "no_trade", "no_trade", {"day": d["day"], "reason": reason})


# --- the gap range (backend/options/gaprange.py) -------------------------------------------------------------------

def _prev_close(day: str) -> Optional[float]:
    p = _prev_daily(day)
    return float(p["close"]) if p and p.get("close") else None


def _gap_levels(config: AppConfig, client, d: dict, spot: float) -> list[dict]:
    """The chart levels for the day, once (the past sessions' daily candles from the database, their 1-minute bars from
    Kite for the 15-minute swings)."""
    g = d["gap"]
    if g.get("levels") is not None:
        return g["levels"]
    c = config.options
    n = int(c.gap_lookback)
    with get_db() as conn:
        rows = get_candles(conn, oi.INDEX_TOKEN, limit=n + 10)
    daily = [r for r in rows if str(r["date"])[:10] < d["day"]][-n:]
    minute: dict = {}
    if c.gap_lv_swings and daily and _has_token(client):
        try:
            frm, to = date.fromisoformat(str(daily[0]["date"])[:10]), date.fromisoformat(str(daily[-1]["date"])[:10])
            minute = {k: v for k, v in candles_util.from_kite(client.historical_minute(oi.INDEX_TOKEN, frm, to)).items() if k < d["day"]}
        except Exception as exc:
            logger.info("Options gap swings failed: %s", exc)
    on = {k: bool(getattr(c, f)) for k, f in gr.KINDS.items()}
    g["levels"] = gr.levels(daily, minute, on, spot)
    return g["levels"]


def _gap_apply(config: AppConfig, d: dict, res: dict, now: datetime, stage: str) -> bool:
    """Put a decision in use (or go back to the saved range). True when the range changed."""
    g, cur = d["gap"], d.get("range") or {}
    sv = g["saved"]
    new = {"high": res["high"], "low": res["low"]} if res["move"] else {"high": sv["high"], "low": sv["low"]}
    fixed = list(cur.get("fixed") or [])
    for side in fixed:
        new[side] = cur[side]
    if (cur.get("high"), cur.get("low")) == (new["high"], new["low"]):
        return False
    if not res["move"] and not g.get("applied"):
        return False
    g["applied"] = bool(res["move"])
    old = {"high": _f(cur.get("high")), "low": _f(cur.get("low"))}
    src = "gap" if res["move"] else (cur.get("source") if fixed else sv.get("source") or "auto")
    d["range"] = {"high": round(float(new["high"]), 2), "low": round(float(new["low"]), 2), "source": src,
                  "at": now.isoformat(timespec="seconds"), "t": ampm(now), "fixed": fixed}
    d["history"].append({"at": now.isoformat(timespec="seconds"), "t": ampm(now), "source": "gap", "old": old,
                         "new": {"high": d["range"]["high"], "low": d["range"]["low"]}, "note": f"{stage} · {res['why']}"})
    return True


def _gap(config: AppConfig, client, d: dict, now: datetime) -> Optional[str]:
    """9:08 the pre-open proposal, 9:15 the open, gap_final_at the final range; gap_entry_from with Ask me on and no
    answer: back to the saved range. One step a pass; each once a day."""
    c = config.options
    t = now.time()
    if d.get("locked") or d.get("skip") or not c.enabled or not day_on(config, now.date()):
        return None
    cur = d.get("range") or {}
    if not cur:
        return None
    g = d.setdefault("gap", {})
    if g.get("keep"):
        return None
    g.setdefault("saved", {"high": cur["high"], "low": cur["low"], "source": cur.get("source") or "auto", "fixed": list(cur.get("fixed") or [])})
    if g.get("moved") and c.gap_ask and not g.get("ok") and t >= hm(c.gap_entry_from):
        keep_saved(config, "no answer", now, d)
        return "gap_no_answer"
    if "final" in g:
        return None
    fixed = tuple(cur.get("fixed") or ())
    if len(fixed) == 2:
        g["final"] = {"move": False, "why": "both sides set by you"}
        return None
    if t >= hm(c.gap_final_at):
        bars = _today_bars(client, d["day"]) if _has_token(client) else []
        f5 = gr.first5(bars)
        if not f5:
            return None
        lv = _gap_levels(config, client, d, f5["open"])
        res = gr.decide(c, g["saved"], float(f5["open"]), lv, f5, fixed)
        res.update({"t": ampm(now), "open": f5["open"], "first5": f5})
        g["final"] = res
        g["moved"] = bool(res["move"])
        changed = _gap_apply(config, d, res, now, "final")
        if res["move"] or changed or g.get("open", {}).get("move") or g.get("pre", {}).get("move"):
            _log(d, now, f"gap range final · {res['why']}")
            _alert(d, "gap_final", "gap", {"stage": "final", "res": res, "range": d.get("range"), "saved": g["saved"], "day": d["day"],
                                           "entry_from": c.gap_entry_from, "ask": bool(c.gap_ask)})
            return "gap_final"
        return None
    if t >= time(9, 16) and "open" not in g:
        bars = _today_bars(client, d["day"]) if _has_token(client) else []
        first = next((b for b in bars if b["t"] == "09:15"), None)
        if not first:
            return None
        op = float(first["o"])
        lv = _gap_levels(config, client, d, op)
        res = gr.decide(c, g["saved"], op, lv, None, fixed)
        res.update({"t": ampm(now), "open": op})
        g["open"] = res
        pre = g.get("pre") or {}
        same = pre.get("move") == res["move"] and (not res["move"] or (pre.get("high"), pre.get("low")) == (res["high"], res["low"]))
        _gap_apply(config, d, res, now, "9:15 open")
        if (res["move"] or pre.get("move")) and not same:
            _log(d, now, f"gap range at the open · {res['why']}")
            _alert(d, "gap_open", "gap", {"stage": "open", "res": res, "range": d.get("range"), "saved": g["saved"], "day": d["day"],
                                          "final_at": c.gap_final_at, "entry_from": c.gap_entry_from})
            return "gap_open"
        return None
    if c.gap_preopen and time(9, 8) <= t < time(9, 15) and "pre" not in g and _has_token(client):
        spot, pc = _spot(client, None), _prev_close(d["day"])
        if not spot or not pc:
            return None
        if abs(spot - pc) < 0.05:
            g["pre"] = {"move": False, "why": "no pre-open price from Kite (still yesterday's close)", "t": ampm(now)}
            return None
        lv = _gap_levels(config, client, d, spot)
        res = gr.decide(c, g["saved"], spot, lv, None, fixed)
        res.update({"t": ampm(now), "open": spot})
        g["pre"] = res
        if res["move"]:
            _gap_apply(config, d, res, now, "pre-open")
            _log(d, now, f"gap range proposed (pre-open {num(spot, 2)}) · {res['why']}")
            _alert(d, "gap_pre", "gap", {"stage": "pre", "res": res, "range": d.get("range"), "saved": g["saved"], "day": d["day"],
                                         "final_at": c.gap_final_at, "entry_from": c.gap_entry_from})
            return "gap_pre"
    return None


def keep_saved(config: AppConfig, who: str = "web", now: Optional[datetime] = None, d: Optional[dict] = None) -> dict:
    """↩ Keep the saved range: the gap move is undone for the day (refused once locked)."""
    now = now or datetime.now(IST)
    with _lock:
        own = d is None
        d = d or ensure_day(range_day(config, now).isoformat(), now)
        if d.get("locked"):
            raise RangeError(f"the range locked at the first entry ({d.get('locked_t') or 'today'})")
        g = d.setdefault("gap", {})
        cur = d.get("range") or {}
        sv = g.get("saved") or {"high": cur.get("high"), "low": cur.get("low")}
        g["keep"] = {"by": who, "t": ampm(now)}
        if (cur.get("high"), cur.get("low")) != (sv.get("high"), sv.get("low")):
            d["range"] = {"high": sv["high"], "low": sv["low"], "source": sv.get("source") or "auto", "at": now.isoformat(timespec="seconds"),
                          "t": ampm(now), "fixed": list(sv.get("fixed") or [])}
            d["history"].append({"at": now.isoformat(timespec="seconds"), "t": ampm(now), "source": "saved" if who != "no answer" else "no answer",
                                 "old": {"high": _f(cur.get("high")), "low": _f(cur.get("low"))}, "new": {"high": sv["high"], "low": sv["low"]}, "by": who})
        _log(d, now, f"gap range undone · the saved range {num(sv.get('low'))} – {num(sv.get('high'))} stays ({SOURCE_WORD.get(who, who)})")
        if who != "telegram":
            _alert(d, f"gap_keep|{len(d['history'])}", "gap_keep", {"range": d.get("range"), "who": who, "t": ampm(now), "day": d["day"]})
        if own:
            _save_day(d)
        return d


def gap_ok(config: AppConfig, who: str = "web", now: Optional[datetime] = None) -> dict:
    """✅ Use it: the moved range is OK'd (Ask me on: entries may start from gap_entry_from)."""
    now = now or datetime.now(IST)
    with _lock:
        d = ensure_day(range_day(config, now).isoformat(), now)
        g = d.setdefault("gap", {})
        if not g.get("moved") or g.get("keep"):
            raise RangeError("no moved range to OK today")
        g["ok"] = {"by": who, "t": ampm(now)}
        _log(d, now, f"moved range OK'd ({SOURCE_WORD.get(who, who)})")
        _save_day(d)
        return d


def gap_view(config: AppConfig, d: Optional[dict]) -> Optional[dict]:
    """The range card's gap line: None on a day without a gap step."""
    g = (d or {}).get("gap") or {}
    res = g.get("final") or g.get("open") or g.get("pre")
    if not res:
        return None
    c = config.options
    stage = "final" if g.get("final") else "at the open" if g.get("open") else "proposed (pre-open)"
    return {"stage": stage, "move": bool(res.get("move")), "dir": res.get("dir"), "gap": res.get("gap"), "open": res.get("open"),
            "why": res.get("why"), "src": res.get("src") or {}, "saved": g.get("saved"), "t": res.get("t"),
            "keep": g.get("keep"), "ok": g.get("ok"), "ask": bool(c.gap_ask), "entry_from": ampm(c.gap_entry_from),
            "final_at": ampm(c.gap_final_at), "levels": (g.get("levels") or [])[:40], "pre_note": (g.get("pre") or {}).get("why")
            if not (g.get("pre") or {}).get("move") else None}


def _auto_range(config: AppConfig, client, d: dict, now: datetime) -> bool:
    """range_at: today's NIFTY high / low becomes the next trading day's range (unless that day already has an edit)."""
    hi, lo = d.get("day_hi"), d.get("day_lo")
    if _has_token(client):
        try:
            bars = _today_bars(client, d["day"])
            if bars:
                hi, lo = max(b["h"] for b in bars), min(b["l"] for b in bars)
        except Exception as exc:
            logger.info("Options auto range bars failed: %s", exc)
    if not hi or not lo:
        return False
    nxt = next_trading(date.fromisoformat(d["day"])).isoformat()
    with _lock:
        nd = day_row(nxt) or new_day(nxt)
        auto = {"high": round(float(hi), 2), "low": round(float(lo), 2), "from": d["day"], "at": now.isoformat(timespec="seconds"),
                "t": ampm(now), "how": "day high / low"}
        nd["auto"] = auto
        cur = nd.get("range")
        if not cur or cur.get("source") == "auto":
            old = {"high": cur["high"], "low": cur["low"]} if cur else None
            nd["range"] = {"high": auto["high"], "low": auto["low"], "source": "auto", "at": auto["at"], "t": auto["t"]}
            nd["history"].append({"at": auto["at"], "t": auto["t"], "source": "auto", "old": old, "new": {"high": auto["high"], "low": auto["low"]},
                                  "note": f"{day_label(d['day'])} day high / low"})
        _save_day(nd)
    d["auto_saved"] = {"t": ampm(now), "for": nxt}
    _alert(d, "auto", "auto_range", {"for": nxt, "range": {"high": auto["high"], "low": auto["low"]}, "t": ampm(now)})
    _log(d, now, f"range for {day_label(nxt)} saved · {num(auto['low'])} – {num(auto['high'])}")
    return True


def exit_now(config: AppConfig, client=None, now: Optional[datetime] = None) -> dict:
    """Exit now (the page confirms first): paper closes at the bid; real cancels the SL and sells at MARKET (also after
    a refused exit: it tries again)."""
    now = now or datetime.now(IST)
    with _lock:
        t = open_trade()
        if not t:
            raise ValueError("no open position")
        if t.get("mode") == "real" and t.get("exiting"):
            raise ValueError("the sell is already on Kite · waiting for its fill")
        return _close(config, client, t, now, "exit_now", force=True)


# --- Telegram -------------------------------------------------------------------------------------------------------------------

def website_url() -> Optional[str]:
    from backend.kite_api.login_link import public_base_url
    base = public_base_url()
    if any(x in base for x in ("localhost", "127.0.0.1", "0.0.0.0")):
        return None
    return f"{base}/#/strategies/options"


def range_buttons(rng: Optional[dict]) -> list:
    """The morning alert's buttons (callback data nr:<action>; alerts/commands.py answers them)."""
    hi, lo = num((rng or {}).get("high")), num((rng or {}).get("low"))
    rows = [[(f"✅ Keep {lo}–{hi}", None, "nr:keep")],
            [(f"⬆️ Edit high {hi}", None, "nr:hi"), (f"⬇️ Edit low {lo}", None, "nr:lo")],
            [("⏸ Skip today", None, "nr:skip")]]
    url = website_url()
    if url:
        rows[2].append(("🌐 Open on website", url))
    return rows


def gap_buttons(data: dict) -> list:
    """Under a moved range: Edit high / low, Keep the saved range (and ✅ Use it with Ask me on)."""
    rg, sv = data.get("range") or {}, data.get("saved") or {}
    rows = [[(f"⬆️ Edit high {num(rg.get('high'))}", None, "nr:hi"), (f"⬇️ Edit low {num(rg.get('low'))}", None, "nr:lo")],
            [(f"↩ Keep saved {num(sv.get('low'))}–{num(sv.get('high'))}", None, "nr:saved")]]
    if data.get("ask") and data.get("stage") == "final":
        rows.insert(0, [(f"✅ Use it {num(rg.get('low'))}–{num(rg.get('high'))}", None, "nr:use")])
    url = website_url()
    if url:
        rows[-1].append(("🌐 Open on website", url))
    return rows


def send_pending(config: AppConfig, notifier, now: Optional[datetime] = None) -> int:
    """Send the alerts recorded on today's and the range day's rows, each once (the notifier keeps the key). Telegram
    switched off: they are marked handled, nothing goes."""
    from backend.alerts import messages as msg
    now = now or datetime.now(IST)
    days = dict.fromkeys([now.date().isoformat(), range_day(config, now).isoformat()])
    n = 0
    for day in days:
        with _lock:
            d = day_row(day)
            if not d:
                continue
            todo = [a for a in d.get("alerts") or [] if a["key"] not in (d.get("sent") or [])]
            if not todo:
                continue
            for a in todo:
                ok = False
                if config.options.telegram and getattr(notifier, "ready", False):
                    html = msg.nrange_alert(a, config)
                    buttons = range_buttons((a.get("data") or {}).get("range")) if a["kind"] == "range" else \
                        gap_buttons(a.get("data") or {}) if a["kind"] == "gap" and ((a.get("data") or {}).get("res") or {}).get("move") else None
                    if html:
                        ok = notifier.send(f"{day}|nr-{a['key']}", "real", html, buttons=buttons)
                        n += int(bool(ok))
                if ok or not config.options.telegram or not getattr(notifier, "ready", False) or notifier.already_sent(f"{day}|nr-{a['key']}"):
                    d.setdefault("sent", []).append(a["key"])
            d = {**(day_row(day) or d), "sent": d.get("sent")}
            _save_day(d)
    return n


def send_soon(config: AppConfig) -> None:
    """A website save's Telegram line, sent on a thread (the page does not wait for Telegram)."""
    def go():
        try:
            from backend.alerts.dispatch import Notifier
            send_pending(config, Notifier(config.alerts))
        except Exception:
            logger.exception("Options Telegram send failed")
    threading.Thread(target=go, name="options-tg", daemon=True).start()


# --- the views --------------------------------------------------------------------------------------------------------------------

def status(config: AppConfig, d: Optional[dict], t: Optional[dict], now: datetime) -> str:
    c = config.options
    if t:
        return "open"
    if not d:
        return "waiting"
    if d.get("done"):
        return "no_trade" if d.get("no_trade") else "done"
    if d.get("skip"):
        return "skipped"
    if now.time() < hm(c.watch_from):
        return "waiting"
    return "watching"


def _src_label(r: Optional[dict]) -> str:
    if not r:
        return "—"
    if r.get("source") == "auto":
        return "auto" + (" (reset)" if r.get("reset") else "")
    if r.get("source") == "gap":
        return "gap range" + (f" · {r['t']}" if r.get("t") else "") + (f" · your {' & '.join(r['fixed'])}" if r.get("fixed") else "")
    return f"you · {SOURCE_WORD.get(r.get('source'), r.get('source'))}" + (f" · {r['t']}" if r.get("t") else "")


def _hist_text(h: dict) -> str:
    o, n = h.get("old") or {}, h.get("new") or {}
    src = SOURCE_WORD.get(h.get("source"), h.get("source"))
    if not o:
        return f"{h.get('t') or ''} {src} {num(n.get('low'))}–{num(n.get('high'))}".strip()
    bits = []
    if o.get("high") != n.get("high"):
        bits.append(f"high {num(o.get('high'))} → {num(n.get('high'))}")
    if o.get("low") != n.get("low"):
        bits.append(f"low {num(o.get('low'))} → {num(n.get('low'))}")
    return f"{h.get('t') or ''} {src} " + (" · ".join(bits) or f"{num(n.get('low'))}–{num(n.get('high'))} (unchanged)")


def range_view(config: AppConfig, d: dict) -> dict:
    r, a = d.get("range") or {}, d.get("auto") or {}
    hi, lo = _f(r.get("high")), _f(r.get("low"))
    auto_label = (f"{day_label(a.get('from'))} {a['t']} · day high / low" if a.get("t") else
                  f"{day_label(a.get('from'))} daily candle" if a.get("from") else "not saved yet")
    return {"day": d["day"], "day_label": day_label(d["day"]), "high": hi, "low": lo, "width": round(hi - lo, 2) if hi and lo else None,
            "source": r.get("source"), "set_by": _src_label(r), "auto": {"high": a.get("high"), "low": a.get("low"), "label": auto_label},
            "locked": bool(d.get("locked")), "locked_t": d.get("locked_t"), "editable": not d.get("locked"),
            "history": [_hist_text(h) for h in d.get("history") or []], "skip": d.get("skip"), "fixed": list(r.get("fixed") or []),
            "gap": gap_view(config, d)}


def _trade_line(t: Optional[dict]) -> Optional[str]:
    if not t:
        return None
    if t["state"] == "open":
        return f"{t['side']} · bought {t['entry_t']} @ {t['entry_px']:.2f} · open"
    return f"{t['side']} · {WHY.get(t.get('why'), t.get('why'))} {t.get('exit_t')} · {'+' if t['net'] >= 0 else '−'}₹{abs(t['net']):,.0f}"


def check_rows(config: AppConfig, d: dict, now: datetime) -> list[dict]:
    """Today's check (the page's middle card): each row {key, label, value, tone}."""
    c = config.options
    today = now.date()
    ts = trades("day = ?", (d["day"],))
    t1 = next((t for t in ts if t["n"] == 1), None)
    t2 = next((t for t in ts if t["n"] == 2), None)
    rng = d.get("range") or {}
    rows = []
    trading = _trading(today) and d["day"] == today.isoformat()
    on = trading and day_on(config, today) and c.enabled and not c.kill
    rows.append({"key": "day", "label": "Trading day", "value": f"{'✓ ' if on else ''}{DAYS[today.weekday()] if today.weekday() < 5 else today.strftime('%a')} · "
                 + ("on" if on else "holiday" if not _trading(today) else "off" if not day_on(config, today) else "switched off" if not c.enabled
                    else "kill switch"), "tone": "ok" if on else "warn"})
    if d.get("skip"):
        watch = f"skipped today ({SOURCE_WORD.get(d['skip'].get('by'), d['skip'].get('by'))} {d['skip'].get('t')})"
    elif d.get("done"):
        watch = f"done · {d['done']['why']}"
    elif now.time() >= hm(c.watch_from) and trading:
        watch = f"✓ since {ampm(c.watch_from)}"
    else:
        watch = f"from {ampm(c.watch_from)}"
    rows.append({"key": "watch", "label": "Watching", "value": watch, "tone": "ok" if watch.startswith("✓") else ""})
    lc = d.get("last_close")
    rows.append({"key": "close", "label": f"Last {c.candle_min}-min close", "value": f"{num(lc['c'], 2)} · {lc['t']} · {lc['where']} the range" if lc else "—",
                 "tone": ""})
    rows.append({"key": "e1", "label": "Entry 1", "value": _trade_line(t1) or ("waiting · a close above or below the range" if not d.get("done") else "none"),
                 "tone": "bad" if t1 and t1.get("why") in STOPS else "ok" if t1 and t1.get("why") == "target" else "warn" if not t1 else ""})
    if int(c.entries_day) >= 2:
        if t1 and t1.get("why") in STOPS:
            bi = d.get("back_inside")
            back = f"✓ {bi['t']} · entry 2 armed" if bi or t2 else "waiting · a close back inside the range"
        else:
            back = "only after a stop"
        rows.append({"key": "back", "label": "Back inside the range", "value": back, "tone": "ok" if back.startswith("✓") else ""})
        if t2:
            e2 = _trade_line(t2)
        elif t1 and t1.get("why") in STOPS and d.get("back_inside") and not d.get("done"):
            e2 = f"waiting · a close > {num(rng.get('high'))} → CE · < {num(rng.get('low'))} → PE"
        else:
            e2 = "—" if not d.get("done") else "none"
        rows.append({"key": "e2", "label": "Entry 2", "value": e2, "tone": "warn" if e2.startswith("waiting") else ""})
    p = d.get("preview") or {}
    if p.get("ce") or p.get("pe"):
        b = lambda o: f"{o['type']} {num(o['strike'])} Δ{o['delta']:.2f} @ {o['px']:.0f}" if o and o.get("delta") is not None and o.get("px") else "—"
        opt = f"{b(p.get('ce'))} · {b(p.get('pe'))}"
    else:
        opt = f"delta ≈ {float(c.delta):.2f} · {'nearest' if c.expiry == 'near' else 'next'} weekly · at the entry"
    rows.append({"key": "opt", "label": "Option it would buy", "value": opt, "tone": ""})
    rows.append({"key": "until", "label": "New entries until", "value": ampm(c.last_entry), "tone": ""})
    if c.real:
        kx = _kx()
        used, cap = kx.realised_today(d["day"]), float(c.day_loss_cap or 0)
        hit = cap > 0 and used <= -cap
        rows.append({"key": "kite", "label": "Real (Kite)", "value": f"{kx.lots_for(config)} lot{'s' if kx.lots_for(config) != 1 else ''} · {c.kite_product} · "
                     f"real net today {'+' if used >= 0 else '−'}₹{abs(used):,.0f}" + (f" of the ₹{cap:,.0f} cap" if cap > 0 else " · no cap")
                     + (" · cap reached: no new entries" if hit else "")
                     + (f" · entry sent {d['pending_entry']['t']}, waiting for the fill" if d.get("pending_entry") else ""),
                     "tone": "bad" if hit else "warn"})
    return rows


def position_view(config: AppConfig, t: dict, now: datetime) -> dict:
    sgn = 1 if t["side"] == "CE" else -1
    spot, px = _f(t.get("last_spot")), _f(t.get("last_px"))
    pnl = round(((px or t["entry_px"]) - t["entry_px"]) * t["qty"], 2)
    to_target = round((t["target_lvl"] - spot) * sgn, 1) if spot else None
    to_stop = round((spot - t["stop_lvl"]) * sgn, 1) if spot else None
    to_prem = round(px - t["prem_stop"], 1) if px else None
    dl = abs(_f(t.get("delta")) or 0.5)
    nearer = None
    if to_stop is not None and to_prem is not None:
        nifty_as_prem = round(to_stop * dl, 1)
        nearer = (f"NIFTY stop (≈ {nifty_as_prem:g} premium pts at Δ{dl:.2f})" if nifty_as_prem <= to_prem
                  else f"premium stop ({to_prem:g} pts · the NIFTY stop ≈ {nifty_as_prem:g})")
    te = datetime.combine(now.date(), hm(t.get("time_exit") or config.options.time_exit), tzinfo=IST)
    left = max(0, int((te - now).total_seconds() // 60))
    exp = date.fromisoformat(t["expiry"])
    pts = [v for v in (t["stop_lvl"], t["nifty_in"], spot, t["target_lvl"]) if v is not None]
    lo_, hi_ = min(pts), max(pts)
    pos = lambda v: None if v is None or hi_ == lo_ else round((v - lo_) / (hi_ - lo_) * 100, 1)
    real = t.get("mode") == "real"
    kite = _kx().position_kite(t) if real else None
    return {"id": t["id"], "n": t["n"], "mode": t["mode"], "side": t["side"], "entered": t["entry_t"], "kite": kite,
            "option": f"NIFTY {exp.day} {exp:%b} {num(t['strike'])} {t['side']} · {t['lots']} lot{'s' if t['lots'] != 1 else ''} ({t['qty']}) · "
                      + (f"filled {t['entry_px']:.2f} (Kite avg)" if real else f"bought {t['entry_px']:.2f}")
                      + (f" · Δ {t['delta']:+.2f}" if t.get("delta") is not None else ""),
            "now": f"NIFTY {num(spot, 2)} · {t['side']} {px:.2f}" if spot and px else "—", "pnl": pnl,
            "target": f"{num(t['target_lvl'])} · {'+' if sgn > 0 else '−'}{t['target_pts']:g} pts from {num(t['nifty_in'])}"
                      + (f" · {to_target:g} pts away" if to_target is not None else ""),
            "stop": f"{num(t['stop_lvl'])} · {'−' if sgn > 0 else '+'}{t['stop_pts']:g} pts" + (f" · {to_stop:g} pts away" if to_stop is not None else ""),
            "prem_stop": (f"{kite['sl']} · " if kite else "") + f"{t['prem_stop']:.2f} · −{t['prem_stop_pts']:g} pts"
                         + (f" · {to_prem:g} pts away" if to_prem is not None else ""),
            "nearer": nearer or "—",
            "bar": {"stop": pos(t["stop_lvl"]), "entry": pos(t["nifty_in"]), "now": pos(spot), "target": pos(t["target_lvl"]),
                    "label": f"stop {num(t['stop_lvl'])} · entry {num(t['nifty_in'])} · now {num(spot)} · target {num(t['target_lvl'])}"},
            "time_exit": f"{ampm(t.get('time_exit') or config.options.time_exit)} · in {left // 60}h {left % 60}m"}


def chart_view(d: dict, ts: list[dict]) -> dict:
    """The day chart: the candles, the range band, each entry's close / stop / target lines and the markers."""
    r = d.get("range") or {}
    lines, marks = [], []
    for t in ts:
        lines.append({"k": f"e{t['n']}", "v": t["nifty_in"], "c": "warn", "label": f"entry {t['n']} · close {num(t['nifty_in'])}", "from": t.get("signal_e")})
        lines.append({"k": f"s{t['n']}", "v": t["stop_lvl"], "c": "bad", "label": f"stop {num(t['stop_lvl'])}", "from": t.get("signal_e")})
        lines.append({"k": f"t{t['n']}", "v": t["target_lvl"], "c": "ok", "label": f"target {num(t['target_lvl'])}", "from": t.get("signal_e")})
        marks.append({"e": t.get("signal_e"), "v": t["nifty_in"], "c": "warn", "label": f"{t['n']} · {t['entry_t']} BUY {t['side']}"})
        if t["state"] == "closed" and t.get("nifty_out"):
            marks.append({"e": (t.get("exit_at") or "")[11:16], "v": t["nifty_out"], "c": "ok" if t.get("why") == "target" else "bad",
                          "label": f"{t.get('exit_t')} {WHY.get(t.get('why'), t.get('why'))}"})
    return {"day_label": day_label(d["day"]), "candles": [{**k, "label": ampm(k["t"]).replace(" AM", "").replace(" PM", "")} for k in d.get("candles") or []],
            "range": {"high": r.get("high"), "low": r.get("low")} if r else None, "lines": lines, "marks": marks,
            "back_inside": d.get("back_inside"), "saved": _saved_band(d)}


def _saved_band(d: dict) -> Optional[dict]:
    """The saved range drawn faint behind a moved (gap) range."""
    g, r = d.get("gap") or {}, d.get("range") or {}
    sv = g.get("saved")
    if not sv or g.get("keep") or (sv.get("high"), sv.get("low")) == (r.get("high"), r.get("low")):
        return None
    return {"high": sv["high"], "low": sv["low"]}


def chart_data(config: AppConfig, day: Optional[str] = None, now: Optional[datetime] = None) -> dict:
    """GET /api/options/chart: the two-panel day chart. Top: the NIFTY candles, the range, each entry's level lines.
    Bottom: the option premium after each entry (the stored one-a-minute series) with the bought price, the premium
    stop ("on Kite" when a real SL rests there) and ≈ the premium at the NIFTY target / stop (entry ± pts × |Δ|).
    The time axis runs 9:15 → the time exit (or now). Read-only."""
    now = now or datetime.now(IST)
    open_day = _trading(now.date()) and now.time() >= time(9, 15)
    if not day:
        day = now.date().isoformat() if open_day else prev_trading(now.date()).isoformat()
    d = day_row(day) or new_day(day)
    c = config.options
    r = d.get("range") or {}
    out = []
    for t in trades("day = ?", (day,)):
        dl = abs(_f(t.get("delta")) or 0.5)
        real = t.get("mode") == "real"
        sl_kite = real and t["state"] == "open" and t.get("sl_mode") == "kite"
        out.append({"id": t["id"], "n": t["n"], "mode": t["mode"], "side": t["side"], "state": t["state"], "signal_e": t.get("signal_e"),
                    "entry_t": t["entry_t"], "nifty_in": t["nifty_in"], "stop_lvl": t["stop_lvl"], "target_lvl": t["target_lvl"],
                    "stop_pts": t["stop_pts"], "target_pts": t["target_pts"], "entry_px": t["entry_px"], "prem_stop": t["prem_stop"],
                    "delta": t.get("delta"), "strike": t["strike"], "option": f"{num(t['strike'])} {t['side']}",
                    "prem_at_target": round(t["entry_px"] + float(t["target_pts"]) * dl, 2),
                    "prem_at_stop": round(t["entry_px"] - float(t["stop_pts"]) * dl, 2),
                    "sl_on_kite": sl_kite, "last_px": t.get("last_px"), "last_spot": t.get("last_spot"),
                    "pnl": round(((t.get("exit_px") or t.get("last_px") or t["entry_px"]) - t["entry_px"]) * t["qty"], 2),
                    "exit_e": (t.get("exit_at") or "")[11:16] or None, "exit_t": t.get("exit_t"), "exit_px": t.get("exit_px"),
                    "nifty_out": t.get("nifty_out"), "why": WHY.get(t.get("why")) if t.get("why") else None, "net": t.get("net"),
                    "series": [[p[0], p[1], p[2] if len(p) > 2 else None] for p in t.get("series") or []]})
    live = day == now.date().isoformat() and _trading(now.date()) and now.time() < hm(c.time_exit)
    end = now.strftime("%H:%M") if live and now.time() >= time(9, 15) else c.time_exit
    op = next((x for x in out if x["state"] == "open"), None)
    spot = (op or {}).get("last_spot") or d.get("last_spot")
    return {"day": day, "day_label": day_label(day), "candle_min": int(c.candle_min), "start": "09:15", "end": max(end, "09:30"),
            "time_exit": c.time_exit, "live": live,
            "candles": [{"t": k["t"], "e": k["e"], "o": k["o"], "h": k["h"], "l": k["l"], "c": k["c"]} for k in d.get("candles") or []],
            "range": {"high": r.get("high"), "low": r.get("low")} if r.get("high") else None, "saved": _saved_band(d),
            "gap": (gap_view(config, d) or {}).get("why") if _saved_band(d) else None,
            "trades": out, "now": {"e": now.strftime("%H:%M"), "spot": spot} if live else None,
            "back_inside": d.get("back_inside"), "next": _next_range(config, day, now)}


def _next_range(config: AppConfig, day: str, now: datetime) -> Optional[dict]:
    """Outside market hours (a weekend / holiday, before 9:15 AM, from 3:30 PM): the next trading day's range, drawn
    as a band to the right of the last session. None during market hours or when that day has no range yet."""
    if _trading(now.date()) and time(9, 15) <= now.time() < time(15, 30):
        return None
    nd = next_trading(date.fromisoformat(day)).isoformat()
    if nd <= day:
        return None
    r = (day_row(nd) or {}).get("range") or {}
    if not r.get("high") or not r.get("low"):
        return None
    c = config.options
    src = r.get("source") or "auto"
    return {"day": nd, "day_label": day_label(nd), "high": r["high"], "low": r["low"], "source": src,
            "source_label": "auto · editable until the first entry" if src == "auto" else f"edited ({SOURCE_WORD.get(src, src)}) · editable until the first entry",
            "from_day": src == "auto", "watch_from": c.watch_from, "last_entry": c.last_entry, "range_at": c.range_at}


def chart_rev(d: dict, ts: list[dict]) -> str:
    """Changes when the chart has something new (a candle closed, a premium point, a trade opened or closed)."""
    return f"{d['day']}|{len(d.get('candles') or [])}|" + ",".join(f"{t['id']}:{t['state']}:{len(t.get('series') or [])}" for t in ts)


def state(config: AppConfig, now: Optional[datetime] = None, client=None) -> dict:
    """GET /api/options (stream topic "options"): the chips, today's range card, today's check, the switches, the open
    position, the rules, the day chart. Read-only (no Kite call: `client` only says whether Kite is logged in)."""
    now = now or datetime.now(IST)
    today = now.date()
    trading = _trading(today)
    day = today.isoformat() if trading else next_trading(today).isoformat()
    d = day_row(day) or ensure_day(day, now)
    rd = range_day(config, now).isoformat()
    edit = d if rd == d["day"] else (day_row(rd) or ensure_day(rd, now))
    t = open_trade()
    ts = trades("day = ?", (d["day"],))
    sw = switches(config)
    c = config.options
    return {"at": now.isoformat(timespec="seconds"), "day": d["day"], "day_label": day_label(d["day"]), "trading_day": trading,
            "day_on": day_on(config, date.fromisoformat(d["day"])), "mode": "real" if c.real else "paper", "switches": sw, "rules": rules(config),
            "days": list(DAYS), "chart_rev": chart_rev(d, ts),
            "kite": {"login": _has_token(client), "lots": _kx().lots_for(config), "lots_max": int(c.kite_lots_max),
                     "day_loss_cap": float(c.day_loss_cap), "loss_today": _kx().realised_today(d["day"]), "product": c.kite_product,
                     "pending": (d.get("pending_entry") or {}).get("t")},
            "nifty": d.get("last_spot") or (t or {}).get("last_spot"), "range": range_view(config, d),
            "edit": range_view(config, edit), "edit_is_next": edit["day"] != d["day"], "status": status(config, d, t, now),
            "entries": int(d.get("entries") or 0), "entries_max": int(c.entries_day), "check": check_rows(config, d, now),
            "position": position_view(config, t, now) if t else None, "chart": chart_view(d, ts),
            "watch_label": ampm(c.watch_from), "time_exit_label": ampm(c.time_exit), "last_entry_label": ampm(c.last_entry),
            "log": (d.get("log") or [])[-12:], "no_trade": d.get("no_trade"), "open": bool(t)}


def guide(config: AppConfig) -> dict:
    """The strategy guide's live values (GET /api/strategies/guide → options)."""
    c = config.options
    return {"rules": rules(config), "switches": switches(config), "days": list(DAYS),
            "kite": {"tag": "bprange", "product": c.kite_product, "lots_max": int(c.kite_lots_max), "day_loss_cap": float(c.day_loss_cap),
                     "market_protection": float(config.tips.kite_market_protection), "sl_buffer_pct": float(config.tips.kite_sl_buffer_pct)}}


# --- the book (one row per entry; no-trade days) ------------------------------------------------------------------------------

def trade_row(t: dict) -> dict:
    return {"kind": "trade", "id": t["id"], "day": t["day"], "day_label": day_label(t["day"]), "mode": t["mode"], "n": t["n"], "side": t["side"],
            "option": f"{num(t['strike'])} {t['side']}", "range": f"{num(t['range']['low'])}–{num(t['range']['high'])}", "entry_label": t["entry_t"],
            "nifty_in": t["nifty_in"], "prem_in": t["entry_px"], "exit_label": t.get("exit_t"), "why": WHY.get(t.get("why")) if t.get("why") else None,
            "prem_out": t.get("exit_px"), "net": t.get("net"), "gross": t.get("gross"), "charges": t.get("charges"),
            "open_pnl": round(((t.get("last_px") or t["entry_px"]) - t["entry_px"]) * t["qty"], 2) if t["state"] == "open" else None}


def totals(rows: list[dict], nt: int) -> dict:
    closed = [r for r in rows if r.get("net") is not None]
    won = sum(1 for r in closed if r["net"] > 0)
    nets = [r["net"] for r in closed]
    return {"trades": len(rows), "won": won, "lost": len(closed) - won, "win_pct": round(won / len(closed) * 100, 1) if closed else None,
            "net": round(sum(nets), 2) if nets else 0.0, "best": max(nets) if nets else None, "worst": min(nets) if nets else None,
            "targets": sum(1 for r in closed if r.get("why") == "target"), "stops": sum(1 for r in closed if r.get("why") in (WHY["stop"], WHY["prem_stop"])),
            "no_trade_days": nt, "open": sum(1 for r in rows if r.get("net") is None)}


def trades_view(mode: str = "all", days_n: int = 30, now: Optional[datetime] = None) -> dict:
    now = now or datetime.now(IST)
    since = (now.date() - timedelta(days=int(days_n))).isoformat()
    ts = [trade_row(t) for t in trades("day >= ?", (since,), "day DESC, n DESC")]
    from backend.ai import why
    why.attach(ts, "options")                              # the evening "🤖 why" line under a closed trade (never raises)
    nts = [{"kind": "no_trade", "day": d["day"], "day_label": day_label(d["day"]), "reason": d["no_trade"]}
           for d in day_rows(since, now.date().isoformat()) if d.get("no_trade")]
    tot = {m: totals([r for r in ts if m == "all" or r["mode"] == m], len(nts) if m != "real" else 0) for m in ("all", "paper", "real")}
    rows = [r for r in ts if mode == "all" or r["mode"] == mode] + (nts if mode != "real" else [])
    rows.sort(key=lambda r: (r["day"], r.get("n") or 0), reverse=True)
    return {"rows": rows, "totals": tot, "mode": mode, "days": int(days_n)}


CSV_COLS = ("kind", "id", "day", "mode", "n", "side", "option", "range", "entry_label", "nifty_in", "prem_in", "exit_label", "why", "prem_out",
            "gross", "charges", "net", "reason")


def csv_text(mode: str = "all", days_n: int = 30, now: Optional[datetime] = None) -> tuple[str, str]:
    v = trades_view(mode, days_n, now)
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=CSV_COLS, extrasaction="ignore")
    w.writeheader()
    for r in v["rows"]:
        w.writerow(r)
    return buf.getvalue(), f"nifty_range_{mode}_{int(days_n)}d.csv"


def day_pnl(day: str) -> dict:
    """{net, trades, open} of one day (closed net + the open position's mark, before its exit charges)."""
    ts = trades("day = ?", (day,))
    net = sum(t.get("net") or 0.0 for t in ts if t["state"] == "closed")
    op = next((t for t in ts if t["state"] == "open"), None)
    if op:
        net += ((op.get("last_px") or op["entry_px"]) - op["entry_px"]) * op["qty"] - float(op.get("charges_in") or 0)
    return {"net": round(net, 2), "trades": len(ts), "open": bool(op)}


def net_by_day() -> list[tuple[str, float]]:
    """[(day, cumulative net)] over the closed trades, for the Home sparkline."""
    out, run = [], 0.0
    by: dict[str, float] = {}
    for t in trades("state = 'closed'"):
        by[t["day"]] = by.get(t["day"], 0.0) + float(t.get("net") or 0)
    for day in sorted(by):
        run += by[day]
        out.append((day, round(run, 2)))
    return out


def has_book() -> bool:
    with get_db() as conn:
        return bool(conn.execute("SELECT 1 FROM nrange_trades LIMIT 1").fetchone() or conn.execute("SELECT 1 FROM nrange_days LIMIT 1").fetchone())
