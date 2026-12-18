"""🥇 Gold breakout: the XAUTUSD perpetual on Delta Exchange India, the morning range broken on the first closes after it.

  box       the high / low of the 30-minute candle(s) from box_start to box_end (06:00–06:30 IST by default), frozen for
            the day once they have closed
  signals   only at the signal closes (07:00 and 07:30 IST by default, every 30m close from sig_first to sig_last): a close
            above the box high → a LONG plan (trigger = that candle's high, structural stop = its low, entry level = trigger +
            buffer × ATR); a close under the box low → a SHORT plan, mirrored. ATR = Wilder's ATR(atr_len) of the 30m
            candles at that close (fixed for the entry). The same side again keeps the plan unchanged; the opposite side while
            the plan is unfilled flips it (a new plan from that candle with a fresh validity)
  validity  a plan lives valid_candles × 30 min from when it was set; unfilled by then → cancelled, "no trade today"
  entry     when the price (the mark, checked every 2 s) reaches the entry level: paper fills at the ask (long) / bid (short),
            the mark when missing. One trade a day: after an entry, or an expired plan, nothing more that day
  units     A = floor(size / 2) (the target leg), B = size − A (the trail leg); A = 0 → no target leg
  risk      R = |fill − structural stop|, capped at r_cap points; the shared stop starts at fill ∓ R
  exits     A's take-profit at fill ± target_r × R · break-even at +be_r × R (stop → the fill) · from +trail_r × R the stop
            trails the best price since entry ∓ trail_atr × the CURRENT ATR (refreshed on each 30m close), only ever
            tighter and never looser than break-even · the stop is shared (after A exits it covers B only) · time exit at
            time_exit IST the next day · kill · "Exit now". Stops and targets are checked on the price every 2 s.
            A stop move is committed when it is ≥ 0.5 point better and at least 10 s after the last one (a new kind of move
            — break-even, the first trail — goes at once); each is logged on the card + Telegram.
  real      only with DELTA_API_KEY / DELTA_API_SECRET in .env and the Real switch on: the plan rests a stop-market ENTRY for
            the whole size at the entry level with a bracket stop at the structural stop (clamped to entry ∓ r_cap); a flip,
            expiry or kill cancels it. On the fill: R from the actual fill, the stop edited at once if it differs, Unit A's
            take-profit as a reduce-only limit. Break-even / trail edit the stop on Delta (the same throttle). A's TP fill
            shrinks the stop to B's size; a Delta-side stop fill closes "stop (Delta)". Every exit the app starts cancels the
            resting stop / TP first. Fallbacks as pebuy_delta: bracket on entry → attach after the fill → standalone stop →
            app_watch (a red line + Telegram; the app closes at the stop). NOTE: Delta's stop-entry + bracket on XAUTUSD is
            not verified against the live API.
  fees      Delta's perpetual taker fee FEE_PCT % of the notional + GST_ON_FEES_PCT % GST per fill (unverified for XAUT)
Every default lives in RULES / SWITCHES; the saved values sit in crypto_gold_config (validated). Records never deleted."""

import csv
import io
import json
import threading
import time as _time
from html import escape
from typing import Callable, Optional

from backend.crypto import feed
from backend.crypto import delta_health as dh
from backend.crypto import pebuy as pb
from backend.crypto import pebuy_delta as dx
from backend.crypto import scalper as sc
from backend.database.models import get_db
from backend.logging_config.logger import setup_logger
from backend.timefmt import ampm

logger = setup_logger("crypto")

SYMBOL = "XAUTUSD"
PRODUCT_ID = 131253                    # at the time of writing; resolved by symbol from /v2/products/XAUTUSD
CONTRACT_XAUT = 0.001                  # 1 contract = 0.001 XAUT
TICK = 0.01
TF, TF_S = "30m", 1800
FEE_PCT = 0.05                         # Delta's perpetual taker fee, % of the notional (crypto.scalp_fee_pct's default) — unverified for XAUT
GST_ON_FEES_PCT = pb.GST_ON_FEES_PCT
FEE_VERIFIED = False
WATCH_S = 2.0
MOVE_MIN_PTS = 0.5                     # a stop move is committed when at least this much better …
CANDLE_RETRY_S = 5.0                   # the latest closed candle not in Delta's reply yet: read again after this
QUOTE_IDLE_S = 60.0                    # no plan / position: the price chip is read once a minute
LATE_S = 600.0                         # a signal close more than this late is recorded as missed (no plan)
MOVE_EVERY_S = 10.0                    # … and at least this long after the last one (a new kind of move goes at once)
DAYS = pb.DAYS
DAYS_LONG = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
SGN = {"long": 1, "short": -1}
REASONS = {"stop": "stop", "target": "target", "time": "time", "kill": "kill", "exit_now": "exit now", "stop_delta": "stop (Delta)",
           "target_delta": "target (Delta)"}

RULES = {"box_start": "06:00", "box_end": "06:30", "sig_first": "07:00", "sig_last": "07:30", "atr_len": 14, "buffer_atr": 0.1,
         "valid_candles": 2, "r_cap": 15.0, "target_r": 3.0, "be_r": 1.0, "trail_r": 3.0, "trail_atr": 1.5, "time_exit": "04:00",
         "size": 1000, "days": [False, True, True, False, True, True, True], "capital_usd": 200.0, "usd_inr": 85.0}
SWITCHES = {"enabled": False, "paper": True, "real": False, "telegram": True, "kill": False}
INTS = ("atr_len", "valid_candles", "size")
FLOATS = ("buffer_atr", "r_cap", "target_r", "be_r", "trail_r", "trail_atr", "capital_usd", "usd_inr")
POS_COLS = ("day", "mode", "side", "symbol", "product_id", "contract_value", "size", "size_a", "size_b", "entry_level", "trigger_px", "struct_stop",
            "atr_in", "entry_at", "fill_px", "r", "r_capped", "stop_px", "stop_kind", "target_px", "best_px", "atr_now", "last_move_at",
            "time_exit_at", "state", "stop_log", "events_json", "rules_json", "usd_inr", "entry_order_ids", "sl_mode", "sl_order_ids",
            "tp_order_ids", "bracket_id", "delta_sl", "sl_log", "last_mark", "last_bid", "last_ask", "last_at")
UNIT_COLS = ("position_id", "day", "mode", "unit", "side", "symbol", "size", "contract_value", "entry_at", "entry_px", "r", "stop_in",
             "target_px", "fees_usd", "usd_inr", "state")

ist, fmt, at_ist, _f = pb.ist, pb.fmt, pb.at_ist, pb._f
_dm, _dmt, _in = pb._dm, pb._dmt, pb._in


def _now() -> float:
    return _time.time()


# --- settings ----------------------------------------------------------------------------------------------------------------------

def _load(key: str, base: dict) -> tuple[dict, set]:
    with get_db() as conn:
        r = conn.execute("SELECT value FROM crypto_gold_config WHERE key = ?", (key,)).fetchone()
    out, got = dict(base), set()
    try:
        saved = {k: v for k, v in json.loads(r[0]).items() if k in base} if r else {}
        out.update(saved)
        got = set(saved)
    except ValueError:
        pass
    return out, got


def _save(key: str, d: dict) -> None:
    with get_db() as conn:
        conn.execute("INSERT INTO crypto_gold_config (key, value, updated) VALUES (?, ?, ?) ON CONFLICT(key) DO UPDATE SET "
                     "value = excluded.value, updated = excluded.updated", (key, json.dumps(d), _now()))


def defaults() -> dict:
    """RULES with USD → ₹ seeded from the PE buyer's saved rule."""
    try:
        return {**RULES, "usd_inr": pb.usd_inr()}
    except Exception:
        return dict(RULES)


def coerce(d: dict) -> dict:
    out = dict(d)
    for k in INTS:
        try:
            if float(out[k]).is_integer():
                out[k] = int(float(out[k]))
        except (TypeError, ValueError, KeyError):
            pass
    for k in FLOATS:
        try:
            out[k] = float(out[k])
        except (TypeError, ValueError, KeyError):
            pass
    if isinstance(out.get("days"), list):
        out["days"] = [v if isinstance(v, bool) else str(v).lower() in ("1", "true", "on") for v in out["days"]]
    return out


def validate(r: dict) -> Optional[str]:
    """The reason a rules set is rejected, or None."""
    for k in r:
        if k not in RULES:
            return f"unknown rule: {k}"
    for k in ("box_start", "box_end", "sig_first", "sig_last", "time_exit"):
        if not isinstance(r.get(k), str) or not pb.HM.match(r[k]):
            return f"{k} must be HH:MM (24-hour IST)"
    for k in ("box_start", "box_end", "sig_first", "sig_last"):
        if r[k][3:] not in ("00", "30"):
            return f"{k} must be on a 30-minute candle boundary (:00 or :30)"
    if not r["box_start"] < r["box_end"] <= r["sig_first"] <= r["sig_last"]:
        return "the box must start before it ends, and the signal closes come at or after the box's end, in order"
    if r["time_exit"] > r["box_start"]:
        return "time exit (the next day) must be at or before the next box start"
    for k in INTS:
        if not isinstance(r[k], int) or isinstance(r[k], bool):
            return f"{k} must be a whole number"
    for k in FLOATS:
        if not isinstance(r[k], (int, float)) or isinstance(r[k], bool):
            return f"{k} must be a number"
    if not 2 <= r["atr_len"] <= 200:
        return "ATR length must be 2 … 200"
    if not 0 <= r["buffer_atr"] <= 5:
        return "entry buffer must be 0 … 5 × ATR"
    if not 1 <= r["valid_candles"] <= 48:
        return "plan validity must be 1 … 48 candles"
    if not 0 < r["r_cap"] <= 10000:
        return "R cap must be above 0 points"
    for k in ("target_r", "be_r", "trail_r"):
        if not 0 < r[k] <= 50:
            return f"{k} must be in (0, 50] R"
    if not 0 < r["trail_atr"] <= 20:
        return "trail distance must be in (0, 20] × ATR"
    if not 1 <= r["size"] <= 1_000_000:
        return "size must be 1 … 1,000,000 contracts"
    if r["capital_usd"] <= 0:
        return "capital must be above 0"
    if not 50 <= r["usd_inr"] <= 200:
        return "USD → ₹ must be 50 … 200"
    if not isinstance(r.get("days"), list) or len(r["days"]) != 7:
        return "days must be 7 switches (Mon … Sun)"
    return None


def rules() -> dict:
    base = defaults()
    saved, got = _load("rules", RULES)
    r = coerce({**base, **{k: v for k, v in saved.items() if k in got}})
    if validate(r):
        logger.warning("🥇 Gold: saved rules rejected (%s); using the defaults", validate(r))
        return base
    return r


def save_rules(values: dict, reset: bool = False) -> dict:
    bad = sorted(k for k in values if k not in RULES)
    if bad:
        raise ValueError(f"not a Gold breakout rule: {bad}")
    r = coerce({**(defaults() if reset else rules()), **values})
    why = validate(r)
    if why:
        raise ValueError(why)
    _save("rules", r)
    return r


def switches() -> dict:
    s, _ = _load("switches", SWITCHES)
    s["paper"] = not s.get("real")
    return s


def usd_inr() -> float:
    return float(rules()["usd_inr"])


# --- the pure pieces -------------------------------------------------------------------------------------------------------------

def split(total: int) -> tuple[int, int]:
    """(A, B): A = floor(total / 2) (the target leg), B = the rest (the trail leg)."""
    a = int(total) // 2
    return a, int(total) - a


def fee(px: float, size: int, cv: float = CONTRACT_XAUT) -> float:
    """One fill's taker fee + GST in USD (FEE_PCT % of the notional)."""
    return abs(px) * size * cv * FEE_PCT / 100.0 * (1 + GST_ON_FEES_PCT / 100.0)


def rnd(x: float, tick: float = TICK) -> float:
    return dx.round_tick(x, tick)


def signal_times(day: str, r: dict) -> list[float]:
    a, b = at_ist(day, r["sig_first"]), at_ist(day, r["sig_last"])
    return [a + i * TF_S for i in range(int((b - a) // TF_S) + 1)]


def closed(cs: list[dict], now: float) -> list[dict]:
    return [c for c in sorted(cs, key=lambda c: c["t"]) if c["t"] + TF_S <= now]


def box_of(cs: list[dict], day: str, r: dict, now: float) -> Optional[tuple[float, float]]:
    """(high, low) of the box candles once all of them have closed, else None."""
    a, b = at_ist(day, r["box_start"]), at_ist(day, r["box_end"])
    want = int((b - a) // TF_S)
    got = [c for c in closed(cs, now) if a <= c["t"] < b]
    if len(got) < want:
        return None
    return max(c["h"] for c in got), min(c["l"] for c in got)


def atr_at(cs: list[dict], n: int, upto: float) -> Optional[float]:
    """Wilder's ATR(n) over the 30m candles that closed by `upto`."""
    return sc.atr_wilder([c for c in sorted(cs, key=lambda c: c["t"]) if c["t"] + TF_S <= upto], n)


def make_plan(c: dict, side: str, atr: float, at: float, r: dict) -> dict:
    """The plan from the signal candle `c` (closed at `at`)."""
    s = SGN[side]
    trig, struct = (c["h"], c["l"]) if side == "long" else (c["l"], c["h"])
    entry = rnd(trig + s * r["buffer_atr"] * atr)
    sl0 = struct if abs(entry - struct) <= r["r_cap"] else entry - s * r["r_cap"]
    return {"side": side, "set_at": at, "candle_t": c["t"], "close": c["c"], "trigger": trig, "struct_stop": struct, "atr": round(atr, 4),
            "buffer": round(r["buffer_atr"] * atr, 4), "entry": entry, "bracket_sl": rnd(sl0), "valid_until": at + r["valid_candles"] * TF_S,
            "status": "pending", "mode": "paper", "order_id": None, "bracket": False, "log": []}


def signal(close: float, box: tuple[float, float]) -> Optional[str]:
    hi, lo = box
    return "long" if close > hi else "short" if close < lo else None


def risk(fill: float, struct: float, cap: float) -> tuple[float, bool]:
    """(R, capped): |fill − structural stop|, capped at `cap` points (never under a tick)."""
    raw = abs(fill - struct)
    return (round(max(TICK, min(raw, cap)), 4), raw > cap)


def next_stop(p: dict, price_best: float, atr: Optional[float], r: dict) -> tuple[float, str]:
    """The stop the rules want now: (level, kind) — break-even at +be_r × R, the trail from +trail_r × R (best ∓ trail × ATR,
    never looser than break-even), else the current stop. Only ever tighter."""
    s, fill, R = SGN[p["side"]], p["fill_px"], p["r"]
    stop, kind = p["stop_px"], p.get("stop_kind") or "initial"
    gain = (price_best - fill) * s
    if gain >= r["trail_r"] * R and atr:
        cand = max(rnd(price_best - s * r["trail_atr"] * atr) * s, fill * s) * s
        if (cand - stop) * s > 0:
            return cand, "trail"
        return stop, kind
    if gain >= r["be_r"] * R and (fill - stop) * s > 0:
        return fill, "break-even"
    return stop, kind


def unit_pnl(u: dict, px: Optional[float]) -> Optional[float]:
    return None if px is None else (px - u["entry_px"]) * SGN[u["side"]] * u["size"] * u["contract_value"]


# --- the store ------------------------------------------------------------------------------------------------------------------------

_JSON = ("signals_json", "plan_json", "plans_json", "rules_json", "stop_log", "events_json", "sl_log", "sl_order_ids", "tp_order_ids", "entry_order_ids")


def _dec(r) -> dict:
    d = dict(r)
    for k in _JSON:
        if k in d:
            try:
                d[k] = json.loads(d[k]) if d[k] else ({} if k in ("plan_json", "rules_json") else [])
            except ValueError:
                d[k] = {} if k in ("plan_json", "rules_json") else []
    return d


def _enc(kw: dict) -> dict:
    return {k: (json.dumps(v) if isinstance(v, (dict, list)) else v) for k, v in kw.items()}


def day_row(day: str) -> Optional[dict]:
    with get_db() as conn:
        r = conn.execute("SELECT * FROM crypto_gold_days WHERE day = ?", (day,)).fetchone()
    return _dec(r) if r else None


def day_rows(where: str = "1", args: tuple = ()) -> list[dict]:
    with get_db() as conn:
        return [_dec(r) for r in conn.execute(f"SELECT * FROM crypto_gold_days WHERE {where} ORDER BY day DESC", args).fetchall()]


def _day_set(day: str, **kw) -> None:
    kw = _enc({**kw, "updated": _now()})
    with get_db() as conn:
        conn.execute(f"UPDATE crypto_gold_days SET {', '.join(f'{k} = ?' for k in kw)} WHERE day = ?", (*kw.values(), day))


def positions(where: str = "1", args: tuple = (), order: str = "id DESC") -> list[dict]:
    with get_db() as conn:
        return [_dec(r) for r in conn.execute(f"SELECT * FROM crypto_gold_positions WHERE {where} ORDER BY {order}", args).fetchall()]


def open_position() -> Optional[dict]:
    ps = positions("state = 'open'", order="id")
    return ps[0] if ps else None


def _pos_set(pid: int, **kw) -> None:
    kw = _enc(kw)
    with get_db() as conn:
        conn.execute(f"UPDATE crypto_gold_positions SET {', '.join(f'{k} = ?' for k in kw)} WHERE id = ?", (*kw.values(), pid))


def units(where: str = "1", args: tuple = (), order: str = "id DESC") -> list[dict]:
    with get_db() as conn:
        return [dict(r) for r in conn.execute(f"SELECT * FROM crypto_gold_trades WHERE {where} ORDER BY {order}", args).fetchall()]


def _unit_set(uid: int, **kw) -> None:
    kw = _enc(kw)
    with get_db() as conn:
        conn.execute(f"UPDATE crypto_gold_trades SET {', '.join(f'{k} = ?' for k in kw)} WHERE id = ?", (*kw.values(), uid))


def _ids(v) -> list:
    return dx._ids(v)


# --- the engine (one instance per app: the service thread and the routes share it) ---------------------------------------------------

class GoldBreakout(dh.DeltaErrors):
    def __init__(self, state=None, client: Optional[feed.DeltaClient] = None, private: Optional[Callable[[], dx.Client]] = None,
                 clock: Callable[[], float] = _time.time, notify: Optional[Callable[[str, str], bool]] = None):
        self.state = state
        self.client = client or feed.DeltaClient()
        self.private = private or dx.Client
        self.clock = clock
        self._notify = notify
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.candles: list[dict] = []
        self.candles_bar: Optional[int] = None     # the last 30m close the candles were read after
        self.candles_at = 0.0
        self.quote: dict = {}
        self.product: Optional[dict] = None
        self.real_error: Optional[dict] = None
        self.last_error: Optional[str] = None
        self.running = False

    ERR_NAME = "Gold breakout"

    def send(self, key: str, lines: list[str]) -> bool:
        if not switches().get("telegram"):
            return False
        if self._notify is not None:
            return bool(self._notify(key, "\n".join(lines)))
        if self.state is None:
            return False
        from backend.crypto import signals as sg
        try:
            n = sg.notifier(self.state.config)
            return bool(getattr(n, "ready", False) and n.send(key, sg.KIND, "\n".join(escape(x) for x in lines)))
        except Exception:
            logger.exception("🥇 Gold Telegram failed")
            return False

    # market data (Delta public)
    def prod(self) -> dict:
        """{id, contract_value, tick}: XAUTUSD resolved by symbol (cached), else the defaults."""
        if self.product is None:
            try:
                res = self.client.get(pb.PRODUCT_URL.format(symbol=SYMBOL), {}, timeout=sc.TICKER_TIMEOUT_S).get("result") or {}
                self.product = {"id": int(res.get("id") or PRODUCT_ID), "contract_value": _f(res.get("contract_value")) or CONTRACT_XAUT,
                                "tick": _f(res.get("tick_size")) or TICK}
            except Exception:
                return {"id": PRODUCT_ID, "contract_value": CONTRACT_XAUT, "tick": TICK}
        return self.product

    def read_quote(self, now: float) -> Optional[dict]:
        try:
            res = self.client.get(pb.TICKER_URL.format(symbol=SYMBOL), {}, timeout=sc.TICKER_TIMEOUT_S).get("result") or {}
        except Exception as exc:
            self.last_error = f"XAUT ticker: {type(exc).__name__}: {dh.clean_error(str(exc))[:100]}"
            return None
        q = res.get("quotes") or {}
        out = {"mark": _f(res.get("mark_price")) or _f(res.get("close")), "bid": _f(q.get("best_bid")), "ask": _f(q.get("best_ask")), "at": now}
        if out["mark"] is None:
            self.last_error = "XAUT ticker: no price"
            return None
        self.error_cleared(now)
        self.quote = out
        return out

    def read_candles(self, now: float, r: dict, force: bool = False) -> list[dict]:
        """Today's 30m candles + enough history for the ATR, read again after each 30m close."""
        bar = int(now // TF_S)
        have_last = any(c["t"] == (bar - 1) * TF_S for c in self.candles)
        if not force and self.candles_bar == bar and self.candles and (have_last or now - self.candles_at < CANDLE_RETRY_S):
            return self.candles
        try:
            cs = self.client.candles(SYMBOL, TF, int(now) - TF_S * (r["atr_len"] * 4 + 60), int(now))
        except Exception as exc:
            self.last_error = f"XAUT candles: {type(exc).__name__}: {dh.clean_error(str(exc))[:100]}"
            return self.candles
        self.candles, self.candles_bar, self.candles_at = cs, bar, now
        try:                                            # kept (never deleted): the day chart survives a restart
            feed.upsert(SYMBOL, TF, cs)
        except Exception:
            logger.debug("🥇 Gold: candles not stored", exc_info=True)
        return cs

    def mode_now(self) -> str:
        return "real" if switches().get("real") and dx.keys_state()["ready"] else "paper"

    def _real_failed(self, now: float, what: str, exc: dx.DeltaError) -> None:
        self.real_error = {"at": now, "reason": exc.reason, "what": what, "auth": exc.auth}
        logger.warning("🥇 Gold: Delta real %s failed (%s)", what, exc.reason)
        self.send(f"goldbrk|realerr|{int(now)}", [f"🥇 Gold · Delta real: {exc.reason} · " + ("paper used" if what == "entry" else
                                                                                          "exit not done, the position is still open")])

    # the step (every 2 s while enabled or a position is open)
    def step(self, now: Optional[float] = None) -> dict:
        now = self.clock() if now is None else float(now)
        with self._lock:
            out: dict = {"exits": [], "events": []}
            sw = switches()
            p = open_position()
            q = None
            if p or sw["enabled"]:
                d = day_row(ist(now).date().isoformat())
                pending = bool(d and (d.get("plan_json") or {}).get("status") == "pending")
                if p or pending or now - float(self.quote.get("at") or 0) >= QUOTE_IDLE_S:
                    q = self.read_quote(now)
                self.read_candles(now, p.get("rules_json") if p and p.get("rules_json") else rules())
            if p:
                out["exits"] = self.watch(p, now, q)
            if not sw["enabled"]:
                return out
            self.run_day(ist(now).date().isoformat(), now, q, sw, out)
            return out

    def run_day(self, day: str, now: float, q: Optional[dict], sw: dict, out: dict) -> None:
        r = rules()
        d = day_row(day)
        if d is None:
            if now < at_ist(day, r["box_start"]):
                return
            wd = ist(now).weekday()
            mode = self.mode_now()
            status, reason = ("off", f"{DAYS_LONG[wd]} · day off") if not r["days"][wd] else ("waiting", None)
            if sw.get("kill") and status == "waiting":
                status, reason = "no_trade", "kill switch on · no trade"
            with get_db() as conn:
                conn.execute("INSERT OR IGNORE INTO crypto_gold_days (day, mode, status, reason, rules_json, signals_json, plans_json, "
                             "decided_at, updated) VALUES (?,?,?,?,?,?,?,?,?)",
                             (day, mode, status, reason, json.dumps(r), "[]", "[]", now if status != "waiting" else None, now))
            if status != "waiting":
                self.send(f"goldbrk|day|{day}", [f"🥇 Gold · {ist(now):%a} {ist(now).day} {ist(now):%b}", reason])
                out["events"].append(status)
                return
            d = day_row(day)
        if d["status"] not in ("waiting", "plan"):
            return
        rj = d.get("rules_json") or r
        if sw.get("kill"):
            self.end_day(d, now, "no_trade", "kill switch on · no trade")
            return
        cs = self.candles
        if d.get("box_hi") is None:
            box = box_of(cs, day, rj, now)
            if box is None:
                if now >= at_ist(day, rj["sig_last"]) + TF_S:
                    self.end_day(d, now, "no_trade", "no box (the box candles never came) · no trade")
                return
            _day_set(day, box_hi=box[0], box_lo=box[1])
            d["box_hi"], d["box_lo"] = box
            out["events"].append("box")
        plan = d.get("plan_json") or {}
        if plan.get("status") == "pending" and plan.get("mode") == "real":
            if self.poll_entry(d, plan, now, out):
                return
        if plan.get("status") == "pending" and now >= plan["valid_until"]:
            self.expire(d, plan, now)
            return
        done = {round(float(s["at"])) for s in d.get("signals_json") or []}
        for T in signal_times(day, rj):
            if T > now or round(T) in done:
                continue
            if now - T > LATE_S:                             # the app was off at that close: never traded late
                self.on_signal(d, T, None, None, now, rj, "missed (the app was off)")
            else:
                c = next((x for x in cs if x["t"] == T - TF_S), None)
                if c is None:
                    break                                    # the candle API lags a moment: next tick
                self.on_signal(d, T, c, atr_at(cs, rj["atr_len"], T), now, rj)
            d = day_row(day)
            if d["status"] not in ("waiting", "plan"):
                return
            plan = d.get("plan_json") or {}
        if plan.get("status") == "pending" and plan.get("mode") == "paper" and q:
            px = q["mark"]
            if (px - plan["entry"]) * SGN[plan["side"]] >= 0:
                fill = (q["ask"] if plan["side"] == "long" else q["bid"]) or px
                self.open_position(d, plan, now, fill, None, None, out)
                return
        sigs = d.get("signals_json") or []
        if not plan and len(sigs) >= len(signal_times(day, rj)):
            closes = " / ".join(ampm(ist(s["at"])) for s in sigs)
            self.end_day(d, now, "no_trade", f"no close outside the box at {closes} · no trade")

    def on_signal(self, d: dict, T: float, c: Optional[dict], atr: Optional[float], now: float, rj: dict, why: str = "no candle / ATR") -> None:
        day = d["day"]
        box = (d["box_hi"], d["box_lo"])
        sigs = list(d.get("signals_json") or [])
        plan = d.get("plan_json") or {}
        lab = ampm(ist(T))
        if c is None or atr is None:
            sigs.append({"at": T, "close": None, "side": None, "verdict": why})
            _day_set(day, signals_json=sigs)
            return
        side = signal(c["c"], box)
        ent = {"at": T, "close": c["c"], "high": c["h"], "low": c["l"], "side": side}
        if side is None:
            ent["verdict"] = "inside the box"
        elif plan.get("status") == "pending" and plan["side"] == side:
            ent["verdict"] = "same side · plan kept"
        else:
            ent["verdict"] = ("flip → " if plan.get("status") == "pending" else "") + f"{'above' if side == 'long' else 'below'} box → {side.upper()}"
            new = make_plan(c, side, atr, T, rj)
            if plan.get("status") == "pending":
                self.cancel_entry(plan, now, "flipped")
                plans = list(d.get("plans_json") or []) + [{**plan, "status": "flipped", "ended_at": now}]
                _day_set(day, plans_json=plans)
            new = self.place_entry(new, now, rj)
            _day_set(day, plan_json=new, status="plan")
            self.send(f"goldbrk|plan|{day}|{int(T)}", [f"🥇 Gold · {new['mode'].upper()} · {'flip · ' if ent['verdict'].startswith('flip') else ''}"
                                                       f"{side.upper()} plan at {lab}",
                                                       f"close {fmt(c['c'], 2)} {'>' if side == 'long' else '<'} box {fmt(box[0] if side == 'long' else box[1], 2)} · "
                                                       f"entry {fmt(new['entry'], 2)} (trigger {fmt(new['trigger'], 2)} {'+' if side == 'long' else '−'} "
                                                       f"{fmt(new['buffer'], 2)}) · stop {fmt(new['struct_stop'], 2)}",
                                                       f"valid until {ampm(ist(new['valid_until']))}"])
        sigs.append(ent)
        _day_set(day, signals_json=sigs)

    # the resting entry on Delta (REAL plans)
    def place_entry(self, plan: dict, now: float, r: dict) -> dict:
        if self.mode_now() != "real":
            return plan
        pr = self.prod()
        side = "buy" if plan["side"] == "long" else "sell"
        c = self.private()
        log = []
        try:
            try:
                o = c.stop_entry(pr["id"], r["size"], side, plan["entry"], bracket_sl=plan["bracket_sl"])
                plan["bracket"] = True
                log.append(f"stop entry {fmt(plan['entry'], 2)} + bracket SL {fmt(plan['bracket_sl'], 2)} ✓")
            except dx.DeltaError as exc:
                if exc.auth:
                    raise
                log.append(f"bracket on the entry rejected: {exc.reason}")
                o = c.stop_entry(pr["id"], r["size"], side, plan["entry"])
                log.append(f"stop entry {fmt(plan['entry'], 2)} ✓ (the stop goes on after the fill)")
        except dx.DeltaError as exc:
            self._real_failed(now, "entry", exc)
            plan["log"] = log + [f"stop entry rejected: {exc.reason} · paper used"]
            return plan
        plan.update({"mode": "real", "order_id": o.get("id"), "log": log, "size": r["size"]})
        return plan

    def cancel_entry(self, plan: dict, now: float, why: str) -> None:
        if plan.get("mode") != "real" or plan.get("order_id") is None:
            return
        try:
            self.private().cancel(plan["order_id"], self.prod()["id"])
            plan.setdefault("log", []).append(f"entry #{plan['order_id']} cancelled ({why}) ✓")
        except dx.DeltaError as exc:
            plan.setdefault("log", []).append(f"entry #{plan['order_id']} cancel failed ({why}): {exc.reason}")
            self.last_error = f"Gold entry cancel: {exc.reason}"

    def poll_entry(self, d: dict, plan: dict, now: float, out: dict) -> bool:
        """A REAL plan: did the resting entry fill on Delta? Then the position opens at Delta's fill."""
        if plan.get("order_id") is None:
            return False
        try:
            o = self.private().get_order(plan["order_id"]) or {}
        except dx.DeltaError as exc:
            self.last_error = f"Gold entry check: {exc.reason}"
            return False
        filled = int(float(o.get("size") or 0)) - int(float(o.get("unfilled_size") or 0))
        if o.get("state") == "closed" and filled > 0 and o.get("average_fill_price") not in (None, ""):
            self.open_position(d, plan, now, float(o["average_fill_price"]), filled, dx._num(o.get("paid_commission")), out)
            return True
        return False

    def expire(self, d: dict, plan: dict, now: float) -> None:
        self.cancel_entry(plan, now, "expired")
        plans = list(d.get("plans_json") or []) + [{**plan, "status": "expired", "ended_at": now}]
        why = (f"plan {plan['side'].upper()} at {ampm(ist(plan['set_at']))} · not filled by {ampm(ist(plan['valid_until']))} · no trade")
        _day_set(d["day"], plan_json={**plan, "status": "expired"}, plans_json=plans)
        self.end_day({**d, "plan_json": {**plan, "status": "expired"}}, now, "no_trade", why)

    def end_day(self, d: dict, now: float, status: str, why: str) -> None:
        plan = d.get("plan_json") or {}
        if plan.get("status") == "pending":
            self.cancel_entry(plan, now, "day ended")
            _day_set(d["day"], plan_json={**plan, "status": "cancelled"},
                     plans_json=list(d.get("plans_json") or []) + [{**plan, "status": "cancelled", "ended_at": now}])
        _day_set(d["day"], status=status, reason=why, decided_at=now)
        logger.info("🥇 Gold %s: %s", d["day"], why)
        self.send(f"goldbrk|day|{d['day']}", [f"🥇 Gold · {ist(now):%a} {ist(now).day} {ist(now):%b}", why])

    # the position
    def open_position(self, d: dict, plan: dict, now: float, fill: float, size: Optional[int], fees_in: Optional[float], out: dict) -> dict:
        rj = d.get("rules_json") or rules()
        pr = self.prod()
        cv, tick = pr["contract_value"], pr["tick"]
        total = int(size or plan.get("size") or rj["size"])
        a, b = split(total)
        side, s = plan["side"], SGN[plan["side"]]
        R, capped = risk(fill, plan["struct_stop"], rj["r_cap"])
        stop = rnd(fill - s * R, tick)
        target = rnd(fill + s * rj["target_r"] * R, tick)
        te = at_ist(d["day"], rj["time_exit"], 1)
        log = [[int(now), f"in {side.upper()} {total} @ {fmt(fill, 2)} · R {fmt(R, 2)}{' (capped)' if capped else ''} · stop {fmt(stop, 2)}"]]
        p = {"day": d["day"], "mode": plan.get("mode") or "paper", "side": side, "symbol": SYMBOL, "product_id": pr["id"], "contract_value": cv,
             "size": total, "size_a": a, "size_b": b, "entry_level": plan["entry"], "trigger_px": plan["trigger"], "struct_stop": plan["struct_stop"],
             "atr_in": plan["atr"], "entry_at": now, "fill_px": fill, "r": R, "r_capped": int(capped), "stop_px": stop, "stop_kind": "initial",
             "target_px": target if a else None, "best_px": fill, "atr_now": plan["atr"], "last_move_at": now, "time_exit_at": te, "state": "open",
             "stop_log": json.dumps(log), "events_json": json.dumps([[int(now), fill]]), "rules_json": json.dumps(rj), "usd_inr": float(rj["usd_inr"]),
             "entry_order_ids": json.dumps([plan["order_id"]] if plan.get("order_id") is not None else []), "sl_mode": None,
             "sl_order_ids": None, "tp_order_ids": None, "bracket_id": None, "delta_sl": None, "sl_log": None,
             "last_mark": fill, "last_bid": None, "last_ask": None, "last_at": now}
        if p["mode"] == "real":
            p.update(self.protect(plan, fill, total, a, stop, target, tick, now))
        with get_db() as conn:
            cur = conn.execute(f"INSERT INTO crypto_gold_positions ({', '.join(POS_COLS)}) VALUES ({', '.join('?' * len(POS_COLS))})",
                               tuple(p[k] for k in POS_COLS))
            pid = cur.lastrowid
            fees = [fees_in * u / total if fees_in else fee(fill, u, cv) for u in (a, b)]
            for unit, n, f_ in (("A", a, fees[0]), ("B", b, fees[1])):
                if n <= 0:
                    continue
                u = {"position_id": pid, "day": d["day"], "mode": p["mode"], "unit": unit, "side": side, "symbol": SYMBOL, "size": n,
                     "contract_value": cv, "entry_at": now, "entry_px": fill, "r": R, "stop_in": stop, "target_px": target if unit == "A" else None,
                     "fees_usd": round(f_, 4), "usd_inr": float(rj["usd_inr"]), "state": "open"}
                conn.execute(f"INSERT INTO crypto_gold_trades ({', '.join(UNIT_COLS)}) VALUES ({', '.join('?' * len(UNIT_COLS))})",
                             tuple(u[k] for k in UNIT_COLS))
        _day_set(d["day"], status="filled", plan_json={**plan, "status": "filled", "filled_at": now, "fill": fill}, position_id=pid, decided_at=now)
        logger.info("🥇 Gold %s: %s %s @ %s · R %s · stop %s", p["mode"], side, total, fill, R, stop)
        self.send(f"goldbrk|entry|{pid}", [f"🥇 Gold · {p['mode'].upper()} · {side.upper()} {total} XAUT contracts @ {fmt(fill, 2)}",
                                           f"R {fmt(R, 2)}{' (capped)' if capped else ''} · stop {fmt(stop, 2)} · "
                                           + (f"A {a} target {fmt(target, 2)} · " if a else "") + f"B {b} trails",
                                           f"time exit {ist(te).day} {ist(te):%b} {ampm(ist(te))}"])
        if p.get("sl_mode") == "app_watch":
            self.send(f"goldbrk|slalert|{pid}", [f"🥇 Gold · REAL: SL not on Delta — app watching (SL {fmt(stop, 2)})"])
        out["events"].append("entry")
        return {**p, "id": pid}

    def protect(self, plan: dict, fill: float, total: int, a: int, stop: float, target: float, tick: float, now: float) -> dict:
        """The REAL fill's stop + Unit A's take-profit on Delta (the bracket stop edited to the fill's R, else attach →
        standalone → app_watch)."""
        c, pid = self.private(), self.prod()["id"]
        exit_side = "sell" if plan["side"] == "long" else "buy"
        log = list(plan.get("log") or [])
        mode, sl_ids, tp_ids, delta_sl, bracket_id = None, [], [], None, None
        if plan.get("bracket"):
            mode, bracket_id, delta_sl = "bracket_entry", plan.get("order_id"), plan["bracket_sl"]
            if abs(stop - plan["bracket_sl"]) >= tick / 2:
                try:
                    c.edit_bracket(plan["order_id"], pid, stop, None)
                    log.append(f"bracket SL moved to the fill's R: {fmt(plan['bracket_sl'], 2)} → {fmt(stop, 2)} ✓")
                    delta_sl = stop
                except dx.DeltaError as exc:
                    log.append(f"bracket SL move rejected ({exc.reason}): {fmt(plan['bracket_sl'], 2)} stays · the app watches {fmt(stop, 2)}")
        else:
            try:
                res = c.attach_bracket(pid, stop, None)
                mode, bracket_id, delta_sl = "bracket_attach", (res or {}).get("id"), stop
                log.append(f"bracket attached ✓ SL {fmt(stop, 2)}")
            except dx.DeltaError as exc:
                log.append(f"bracket attach rejected: {exc.reason}")
                try:
                    o = c.stop_order(pid, total, exit_side, stop, "stop_loss_order")
                    mode, delta_sl = "standalone", stop
                    if o.get("id") is not None:
                        sl_ids.append(o["id"])
                    log.append(f"stop order ✓ SL {fmt(stop, 2)}")
                except dx.DeltaError as exc2:
                    mode = "app_watch"
                    log.append(f"stop order rejected: {exc2.reason} · SL not on Delta — app watching")
        if mode in ("bracket_entry", "bracket_attach"):
            try:
                for o in c.open_orders(pid):
                    if isinstance(o, dict) and o.get("stop_order_type") == "stop_loss_order" and o.get("id") is not None and o.get("id") != plan.get("order_id"):
                        sl_ids.append(o["id"])
            except dx.DeltaError as exc:
                log.append(f"bracket orders not read: {exc.reason}")
        if a > 0:
            try:
                o = c.limit_reduce(pid, a, exit_side, target)
                if o.get("id") is not None:
                    tp_ids.append(o["id"])
                log.append(f"Unit A take-profit ✓ {a} @ {fmt(target, 2)}")
            except dx.DeltaError as exc:
                log.append(f"Unit A take-profit rejected: {exc.reason} · the app watches the target")
        return {"sl_mode": mode, "sl_order_ids": json.dumps(sl_ids), "tp_order_ids": json.dumps(tp_ids),
                "bracket_id": None if bracket_id is None else str(bracket_id), "delta_sl": delta_sl,
                "sl_log": json.dumps(pb.sl_log_add([], now, log))}

    def open_units(self, p: dict) -> list[dict]:
        return units("position_id = ? AND state = 'open'", (p["id"],), order="unit")

    def watch(self, p: dict, now: float, q: Optional[dict], force: Optional[str] = None) -> list[dict]:
        """One tick of the open position: Delta-side fills (REAL), then time · stop · A's target, then the stop's move."""
        rj = p.get("rules_json") or rules()
        out: list[dict] = []
        if force is None and p["mode"] == "real" and dx.on_delta(p) and not p.get("exit_error"):
            out += self.delta_fills(p, now)
            if p["state"] == "closed":
                return out
        if q:
            px = q["mark"]
            best = max(p["best_px"], px) if p["side"] == "long" else min(p["best_px"], px)
            kw = {"last_mark": px, "last_bid": q.get("bid"), "last_ask": q.get("ask"), "last_at": now, "best_px": best}
            ev = p.get("events_json") or []
            if not ev or int(now) // 60 > int(ev[-1][0]) // 60:
                kw["events_json"] = ev + [[int(now), px]]
            if self.candles_bar is not None:
                a = atr_at(self.candles, rj["atr_len"], now)
                if a:
                    kw["atr_now"] = round(a, 4)
            _pos_set(p["id"], **kw)
            p.update(kw)
        us = self.open_units(p)
        if force:
            return out + self.close_units(p, us, now, force, q)
        if p.get("exit_error"):
            return out
        if now >= p["time_exit_at"]:
            return out + self.close_units(p, us, now, "time", q)
        if not q:
            return out
        s, px = SGN[p["side"]], q["mark"]
        app_stop = p["mode"] != "real" or not dx.on_delta(p) or p.get("delta_sl") is None or abs(float(p["delta_sl"]) - p["stop_px"]) > 1e-9
        if app_stop and (px - p["stop_px"]) * s <= 0:
            return out + self.close_units(p, us, now, "stop", q)
        if p["mode"] == "real" and pb.delta_guard(self, p, now, px, f"goldbrk:{p['id']}", "sell" if p["side"] == "long" else "buy",
                                                  sum(u["size"] for u in us), p.get("delta_sl") or p["stop_px"], (px - p["stop_px"]) * s <= 0,
                                                  _pos_set, f"🥇 Gold · REAL · #{p['id']}"):
            return out + self.close_units(p, us, now, "stop", q)
        ua = [u for u in us if u["unit"] == "A"]
        if ua and p.get("target_px") is not None and not (p["mode"] == "real" and _ids(p.get("tp_order_ids"))) and (px - p["target_px"]) * s >= 0:
            out += self.close_units(p, ua, now, "target", q)
            self.after_a(p, now)
            us = self.open_units(p)
            if not us:
                return out
        self.manage_stop(p, now, rj)
        return out

    def manage_stop(self, p: dict, now: float, rj: dict) -> Optional[str]:
        new, kind = next_stop(p, p["best_px"], p.get("atr_now"), rj)
        s = SGN[p["side"]]
        better = (new - p["stop_px"]) * s
        if better <= 0:
            return None
        new_kind = kind != (p.get("stop_kind") or "initial")
        if not new_kind and (better < MOVE_MIN_PTS or now - float(p.get("last_move_at") or 0) < MOVE_EVERY_S):
            return None
        old = p["stop_px"]
        where = ""
        if p["mode"] == "real" and dx.on_delta(p):
            try:
                dx.edit_sl(self.private(), {**p, "size": sum(u["size"] for u in self.open_units(p)), "delta_tp": None}, new)
                where = ", Delta ✓"
                p["delta_sl"] = new
            except dx.DeltaError as exc:
                where = f", Delta rejected: {exc.reason} · app watching"
        elif p["mode"] == "real":
            where = ", app"
        line = f"Stop {fmt(old, 1)} → {fmt(new, 1)} ({kind}{where})"
        log = list(p.get("stop_log") or []) + [[int(now), line]]
        kw = {"stop_px": new, "stop_kind": kind, "last_move_at": now, "stop_log": log, "delta_sl": p.get("delta_sl")}
        if kind == "break-even" and not p.get("be_at"):
            kw["be_at"] = now
        if kind == "trail" and not p.get("trail_at"):
            kw["trail_at"] = now
        _pos_set(p["id"], **kw)
        p.update(kw)
        logger.info("🥇 Gold #%s %s", p["id"], line)
        self.send(f"goldbrk|stop|{p['id']}|{int(now)}", [f"🥇 Gold · {p['mode'].upper()} · {line}"])
        return line

    def after_a(self, p: dict, now: float) -> None:
        """Unit A is out: the shared stop now covers B only (REAL: the stop order's size goes to B's)."""
        if p["mode"] != "real" or not dx.on_delta(p):
            return
        b = sum(u["size"] for u in self.open_units(p))
        if b <= 0:
            return
        ids = _ids(p.get("sl_order_ids"))
        log = []
        if ids:
            try:
                self.private().edit_stop(ids[0], p["product_id"], p.get("delta_sl") or p["stop_px"], b)
                log.append(f"stop size → {b} (Unit B) ✓")
            except dx.DeltaError as exc:
                log.append(f"stop size → {b} rejected: {exc.reason} (reduce-only: it closes only what is left)")
        else:
            log.append(f"stop covers the rest ({b}, reduce-only)")
        p["sl_log"] = pb.sl_log_add(p.get("sl_log"), now, log)
        _pos_set(p["id"], sl_log=p["sl_log"])

    def delta_fills(self, p: dict, now: float) -> list[dict]:
        """REAL: Delta's stop or Unit A's take-profit filled there? Then those units close at Delta's fill."""
        out: list[dict] = []
        try:
            c = self.private()
            for oid in _ids(p.get("tp_order_ids")):
                o = c.get_order(oid) or {}
                if self._filled(o):
                    ua = [u for u in self.open_units(p) if u["unit"] == "A"]
                    if ua:
                        p["sl_log"] = pb.sl_log_add(p.get("sl_log"), now, [f"Unit A target filled on Delta @ {fmt(float(o['average_fill_price']), 2)}"])
                        _pos_set(p["id"], sl_log=p["sl_log"], tp_order_ids=[])
                        p["tp_order_ids"] = []
                        out += [self.finish(p, u, now, "target_delta", float(o["average_fill_price"]), dx._num(o.get("paid_commission")), [oid])
                                for u in ua]
                        self.after_a(p, now)
            sl_ids = _ids(p.get("sl_order_ids"))
            hit = None
            for oid in sl_ids:
                o = c.get_order(oid) or {}
                if self._filled(o):
                    hit = (float(o["average_fill_price"]), dx._num(o.get("paid_commission")), [oid])
                    break
            if hit is None and not sl_ids:
                pos = c.position(p["product_id"])
                if pos.get("size") is not None and int(float(pos["size"])) == 0:
                    hit = (p.get("delta_sl") or p["stop_px"], None, [])
        except dx.DeltaError as exc:
            self.last_error = f"Gold #{p['id']} Delta order check: {exc.reason}"
            return out
        if hit:
            us = self.open_units(p)
            log = [f"stop filled on Delta @ {fmt(hit[0], 2)}"]
            for oid in _ids(p.get("tp_order_ids")):
                try:
                    c.cancel(oid, p["product_id"])
                    log.append(f"Unit A take-profit #{oid} cancelled ✓")
                except dx.DeltaError as exc:
                    log.append(f"Unit A take-profit #{oid} cancel failed: {exc.reason}")
            p["sl_log"] = pb.sl_log_add(p.get("sl_log"), now, log)
            _pos_set(p["id"], sl_log=p["sl_log"])
            n = sum(u["size"] for u in us) or 1
            out += [self.finish(p, u, now, "stop_delta", hit[0], None if hit[1] is None else hit[1] * u["size"] / n, hit[2]) for u in us]
        return out

    @staticmethod
    def _filled(o: dict) -> bool:
        n = int(float(o.get("size") or 0)) - int(float(o.get("unfilled_size") or 0))
        return o.get("state") == "closed" and n > 0 and o.get("average_fill_price") not in (None, "")

    def close_units(self, p: dict, us: list[dict], now: float, reason: str, q: Optional[dict]) -> list[dict]:
        """Closes `us` at the market (paper: the bid for a long, the ask for a short, the mark when missing). REAL: an exit
        of every unit cancels the resting stop / TP first."""
        if not us:
            return []
        q = q or {}
        exit_long = p["side"] == "long"
        px = (q.get("bid") if exit_long else q.get("ask")) or q.get("mark") or p.get("last_mark")
        if px is None:
            self.last_error = f"Gold #{p['id']}: no price to exit at"
            return []
        n = sum(u["size"] for u in us)
        fees_out, ids = None, []
        if p["mode"] == "real":
            c = self.private()
            everyone = n >= sum(u["size"] for u in self.open_units(p))
            if everyone:
                log = []
                rest = _ids(p.get("sl_order_ids")) + _ids(p.get("tp_order_ids"))
                for oid in rest:
                    try:
                        c.cancel(oid, p["product_id"])
                        log.append(f"cancelled #{oid} ✓")
                    except dx.DeltaError as exc:
                        log.append(f"cancel #{oid} failed: {exc.reason} · closing anyway")
                if not rest and dx.on_delta(p):
                    try:
                        c.cancel_all(p["product_id"])
                        log.append("cancelled the stop orders on the product ✓")
                    except dx.DeltaError as exc:
                        log.append(f"cancel all failed: {exc.reason} · closing anyway")
                p["sl_log"] = pb.sl_log_add(p.get("sl_log"), now, log)
                p["sl_mode"] = "app_watch" if p.get("sl_mode") else p.get("sl_mode")
                _pos_set(p["id"], sl_log=p["sl_log"], sl_mode=p["sl_mode"], sl_order_ids=[], tp_order_ids=[])
                p["sl_order_ids"], p["tp_order_ids"] = [], []
            try:
                f = c.fill(p["product_id"], n, "sell" if exit_long else "buy", px)
                px, ids, fees_out = f["px"], f["order_ids"], (f["fees"] or None)
            except dx.DeltaError as exc:
                self._real_failed(now, "exit", exc)
                _pos_set(p["id"], exit_error=exc.reason)
                p["exit_error"] = exc.reason
                return []
        return [self.finish(p, u, now, reason, px, None if fees_out is None else fees_out * u["size"] / n, ids) for u in us]

    def finish(self, p: dict, u: dict, now: float, reason: str, px: float, fees_out: Optional[float], ids: list) -> dict:
        if fees_out is None:
            fees_out = fee(px, u["size"], u["contract_value"])
        fees = float(u["fees_usd"] or 0) + fees_out
        pnl = (unit_pnl(u, px) or 0.0) - fees
        kw = {"exit_at": now, "exit_px": px, "exit_reason": reason, "fees_usd": round(fees, 4), "pnl_usd": round(pnl, 4),
              "pnl_inr": round(pnl * float(u["usd_inr"] or usd_inr()), 2), "exit_order_ids": json.dumps(ids), "state": "closed"}
        _unit_set(u["id"], **kw)
        u.update(kw)
        sg = "+" if pnl >= 0 else "−"
        logger.info("🥇 Gold %s #%s unit %s exit %s @ %s · P&L $%.2f", p["mode"], p["id"], u["unit"], reason, px, pnl)
        self.send(f"goldbrk|exit|{u['id']}", [f"🥇 Gold · {p['mode'].upper()} · Unit {u['unit']} out · {REASONS.get(reason, reason)}",
                                              f"{p['side'].upper()} {u['size']} · {fmt(u['entry_px'], 2)} → {fmt(px, 2)} · fees ${fees:.2f}",
                                              f"P&L {sg}${abs(pnl):,.2f} · {sg}₹{abs(kw['pnl_inr']):,.0f}"])
        if not self.open_units(p):
            _pos_set(p["id"], state="closed", exit_at=now, exit_reason=reason, exit_error=None)
            p.update({"state": "closed", "exit_at": now, "exit_reason": reason})
            us = units("position_id = ?", (p["id"],), order="unit")
            net = sum(float(x["pnl_usd"] or 0) for x in us)
            s2 = "+" if net >= 0 else "−"
            self.send(f"goldbrk|done|{p['id']}", [f"🥇 Gold · {p['mode'].upper()} · day {pb._dm(at_ist(p['day'], '12:00'))} · net {s2}${abs(net):,.2f}",
                                                  " · ".join(f"{x['unit']} {REASONS.get(x['exit_reason'], x['exit_reason'])}" for x in us)])
        return u

    # the owner's actions
    def exit_all(self, reason: str, now: Optional[float] = None) -> list[dict]:
        now = self.clock() if now is None else float(now)
        with self._lock:
            p = open_position()
            if p is None:
                return []
            q = self.read_quote(now) or self.quote or None
            res = self.watch(p, now, q, force=reason)
            return [{"id": u["id"], "unit": u["unit"], "closed": True} for u in res] or [{"id": p["id"], "closed": False,
                                                                                         "why": self.last_error or "not closed"}]

    def kill(self, now: Optional[float] = None) -> None:
        now = self.clock() if now is None else float(now)
        with self._lock:
            self.exit_all("kill", now)
            d = day_row(ist(now).date().isoformat())
            if d and d["status"] in ("waiting", "plan"):
                self.end_day(d, now, "no_trade", "kill switch · plan cancelled · no trade")

    def edit_sl(self, pid: int, price: float, now: Optional[float] = None) -> dict:
        """Moves the open REAL position's shared stop (long: below the mark · short: above). {ok, reason, sl}."""
        now = self.clock() if now is None else float(now)
        with self._lock:
            p = open_position()
            if p is None or p["id"] != int(pid):
                raise ValueError(f"no open position #{pid}")
            if p["mode"] != "real" or not p.get("sl_mode"):
                raise ValueError("the SL box is for REAL positions (paper: the app watches the rules)")
            new = rnd(float(price), self.prod()["tick"])
            mark, s = p.get("last_mark"), SGN[p["side"]]
            if new <= 0:
                raise ValueError("the SL must be above 0")
            if mark is not None and (mark - new) * s <= 0:
                raise ValueError(f"a {p['side']}'s SL must be {'below' if s > 0 else 'above'} the mark ({fmt(mark, 2)})")
            old = p["stop_px"]
            try:
                dx.edit_sl(self.private(), {**p, "size": sum(u["size"] for u in self.open_units(p)), "delta_tp": None}, new)
            except dx.DeltaError as exc:
                _pos_set(p["id"], sl_log=pb.sl_log_add(p.get("sl_log"), now, [f"SL {dx.money(old)} → {dx.money(new)} rejected: {exc.reason}"]))
                return {"ok": False, "reason": exc.reason, "sl": old}
            where = "Delta ✓" if dx.on_delta(p) else "app"
            _pos_set(p["id"], stop_px=new, delta_sl=new if dx.on_delta(p) else p.get("delta_sl"), last_move_at=now,
                     stop_log=list(p.get("stop_log") or []) + [[int(now), f"Stop {fmt(old, 1)} → {fmt(new, 1)} (by hand, {where})"]],
                     sl_log=pb.sl_log_add(p.get("sl_log"), now, [f"SL {dx.money(old)} → {dx.money(new)} ({where})"]))
            return {"ok": True, "reason": None, "sl": new}

    def set_switch(self, name: str, on: bool, confirm: bool = False) -> dict:
        if name not in SWITCHES:
            raise ValueError(f"switch must be one of {list(SWITCHES)}")
        s = switches()
        if name == "real" and on:
            if not dx.keys_state()["ready"]:
                raise ValueError("Real needs DELTA_API_KEY and DELTA_API_SECRET in .env")
            if not confirm:
                raise ValueError("turning Real on needs confirm: true")
        if name == "paper":
            if not on and not s.get("real"):
                raise ValueError("paper is on whenever Real is off: turn Real on instead")
            name, on = "real", not on
        s[name] = bool(on)
        s.pop("paper", None)
        _save("switches", s)
        logger.info("🥇 Gold switch %s → %s", name, "on" if on else "off")
        if name == "kill" and on:
            self.kill()
        if name == "enabled" and not on:              # switched off: an unfilled plan is cancelled (its resting entry too)
            now = self.clock()
            d = day_row(ist(now).date().isoformat())
            if d and d["status"] in ("waiting", "plan") and (d.get("plan_json") or {}).get("status") == "pending":
                self.end_day(d, now, "no_trade", "switched off · plan cancelled · no trade")
        self._wake.set()
        return switches()

    # the thread (inside the crypto services: BP_NO_CRYPTO=1 keeps it stopped)
    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="crypto-goldbrk", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                act = switches()["enabled"] or open_position() is not None
            except Exception:
                act = False
            self.running = act
            if act:
                try:
                    self.step()
                except Exception as exc:
                    if dh.db_locked(exc):               # the weekly archive holds the database: retry next tick
                        logger.debug("🥇 Gold step: database busy (%s); retrying next tick", exc)
                    else:
                        self.last_error = f"{type(exc).__name__}: {dh.clean_error(str(exc))[:160]}"
                        logger.exception("🥇 Gold step failed")
                self.error_watch()
            self._wake.wait(WATCH_S if act else 30)
            self._wake.clear()


# --- the views ---------------------------------------------------------------------------------------------------------------------

def health(svc, now: float) -> dict:
    info = svc.error_info() if svc is not None and hasattr(svc, "error_info") else None
    return {"running": bool(svc and svc.running), "last_error": info, "line": dh.health_line(info, now, WATCH_S)}


def plan_view(d: Optional[dict], r: dict, now: float) -> dict:
    """Today's plan card: the rows {key, label, value, ok}."""
    rj = (d or {}).get("rules_json") or r
    rows = []
    box = (d or {}).get("box_hi")
    bl = f"Box ({ampm(rj['box_start']).replace(' AM', '').replace(' PM', '')}–{ampm(rj['box_end']).replace(' AM', '').replace(' PM', '')} candle)"
    rows.append({"key": "box", "label": bl, "value": f"{fmt(d['box_lo'], 2)} – {fmt(box, 2)}" if box is not None
                 else ("day off" if (d or {}).get("status") == "off" else f"after {ampm(rj['box_end'])}"), "ok": True if box is not None else None})
    sigs = {round(float(s["at"])): s for s in (d or {}).get("signals_json") or []}
    day = (d or {}).get("day") or ist(now).date().isoformat()
    for T in signal_times(day, rj):
        s = sigs.get(round(T))
        lab = ampm(ist(T)).replace(" AM", "").replace(" PM", "")
        rows.append({"key": f"sig{int(T)}", "label": f"{lab} close", "value": "—" if not s else
                     (f"{fmt(s['close'], 2)} · {s['verdict']}" if s.get("close") is not None else s["verdict"]),
                     "ok": None if not s else (True if s.get("side") else False)})
    plan = (d or {}).get("plan_json") or {}
    if plan:
        sg = "+" if plan["side"] == "long" else "−"
        rows.append({"key": "entry", "label": f"Entry level · trigger {sg} {fmt(rj['buffer_atr'], 2).rstrip('0').rstrip('.')}×ATR",
                     "value": f"{fmt(plan['trigger'], 2)} {sg} {fmt(plan['buffer'], 2)} = {fmt(plan['entry'], 2)}", "ok": True})
        pts = abs(plan["entry"] - plan["struct_stop"])
        rows.append({"key": "stop", "label": f"Structural stop (candle {'low' if plan['side'] == 'long' else 'high'})",
                     "value": f"{fmt(plan['struct_stop'], 2)} · {fmt(pts, 1)} pts (cap {fmt(rj['r_cap'], 0)})", "ok": pts <= rj["r_cap"]})
        rows.append({"key": "valid", "label": "Plan valid until", "value": ampm(ist(plan["valid_until"])), "ok": now < plan["valid_until"] or plan["status"] != "pending"})
    st_ = (d or {}).get("status") or "waiting"
    val = {"waiting": "waiting for the box / a signal", "plan": f"{plan.get('side', '').upper()} plan · waiting for {fmt(plan.get('entry'), 2)}",
           "filled": f"filled {ampm(ist(plan['filled_at']))} @ {fmt(plan.get('fill'), 2)}" if plan.get("filled_at") else "filled",
           "no_trade": (d or {}).get("reason") or "no trade", "off": (d or {}).get("reason") or "day off"}.get(st_, st_)
    rows.append({"key": "status", "label": "Status", "value": val, "ok": True if st_ in ("plan", "filled") else False if st_ in ("no_trade", "off") else None})
    return {"rows": rows, "plan": plan or None, "status": st_, "mode": (plan or {}).get("mode") or (d or {}).get("mode"),
            "log": [x for x in plan.get("log") or []][-4:]}


def chart_view(svc, d: Optional[dict], p: Optional[dict], r: dict, now: float) -> dict:
    """The day chart: the 30m candles from the box start (at most 44), the box band, the plan / position lines, the trail path."""
    day = (p or {}).get("day") or (d or {}).get("day") or ist(now).date().isoformat()
    rj = (d or {}).get("rules_json") or r
    t0 = at_ist(day, rj["box_start"])
    cs = [c for c in (svc.candles if svc else []) if c["t"] >= t0][:44]
    if not cs:                                          # the thread has not read them yet (a restart): the stored ones
        try:
            cs = feed.load(SYMBOL, TF, start=int(t0), limit=44)
        except Exception:
            cs = []
    out = {"day_label": f"{ist(t0):%a} {ist(t0).day} {ist(t0):%b}",
           "candles": [{"t": c["t"], "label": ampm(ist(c["t"])).replace(" AM", "").replace(" PM", ""), "o": c["o"], "h": c["h"], "l": c["l"], "c": c["c"]}
                       for c in cs], "box": None, "lines": [], "trail": [], "signals": []}
    if d and d.get("box_hi") is not None:
        out["box"] = {"hi": d["box_hi"], "lo": d["box_lo"], "label": f"box {fmt(d['box_lo'], 2)} – {fmt(d['box_hi'], 2)}"}
    for s in (d or {}).get("signals_json") or []:
        if s.get("side"):
            out["signals"].append({"t": s["at"] - TF_S, "label": f"signal: close {fmt(s['close'], 2)} {'>' if s['side'] == 'long' else '<'} box"})
    plan = (d or {}).get("plan_json") or {}
    if p:
        s, R = SGN[p["side"]], p["r"]
        out["lines"] = [{"k": "entry", "v": p["fill_px"], "label": f"entry {fmt(p['fill_px'], 2)}", "c": "warn"},
                        {"k": "stop", "v": p["stop_px"], "label": f"stop {fmt(p['stop_px'], 2)} ({p.get('stop_kind') or 'initial'})", "c": "bad"},
                        {"k": "be", "v": p["fill_px"] + s * rj["be_r"] * R, "label": f"+{fmt(rj['be_r'], 1)}R {fmt(p['fill_px'] + s * rj['be_r'] * R, 2)} · stop → entry", "c": "violet"},
                        {"k": "t", "v": p["fill_px"] + s * rj["target_r"] * R, "label": f"+{fmt(rj['target_r'], 1)}R {fmt(p['fill_px'] + s * rj['target_r'] * R, 2)} · Unit A target", "c": "ok"}]
        if rj["trail_r"] != rj["target_r"]:
            out["lines"].append({"k": "tr", "v": p["fill_px"] + s * rj["trail_r"] * R, "label": f"+{fmt(rj['trail_r'], 1)}R · trail starts", "c": "ok"})
        out["trail"] = [{"t": x[0], "v": _stop_from(x[1])} for x in (p.get("stop_log") or []) if _stop_from(x[1]) is not None]
    elif plan:
        out["lines"] = [{"k": "entry", "v": plan["entry"], "label": f"entry {fmt(plan['entry'], 2)} ({plan['side']} plan)", "c": "warn"},
                        {"k": "stop", "v": plan["struct_stop"], "label": f"stop {fmt(plan['struct_stop'], 2)}", "c": "bad"}]
    return out


def _stop_from(line: str) -> Optional[float]:
    """'Stop 3,986.0 → 3,995.6 (…)' → 3995.6; 'in LONG … stop 3,986.00' → 3986.0."""
    try:
        if "→" in line:
            return float(line.split("→")[1].strip().split(" ")[0].replace(",", ""))
        if " stop " in line:
            return float(line.rsplit(" stop ", 1)[1].split(" ")[0].replace(",", ""))
    except (ValueError, IndexError):
        return None
    return None


def position_view(p: dict, now: float) -> dict:
    us = units("position_id = ?", (p["id"],), order="unit")
    mark = p.get("last_mark")
    k = float(p.get("usd_inr") or usd_inr())
    rows, tot = [], 0.0
    for u in us:
        if u["state"] == "closed":
            g = float(u["pnl_usd"] or 0)
            rows.append({"unit": u["unit"], "size": u["size"], "role": "target" if u["unit"] == "A" else "trail", "state": "closed",
                         "text": f"closed {ampm(ist(u['exit_at']))} @ {fmt(u['exit_px'], 2)} · {REASONS.get(u['exit_reason'], u['exit_reason'])}",
                         "pnl_usd": round(g, 2)})
        else:
            g = (unit_pnl(u, mark) or 0.0) - float(u["fees_usd"] or 0) - fee(mark or u["entry_px"], u["size"], u["contract_value"])
            rows.append({"unit": u["unit"], "size": u["size"], "role": "target" if u["unit"] == "A" else "trail", "state": "open",
                         "text": f"open · now {fmt(mark, 2)}" + (f" · target {fmt(u['target_px'], 2)}" if u.get("target_px") else ""),
                         "pnl_usd": round(g, 2)})
        tot += g
    s = SGN[p["side"]]
    rj = p.get("rules_json") or {}
    kind = p.get("stop_kind") or "initial"
    return {"id": p["id"], "mode": p["mode"], "side": p["side"], "day": p["day"], "entered_label": ampm(ist(p["entry_at"])), "fill_px": p["fill_px"],
            "entry_level": p["entry_level"], "r": p["r"], "r_capped": bool(p.get("r_capped")), "size": p["size"], "size_a": p["size_a"],
            "size_b": p["size_b"], "units": rows, "mark": mark, "best_px": p["best_px"], "stop_px": p["stop_px"], "stop_kind": kind,
            "stop_label": f"{fmt(p['stop_px'], 2)} · " + {"initial": "initial (fill ∓ R)", "break-even": "break-even (entry)",
                                                        "trail": f"trailing ({fmt(rj.get('trail_atr'), 1)}×ATR)"}.get(kind, kind),
            "target_px": p.get("target_px"), "atr_now": p.get("atr_now"),
            "gain_r": None if mark is None or not p["r"] else round((mark - p["fill_px"]) * s / p["r"], 2),
            "stop_log": [{"label": ampm(ist(x[0])), "text": x[1]} for x in (p.get("stop_log") or [])[-8:] if isinstance(x, list) and len(x) == 2],
            "pnl_usd": round(tot, 2), "pnl_inr": round(tot * k, 0), "time_exit_label": f"{ist(p['time_exit_at']):%a} {ist(p['time_exit_at']).day} "
            f"{ist(p['time_exit_at']):%b} {ampm(ist(p['time_exit_at']))}", "time_exit_in": _in(p["time_exit_at"] - now),
            "exit_error": p.get("exit_error"), **pb.sl_view({**p, "delta_tp": None})}


def state(svc: Optional[GoldBreakout] = None, now: Optional[float] = None) -> dict:
    now = _now() if now is None else float(now)
    r, sw = rules(), switches()
    keys = dx.keys_state()
    day = ist(now).date().isoformat()
    d = day_row(day)
    p = open_position()
    q = (svc.quote if svc else {}) or {}
    atr = atr_at(svc.candles, r["atr_len"], now) if svc and svc.candles else None
    a, b = split(r["size"])
    wd = ist(now).weekday()
    box_t = at_ist(day, r["box_start"]) if now < at_ist(day, r["box_start"]) else at_ist(day, r["box_start"], 1)
    pd = day_row(p["day"]) if p and p["day"] != day else d
    return {"now": now, "now_label": _dmt(now), "switches": sw, "keys": keys, "mode": "real" if sw["real"] and keys["ready"] else "paper",
            "rules": r, "defaults": defaults(), "days": list(DAYS), "split": {"a": a, "b": b, "label": f"A {a} · B {b}" if a else f"A skipped · B {b}"},
            "price": q.get("mark"), "bid": q.get("bid"), "ask": q.get("ask"), "atr": None if atr is None else round(atr, 2),
            "quote_label": _dmt(q["at"]) if q.get("at") else None, "symbol": SYMBOL, "product": svc.product if svc else None,
            "day_label": f"{ist(now):%a} {ist(now).day} {ist(now):%b}", "day_on": bool(r["days"][wd]), "day_name": DAYS[wd],
            "box_label": ampm(r["box_end"]), "signals_label": " / ".join(ampm(ist(t)) for t in signal_times(day, r)),
            "next_box_label": f"{'today' if ist(box_t).date() == ist(now).date() else 'tomorrow'} {ampm(ist(box_t))}",
            "time_exit_label": ampm(r["time_exit"]), "plan": plan_view(d, r, now), "chart": chart_view(svc, pd, p, r, now),
            "position": position_view(p, now) if p else None, "usd_inr": usd_inr(), "contract": CONTRACT_XAUT,
            "fee": {"pct": FEE_PCT, "gst_pct": GST_ON_FEES_PCT, "verified": FEE_VERIFIED},
            "sl_alerts": ["SL not on Delta — app watching"] if p and p["mode"] == "real" and p.get("sl_mode") == "app_watch" else [],
            "real_error": ({**svc.real_error, "at_label": _dmt(svc.real_error["at"])} if svc and svc.real_error else None),
            "health": health(svc, now)}


def _period(mode: str, days_n: int, now: float) -> tuple[list[dict], list[dict]]:
    since = ist(now - max(1, int(days_n)) * 86400).date().isoformat()
    w, a = "day >= ?", [since]
    if mode in ("paper", "real"):
        w += " AND mode = ?"
        a.append(mode)
    return units(w, tuple(a)), day_rows(w + " AND status IN ('no_trade', 'off')", tuple(a))


def totals(us: list[dict], ds: list[dict]) -> dict:
    c = [u for u in us if u["state"] == "closed"]
    o = [u for u in us if u["state"] != "closed"]
    p = [float(u["pnl_usd"] or 0) for u in c]
    won = sum(1 for x in p if x > 0)
    why = [u.get("exit_reason") for u in c]
    return {"trades": len({u["position_id"] for u in c}), "units": len(c), "open": len(o), "won": won, "lost": sum(1 for x in p if x <= 0),
            "win_pct": round(won / len(c) * 100, 1) if c else None, "net_usd": round(sum(p), 2),
            "net_inr": round(sum(float(u["pnl_inr"] or 0) for u in c), 0), "fees_usd": round(sum(float(u["fees_usd"] or 0) for u in c), 2),
            "avg_usd": round(sum(p) / len(c), 2) if c else None, "best_usd": round(max(p), 2) if p else None,
            "worst_usd": round(min(p), 2) if p else None, "stops": sum(1 for x in why if x in ("stop", "stop_delta")),
            "targets": sum(1 for x in why if x in ("target", "target_delta")), "time_exits": sum(1 for x in why if x == "time"),
            "no_trade_days": sum(1 for d in ds if d["status"] == "no_trade"),
            "open_unreal_usd": round(sum(unit_pnl(u, _last(u)) or 0.0 for u in o), 2), "open_fees_usd": round(sum(float(u["fees_usd"] or 0) for u in o), 2)}


def _last(u: dict) -> Optional[float]:
    ps = positions("id = ?", (u["position_id"],))
    return ps[0].get("last_mark") if ps else None


def unit_row(u: dict) -> dict:
    return {"id": u["id"], "kind": "unit", "day": u["day"], "day_label": _dm(at_ist(u["day"], "12:00")), "mode": u["mode"], "unit": u["unit"],
            "side": u["side"], "size": u["size"], "entry_label": ampm(ist(u["entry_at"])), "entry_px": u["entry_px"], "r": u.get("r"),
            "exit_label": _dmt(u["exit_at"]) if u.get("exit_at") else "open", "exit_px": u.get("exit_px"), "exit_reason": u.get("exit_reason"),
            "why": (f"target {fmt((u['target_px'] - u['entry_px']) * SGN[u['side']] / u['r'], 0)}R" if u.get("exit_reason") == "target" and u.get("r")
                    else REASONS.get(u.get("exit_reason"), u.get("exit_reason"))),
            "fees_usd": u.get("fees_usd"), "pnl_usd": u.get("pnl_usd"), "pnl_inr": u.get("pnl_inr"), "state": u["state"], "sort": u["entry_at"],
            "open_pnl_usd": None if u["state"] == "closed" or _last(u) is None else round(unit_pnl(u, _last(u)) or 0.0, 2)}


def trades_view(mode: str = "all", days_n: int = 30, now: Optional[float] = None) -> dict:
    now = _now() if now is None else float(now)
    mode = mode if mode in ("paper", "real") else "all"
    us, ds = _period(mode, days_n, now)
    rows = [unit_row(u) for u in us] + [{"kind": d["status"], "day": d["day"], "day_label": _dm(at_ist(d["day"], "12:00")), "mode": d["mode"],
                                         "reason": d["reason"], "sort": d.get("decided_at") or 0} for d in ds]
    rows.sort(key=lambda x: (x["day"], -(ord(x["unit"]) if x.get("unit") else 0), x["sort"]), reverse=True)
    return {"mode": mode, "days": int(days_n), "rows": rows, "totals": {m: totals(*_period(m, days_n, now)) for m in ("all", "paper", "real")}}


CSV_COLS = ("kind", "id", "position_id", "day", "mode", "unit", "side", "symbol", "size", "contract_value", "entry_time", "entry_px", "r",
            "stop_in", "target_px", "exit_time", "exit_px", "exit_reason", "fees_usd", "pnl_usd", "pnl_inr", "usd_inr", "exit_order_ids", "state",
            "reason")


def csv_text(mode: str = "all", days_n: int = 30, now: Optional[float] = None) -> tuple[str, str]:
    now = _now() if now is None else float(now)
    us, ds = _period(mode if mode in ("paper", "real") else "all", days_n, now)
    t_ = lambda v: ist(v).strftime("%Y-%m-%d %H:%M:%S") if v else ""     # noqa: E731
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=list(CSV_COLS), extrasaction="ignore")
    w.writeheader()
    for u in sorted(us, key=lambda x: (x["entry_at"], x["unit"])):
        w.writerow({**u, "kind": "unit", "entry_time": t_(u["entry_at"]), "exit_time": t_(u.get("exit_at"))})
    for d in sorted(ds, key=lambda x: x["day"]):
        w.writerow({"kind": d["status"], "day": d["day"], "mode": d["mode"], "reason": d["reason"]})
    return buf.getvalue(), f"gold_breakout_{mode}_{int(days_n)}d_{ist(now):%Y%m%d}.csv"
