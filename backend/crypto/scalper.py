"""₿ The 1-minute trend-pullback scalper on BTCUSD perpetual (Delta Exchange India). PAPER only: every fill goes through
backend/crypto/scalp_broker.py (Paper; the Delta broker refuses every call), no key is read, nothing reaches Delta's
private API, and the models never touch this strategy. Every number is code.

The owner's rules, section by section (README "₿ 1-minute scalper" has the text):
  §1 indicators(candles)                     EMA9 / EMA21 of close, RSI7 + ATR14 (Wilder), VWAP rolling 120 candles
                                             (typical price × volume), HI5 / LO5 (the 5 candles before the latest),
                                             SWING_HI3 / SWING_LO3 (the last 3), on CLOSED 1m candles only
  §2 gate(session, now, params)              no open position · cooldown · max signals · max losses · > last N minutes
  §3 entry(ind, candle, params)              SHORT S1–S4 / LONG L1–L4, trigger A (EMA9 rejection / bounce) before B
                                             (5-bar breakdown / breakout)
  §4 risk(entry, ind, side, params)          1R = min(swing ± 5 − entry, ATR14) clamped to SL_MIN … SL_MAX; SL, TARGET
  §5 phase1_step / phase2_step(signal, ltp, ind, now, params)   exits on every ticker tick
  §6 accounting(signal, params)              points per lot, total, fixed-only, runner edge, loss flag, fees
  §7 filter_why(side, ind, risk, params)     the optional filters (off by default)

Sessions: crypto.scalp_session_min (60) back to back while crypto.scalper is on (the first when switched on, each next
when the previous ends; the counters are per session); the session end closes any open lot at market. Switching off:
no new entries, the open signal is managed to its exit, then the session ends. Times are unix seconds.

ScalperService (its own daemon thread, the pattern of feed.CryptoService): idle while the switch is off and nothing is
open; on: the 1m candles (the last 200 once, then the last 3 every ~5 s, upserted into crypto_candles tf '1m'), Delta's
public ticker every second (the last traded price), the decisions on each newly closed candle, the exits on each tick.
It never touches the sweep loop."""

import json
import math
import threading
import time as _time
from collections import deque
from html import escape
from typing import Callable, Optional

from backend.crypto import feed
from backend.crypto import scalp_broker as brk
from backend.database.models import get_db
from backend.logging_config.logger import setup_logger

logger = setup_logger("crypto")

TF = "1m"
WINDOW = 180                     # closed candles read for the indicators
MIN_CANDLES = 22                 # EMA21 needs 21, HI5 / LO5 six
BACKFILL_N = 200                 # 1m candles fetched when the scalper starts
CANDLE_EVERY_S = 5.0             # the last 3 candles every ~5 s
CLOSE_GRACE_S = 2                # a candle is decided only from a fetch made ≥ 2 s after its close
TICK_STALE_S = 5                 # a last traded price older than this is not "now"
PRE_TICKS_S = 60                 # ticks kept for the record before an entry
TICKER_URL = "https://api.india.delta.exchange/v2/tickers/{symbol}"   # the host backend/crypto/derivs.py reads
TICKER_TIMEOUT_S = 2.0
FEED_STALE_S = 90                # a Telegram line (every level) when the candles or the ticker are older than this
SWING_PAD = 5.0                  # §4 swing high + 5 / swing low − 5
TOUCH_ATR = 0.15                 # §3 trigger A: within 0.15 × ATR14 of EMA9
RSI_SHORT = (25.0, 55.0)
RSI_LONG = (45.0, 75.0)
VWAP_N = 120
EXT_N = 30                       # §7 a new 30-min low / high …
EXT_RECENT = 3                   # … within the last 3 candles
BTC_PER_CONTRACT = 0.001         # 1 contract = 0.001 BTC → 1 point = $0.001 per contract
SGN = {"long": 1, "short": -1}
REASONS = ("target", "stop", "breakeven", "time", "trail", "ema9", "runner_max", "session_end", "owner")


def _now() -> float:
    return _time.time()


def params(c) -> dict:
    """The engine's parameters from CryptoConfig (crypto.scalp_*)."""
    return {"trail": bool(c.scalp_trail), "qty": int(c.scalp_qty), "session_min": int(c.scalp_session_min),
            "max_signals": int(c.scalp_max_signals), "max_losses": int(c.scalp_max_losses), "cooldown_s": int(c.scalp_cooldown_s),
            "no_entry_last_min": int(c.scalp_no_entry_last_min), "rr": float(c.scalp_rr), "be_r": float(c.scalp_be_r),
            "time_stop_min": int(c.scalp_time_stop_min), "floor_r": float(c.scalp_floor_r), "trail_atr": float(c.scalp_trail_atr),
            "runner_max_min": int(c.scalp_runner_max_min), "sl_min": float(c.scalp_sl_min), "sl_max": float(c.scalp_sl_max),
            "fee_pct": float(c.scalp_fee_pct), "filter_min_target": float(c.scalp_filter_min_target),
            "filter_extension": bool(c.scalp_filter_extension)}


DEFAULTS = {"trail": True, "qty": 2, "session_min": 60, "max_signals": 10, "max_losses": 4, "cooldown_s": 60, "no_entry_last_min": 4,
            "rr": 1.5, "be_r": 0.8, "time_stop_min": 6, "floor_r": 0.5, "trail_atr": 1.0, "runner_max_min": 20, "sl_min": 30.0,
            "sl_max": 150.0, "fee_pct": 0.05, "filter_min_target": 0.0, "filter_extension": False}


def _r2(v: Optional[float]) -> Optional[float]:
    return None if v is None else round(float(v), 2)


# --- §1 indicators ---------------------------------------------------------------------------------------------------------

def ema_series(xs: list[float], n: int) -> list[Optional[float]]:
    """EMA seeded with the SMA of the first n values (None before), then α = 2 / (n + 1)."""
    out: list[Optional[float]] = [None] * len(xs)
    if len(xs) < n:
        return out
    e = sum(xs[:n]) / n
    out[n - 1] = e
    a = 2.0 / (n + 1)
    for i in range(n, len(xs)):
        e = a * xs[i] + (1 - a) * e
        out[i] = e
    return out


def rsi_wilder(closes: list[float], n: int = 7) -> Optional[float]:
    """Wilder's RSI: the first average gain / loss = the mean of the first n changes, then (prev × (n − 1) + x) / n."""
    if len(closes) < n + 1:
        return None
    ch = [closes[i] - closes[i - 1] for i in range(1, len(closes))]
    g = sum(max(x, 0.0) for x in ch[:n]) / n
    lo = sum(max(-x, 0.0) for x in ch[:n]) / n
    for x in ch[n:]:
        g = (g * (n - 1) + max(x, 0.0)) / n
        lo = (lo * (n - 1) + max(-x, 0.0)) / n
    if lo == 0:
        return 50.0 if g == 0 else 100.0
    return 100.0 - 100.0 / (1.0 + g / lo)


def atr_wilder(cs: list[dict], n: int = 14) -> Optional[float]:
    """Wilder's ATR: TR (the first candle's high − low, then max(H − L, |H − prev C|, |L − prev C|)); the first ATR = the
    mean of the first n TRs, then (prev × (n − 1) + TR) / n."""
    if len(cs) < n:
        return None
    tr = [cs[0]["h"] - cs[0]["l"]]
    for i in range(1, len(cs)):
        h, lo, pc = cs[i]["h"], cs[i]["l"], cs[i - 1]["c"]
        tr.append(max(h - lo, abs(h - pc), abs(lo - pc)))
    a = sum(tr[:n]) / n
    for x in tr[n:]:
        a = (a * (n - 1) + x) / n
    return a


def vwap_rolling(cs: list[dict], n: int = VWAP_N) -> Optional[float]:
    """Σ(typical × volume) / Σ volume over the last n candles (no volume: the mean typical price)."""
    w = cs[-n:]
    if not w:
        return None
    tp = [(b["h"] + b["l"] + b["c"]) / 3.0 for b in w]
    vs = [float(b.get("v") or 0) for b in w]
    sv = sum(vs)
    if sv <= 0:
        return sum(tp) / len(tp)
    return sum(t * v for t, v in zip(tp, vs)) / sv


def vwap_series(cs: list[dict], n: int = VWAP_N) -> list[Optional[float]]:
    return [vwap_rolling(cs[: i + 1], n) for i in range(len(cs))]


def _extension(cs: list[dict]) -> tuple[bool, bool]:
    """(new 30-min low, new 30-min high) made by any of the last 3 candles (each against the 30 candles before it)."""
    lo_new = hi_new = False
    for j in range(max(EXT_N, len(cs) - EXT_RECENT), len(cs)):
        prev = cs[j - EXT_N: j]
        if cs[j]["l"] < min(b["l"] for b in prev):
            lo_new = True
        if cs[j]["h"] > max(b["h"] for b in prev):
            hi_new = True
    return lo_new, hi_new


def indicators(candles: list[dict]) -> Optional[dict]:
    """§1 on CLOSED 1m candles (oldest first; the caller drops the forming one): {t, ema9, ema21, rsi7, atr14, vwap, hi5,
    lo5, swing_hi3, swing_lo3, candle {t, o, h, l, c}, new_low_30, new_high_30}; None with fewer than MIN_CANDLES."""
    cs = list(candles)[-WINDOW:]
    if len(cs) < MIN_CANDLES:
        return None
    closes = [b["c"] for b in cs]
    e9, e21 = ema_series(closes, 9)[-1], ema_series(closes, 21)[-1]
    last = cs[-1]
    before = cs[-6:-1]
    lo30, hi30 = _extension(cs)
    return {"t": int(last["t"]), "ema9": e9, "ema21": e21, "rsi7": rsi_wilder(closes, 7), "atr14": atr_wilder(cs, 14),
            "vwap": vwap_rolling(cs, VWAP_N), "hi5": max(b["h"] for b in before), "lo5": min(b["l"] for b in before),
            "swing_hi3": max(b["h"] for b in cs[-3:]), "swing_lo3": min(b["l"] for b in cs[-3:]),
            "candle": {"t": int(last["t"]), "o": last["o"], "h": last["h"], "l": last["l"], "c": last["c"]},
            "new_low_30": lo30, "new_high_30": hi30}


# --- §2 gate · §3 entry · §4 risk · §7 filters -------------------------------------------------------------------------------

def gate(session: Optional[dict], now: float, p: dict) -> Optional[str]:
    """§2: why no entry now, or None. `session` = {ends, signals, losses, open (a position is open), last_closed_at
    (the last signal fully closed, any session)}."""
    if not session:
        return "no session"
    if session.get("open"):
        return "a position is open"
    lc = session.get("last_closed_at")
    if lc is not None and now - float(lc) < p["cooldown_s"]:
        return f"cooldown {int(math.ceil(p['cooldown_s'] - (now - float(lc))))}s"
    if int(session.get("signals") or 0) >= p["max_signals"]:
        return f"{p['max_signals']} signals taken (max)"
    if int(session.get("losses") or 0) >= p["max_losses"]:
        return f"{p['max_losses']} losing signals (max)"
    if float(session["ends"]) - now <= p["no_entry_last_min"] * 60:
        return f"last {p['no_entry_last_min']} min of the session"
    return None


def entry(ind: Optional[dict], candle: Optional[dict] = None, p: Optional[dict] = None) -> Optional[dict]:
    """§3 on the latest closed candle: {side, trigger 'A'|'B'} or None. A is checked before B."""
    if not ind or any(ind.get(k) is None for k in ("ema9", "ema21", "vwap", "rsi7", "atr14")):
        return None
    k = candle or ind["candle"]
    o, h, lo, c = k["o"], k["h"], k["l"], k["c"]
    e9, e21, vw, rsi, atr = ind["ema9"], ind["ema21"], ind["vwap"], ind["rsi7"], ind["atr14"]
    if e9 < e21 and c < vw and RSI_SHORT[0] <= rsi <= RSI_SHORT[1]:                         # S1 · S2 · S3
        if h >= e9 - TOUCH_ATR * atr and c < e9 and c < o:                                   # S4 A: EMA9 rejection
            return {"side": "short", "trigger": "A"}
        if c < ind["lo5"]:                                                                   # S4 B: 5-bar breakdown
            return {"side": "short", "trigger": "B"}
    if e9 > e21 and c > vw and RSI_LONG[0] <= rsi <= RSI_LONG[1]:                            # L1 · L2 · L3
        if lo <= e9 + TOUCH_ATR * atr and c > e9 and c > o:                                  # L4 A: EMA9 bounce
            return {"side": "long", "trigger": "A"}
        if c > ind["hi5"]:                                                                   # L4 B: 5-bar breakout
            return {"side": "long", "trigger": "B"}
    return None


def risk(entry_px: float, ind: dict, side: str, p: dict) -> dict:
    """§4: {dist (1R points), sl, target, raw (before the clamp)}."""
    if side == "short":
        raw = min((ind["swing_hi3"] + SWING_PAD) - entry_px, ind["atr14"])
    else:
        raw = min(entry_px - (ind["swing_lo3"] - SWING_PAD), ind["atr14"])
    dist = min(max(raw, p["sl_min"]), p["sl_max"])
    s = SGN[side]
    return {"dist": _r2(dist), "sl": _r2(entry_px - s * dist), "target": _r2(entry_px + s * p["rr"] * dist), "raw": _r2(raw)}


def filter_why(side: str, ind: dict, rk: dict, p: dict) -> Optional[str]:
    """§7 the optional filters (both off by default): why the signal is skipped, or None."""
    mt = float(p.get("filter_min_target") or 0)
    if mt > 0 and p["rr"] * rk["dist"] < mt:
        return f"target {p['rr'] * rk['dist']:.0f} pts < {mt:.0f}"
    if p.get("filter_extension"):
        if side == "short" and ind.get("new_low_30"):
            return "extended: a new 30-min low in the last 3 candles"
        if side == "long" and ind.get("new_high_30"):
            return "extended: a new 30-min high in the last 3 candles"
    return None


def lots(qty: int) -> tuple[int, int]:
    """(Lot A, Lot B): half each, Lot A takes the odd one."""
    qty = max(1, int(qty))
    a = (qty + 1) // 2
    return a, qty - a


# --- §5 exits ---------------------------------------------------------------------------------------------------------------

def _stop_hit(side: str, ltp: float, stop: Optional[float]) -> bool:
    if stop is None:
        return False
    return ltp >= stop if side == "short" else ltp <= stop


def _target_hit(side: str, ltp: float, target: float) -> bool:
    return ltp <= target if side == "short" else ltp >= target


def _tighter(side: str, a: Optional[float], b: Optional[float]) -> Optional[float]:
    xs = [x for x in (a, b) if x is not None]
    if not xs:
        return None
    return min(xs) if side == "short" else max(xs)


def fpts(v: Optional[float]) -> str:
    """+105 · −70 · +12.5 · −35.19 (a real minus)."""
    if v is None:
        return "—"
    s = f"{float(v):+,.2f}".rstrip("0").rstrip(".")
    return s.replace("-", "−")


def px(v: Optional[float]) -> str:
    """59842 -> '59,842'; 59842.5 -> '59,842.5'."""
    if v is None:
        return "—"
    return f"{float(v):,.2f}".rstrip("0").rstrip(".")


WORD = {"target": "target", "stop": "stop", "breakeven": "breakeven", "trail": "trail stop", "ema9": "EMA9 break",
        "session_end": "session end", "owner": "owner"}


def reason_word(code: Optional[str], p: Optional[dict] = None) -> Optional[str]:
    """target · stop · breakeven · time stop 6m · trail stop · EMA9 break · runner max 20m · session end · owner."""
    if not code:
        return None
    p = p or DEFAULTS
    if code == "time":
        return f"time stop {int(p.get('time_stop_min', 6))}m"
    if code == "runner_max":
        return f"runner max {int(p.get('runner_max_min', 20))}m"
    return WORD.get(code, code)


def _event(sig: dict, now: float, text: str, **kw) -> dict:
    e = {"t": int(now), "text": text, **kw}
    sig.setdefault("events_json", [])
    if sig["events_json"] is None:
        sig["events_json"] = []
    sig["events_json"].append(e)
    return e


def _close_lot(sig: dict, lot: str, reason: str, seen: float, now: float, broker, p: dict, level: Optional[float] = None) -> dict:
    """Fill one lot through the broker (at the level for a stop / target / trail stop, else at market) and log it."""
    side = sig["side"]
    q = int(sig["qty_a"] if lot == "A" else sig["qty_b"])
    fill = broker.exit_at_level(side, q, level, seen) if level is not None else broker.exit_market(side, q, seen)
    k = lot.lower()
    pts = (fill["level"] - sig["entry_level"]) * SGN[side]
    sig.update({f"{k}_exit_at": now, f"{k}_exit_seen": _r2(fill["seen"]), f"{k}_exit_level": _r2(fill["level"]),
                f"{k}_reason": reason, f"{k}_pts": _r2(pts)})
    seen_txt = f" (seen {px(fill['seen'])})" if round(fill["seen"], 2) != round(fill["level"], 2) else ""
    return _event(sig, now, f"Lot {lot} {reason_word(reason, p)} {px(fill['level'])}{seen_txt} · {fpts(pts)} pts", kind="exit", lot=lot,
                  reason=reason, level=_r2(fill["level"]), seen=_r2(fill["seen"]), pts=_r2(pts), qty=q)


def _close_open(sig: dict, reason: str, seen: float, now: float, broker, p: dict, level: Optional[float] = None) -> list[dict]:
    """Close every lot still open (A then B)."""
    ev = []
    if sig.get("a_exit_at") is None:
        ev.append(_close_lot(sig, "A", reason, seen, now, broker, p, level))
    if int(sig.get("qty_b") or 0) > 0 and sig.get("b_exit_at") is None:
        ev.append(_close_lot(sig, "B", reason, seen, now, broker, p, level))
    return ev


def _track_best(sig: dict, ltp: float) -> None:
    b = sig.get("runner_best")
    sig["runner_best"] = ltp if b is None else (min(b, ltp) if sig["side"] == "short" else max(b, ltp))


def finish_if_flat(sig: dict, now: float, p: dict) -> bool:
    """All lots closed: phase 'closed', closed_at, §6 accounting. True when it closed now."""
    if sig.get("phase") == "closed":
        return False
    if sig.get("a_exit_at") is None or (int(sig.get("qty_b") or 0) > 0 and sig.get("b_exit_at") is None):
        return False
    sig["phase"] = "closed"
    sig["closed_at"] = now
    sig.update(accounting(sig, p))
    _event(sig, now, f"closed · {fpts(sig['pts_total'])} pts · fees {fpts(-sig['fees'])} · net {fpts(sig['net'])} · {sig['r']:+.2f} R".replace("-", "−"),
           kind="closed")
    return True


def phase1_step(sig: dict, ltp: float, ind: Optional[dict], now: float, p: dict, broker=None) -> list[dict]:
    """§5 PHASE 1 (both lots, one stop) on one tick: SL hit → both close (stop / breakeven, at the SL level); TARGET hit →
    Lot A closes at the target, Lot B too with the trail off, else Lot B to phase 2; TIME_STOP_MIN since entry → both
    close at market; unrealised ≥ BE_TRIGGER_R → SL to entry. Mutates `sig`; returns the events."""
    broker = broker or brk.Paper()
    side, s = sig["side"], SGN[sig["side"]]
    _track_best(sig, ltp)
    ev: list[dict] = []
    if _stop_hit(side, ltp, sig["sl"]):
        ev += _close_open(sig, "breakeven" if sig.get("be_moved_at") else "stop", ltp, now, broker, p, level=sig["sl"])
    elif _target_hit(side, ltp, sig["target"]):
        ev.append(_close_lot(sig, "A", "target", ltp, now, broker, p, level=sig["target"]))
        if int(sig.get("qty_b") or 0) > 0:
            if not p["trail"]:
                ev.append(_close_lot(sig, "B", "target", ltp, now, broker, p, level=sig["target"]))
            else:
                ev.append(start_runner(sig, ltp, ind, now, p, broker))
    elif now - float(sig["entry_at"]) >= p["time_stop_min"] * 60:
        ev += _close_open(sig, "time", ltp, now, broker, p)
    elif not sig.get("be_moved_at") and (ltp - sig["entry_level"]) * s >= p["be_r"] * sig["dist"]:
        sig["sl"] = sig["entry_level"]
        sig["be_moved_at"] = now
        broker.move_stop(side, int(sig["qty_total"]), sig["sl"])
        ev.append(_event(sig, now, f"SL to breakeven {px(sig['sl'])} (+{p['be_r']:g} R seen at {px(ltp)})", kind="be", level=sig["sl"], seen=_r2(ltp)))
    finish_if_flat(sig, now, p)
    return ev


def start_runner(sig: dict, ltp: float, ind: Optional[dict], now: float, p: dict, broker=None) -> dict:
    """§5 PHASE 2 begins: floor = entry ∓ RUNNER_FLOOR_R × 1R (profit side), trail = price ± TRAIL_ATR_MULT × ATR14, the
    runner SL = the tighter of the two."""
    broker = broker or brk.Paper()
    side, s = sig["side"], SGN[sig["side"]]
    floor = sig["entry_level"] + s * p["floor_r"] * sig["dist"]
    atr = (ind or {}).get("atr14")
    trail = ltp - s * p["trail_atr"] * atr if atr is not None else None
    sig["phase"] = "phase2"
    sig["runner_floor"] = _r2(floor)
    sig["runner_sl"] = _r2(_tighter(side, floor, trail))
    broker.move_stop(side, int(sig["qty_b"]), sig["runner_sl"])
    return _event(sig, now, f"Lot B runs · floor {px(floor)} · trail {px(trail)} · runner SL {px(sig['runner_sl'])}", kind="runner",
                  level=sig["runner_sl"], floor=sig["runner_floor"], trail=_r2(trail))


def phase2_step(sig: dict, ltp: float, ind: Optional[dict], now: float, p: dict, broker=None) -> list[dict]:
    """§5 PHASE 2 (Lot B, the runner) on one tick: best since entry, trail = best ± TRAIL_ATR_MULT × ATR14 (the latest
    closed candle's), runner SL = the tighter of (runner SL, trail) — it only tightens. Lot B closes on the runner SL
    (trail stop, at the level), a NEW closed candle (after the one Lot A hit in) on the wrong side of EMA9 (market), or
    RUNNER_MAX_MIN from entry (market)."""
    broker = broker or brk.Paper()
    side, s = sig["side"], SGN[sig["side"]]
    ev: list[dict] = []
    _track_best(sig, ltp)
    atr = (ind or {}).get("atr14")
    if atr is not None:
        trail = sig["runner_best"] - s * p["trail_atr"] * atr
        new = _r2(_tighter(side, sig.get("runner_sl"), trail))
        if new != sig.get("runner_sl"):
            sig["runner_sl"] = new
            broker.move_stop(side, int(sig["qty_b"]), new)
            ev.append(_event(sig, now, f"runner SL {px(new)}", kind="trail", level=new))
    t_a = int(float(sig["a_exit_at"]) // 60 * 60) if sig.get("a_exit_at") is not None else None
    k = (ind or {}).get("candle")
    e9 = (ind or {}).get("ema9")
    if _stop_hit(side, ltp, sig.get("runner_sl")):
        ev.append(_close_lot(sig, "B", "trail", ltp, now, broker, p, level=sig["runner_sl"]))
    elif k and e9 is not None and t_a is not None and k["t"] > t_a and ((side == "short" and k["c"] > e9) or (side == "long" and k["c"] < e9)):
        ev.append(_close_lot(sig, "B", "ema9", ltp, now, broker, p))
    elif now - float(sig["entry_at"]) >= p["runner_max_min"] * 60:
        ev.append(_close_lot(sig, "B", "runner_max", ltp, now, broker, p))
    finish_if_flat(sig, now, p)
    return ev


def step(sig: dict, ltp: float, ind: Optional[dict], now: float, p: dict, broker=None) -> list[dict]:
    """One tick on an open signal: phase 1 or phase 2."""
    if sig.get("phase") == "phase1":
        return phase1_step(sig, ltp, ind, now, p, broker)
    if sig.get("phase") == "phase2":
        return phase2_step(sig, ltp, ind, now, p, broker)
    return []


# --- §6 accounting -----------------------------------------------------------------------------------------------------------

def fees_pts(entry_px: float, qty: int, fee_pct: float) -> float:
    """Taker fee per side per contract = notional (entry × 0.001 BTC) × fee %; two sides; in points (1 point = $0.001 per
    contract) = entry × fee % × 2 per contract."""
    usd = qty * entry_px * BTC_PER_CONTRACT * fee_pct / 100.0 * 2
    return usd / BTC_PER_CONTRACT


def accounting(sig: dict, p: dict) -> dict:
    """§6: points per lot (a_pts / b_pts, per contract, at the levels), pts_total = A × qty_a + B × qty_b (= A + B at
    2 lots), pts_fixed_only = A × qty (= 2 × A), runner_edge = (B − A) × qty_b (= B − A), is_loss = total < 0, fees (points,
    at the entry price), net = total − fees, r = total ÷ (qty × 1R)."""
    qa, qb = int(sig.get("qty_a") or 0), int(sig.get("qty_b") or 0)
    a = float(sig.get("a_pts") or 0)
    b = float(sig.get("b_pts") or 0) if qb else 0.0
    total = qa * a + qb * b
    fees = fees_pts(float(sig["entry_level"]), qa + qb, p["fee_pct"])
    dist = float(sig.get("dist") or 0)
    return {"pts_total": _r2(total), "pts_fixed_only": _r2((qa + qb) * a), "runner_edge": _r2(qb * (b - a)) if qb else 0.0,
            "fees": _r2(fees), "net": _r2(total - fees), "r": round(total / ((qa + qb) * dist), 3) if dist and (qa + qb) else 0.0,
            "is_loss": 1 if total < 0 else 0}


def pts_seen(sig: dict) -> Optional[float]:
    """The signal's points at the prices SEEN (entry and exits), per contract × lots; None until a lot closed."""
    if sig.get("entry_seen") is None or sig.get("a_exit_seen") is None:
        return None
    s = SGN[sig["side"]]
    out = int(sig.get("qty_a") or 0) * (sig["a_exit_seen"] - sig["entry_seen"]) * s
    if int(sig.get("qty_b") or 0) and sig.get("b_exit_seen") is not None:
        out += int(sig["qty_b"]) * (sig["b_exit_seen"] - sig["entry_seen"]) * s
    return _r2(out)


# --- the store ----------------------------------------------------------------------------------------------------------------

SIG_JSON = ("gate_json", "events_json")
SIG_COLS = ("session_id", "symbol", "mode", "side", "t_signal", "entry_seen", "entry_level", "entry_at", "qty_total", "qty_a", "qty_b",
            "dist", "sl", "target", "be_moved_at", "phase", "gate_json", "a_exit_at", "a_exit_seen", "a_exit_level", "a_reason", "a_pts",
            "b_exit_at", "b_exit_seen", "b_exit_level", "b_reason", "b_pts", "runner_sl", "runner_floor", "runner_best", "pts_total",
            "pts_fixed_only", "runner_edge", "fees", "net", "r", "is_loss", "closed_at", "events_json")


def _dec(r, cols=SIG_JSON) -> dict:
    d = dict(r)
    for k in cols:
        try:
            d[k] = json.loads(d[k]) if d.get(k) else ([] if k == "events_json" else None)
        except (TypeError, ValueError):
            d[k] = None
    return d


def _enc(v):
    return json.dumps(v) if isinstance(v, (dict, list)) else v


def insert_signal(sig: dict) -> int:
    cols = [k for k in SIG_COLS if k in sig]
    with get_db() as conn:
        cur = conn.execute(f"INSERT INTO crypto_scalp_signals ({', '.join(cols)}) VALUES ({', '.join('?' for _ in cols)})",
                           [_enc(sig[k]) for k in cols])
        sig["id"] = cur.lastrowid
    return sig["id"]


def save_signal(sig: dict) -> None:
    cols = [k for k in SIG_COLS if k in sig]
    with get_db() as conn:
        conn.execute(f"UPDATE crypto_scalp_signals SET {', '.join(f'{k} = ?' for k in cols)} WHERE id = ?",
                     [_enc(sig[k]) for k in cols] + [sig["id"]])


def signals(where: str = "1", args: tuple = (), order: str = "id DESC", limit: Optional[int] = None) -> list[dict]:
    with get_db() as conn:
        return [_dec(r) for r in conn.execute(f"SELECT * FROM crypto_scalp_signals WHERE {where} ORDER BY {order}"
                                              + (f" LIMIT {int(limit)}" if limit else ""), args)]


def load_signal(sid: int) -> Optional[dict]:
    r = signals("id = ?", (int(sid),))
    return r[0] if r else None


def open_signal(symbol: str) -> Optional[dict]:
    r = signals("symbol = ? AND phase != 'closed'", (symbol,), limit=1)
    return r[0] if r else None


def last_closed_at(symbol: str) -> Optional[float]:
    with get_db() as conn:
        r = conn.execute("SELECT MAX(closed_at) FROM crypto_scalp_signals WHERE symbol = ? AND closed_at IS NOT NULL", (symbol,)).fetchone()
    return r[0] if r else None


def sessions(where: str = "1", args: tuple = (), order: str = "started DESC, id DESC", limit: Optional[int] = None) -> list[dict]:
    with get_db() as conn:
        return [_dec(r, ("params_json",)) for r in conn.execute(f"SELECT * FROM crypto_scalp_sessions WHERE {where} ORDER BY {order}"
                                                                 + (f" LIMIT {int(limit)}" if limit else ""), args)]


def load_session(sid: int) -> Optional[dict]:
    r = sessions("id = ?", (int(sid),))
    return r[0] if r else None


def active_session(symbol: str) -> Optional[dict]:
    r = sessions("symbol = ? AND ended IS NULL", (symbol,), limit=1)
    return r[0] if r else None


def start_session(symbol: str, started: float, p: dict, mode: str = "paper") -> dict:
    with get_db() as conn:
        cur = conn.execute("INSERT INTO crypto_scalp_sessions (symbol, started, ends, mode, params_json) VALUES (?,?,?,?,?)",
                           (symbol, float(started), float(started) + p["session_min"] * 60, mode, json.dumps(p)))
        sid = cur.lastrowid
    return load_session(sid)


def totals(session_id: int) -> dict:
    """The session's counters from its signals: signals taken, losses, points at the levels / seen, fees, net."""
    rs = signals("session_id = ?", (int(session_id),), order="id")
    done = [r for r in rs if r.get("phase") == "closed"]
    lvl = sum(float(r.get("pts_total") or 0) for r in done)
    seen = sum(float(pts_seen(r) or 0) for r in done)
    fees = sum(float(r.get("fees") or 0) for r in done)
    return {"signals": len(rs), "losses": sum(int(r.get("is_loss") or 0) for r in done), "points_level": _r2(lvl),
            "points_seen": _r2(seen), "fees": _r2(fees), "net_level": _r2(lvl - fees)}


def save_totals(session_id: int) -> dict:
    t = totals(session_id)
    with get_db() as conn:
        conn.execute("UPDATE crypto_scalp_sessions SET signals = ?, losses = ?, points_level = ?, points_seen = ?, fees = ?, net_level = ? "
                     "WHERE id = ?", (t["signals"], t["losses"], t["points_level"], t["points_seen"], t["fees"], t["net_level"], int(session_id)))
    return t


def end_session(session_id: int, ended: float, reason: str) -> None:
    save_totals(session_id)
    with get_db() as conn:
        conn.execute("UPDATE crypto_scalp_sessions SET ended = ?, reason_end = ? WHERE id = ? AND ended IS NULL", (float(ended), reason, int(session_id)))


def store_ticks(symbol: str, ticks: list[tuple]) -> None:
    if not ticks:
        return
    with get_db() as conn:
        conn.executemany("INSERT INTO crypto_scalp_ticks (symbol, t, ltp) VALUES (?,?,?) ON CONFLICT(symbol, t) DO UPDATE SET ltp = excluded.ltp",
                         [(symbol, int(t), float(v)) for t, v in ticks])


def last_tick(symbol: str) -> Optional[dict]:
    with get_db() as conn:
        r = conn.execute("SELECT t, ltp FROM crypto_scalp_ticks WHERE symbol = ? ORDER BY t DESC LIMIT 1", (symbol,)).fetchone()
    return dict(r) if r else None


def session_number(s: dict) -> int:
    """The session's number of its IST day (1 = the first started that day)."""
    from datetime import datetime

    from backend.config import IST
    d = datetime.fromtimestamp(float(s["started"]), IST)
    day0 = d.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    with get_db() as conn:
        r = conn.execute("SELECT COUNT(*) FROM crypto_scalp_sessions WHERE symbol = ? AND started >= ? AND (started < ? OR (started = ? AND id <= ?))",
                         (s["symbol"], day0, float(s["started"]), float(s["started"]), int(s["id"]))).fetchone()
    return int(r[0] or 1)


# --- Telegram (kind "crypto"; crypto.scalp_telegram) -------------------------------------------------------------------------

def _hm(ts: float) -> str:
    from datetime import datetime

    from backend.config import IST
    from backend.timefmt import ampm
    return ampm(datetime.fromtimestamp(float(ts), IST))


def entry_line(sig: dict) -> str:
    """'₿ scalp #17 · SHORT · entry 59,842 · SL 59,912 · target 59,737 · 1R 70 · 2 lots (A 1 · B 1)'."""
    q = int(sig["qty_total"])
    return (f"₿ scalp #{sig['id']} · {sig['side'].upper()} · entry {px(sig['entry_level'])} · SL {px(sig['sl'])} · target {px(sig['target'])} · "
            f"1R {px(sig['dist'])} · {q} lot{'s' if q != 1 else ''} (A {sig['qty_a']} · B {sig['qty_b']})")


def exit_lines(sig: dict, evs: list[dict], p: dict) -> list[str]:
    """One line per lot exit (with the reason and points) and per breakeven move; the signal's total when it closed."""
    out = []
    for e in evs:
        if e.get("kind") == "exit":
            seen = f" (seen {px(e['seen'])})" if e.get("seen") is not None and e["seen"] != e["level"] else ""
            out.append(f"₿ scalp #{sig['id']} · Lot {e['lot']} {reason_word(e['reason'], p)} {px(e['level'])}{seen} · {fpts(e['pts'])} pts")
        elif e.get("kind") == "be":
            out.append(f"₿ scalp #{sig['id']} · SL to breakeven {px(e['level'])}")
        elif e.get("kind") == "closed":
            out.append(f"#{sig['id']} {e['text']}")
    return out


def compose_signal(sig: dict, p: dict) -> list[str]:
    """Level "signal": ONE message when a signal is fully closed, from its stored row: the entry (side, price, the first SL,
    target, lots), Lot A's exit, Lot B's exit (or "no Lot B" with the trail off / a single exit), the result."""
    sid, s = sig["id"], SGN[sig["side"]]
    q = int(sig["qty_total"])
    sl0 = float(sig["entry_level"]) - s * float(sig["dist"])           # the row's sl is the breakeven level once moved
    out = [f"₿ scalp #{sid} · {sig['side'].upper()} · entry {px(sig['entry_level'])} · SL {px(sl0)} · target {px(sig['target'])} · "
           f"{q} lot{'s' if q != 1 else ''} (A {sig['qty_a']} · B {sig['qty_b']})"]

    def lot(k: str) -> str:
        seen = sig.get(f"{k}_exit_seen")
        lvl = sig.get(f"{k}_exit_level")
        seen_txt = f" (seen {px(seen)})" if seen is not None and lvl is not None and round(seen, 2) != round(lvl, 2) else ""
        return f"Lot {k.upper()} {reason_word(sig.get(f'{k}_reason'), p)} {px(lvl)}{seen_txt} · {fpts(sig.get(f'{k}_pts'))} pts"

    out.append(lot("a"))
    if not int(sig.get("qty_b") or 0):
        out.append("no Lot B · 1 lot")
    elif sig.get("b_exit_at") == sig.get("a_exit_at") and sig.get("b_reason") == sig.get("a_reason"):
        out.append(f"no Lot B · {'trail off' if not p.get('trail', True) else 'single exit'}, both lots {fpts(sig.get('b_pts'))} pts")
    else:
        out.append(lot("b"))
    r = f"{float(sig.get('r') or 0):+.2f}".replace("-", "−")
    out.append(f"result {fpts(sig.get('pts_total'))} pts · fees {px(sig.get('fees') or 0)} · net {fpts(sig.get('net'))} pts · {r} R · "
               f"fixed-only {fpts(sig.get('pts_fixed_only'))} · runner edge {fpts(sig.get('runner_edge'))}")
    return out


def signal_brief(sig: dict, p: Optional[dict] = None) -> str:
    """Level "session": one line per signal, '#17 2:03 PM · SHORT · A target · B trail stop · net +12.5 pts'."""
    b = f"B {reason_word(sig.get('b_reason'), p)}" if int(sig.get("qty_b") or 0) else "no Lot B"
    if sig.get("phase") != "closed":
        return f"#{sig['id']} {_hm(sig['entry_at'])} · {sig['side'].upper()} · open"
    return f"#{sig['id']} {_hm(sig['entry_at'])} · {sig['side'].upper()} · A {reason_word(sig.get('a_reason'), p)} · {b} · net {fpts(sig.get('net'))} pts"


def session_line(s: dict, rows: Optional[list[dict]] = None, p: Optional[dict] = None) -> str:
    """'₿ scalp session 3 ended · 2:00 PM–3:00 PM · 4 signals · 1 loss · +142 pts · fees 240 · net −98 pts'; with `rows`
    (level "session": the session's signals) one more line per signal."""
    n, lo = int(s.get("signals") or 0), int(s.get("losses") or 0)
    head = (f"₿ scalp session {session_number(s)} ended · {_hm(s['started'])}–{_hm(s.get('ended') or s['ends'])} · {n} signal{'s' if n != 1 else ''} · "
            f"{lo} loss{'es' if lo != 1 else ''} · {fpts(s.get('points_level'))} pts · fees {px(s.get('fees') or 0)} · net {fpts(s.get('net_level'))} pts")
    return "\n".join([head] + [signal_brief(r, p) for r in rows or []])


def telegram(config, key: str, lines: list[str], level_needed="always") -> bool:
    """One message (kind "crypto") when crypto.scalp_telegram is on (the master switch) and Telegram is set up; dedupe by
    key. `level_needed`: "always" (switched on / off, max losses, feed errors, the session end), or the level(s) of
    crypto.scalp_alerts the message belongs to ("all": entries, exits, breakeven; "signal": the per-signal message)."""
    if not lines or not getattr(config.crypto, "scalp_telegram", True):
        return False
    if level_needed != "always":
        need = (level_needed,) if isinstance(level_needed, str) else tuple(level_needed)
        if getattr(config.crypto, "scalp_alerts", "all") not in need:
            return False
    from backend.crypto import signals as sg
    try:
        n = sg.notifier(config)
        if not getattr(n, "ready", False):
            return False
        return bool(n.send(key, sg.KIND, "\n".join(escape(x) for x in lines)))
    except Exception:
        logger.exception("₿ scalp Telegram failed")
        return False


# --- the engine (stateful: the session roll, the open signal, the decisions) -------------------------------------------------

class Engine:
    """Ties the pure steps to the store, the broker and Telegram. `step(now, ltp, candles)` = one pass: the session roll,
    the open signal's exits on the tick, an entry on a newly closed candle. Thread-safe (the owner's "close now" comes
    from a request thread). The open signal and the session live in the DB, so a restart resumes them."""

    def __init__(self, get_config: Callable[[], object], broker=None):
        self.get_config = get_config
        self.broker = broker or brk.Paper()
        self.lock = threading.RLock()
        self.ltp: Optional[float] = None
        self.ltp_at: Optional[float] = None
        self.ind: Optional[dict] = None
        self.last_decided_t = 0
        self.last_why: Optional[str] = None
        self.pre: deque = deque()

    @property
    def config(self):
        return self.get_config()

    def busy(self) -> bool:
        """A session or a signal still open (the loop keeps running after the switch went off)."""
        sym = self.config.crypto.symbol
        return active_session(sym) is not None or open_signal(sym) is not None

    def _price(self, now: float) -> Optional[float]:
        if self.ltp is not None:
            return self.ltp
        k = (self.ind or {}).get("candle")
        return k["c"] if k else None

    def step(self, now: Optional[float] = None, ltp: Optional[float] = None, candles: Optional[list[dict]] = None) -> dict:
        """One pass. `candles` = the CLOSED 1m candles (oldest first). {events, entry, session_ended, why}."""
        now = _now() if now is None else float(now)
        with self.lock:
            c = self.config.crypto
            p = params(c)
            sym = c.symbol
            out: dict = {"events": [], "entry": None, "session_started": None, "session_ended": None, "why": None}
            if ltp is not None:
                self.ltp, self.ltp_at = float(ltp), now
                self.pre.append((int(now), float(ltp)))
                while self.pre and self.pre[0][0] < now - PRE_TICKS_S:
                    self.pre.popleft()
            new_candle = False
            if candles:
                cs = [b for b in candles if b["t"] + 60 <= now]
                if cs and cs[-1]["t"] > self.last_decided_t:
                    self.ind = indicators(cs)
                    self.last_decided_t = cs[-1]["t"]
                    new_candle = True
            sig = open_signal(sym)
            if sig is not None and ltp is not None:                         # §5 the exits on this tick
                store_ticks(sym, [(int(now), ltp)])
                out["events"] += self._manage(sig, float(ltp), now, p)
                sig = open_signal(sym)
            out.update(self._roll(now, p, sig))                             # sessions: end at time, next back to back, start, switched off
            if new_candle:
                out["entry"], out["why"] = self._try_entry(now, p)
                self.last_why = out["why"]
            return out

    def _manage(self, sig: dict, ltp: float, now: float, p: dict) -> list[dict]:
        evs = step(sig, ltp, self.ind, now, p, self.broker)
        if evs:
            save_signal(sig)
            save_totals(sig["session_id"])
            key_t = int(now)
            telegram(self.config, f"scalp|{sig['id']}|{key_t}|{len(sig.get('events_json') or [])}", exit_lines(sig, evs, p), "all")
            self._closed(sig, p)
        return evs

    def _closed(self, sig: dict, p: dict, max_losses: bool = True) -> None:
        """A signal fully closed: the per-signal message (level "signal", from the stored row) and, once per session,
        "max losing signals reached" (every level)."""
        if sig.get("phase") != "closed":
            return
        row = load_signal(sig["id"]) or sig
        telegram(self.config, f"scalp|{sig['id']}|signal", compose_signal(row, p), "signal")
        if max_losses and row.get("is_loss") and totals(sig["session_id"])["losses"] >= p["max_losses"]:
            telegram(self.config, f"scalp|maxloss|{sig['session_id']}",
                     [f"₿ scalp · {p['max_losses']} losing signals · no new entries until the next session"])

    def close_all(self, reason: str, now: float, p: dict, seen: Optional[float] = None) -> list[dict]:
        """Close the open signal's lots at market (session end, the owner)."""
        sym = self.config.crypto.symbol
        sig = open_signal(sym)
        if sig is None:
            return []
        px_ = seen if seen is not None else self._price(now)
        if px_ is None:
            px_ = sig["entry_level"]
        evs = _close_open(sig, reason, float(px_), now, self.broker, p)
        finish_if_flat(sig, now, p)
        save_signal(sig)
        save_totals(sig["session_id"])
        telegram(self.config, f"scalp|{sig['id']}|{reason}|{int(now)}", exit_lines(sig, evs + [e for e in sig["events_json"][-1:] if e.get("kind") == "closed"], p), "all")
        self._closed(sig, p, max_losses=reason != "session_end")
        return evs

    def _roll(self, now: float, p: dict, sig: Optional[dict]) -> dict:
        c = self.config.crypto
        sym, on = c.symbol, bool(c.scalper)
        out = {"session_started": None, "session_ended": None}
        s = active_session(sym)
        if s is not None and now >= float(s["ends"]):
            if sig is not None:
                self.close_all("session_end", now, p)
                sig = None
            self._end(s, now, "time")
            out["session_ended"] = s["id"]
            prev_end = float(s["ends"])
            s = None
            if on:
                start = prev_end if now - prev_end < p["session_min"] * 60 else now
                s = start_session(sym, start, p, self.broker.mode)
                out["session_started"] = s["id"]
        if s is None and on:
            s = start_session(sym, now, p, self.broker.mode)
            out["session_started"] = s["id"]
            telegram(self.config, f"scalp|on|{s['id']}",
                     [f"₿ scalp switched on · session {session_number(s)} starts · {_hm(s['started'])}–{_hm(s['ends'])}"])
        if s is not None and not on:
            self._off(s, sig)
            if sig is None:
                self._end(s, now, "switched off")
                out["session_ended"] = s["id"]
        return out

    def _off(self, s: dict, sig: Optional[dict]) -> None:
        """Switched off (every level, once per session): the session that ends now, or when the open signal closes."""
        when = f"ends when #{sig['id']} closes" if sig is not None else "ends now"
        telegram(self.config, f"scalp|off|{s['id']}", [f"₿ scalp switched off · session {session_number(s)} ({_hm(s['started'])}–{_hm(s['ends'])}) {when}"])

    def _end(self, s: dict, now: float, reason: str) -> None:
        ended = min(now, float(s["ends"])) if reason == "time" else now
        end_session(s["id"], ended, reason)
        rows = signals("session_id = ?", (int(s["id"]),), order="id") if getattr(self.config.crypto, "scalp_alerts", "all") == "session" else None
        telegram(self.config, f"scalp|session|{s['id']}", [session_line(load_session(s["id"]), rows, params(self.config.crypto))])

    def _try_entry(self, now: float, p: dict) -> tuple[Optional[dict], Optional[str]]:
        c = self.config.crypto
        sym = c.symbol
        if not c.scalper:
            return None, "the scalper is off"
        s = active_session(sym)
        ctx = None
        if s is not None:
            t = totals(s["id"])
            ctx = {"ends": s["ends"], "signals": t["signals"], "losses": t["losses"], "open": open_signal(sym) is not None,
                   "last_closed_at": last_closed_at(sym)}
        why = gate(ctx, now, p)
        if why:
            return None, why
        ind = self.ind
        if not ind:
            return None, "not enough candles"
        if ind["t"] + 60 < now - 120:
            return None, "candles stale"
        e = entry(ind, ind["candle"], p)
        if not e:
            return None, "no setup"
        if self.ltp is None or self.ltp_at is None or now - self.ltp_at > TICK_STALE_S:
            return None, "no fresh ticker price"
        side, ltp = e["side"], float(self.ltp)
        rk = risk(ltp, ind, side, p)
        fw = filter_why(side, ind, rk, p)
        if fw:
            return None, fw
        fill = self.broker.open(side, p["qty"], ltp)
        rk = risk(fill["level"], ind, side, p)
        qa, qb = lots(p["qty"])
        k = ind["candle"]
        gj = {x: _r2(ind[x]) for x in ("ema9", "ema21", "vwap", "rsi7", "atr14", "hi5", "lo5", "swing_hi3", "swing_lo3")}
        gj.update({"trigger": e["trigger"], "o": k["o"], "h": k["h"], "l": k["l"], "c": k["c"], "t": k["t"], "dist_raw": rk["raw"]})
        sig = {"session_id": s["id"], "symbol": sym, "mode": self.broker.mode, "side": side, "t_signal": int(k["t"]),
               "entry_seen": _r2(fill["seen"]), "entry_level": _r2(fill["level"]), "entry_at": now, "qty_total": qa + qb, "qty_a": qa,
               "qty_b": qb, "dist": rk["dist"], "sl": rk["sl"], "target": rk["target"], "phase": "phase1", "gate_json": gj,
               "runner_best": _r2(fill["level"]), "events_json": []}
        _event(sig, now, f"entry {side.upper()} {px(fill['level'])} · trigger {e['trigger']} · SL {px(rk['sl'])} · target {px(rk['target'])} · 1R {px(rk['dist'])}",
               kind="entry", level=_r2(fill["level"]), seen=_r2(fill["seen"]))
        insert_signal(sig)
        save_totals(s["id"])
        store_ticks(sym, list(self.pre))
        telegram(self.config, f"scalp|{sig['id']}|entry", [entry_line(sig)], "all")
        return sig, None

    def flat(self, now: Optional[float] = None, seen: Optional[float] = None) -> dict:
        """The owner's "close now": every open lot at the price seen (reason 'owner'). {ok, id, why}."""
        now = _now() if now is None else float(now)
        with self.lock:
            p = params(self.config.crypto)
            sym = self.config.crypto.symbol
            sig = open_signal(sym)
            if sig is None:
                return {"ok": False, "why": "no open signal"}
            price = seen if seen is not None else (self.ltp if self.ltp_at and now - self.ltp_at <= 30 else None)
            if price is None:
                t = last_tick(sym)
                price = t["ltp"] if t else None
            if price is None:
                return {"ok": False, "why": "no price seen yet"}
            self.close_all("owner", now, p, seen=float(price))
            s = active_session(sym)
            if s is not None and not self.config.crypto.scalper:
                self._off(s, None)
                self._end(s, now, "switched off")
            return {"ok": True, "id": sig["id"]}


# --- the service thread -------------------------------------------------------------------------------------------------------

def parse_ltp(body) -> float:
    """Delta's ticker reply -> the last traded price (result.close; else mark_price). Raises ValueError."""
    res = body.get("result") if isinstance(body, dict) else None
    if not isinstance(res, dict):
        raise ValueError(f"unexpected ticker reply: {str(body)[:120]}")
    for k in ("close", "last_price", "mark_price"):
        try:
            v = res.get(k)
            if v not in (None, ""):
                return float(v)
        except (TypeError, ValueError):
            continue
    raise ValueError("ticker reply without a price")


class ScalperService:
    """The scalper's own daemon thread (started with the app next to feed.CryptoService; never blocks the sweep loop).
    Idle while crypto.scalper is off and nothing is open; else every second: the 1m candles when due, one ticker GET,
    Engine.step. Never raises out of its loop."""

    def __init__(self, state, client: Optional[feed.DeltaClient] = None, clock: Callable[[], float] = _time.time):
        self.state = state
        self.client = client or feed.DeltaClient()
        self.clock = clock
        self.engine = Engine(lambda: self.state.config)
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.running = False
        self.backfilled = False
        self.candles_at = 0.0
        self.ticker_at: Optional[float] = None
        self.errors = 0
        self.last_error: Optional[str] = None
        self.active_since: Optional[float] = None      # the first tick since the loop went active (the feed's age before any fetch)

    @property
    def config(self):
        return self.state.config

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="crypto-scalper", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def poke(self) -> None:
        self._wake.set()

    def alive(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                active = bool(self.config.crypto.scalper) or self.engine.busy()
            except Exception:
                active = False
            if not active:
                self.running = False
                self.backfilled = False
                self.active_since = None
                self._wake.wait(30)
                self._wake.clear()
                continue
            self.running = True
            try:
                self.tick()
            except Exception as exc:
                self.errors += 1
                self.last_error = f"{type(exc).__name__}: {str(exc)[:160]}"
                logger.exception("₿ scalper tick failed")
            self._wake.wait(1.0)
            self._wake.clear()

    def fetch_candles(self, now: float) -> int:
        """The last BACKFILL_N 1m candles once, then the last 3 (upserted into crypto_candles tf '1m')."""
        sym = self.config.crypto.symbol
        n = 3 if self.backfilled else BACKFILL_N
        got = feed.upsert(sym, TF, self.client.candles(sym, TF, int(now) - n * 60, int(now)))
        self.backfilled = True
        self.candles_at = now
        return got

    def poll_ltp(self, now: float) -> Optional[float]:
        try:
            body = self.client.get(TICKER_URL.format(symbol=self.config.crypto.symbol), {}, timeout=TICKER_TIMEOUT_S)
            v = parse_ltp(body)
            self.ticker_at = now
            return v
        except Exception as exc:
            self.last_error = f"ticker: {type(exc).__name__}: {str(exc)[:120]}"
            return None

    def feed_alerts(self, now: float) -> None:
        """Candles or the ticker stale > FEED_STALE_S: one Telegram line (every level), once per outage (the key holds the
        last good fetch)."""
        for what, at in (("candles", self.candles_at), ("ticker", self.ticker_at)):
            good = max(float(at or 0), float(self.active_since or now))
            if now - good > FEED_STALE_S:
                err = f" · {self.last_error}" if self.last_error else ""
                telegram(self.config, f"scalp|feed|{what}|{int(good)}", [f"₿ scalp · feed error · {what} stale {int(now - good)} s{err}"])

    def tick(self, now: Optional[float] = None) -> dict:
        now = self.clock() if now is None else now
        if self.active_since is None:
            self.active_since = now
        sym = self.config.crypto.symbol
        if not self.backfilled or now - self.candles_at >= CANDLE_EVERY_S:
            try:
                self.fetch_candles(now)
            except Exception as exc:
                self.errors += 1
                self.last_error = f"candles: {type(exc).__name__}: {str(exc)[:120]}"
        ltp = self.poll_ltp(now)
        self.feed_alerts(now)
        cs = [b for b in feed.closed(feed.load(sym, TF, limit=WINDOW + 2), TF, now) if b["t"] + 60 + CLOSE_GRACE_S <= self.candles_at]
        return self.engine.step(now, ltp=ltp, candles=cs[-WINDOW:])
