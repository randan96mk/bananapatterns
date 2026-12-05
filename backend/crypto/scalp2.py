"""₿ Scalper v2 on BTCUSD perpetual (Delta Exchange India): two PAPER accounts on the same live feed, each with its own
timeframe, settings, book, limits and logs. PAPER only: no key is read and nothing reaches Delta's private API.

TODAY'S RULES (v1, backend/crypto/scalper.py; logged at startup by log_rules()) — shorts mirror longs in every rule:
  indicators  on CLOSED candles: EMA9, EMA21 (SMA seed), RSI7 and ATR14 (Wilder), VWAP, HI5 / LO5 (the 5 candles before
              the latest), SWING_HI3 / SWING_LO3 (the last 3)
  gates       SHORT: EMA9 < EMA21 · close < VWAP · 25 ≤ RSI7 ≤ 55   LONG: EMA9 > EMA21 · close > VWAP · 45 ≤ RSI7 ≤ 75
  trigger A   EMA9 rejection (short: H ≥ EMA9 − 0.15·ATR14, C < EMA9, C < O) / EMA9 bounce (long: L ≤ EMA9 + 0.15·ATR14,
              C > EMA9, C > O); checked first
  trigger B   5-bar breakdown (short: C < LO5) / 5-bar breakout (long: C > HI5)
  stop / 1R   v1: 1R = min(SWING_HI3 + 5 − entry, ATR14) clamped 30 … 150 points (long: entry − (SWING_LO3 − 5)); SL = entry ± 1R

WHAT V2 CHANGES (the owner's specification; scalp2_config.py holds every default):
  1. one timeframe per account drives everything: its candles are built from the stored 1m candles (UTC-aligned), signals
     only on CLOSED candles of the timeframe, every lookback and every *_bars limit in its candles
  2. realistic paper costs (scalp2_costs.py): maker / taker fees + GST, slippage on market / stop fills, Delta funding
  3. sizing (fixed qty or risk), tick rounding, leverage cap, one position per account, daily (UTC) trade / loss limits,
     the margin / liquidation check
  4. the cost check: a 1R % below min_r_pct is skipped (never widened)
  5. entry = a LIMIT at the signal candle's close, valid limit_valid_bars, never chased (paper: filled when a later
     trade crosses it)
  6. breakeven at +breakeven_trigger_r (on ticks) to entry ± breakeven_offset_pct, once, only in favour
  7. single_with_runner: partial_pct at target_r (resting limit), the rest trails runner_trail_atr × ATR14 from the best
     close (after the partial), everything out at max_hold bars; cooldown bars after any exit; two_lots = v1's phases
  8. data safety: a candle with a missing 1m candle never signals (skip data_gap); exchange time when the ticker has it
  9. gate diagnostics: a candle that met the trend gate or a trigger but was rejected logs the gate (skip gate:<name>)

Pieces: Book (one account's state machine over a Store: on_tick / on_candle / flat; the same code runs live on DbStore and
in the replay on MemStore), Scalp2Service (one daemon thread, one ticker poll a second, both accounts stepped)."""

import json
import threading
import time as _time
from datetime import datetime, timezone
from html import escape
from typing import Callable, Optional

from backend.crypto import feed
from backend.crypto import scalp2_candles as cdl
from backend.crypto import scalp2_config as cfgm
from backend.crypto import scalp2_costs as cost
from backend.crypto import scalp_broker as brk
from backend.crypto import scalper as sc
from backend.database.models import get_db
from backend.logging_config.logger import setup_logger

logger = setup_logger("crypto")

SGN = {"long": 1, "short": -1}
TICKER_URL = sc.TICKER_URL
CANDLE_EVERY_S = 5.0
CLOSE_GRACE_S = 2
RECONNECT_S = 60                 # no good candle fetch for this long: a reconnect (re-page the history before trading)
FEED_STALE_S = 90
BACKFILL_MAX_DAYS = 60
TRIGGER_WORD = {("A", "short"): "A · EMA9 rejection", ("A", "long"): "A · EMA9 bounce",
                ("B", "short"): "B · 5-bar breakdown", ("B", "long"): "B · 5-bar breakout"}
EXIT_WORD = {"stop": "stop", "breakeven": "breakeven", "partial": "partial", "runner_trail": "runner trail", "max_hold": "max hold",
             "owner": "owner", "reverse": "reversed", "ema9": "EMA9 break", "cancelled": "cancelled"}
V1_REASON = {"stop": "stop", "breakeven": "breakeven", "target": "partial", "trail": "runner_trail", "time": "max_hold",
             "runner_max": "max_hold", "ema9": "ema9", "owner": "owner", "session_end": "owner"}
V1_LEVEL = {"stop": "stop", "breakeven": "stop", "trail": "stop", "target": "limit"}
JSON_COLS = ("gate_json", "events_json", "state_json")
TRADE_COLS = ("account", "symbol", "mode", "timeframe", "config_hash", "side", "trigger", "signal_t", "order_at", "entry_limit",
              "entry_fill", "entry_at", "qty", "qty_partial", "contract_value", "r_pts", "r_pct", "sl_initial", "sl", "be_at",
              "partial_target", "partial_at", "partial_fill", "runner_sl", "runner_best_close", "exit_at", "exit_fill", "exit_reason",
              "r_before", "fees_maker", "fees_taker", "gst", "slippage_cost", "funding", "cost_r", "r_after", "net_usd", "net_inr",
              "bars_held", "state", "gate_json", "events_json", "state_json")
SKIP_COLS = ("account", "t", "timeframe", "config_hash", "side", "trigger", "reason", "r_pct", "min_r_pct", "cost_r", "gate_json")
OPEN_STATES = ("order", "open", "partial")


def _now() -> float:
    return _time.time()


def _r(v: Optional[float], nd: int = 2) -> Optional[float]:
    return None if v is None else round(float(v), nd) + 0.0


def utc_day0(t: float) -> int:
    return int(t) - int(t) % 86400


def rules_text() -> list[str]:
    return [f"₿ scalp2 rules: SHORT EMA9 < EMA21 · C < VWAP · RSI7 {sc.RSI_SHORT[0]:g}–{sc.RSI_SHORT[1]:g} · trigger A EMA9 rejection "
            f"(H ≥ EMA9 − {sc.TOUCH_ATR:g}·ATR14, C < EMA9, C < O) else B 5-bar breakdown (C < LO5)",
            f"₿ scalp2 rules: LONG EMA9 > EMA21 · C > VWAP · RSI7 {sc.RSI_LONG[0]:g}–{sc.RSI_LONG[1]:g} · trigger A EMA9 bounce "
            f"(L ≤ EMA9 + {sc.TOUCH_ATR:g}·ATR14, C > EMA9, C > O) else B 5-bar breakout (C > HI5)",
            "₿ scalp2 rules: ATR14 / RSI7 Wilder · HI5 / LO5 = the 5 candles before the latest · SWING3 = the last 3 · "
            "initial stop: atr = stop_atr_mult × ATR14, today = min(SWING3 ± buffer − entry, ATR14) clamped · 1R = |entry − stop|"]


def log_rules(accounts=cfgm.ACCOUNTS) -> None:
    for line in rules_text():
        logger.info(line)
    for a in accounts:
        p = cfgm.effective(a)
        logger.info("₿ scalp2 account %s (%s, %s): timeframe %s · config #%s · %s", a, "on" if cfgm.enabled(a) else "off", "paper",
                    p["timeframe"], cfgm.config_hash(p), json.dumps(p, sort_keys=True))


# --- the pure pieces --------------------------------------------------------------------------------------------------------------

def gates(ind: dict) -> dict:
    """Each side's gates on the latest candle: {side: {trend, vwap, rsi, trigger ('A' | 'B' | None)}}."""
    k = ind["candle"]
    o, h, lo, c = k["o"], k["h"], k["l"], k["c"]
    e9, e21, vw, rsi, atr = ind["ema9"], ind["ema21"], ind["vwap"], ind["rsi7"], ind["atr14"]
    ta_s = h >= e9 - sc.TOUCH_ATR * atr and c < e9 and c < o
    ta_l = lo <= e9 + sc.TOUCH_ATR * atr and c > e9 and c > o
    return {"short": {"trend": e9 < e21, "vwap": c < vw, "rsi": sc.RSI_SHORT[0] <= rsi <= sc.RSI_SHORT[1],
                      "trigger": "A" if ta_s else ("B" if c < ind["lo5"] else None)},
            "long": {"trend": e9 > e21, "vwap": c > vw, "rsi": sc.RSI_LONG[0] <= rsi <= sc.RSI_LONG[1],
                     "trigger": "A" if ta_l else ("B" if c > ind["hi5"] else None)}}


def gate_rejects(ind: dict) -> list[dict]:
    """§9: for each side that met the trend gate or a trigger but not every gate: {side, trigger, gate (the first failing:
    trend · vwap · rsi · trigger), text}."""
    out = []
    for side, g in gates(ind).items():
        if not (g["trend"] or g["trigger"]):
            continue
        for name in ("trend", "vwap", "rsi", "trigger"):
            if not g[name]:
                rng = sc.RSI_SHORT if side == "short" else sc.RSI_LONG
                text = {"trend": f"EMA9 {'≥' if side == 'short' else '≤'} EMA21", "vwap": f"close {'≥' if side == 'short' else '≤'} VWAP",
                        "rsi": f"RSI7 {ind['rsi7']:.0f} ({side} needs {rng[0]:g}–{rng[1]:g})", "trigger": "no trigger A / B"}[name]
                out.append({"side": side, "trigger": g["trigger"], "gate": name, "text": text})
                break
    return out


def ind_json(ind: dict) -> dict:
    out = {k: _r(ind.get(k)) for k in ("ema9", "ema21", "vwap", "rsi7", "atr14", "hi5", "lo5", "swing_hi3", "swing_lo3")}
    out.update({k: ind["candle"][k] for k in ("t", "o", "h", "l", "c")})
    return out


def stop_distance(entry: float, ind: dict, side: str, p: dict) -> float:
    """The initial 1R distance (before the tick rounding): atr = stop_atr_mult × ATR14; today = min(swing3 ± buffer − entry,
    ATR14) clamped (buffer / clamps in points when set, else ATR multiples)."""
    atr = float(ind["atr14"])
    if p["stop_mode"] == "atr":
        return p["stop_atr_mult"] * atr
    buf = p["stop_buffer_pts"] if p["stop_buffer_pts"] is not None else p["stop_buffer_atr"] * atr
    if side == "short":
        raw = min(ind["swing_hi3"] + buf - entry, atr)
    else:
        raw = min(entry - (ind["swing_lo3"] - buf), atr)
    lo = p["stop_min_pts"] if p["stop_min_pts"] is not None else p["stop_clamp_min_atr"] * atr
    hi = p["stop_max_pts"] if p["stop_max_pts"] is not None else p["stop_clamp_max_atr"] * atr
    return min(max(raw, lo), hi)


def levels(entry: float, ind: dict, side: str, p: dict, tick: float) -> dict:
    """{r_pts, r_pct, sl, target} with the stop / target rounded away from the entry."""
    s = SGN[side]
    d = stop_distance(entry, ind, side, p)
    sl = cost.away(entry - s * d, side, tick, "stop")
    r = abs(entry - sl)
    tgt = cost.away(entry + s * p["target_r"] * r, side, tick, "target")
    return {"r_pts": _r(r, 6), "r_pct": round(100 * r / entry, 6) if entry else None, "sl": sl, "target": tgt}


def size(entry: float, r_pts: float, p: dict, cv: float) -> dict:
    """{qty (contracts), capped (by max_leverage × equity)}."""
    if p["sizing_mode"] == "risk":
        q = int((p["risk_per_trade_inr"] / p["usd_inr"]) / r_pts / cv) if r_pts > 0 else 0
    else:
        q = int(p["qty"])
    cap_usd = p["max_leverage"] * p["equity_inr"] / p["usd_inr"]
    cap_q = int(cap_usd / (entry * cv)) if entry > 0 else 0
    return {"qty": max(0, min(q, cap_q)), "capped": q > cap_q}


def margin_ok(entry: float, sl: float, r_pts: float, side: str, qty: int, cv: float, p: dict) -> tuple[bool, float]:
    """The liquidation price must sit ≥ 1R beyond the stop. (ok, liquidation)."""
    liq = cost.liquidation(entry, side, qty * cv, p)
    beyond = (sl - liq) * SGN[side]
    return beyond >= r_pts, liq


def v1_params(p: dict) -> dict:
    """two_lots: v1's phase parameters from the v2 settings (minutes = bars × the timeframe)."""
    m = cfgm.TF_SECONDS[p["timeframe"]] / 60.0
    return {**sc.DEFAULTS, "trail": True, "rr": p["target_r"], "be_r": p["breakeven_trigger_r"], "time_stop_min": p["two_lots_time_stop_bars"] * m,
            "floor_r": p["two_lots_floor_r"], "trail_atr": p["two_lots_trail_atr"], "runner_max_min": p["two_lots_runner_max_bars"] * m,
            "fee_pct": p["fee_taker_pct"]}


def accounting(t: dict) -> dict:
    """The trade's results from its fills (state_json.exits): r_before at the order / stop prices, the costs (fees by
    maker / taker, GST, slippage = fills vs order prices, funding), cost_r, r_after, net USD / ₹."""
    st = t["state_json"]
    p = st["cfg"]
    s = SGN[t["side"]]
    cv = float(t["contract_value"])
    q_all = int(t["qty"] or 0) * cv
    lvl_in = float(st.get("entry_level") if st.get("entry_level") is not None else t["entry_fill"])
    fill_in = float(t["entry_fill"])
    gross = slip = fm = ft = 0.0
    fm_in, g_in = cost.fee(fill_in * q_all, st.get("entry_maker", True), p)
    if st.get("entry_maker", True):
        fm += fm_in
    else:
        ft += fm_in
    slip += (fill_in - lvl_in) * s * q_all
    for x in st.get("exits") or []:
        qb = int(x["qty"]) * cv
        gross += (x["level"] - lvl_in) * s * qb
        slip += (x["level"] - x["fill"]) * s * qb
        f, _ = cost.fee(x["fill"] * qb, x["maker"], p)
        if x["maker"]:
            fm += f
        else:
            ft += f
    gst = (fm + ft) * p["gst_on_fees_pct"] / 100.0
    fund = float(st.get("funding_usd") or 0)
    r_usd = float(t["r_pts"]) * q_all
    costs = fm + ft + gst + slip + fund
    r_before = gross / r_usd if r_usd else 0.0
    cost_r = costs / r_usd if r_usd else 0.0
    net = gross - costs
    return {"r_before": round(r_before, 4), "fees_maker": _r(fm, 4), "fees_taker": _r(ft, 4), "gst": _r(gst, 4),
            "slippage_cost": _r(slip, 4), "funding": _r(fund, 4), "cost_r": round(cost_r, 4), "r_after": round(r_before - cost_r, 4),
            "net_usd": _r(net, 4), "net_inr": _r(net * p["usd_inr"], 2)}


# --- the stores ----------------------------------------------------------------------------------------------------------------------

def _dec(r) -> dict:
    d = dict(r)
    for k in JSON_COLS:
        if k in d:
            try:
                d[k] = json.loads(d[k]) if d.get(k) else ([] if k == "events_json" else ({} if k == "state_json" else None))
            except (TypeError, ValueError):
                d[k] = None
    return d


def _enc(v):
    return json.dumps(v, default=str) if isinstance(v, (dict, list)) else v


def trades(where: str = "1", args: tuple = (), order: str = "id DESC", limit: Optional[int] = None) -> list[dict]:
    with get_db() as conn:
        return [_dec(r) for r in conn.execute(f"SELECT * FROM crypto_scalp_trades WHERE {where} ORDER BY {order}"
                                              + (f" LIMIT {int(limit)}" if limit else ""), args)]


def skips(where: str = "1", args: tuple = (), order: str = "id DESC", limit: Optional[int] = None) -> list[dict]:
    with get_db() as conn:
        return [_dec(r) for r in conn.execute(f"SELECT * FROM crypto_scalp_skips WHERE {where} ORDER BY {order}"
                                              + (f" LIMIT {int(limit)}" if limit else ""), args)]


def load_trade(tid: int) -> Optional[dict]:
    r = trades("id = ?", (int(tid),))
    return r[0] if r else None


class DbStore:
    """One account's book in crypto_scalp_trades / crypto_scalp_skips."""

    def __init__(self, account: str):
        self.account = account

    def open_trade(self) -> Optional[dict]:
        r = trades("account = ? AND state IN ('order', 'open', 'partial')", (self.account,), limit=1)
        return r[0] if r else None

    def day_trades(self, day0: int) -> list[dict]:
        return trades("account = ? AND state != 'cancelled' AND order_at >= ? AND entry_at IS NOT NULL", (self.account, day0), order="id")

    def day_closed(self, day0: int) -> list[dict]:
        return trades("account = ? AND state = 'closed' AND exit_at >= ?", (self.account, day0), order="id")

    def last_exit_at(self) -> Optional[float]:
        with get_db() as conn:
            r = conn.execute("SELECT MAX(exit_at) FROM crypto_scalp_trades WHERE account = ? AND state = 'closed'", (self.account,)).fetchone()
        return r[0] if r else None

    def save(self, t: dict) -> dict:
        cols = [k for k in TRADE_COLS if k in t]
        with get_db() as conn:
            if t.get("id"):
                conn.execute(f"UPDATE crypto_scalp_trades SET {', '.join(f'{k} = ?' for k in cols)} WHERE id = ?",
                             [_enc(t[k]) for k in cols] + [t["id"]])
            else:
                cur = conn.execute(f"INSERT INTO crypto_scalp_trades ({', '.join(cols)}) VALUES ({', '.join('?' for _ in cols)})",
                                   [_enc(t[k]) for k in cols])
                t["id"] = cur.lastrowid
        return t

    def skip(self, row: dict) -> None:
        cols = [k for k in SKIP_COLS if k in row]
        with get_db() as conn:
            conn.execute(f"INSERT INTO crypto_scalp_skips ({', '.join(cols)}) VALUES ({', '.join('?' for _ in cols)})", [_enc(row[k]) for k in cols])


class MemStore:
    """The same book in memory (the replay)."""

    def __init__(self, account: str = "replay"):
        self.account = account
        self.rows: list[dict] = []
        self.skips: list[dict] = []

    def open_trade(self) -> Optional[dict]:
        for t in reversed(self.rows):
            if t["state"] in OPEN_STATES:
                return t
        return None

    def day_trades(self, day0: int) -> list[dict]:
        return [t for t in self.rows if t["state"] != "cancelled" and t.get("entry_at") is not None and (t.get("order_at") or 0) >= day0]

    def day_closed(self, day0: int) -> list[dict]:
        return [t for t in self.rows if t["state"] == "closed" and (t.get("exit_at") or 0) >= day0]

    def last_exit_at(self) -> Optional[float]:
        xs = [t["exit_at"] for t in self.rows if t["state"] == "closed" and t.get("exit_at") is not None]
        return max(xs) if xs else None

    def save(self, t: dict) -> dict:
        if not t.get("id"):
            t["id"] = len(self.rows) + 1
            self.rows.append(t)
        return t

    def skip(self, row: dict) -> None:
        self.skips.append(dict(row))


# --- one account's book ------------------------------------------------------------------------------------------------------------

def _event(t: dict, now: float, text: str, kind: str, **kw) -> dict:
    e = {"t": int(now), "text": text, "kind": kind, **kw}
    if t.get("events_json") is None:
        t["events_json"] = []
    t["events_json"].append(e)
    return e


class Book:
    """One account: the order, the position and the decisions, over a Store. on_tick(now, ltp) manages the resting order
    and the open position on every trade price; on_candle(now, candles, p) runs on each newly CLOSED candle of the
    account's timeframe (the runner trail, then the signal). flat() is the owner's close. Thread-safe."""

    def __init__(self, account: str, store, symbol: str = "BTCUSD", product: Optional[dict] = None,
                 funding_rate: Optional[Callable[[float], Optional[float]]] = None, notify: Optional[Callable] = None):
        self.account = account
        self.store = store
        self.symbol = symbol
        self.product = product or cost.cached_product(symbol)
        self.funding_rate = funding_rate or (lambda at: cost.funding_rate(symbol, at))
        self.notify = notify or (lambda *a, **kw: None)
        self.lock = threading.RLock()
        self.ind: Optional[dict] = None
        self.ltp: Optional[float] = None
        self.ltp_at: Optional[float] = None
        self.last_why: Optional[str] = None

    # -- helpers --
    def _tick_size(self) -> float:
        return float(self.product["tick_size"])

    def _cv(self) -> float:
        return float(self.product["contract_value"])

    def _prefix(self, p: dict) -> str:
        return f"₿ {p['timeframe']}"

    def _skip(self, now: float, t_candle: int, p: dict, reason: str, side=None, trigger=None, r_pct=None, min_r_pct=None, cost_r=None,
              gj=None) -> dict:
        row = {"account": self.account, "t": int(t_candle), "timeframe": p["timeframe"], "config_hash": cfgm.config_hash(p), "side": side,
               "trigger": trigger, "reason": reason, "r_pct": _r(r_pct, 4), "min_r_pct": _r(min_r_pct, 4), "cost_r": _r(cost_r, 4), "gate_json": gj}
        self.store.skip(row)
        return row

    def _exit(self, t: dict, qty: int, level: float, kind: str, now: float, reason: str, seen: float) -> dict:
        """One exit fill: kind 'limit' (maker at the level), 'stop' (the worse of the level and the trade seen, + slippage; or the
        level with stop_fill 'level'), 'market' (the trade seen + slippage)."""
        st = t["state_json"]
        p = st["cfg"]
        side = t["side"]
        buy = side == "short"                         # closing a short buys
        if kind == "limit":
            fill = level
        elif kind == "stop":
            base = level if p["stop_fill"] == "level" else (min(level, seen) if side == "long" else max(level, seen))
            fill = cost.slip_px(base, side, buy, p)
        else:
            level = seen
            fill = cost.slip_px(seen, side, buy, p)
        x = {"qty": int(qty), "level": float(level), "fill": round(float(fill), 6), "maker": kind == "limit", "at": now, "reason": reason, "seen": seen}
        st.setdefault("exits", []).append(x)
        st["qty_open"] = int(st.get("qty_open") or 0) - int(qty)
        return x

    def _close(self, t: dict, now: float, reason: str) -> None:
        st = t["state_json"]
        xs = st.get("exits") or []
        tq = sum(x["qty"] for x in xs) or 1
        t["exit_at"] = now
        t["exit_fill"] = _r(sum(x["fill"] * x["qty"] for x in xs) / tq, 4)
        t["exit_reason"] = reason
        t["state"] = "closed"
        t["bars_held"] = self._bars(t, now)
        t.update(accounting(t))
        _event(t, now, f"closed · {EXIT_WORD.get(reason, reason)} · R {t['r_before']:+.2f} before costs · costs {t['cost_r']:.2f}R · "
                       f"{t['r_after']:+.2f}R after · ₹{t['net_inr']:,.0f}".replace("-", "−"), "closed")
        self.store.save(t)

    def _closed_note(self, t: dict) -> None:
        """Level "signal": the one message of a closed trade (after its event lines)."""
        if t.get("state") == "closed":
            self.notify(f"scalp2|{self.account}|{t['id']}|closed", trade_lines(t, t["state_json"]["cfg"]), "signal")

    def _bars(self, t: dict, now: float) -> int:
        if t.get("entry_at") is None:
            return 0
        return int((now - float(t["entry_at"])) // cfgm.TF_SECONDS[t["timeframe"]])

    def _funding(self, t: dict, now: float, ltp: float) -> None:
        st = t["state_json"]
        p = st["cfg"]
        if not p.get("funding"):
            return
        a = float(st.get("funding_at") or t["entry_at"])
        for F in cost.funding_times(a, now):
            rate = self.funding_rate(F)
            if rate is None:
                continue
            value = ltp * int(st.get("qty_open") or 0) * self._cv()
            usd = SGN[t["side"]] * value * rate / 100.0     # longs pay a positive rate
            st["funding_usd"] = float(st.get("funding_usd") or 0) + usd
            _event(t, F, f"funding {rate:+.4f} % · {'paid' if usd > 0 else 'received'} ${abs(usd):,.2f}", "funding", rate=rate, usd=round(usd, 4))
        st["funding_at"] = now

    # -- ticks --
    def on_tick(self, now: float, ltp: float) -> list[dict]:
        with self.lock:
            self.ltp, self.ltp_at = float(ltp), float(now)
            t = self.store.open_trade()
            if t is None:
                return []
            n0 = len(t.get("events_json") or [])
            if t["state"] == "order":
                self._order_tick(t, now, float(ltp))
            elif t["state_json"]["cfg"]["lots_mode"] == "two_lots":
                self._v1_tick(t, now, float(ltp))
            else:
                self._runner_tick(t, now, float(ltp))
            evs = (t.get("events_json") or [])[n0:]
            if evs and t["state"] != "closed":
                self.store.save(t)
            if evs:
                self.notify(f"scalp2|{self.account}|{t['id']}|{len(t['events_json'])}", event_lines(t, evs), "all")
            self._closed_note(t)
            return evs

    def _order_tick(self, t: dict, now: float, ltp: float) -> None:
        st = t["state_json"]
        p = st["cfg"]
        side = t["side"]
        if now >= st["expires_at"]:
            t["state"] = "cancelled"
            t["exit_reason"] = "cancelled"
            t["exit_at"] = now
            _event(t, now, f"limit {sc.px(t['entry_limit'])} not filled in {p['limit_valid_bars']} bars · cancelled", "cancel")
            self.store.save(t)
            return
        if p["entry_order"] == "limit":
            crossed = ltp <= t["entry_limit"] if side == "long" else ltp >= t["entry_limit"]
            if crossed:
                self.fill(t, now, float(t["entry_limit"]), int(t["qty"]), maker=True)
            return
        self.fill(t, now, ltp, int(t["qty"]), maker=False)

    def fill(self, t: dict, now: float, level: float, qty_filled: int, maker: bool) -> None:
        """The entry fills (paper: whole; a qty_filled < qty keeps only the filled part, the rest cancelled)."""
        st = t["state_json"]
        p = st["cfg"]
        side = t["side"]
        tick = self._tick_size()
        fill_px = level if maker else cost.slip_px(level, side, side == "long", p)
        if not maker:                                 # a market entry: the levels from the price it went in at
            lv = levels(level, t["gate_json"], side, p, tick)
            ec = cost.expected_cost_pct(p, side, now, p["max_hold_bars"] * cfgm.TF_SECONDS[t["timeframe"]], self.funding_rate(now))
            cr = ec["total"] / lv["r_pct"] if lv["r_pct"] else 999.0
            if cr > p["max_cost_r"]:
                t.update({"state": "cancelled", "exit_reason": "cancelled", "exit_at": now})
                _event(t, now, f"market entry skipped: costs {cr:.2f}R > {p['max_cost_r']:g}R", "cancel")
                self._skip(now, t["signal_t"], p, "max_cost_r", side, t["trigger"], lv["r_pct"], ec["min_r_pct"], cr, t["gate_json"])
                self.store.save(t)
                return
            t.update({"r_pts": lv["r_pts"], "r_pct": _r(lv["r_pct"], 4), "sl_initial": lv["sl"], "sl": lv["sl"], "partial_target": lv["target"]})
        if qty_filled < int(t["qty"]):
            _event(t, now, f"partial fill {qty_filled} of {t['qty']} · the rest cancelled", "fill_part")
            t["qty"] = int(qty_filled)
            t["qty_partial"] = min(int(t["qty_partial"] or 0), int(qty_filled))
        st.update({"entry_level": float(level), "entry_maker": bool(maker), "qty_open": int(t["qty"]), "funding_at": now, "sl_kind": "initial"})
        t.update({"entry_fill": round(fill_px, 6), "entry_at": now, "state": "open", "runner_best_close": None})
        _event(t, now, f"filled {t['side'].upper()} {sc.px(round(fill_px, 2))} ({'maker' if maker else 'taker'}) · SL {sc.px(t['sl'])} · "
                       f"1R {sc.px(t['r_pts'])} ({t['r_pct']:.2f} %)", "fill", level=_r(fill_px))
        if p["lots_mode"] == "two_lots":
            qa, qb = sc.lots(int(t["qty"]))
            st["lots"] = {"id": t.get("id"), "side": side, "entry_level": float(level), "entry_seen": float(level), "entry_at": now,
                          "qty_total": qa + qb, "qty_a": qa, "qty_b": qb, "dist": float(t["r_pts"]), "sl": float(t["sl"]),
                          "target": float(t["partial_target"]), "phase": "phase1", "runner_best": float(level), "events_json": []}
            t["qty_partial"] = qa

    def _runner_tick(self, t: dict, now: float, ltp: float) -> None:
        st = t["state_json"]
        p = st["cfg"]
        side, s = t["side"], SGN[t["side"]]
        self._funding(t, now, ltp)
        sl = float(t["sl"])
        if (ltp <= sl) if side == "long" else (ltp >= sl):
            reason = {"initial": "stop", "breakeven": "breakeven", "trail": "runner_trail"}[st.get("sl_kind") or "initial"]
            x = self._exit(t, st["qty_open"], sl, "stop", now, reason, ltp)
            _event(t, now, f"{EXIT_WORD[reason]} {sc.px(sl)} · fill {sc.px(round(x['fill'], 2))} · {x['qty']} ct", "exit", reason=reason, level=sl)
            return self._close(t, now, reason)
        qp = int(t.get("qty_partial") or 0)
        if t["state"] == "open" and qp > 0 and ((ltp >= t["partial_target"]) if side == "long" else (ltp <= t["partial_target"])):
            x = self._exit(t, min(qp, st["qty_open"]), float(t["partial_target"]), "limit", now, "partial", ltp)
            t.update({"partial_at": now, "partial_fill": x["fill"], "state": "partial"})
            _event(t, now, f"partial {x['qty']} ct at {sc.px(t['partial_target'])} ({p['target_r']:g}R, maker)", "partial", level=t["partial_target"])
            if st["qty_open"] <= 0:
                return self._close(t, now, "partial")
            self._trail(t)
        if self._bars(t, now) >= p["max_hold_bars"]:
            x = self._exit(t, st["qty_open"], ltp, "market", now, "max_hold", ltp)
            _event(t, now, f"max hold {p['max_hold_bars']} bars · market {sc.px(ltp)} · fill {sc.px(round(x['fill'], 2))}", "exit", reason="max_hold")
            return self._close(t, now, "max_hold")
        if not t.get("be_at") and (ltp - st["entry_level"]) * s >= p["breakeven_trigger_r"] * float(t["r_pts"]) - 1e-9:
            off = float(t["entry_fill"]) * cost.be_offset_pct(p) / 100.0
            be = cost.away(float(t["entry_fill"]) + s * off, side, self._tick_size(), "stop")
            if (be - float(t["sl"])) * s > 0:
                t["sl"] = be
                st["sl_kind"] = "breakeven"
            t["be_at"] = now
            _event(t, now, f"breakeven: +{p['breakeven_trigger_r']:g}R seen at {sc.px(ltp)} · stop → {sc.px(t['sl'])}", "be", level=t["sl"])
        t["bars_held"] = self._bars(t, now)

    def _trail(self, t: dict) -> None:
        """After the partial: the runner's stop = best close ∓ runner_trail_atr × ATR14, only in favour."""
        st = t["state_json"]
        p = st["cfg"]
        side, s = t["side"], SGN[t["side"]]
        best, atr = t.get("runner_best_close"), (self.ind or {}).get("atr14")
        if best is None or atr is None or t["state"] != "partial":
            return
        tr = cost.away(best - s * p["runner_trail_atr"] * atr, side, self._tick_size(), "stop")
        t["runner_sl"] = tr if t.get("runner_sl") is None else (max(t["runner_sl"], tr) if s > 0 else min(t["runner_sl"], tr))
        if (tr - float(t["sl"])) * s > 0:
            t["sl"] = tr
            st["sl_kind"] = "trail"

    def _v1_tick(self, t: dict, now: float, ltp: float) -> None:
        """two_lots: v1's phase 1 / phase 2 (scalper.step) on this tick; its exits become v2 fills."""
        st = t["state_json"]
        p = st["cfg"]
        side, s = t["side"], SGN[t["side"]]
        self._funding(t, now, ltp)
        sig = st["lots"]
        if self._bars(t, now) >= p["max_hold_bars"]:
            evs = sc._close_open(sig, "time", ltp, now, brk.Paper(), v1_params(p))
            sc.finish_if_flat(sig, now, v1_params(p))
        else:
            evs = sc.step(sig, ltp, self.ind, now, v1_params(p), brk.Paper())
        for e in evs:
            if e.get("kind") == "exit":
                reason = V1_REASON.get(e["reason"], e["reason"])
                kind = V1_LEVEL.get(e["reason"], "market")
                x = self._exit(t, e["qty"], e["level"], kind, now, reason, e["seen"])
                if e["lot"] == "A" and e["reason"] == "target":
                    t.update({"partial_at": now, "partial_fill": x["fill"], "state": "partial"})
                _event(t, now, f"Lot {e['lot']} {EXIT_WORD.get(reason, reason)} {sc.px(e['level'])} · fill {sc.px(round(x['fill'], 2))}", "exit",
                       reason=reason, level=e["level"], lot=e["lot"])
            elif e.get("kind") == "be":
                off = float(st["entry_level"]) * cost.be_offset_pct(p) / 100.0
                if off:
                    sig["sl"] = cost.away(float(st["entry_level"]) + s * off, side, self._tick_size(), "stop")
                t.update({"be_at": now, "sl": sig["sl"]})
                st["sl_kind"] = "breakeven"
                _event(t, now, f"breakeven: stop → {sc.px(sig['sl'])}", "be", level=sig["sl"])
            elif e.get("kind") == "runner":
                t["runner_sl"] = e.get("level")
        if sig.get("phase") == "phase2":
            t["runner_sl"] = sig.get("runner_sl")
            t["sl"] = sig.get("runner_sl")
        t["runner_best_close"] = sig.get("runner_best")
        t["bars_held"] = self._bars(t, now)
        if sig.get("phase") == "closed":
            last = [x for x in st["exits"]][-1]
            self._close(t, now, last["reason"])

    # -- candles --
    def on_candle(self, now: float, cs: list[dict], p: dict, allow_entry: bool = True) -> dict:
        """A newly CLOSED candle of the timeframe (cs = closed candles oldest first, the latest last; may reach back to the
        VWAP anchor). The runner trail, then the decision. {order, skips, why}."""
        with self.lock:
            out: dict = {"order": None, "skips": [], "why": None}
            if not cs:
                return out
            k = cs[-1]
            ind = cdl.indicators(cs, p["vwap_anchor"])
            if ind is not None:
                self.ind = ind
            t = self.store.open_trade()
            if t is not None and t["state"] in ("open", "partial") and t["state_json"]["cfg"]["lots_mode"] != "two_lots":
                if k["t"] + cfgm.TF_SECONDS[t["timeframe"]] > float(t["entry_at"]):
                    s = SGN[t["side"]]
                    b = t.get("runner_best_close")
                    t["runner_best_close"] = k["c"] if b is None else (max(b, k["c"]) if s > 0 else min(b, k["c"]))
                    sl0 = t["sl"]
                    self._trail(t)
                    t["bars_held"] = self._bars(t, now)
                    if t["sl"] != sl0:
                        _event(t, now, f"runner trail → {sc.px(t['sl'])}", "trail", level=t["sl"])
                    self.store.save(t)
            if not allow_entry:
                out["why"] = "account off"
            else:
                out.update(self._decide(now, cs, ind, p, t))
            self.last_why = out["why"]
            return out

    def _decide(self, now: float, cs: list[dict], ind: Optional[dict], p: dict, t: Optional[dict]) -> dict:
        k = cs[-1]
        tf_s = cfgm.TF_SECONDS[p["timeframe"]]
        sig_close = k["t"] + tf_s
        out: dict = {"order": None, "skips": [], "why": None}
        if k.get("gap"):
            out["skips"].append(self._skip(now, k["t"], p, "data_gap", gj={"n_1m": k.get("n"), "need": tf_s // 60}))
            out["why"] = "data gap"
            return out
        if ind is None or any(ind.get(x) is None for x in ("ema9", "ema21", "vwap", "rsi7", "atr14")):
            out["why"] = "not enough candles"
            return out
        e = sc.entry(ind, ind["candle"])
        gj = ind_json(ind)
        if not e:
            for g in gate_rejects(ind):
                out["skips"].append(self._skip(now, k["t"], p, f"gate:{g['gate']}", g["side"], g["trigger"], gj={**gj, "why": g["text"]}))
            out["why"] = "no setup"
            return out
        side, trig = e["side"], e["trigger"]
        gj["trigger"] = trig
        if t is not None:
            if t["side"] == side or not p["allow_reverse"]:
                out["why"] = "a position is open" if t["state"] != "order" else "an order is resting"
                return out
            self.flat(now, self.ltp if self.ltp is not None else k["c"], reason="reverse")
        last = self.store.last_exit_at()
        if last is not None:
            cd = int(p["cooldown_bars"])
            first_ok = (-(-int(last) // tf_s) * tf_s + cd * tf_s) if cd > 0 else int(last) // tf_s * tf_s
            if k["t"] < first_ok:
                out["why"] = f"cooldown ({cd} bars)"
                return out
        day0 = utc_day0(sig_close)
        n_today = len(self.store.day_trades(day0))
        loss_r = sum(float(x.get("r_after") or 0) for x in self.store.day_closed(day0))
        if n_today >= p["max_trades_per_day"] or loss_r <= -p["daily_loss_limit_r"]:
            why = f"{n_today} trades today (max {p['max_trades_per_day']})" if n_today >= p["max_trades_per_day"] else \
                f"daily loss {loss_r:+.2f}R (limit {p['daily_loss_limit_r']:g}R)"
            out["skips"].append(self._skip(now, k["t"], p, "daily_limit", side, trig, gj={**gj, "why": why}))
            out["why"] = why
            self.notify(f"scalp2|{self.account}|daily|{day0}", [f"{self._prefix(p)} · daily limit · {why} · no new trades until 5:30 AM IST (00:00 UTC)"], "always")
            return out
        entry_px = cost.round_tick(k["c"], self._tick_size())
        lv = levels(entry_px, ind, side, p, self._tick_size())
        ec = cost.expected_cost_pct(p, side, sig_close, p["max_hold_bars"] * tf_s, self.funding_rate(sig_close))
        cr = ec["total"] / lv["r_pct"] if lv["r_pct"] else 999.0
        if not lv["r_pct"] or lv["r_pct"] < ec["min_r_pct"]:
            out["skips"].append(self._skip(now, k["t"], p, "min_r_pct", side, trig, lv["r_pct"], ec["min_r_pct"], cr, {**gj, "cost": ec}))
            out["why"] = f"1R {lv['r_pct'] or 0:.2f} % < min {ec['min_r_pct']:.2f} % · cost {cr:.2f}R"
            return out
        cv = self._cv()
        sz = size(entry_px, lv["r_pts"], p, cv)
        if sz["qty"] < 1:
            out["skips"].append(self._skip(now, k["t"], p, "margin", side, trig, lv["r_pct"], ec["min_r_pct"], cr, {**gj, "why": "qty 0 after the leverage cap"}))
            out["why"] = "margin: qty 0"
            return out
        ok, liq = margin_ok(entry_px, lv["sl"], lv["r_pts"], side, sz["qty"], cv, p)
        if not ok:
            out["skips"].append(self._skip(now, k["t"], p, "margin", side, trig, lv["r_pct"], ec["min_r_pct"], cr,
                                           {**gj, "why": f"liquidation {liq:,.1f} within 1R of the stop"}))
            out["why"] = "margin"
            return out
        qp = 0
        if p["lots_mode"] == "single_with_runner":
            qp = min(sz["qty"], max(1, int(round(sz["qty"] * p["partial_pct"] / 100.0))))
        valid = int(p["limit_valid_bars"])
        tr = {"account": self.account, "symbol": self.symbol, "mode": "paper", "timeframe": p["timeframe"], "config_hash": cfgm.config_hash(p),
              "side": side, "trigger": trig, "signal_t": int(k["t"]), "order_at": now, "entry_limit": entry_px if p["entry_order"] == "limit" else None,
              "qty": sz["qty"], "qty_partial": qp, "contract_value": cv, "r_pts": lv["r_pts"], "r_pct": _r(lv["r_pct"], 4), "sl_initial": lv["sl"],
              "sl": lv["sl"], "partial_target": lv["target"], "state": "order", "bars_held": 0,
              "gate_json": {**gj, "cost": ec, "liquidation": round(liq, 2), "capped": sz["capped"]}, "events_json": [],
              "state_json": {"cfg": dict(p), "expires_at": sig_close + valid * tf_s, "exits": [], "funding_usd": 0.0}}
        if p["entry_order"] == "limit":
            txt = (f"order {side.upper()} limit {sc.px(entry_px)} · {sz['qty']} ct · SL {sc.px(lv['sl'])} · 1R {sc.px(lv['r_pts'])} "
                   f"({lv['r_pct']:.2f} %) · {'partial' if qp else 'target'} {sc.px(lv['target'])} · valid {valid} bars · trigger {TRIGGER_WORD[(trig, side)]}")
        else:
            txt = f"order {side.upper()} market · {sz['qty']} ct · trigger {TRIGGER_WORD[(trig, side)]}"
        _event(tr, now, txt, "order")
        self.store.save(tr)
        self.notify(f"scalp2|{self.account}|{tr['id']}|order", [f"{self._prefix(p)} · #{tr['id']} · {txt}"], "all")
        out["order"] = tr
        return out

    def cooldown_bars_left(self, p: dict, now: float) -> int:
        last = self.store.last_exit_at()
        cd = int(p["cooldown_bars"])
        if last is None or cd <= 0:
            return 0
        tf_s = cfgm.TF_SECONDS[p["timeframe"]]
        first_ok = -(-int(last) // tf_s) * tf_s + cd * tf_s
        cur = int(now) // tf_s * tf_s                 # the candle forming now
        return max(0, int(-(-(first_ok - cur) // tf_s)))

    def flat(self, now: float, price: Optional[float], reason: str = "owner") -> dict:
        """The owner's close (or a reversal): a resting order is cancelled; an open position closes at market."""
        with self.lock:
            t = self.store.open_trade()
            if t is None:
                return {"ok": False, "why": "nothing open"}
            if t["state"] == "order":
                t.update({"state": "cancelled", "exit_reason": "cancelled", "exit_at": now})
                _event(t, now, f"order cancelled ({reason})", "cancel")
                self.store.save(t)
                return {"ok": True, "id": t["id"], "cancelled": True}
            if price is None:
                return {"ok": False, "why": "no price seen yet"}
            st = t["state_json"]
            self._funding(t, now, float(price))
            x = self._exit(t, st["qty_open"], float(price), "market", now, reason, float(price))
            if st["cfg"]["lots_mode"] == "two_lots":
                st["lots"]["phase"] = "closed"
            _event(t, now, f"{EXIT_WORD.get(reason, reason)} · market {sc.px(price)} · fill {sc.px(round(x['fill'], 2))}", "exit", reason=reason)
            self._close(t, now, reason)
            self.notify(f"scalp2|{self.account}|{t['id']}|{reason}", event_lines(t, t["events_json"][-2:]), "all")
            self._closed_note(t)
            return {"ok": True, "id": t["id"]}


# --- Telegram (kind "crypto"; crypto.scalp_telegram is the master switch; per account settings "alerts") -----------------------------

def event_lines(t: dict, evs: list[dict]) -> list[str]:
    return [f"₿ {t['timeframe']} · #{t['id']} {t['side'].upper()} · {e['text']}" for e in evs if e.get("kind") not in ("funding", "closed")]


def trade_lines(t: dict, p: dict) -> list[str]:
    """Level "signal": one message per closed trade."""
    r = lambda v: f"{float(v or 0):+.2f}R".replace("-", "−")     # noqa: E731
    return [f"₿ {t['timeframe']} · #{t['id']} {t['side'].upper()} · {TRIGGER_WORD.get((t['trigger'], t['side']), t['trigger'])} · "
            f"entry {sc.px(round(float(t['entry_fill']), 2))} · SL {sc.px(t['sl_initial'])} · 1R {sc.px(t['r_pts'])} ({float(t['r_pct'] or 0):.2f} %)",
            f"exit {EXIT_WORD.get(t['exit_reason'], t['exit_reason'])} {sc.px(t['exit_fill'])}"
            + (f" · partial {sc.px(t['partial_fill'])}" if t.get("partial_fill") is not None else ""),
            f"R {r(t['r_before'])} before costs · costs {float(t['cost_r'] or 0):.2f}R · {r(t['r_after'])} after · "
            f"net ₹{float(t['net_inr'] or 0):,.0f}".replace("-", "−")]


def send(config, account: str, key: str, lines: list[str], level: str = "always") -> bool:
    """One message when crypto.scalp_telegram is on and the account's alerts level allows it: 'always' (switch on / off,
    daily limit, feed error) at every level but off; 'all' only at all; 'signal' at all and signal; 'day' at all, signal, day."""
    if not lines or not getattr(config.crypto, "scalp_telegram", True):
        return False
    lv = cfgm.effective(account)["alerts"]
    allowed = {"always": ("all", "signal", "day"), "all": ("all",), "signal": ("all", "signal"), "day": ("all", "signal", "day")}
    if lv not in allowed.get(level, ()):
        return False
    from backend.crypto import signals as sg
    try:
        n = sg.notifier(config)
        if not getattr(n, "ready", False):
            return False
        return bool(n.send(key, sg.KIND, "\n".join(escape(x) for x in lines)))
    except Exception:
        logger.exception("₿ scalp2 Telegram failed")
        return False


def day_summary(account: str, day0: int, p: dict) -> list[str]:
    rows = trades("account = ? AND state = 'closed' AND exit_at >= ? AND exit_at < ?", (account, day0, day0 + 86400), order="id")
    tot = sum(float(x["r_after"] or 0) for x in rows)
    inr = sum(float(x["net_inr"] or 0) for x in rows)
    d = datetime.fromtimestamp(day0, timezone.utc)
    return [f"₿ {p['timeframe']} · day {d:%a} {d.day} {d:%b} (UTC) · {len(rows)} trade{'s' if len(rows) != 1 else ''} · "
            f"{tot:+.2f}R after costs · net ₹{inr:,.0f}".replace("-", "−")]


# --- the service ---------------------------------------------------------------------------------------------------------------------

def parse_ticker(body) -> tuple[float, Optional[float], Optional[float]]:
    """(the last traded price, the exchange time in unix seconds or None, the funding % or None)."""
    ltp = sc.parse_ltp(body)
    res = body["result"]
    ts = None
    try:
        v = float(res.get("timestamp"))
        ts = v / 1e6 if v > 1e14 else (v / 1e3 if v > 1e11 else v)
    except (TypeError, ValueError):
        ts = None
    try:
        fr = float(res.get("funding_rate")) if res.get("funding_rate") not in (None, "") else None
    except (TypeError, ValueError):
        fr = None
    return ltp, ts, fr


class Scalp2Service:
    """One daemon thread for both accounts (started with the app; v1's ScalperService is no longer started): idle while
    both accounts are off and nothing is open; else every second one ticker GET (the price, the exchange time, the funding
    rate), the 1m candles when due (the history paged deep enough for the largest timeframe first; again after a
    reconnect, before any trading), each account's ticks, and each newly CLOSED candle of each account's timeframe.
    Never raises out of its loop."""

    def __init__(self, state, client: Optional[feed.DeltaClient] = None, clock: Callable[[], float] = _time.time):
        self.state = state
        self.client = client or feed.DeltaClient()
        self.clock = clock
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.running = False
        self.backfilled = False
        self.candles_at = 0.0
        self.candles_ok_at: Optional[float] = None
        self.ticker_at: Optional[float] = None
        self.clock_offset = 0.0
        self.errors = 0
        self.last_error: Optional[str] = None
        self.active_since: Optional[float] = None
        self.decided: dict = {}
        self.day0: Optional[int] = None
        self.funding_t: Optional[int] = None
        self.product: Optional[dict] = None
        self.books = {a: Book(a, DbStore(a), self.symbol, notify=self._notifier(a)) for a in cfgm.ACCOUNTS}
        self.rules_logged = False

    @property
    def config(self):
        return self.state.config

    @property
    def symbol(self) -> str:
        return self.state.config.crypto.symbol

    def _notifier(self, account: str):
        return lambda key, lines, level="always": send(self.config, account, key, lines, level)

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="crypto-scalp2", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def poke(self) -> None:
        self._wake.set()

    def alive(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def active(self) -> bool:
        return any(cfgm.enabled(a) or self.books[a].store.open_trade() is not None for a in cfgm.ACCOUNTS)

    def _loop(self) -> None:
        while not self._stop.is_set():
            if not self.rules_logged:
                try:
                    log_rules()
                except Exception:
                    logger.exception("₿ scalp2 rules log failed")
                self.rules_logged = True
            try:
                act = self.active()
            except Exception:
                act = False
            if not act:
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
                logger.exception("₿ scalp2 tick failed")
            self._wake.wait(1.0)
            self._wake.clear()

    def depth_days(self) -> int:
        need = 0
        for a in cfgm.ACCOUNTS:
            p = cfgm.effective(a)
            need = max(need, cdl.span_s(p["timeframe"], p["vwap_anchor"]))
        return max(1, min(BACKFILL_MAX_DAYS, -(-need // 86400)))

    def fetch_candles(self, now: float) -> int:
        """The history (paged, deep enough for every account's timeframe) when not yet done or after a reconnect, else the
        last 3 1m candles."""
        sym = self.symbol
        if self.candles_ok_at is not None and now - self.candles_ok_at > RECONNECT_S:
            if self.backfilled:
                logger.info("₿ scalp2: feed back after %d s; re-paging the history before trading", int(now - self.candles_ok_at))
            self.backfilled = False
        if not self.backfilled:
            r = feed.backfill(self.client, sym, "1m", self.depth_days(), now, self._stop)
            got = r["candles"]
            self.backfilled = True
        else:
            got = feed.upsert(sym, "1m", self.client.candles(sym, "1m", int(now) - 3 * 60, int(now)))
        self.candles_at = now
        self.candles_ok_at = now
        return got

    def poll_ticker(self, now: float) -> Optional[float]:
        try:
            body = self.client.get(TICKER_URL.format(symbol=self.symbol), {}, timeout=sc.TICKER_TIMEOUT_S)
            ltp, ts, fr = parse_ticker(body)
            self.ticker_at = now
            if ts is not None:
                off = ts - now
                if abs(off - self.clock_offset) > 2:
                    logger.info("₿ scalp2: exchange clock offset %+.1f s", off)
                self.clock_offset = off
            m = int(now) // 60 * 60
            if fr is not None and m != self.funding_t:            # the funding rate into crypto_ticks once a minute
                from backend.crypto import derivs
                try:
                    derivs.store(self.symbol, m, derivs.parse(body))
                except Exception:
                    pass
                self.funding_t = m
            return ltp
        except Exception as exc:
            self.last_error = f"ticker: {type(exc).__name__}: {str(exc)[:120]}"
            return None

    def feed_alerts(self, now: float) -> None:
        for what, at in (("candles", self.candles_at), ("ticker", self.ticker_at)):
            good = max(float(at or 0), float(self.active_since or now))
            if now - good > FEED_STALE_S:
                err = f" · {self.last_error}" if self.last_error else ""
                for a in cfgm.ACCOUNTS:
                    if cfgm.enabled(a):
                        send(self.config, a, f"scalp2|{a}|feed|{what}|{int(good)}",
                             [f"₿ {cfgm.effective(a)['timeframe']} · feed error · {what} stale {int(now - good)} s{err}"])

    def tick(self, now: Optional[float] = None) -> dict:
        local = self.clock() if now is None else float(now)
        if self.active_since is None:
            self.active_since = local
        if self.product is None:
            self.product = cost.product(self.client, self.symbol)
            for b in self.books.values():
                b.product = self.product
        if not self.backfilled or local - self.candles_at >= CANDLE_EVERY_S:
            try:
                self.fetch_candles(local)
            except Exception as exc:
                self.errors += 1
                self.last_error = f"candles: {type(exc).__name__}: {str(exc)[:120]}"
        ltp = self.poll_ticker(local)
        self.feed_alerts(local)
        now_x = local + self.clock_offset                  # the exchange's time when its ticker carries it
        out: dict = {}
        for a in cfgm.ACCOUNTS:
            out[a] = self.step_account(a, now_x, ltp)
        self.day_roll(now_x)
        return out

    def step_account(self, a: str, now: float, ltp: Optional[float]) -> dict:
        book = self.books[a]
        on = cfgm.enabled(a)
        busy = book.store.open_trade() is not None
        res: dict = {"events": [], "order": None, "skips": [], "why": None}
        if not on and not busy:
            return res
        p = cfgm.effective(a)
        if ltp is not None:
            res["events"] = book.on_tick(now, ltp)
        if not self.backfilled:
            res["why"] = "paging the history"
            return res
        tf, s = p["timeframe"], cfgm.TF_SECONDS[p["timeframe"]]
        last_closed = (int(now) // s) * s - s
        if last_closed + s + CLOSE_GRACE_S > self.candles_at:        # decided only from a fetch made after its close
            last_closed -= s
        if last_closed <= self.decided.get((a, tf), 0):
            return res
        first = (a, tf) not in self.decided
        self.decided[(a, tf)] = last_closed
        if first and now - (last_closed + s) > s:                   # at start: a candle closed more than a bar ago is not traded
            return res
        cs = cdl.closed_tf(cdl.load_tf(self.symbol, tf, p["vwap_anchor"], last_closed + s), tf, last_closed + s)
        if not cs or cs[-1]["t"] != last_closed:               # the candle is missing altogether: a data gap, no signal
            if on:
                res["skips"] = [book._skip(now, last_closed, p, "data_gap", gj={"n_1m": 0, "need": s // 60})]
            res["why"] = "data gap"
            return res
        r = book.on_candle(now, cs, p, allow_entry=on)
        res.update({k: r[k] for k in ("order", "skips", "why")})
        return res

    def day_roll(self, now: float) -> None:
        d0 = utc_day0(now)
        if self.day0 is None:
            self.day0 = d0
            return
        if d0 != self.day0:
            prev = self.day0
            self.day0 = d0
            for a in cfgm.ACCOUNTS:
                if cfgm.enabled(a):
                    p = cfgm.effective(a)
                    send(self.config, a, f"scalp2|{a}|day|{prev}", day_summary(a, prev, p), "day")

    def set_enabled(self, a: str, on: bool) -> None:
        was = cfgm.enabled(a)
        cfgm.set_enabled(a, on)
        if was != on:
            p = cfgm.effective(a)
            send(self.config, a, f"scalp2|{a}|switch|{int(self.clock())}",
                 [f"₿ {p['timeframe']} · account {a} switched {'on' if on else 'off'} · PAPER · config #{cfgm.config_hash(p)}"])
            logger.info("₿ scalp2 account %s switched %s · timeframe %s · %s", a, "on" if on else "off", p["timeframe"], json.dumps(p, sort_keys=True))
        self.poke()

    def flat(self, a: str, now: Optional[float] = None) -> dict:
        now = (self.clock() + self.clock_offset) if now is None else float(now)
        b = self.books[a]
        price = b.ltp if b.ltp_at is not None and now - b.ltp_at <= 30 else None
        if price is None:
            t = sc.last_tick(self.symbol)
            price = t["ltp"] if t else None
        if price is None:
            try:
                price = self.poll_ticker(now)
            except Exception:
                price = None
        r = b.flat(now, price)
        self.poke()
        return r
