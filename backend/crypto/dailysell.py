"""₿ Daily seller: one BTC daily-expiry option sold a day on Delta Exchange India, the side from the 1h trend.

  check     every minute inside the window (16:00–16:04 IST by default), only while no leg is open, trades today < 1 and
            today's day switch is on: BTC (the BTCUSD perpetual's mark) vs EMA(200) of the 1h closes, the last CLOSED 1h
            candle. Above → sell a PUT · below → sell a CALL · exactly equal → no trade (the reason is recorded)
  contract  the nearest live expiry (at 16:00 IST: today's 17:30), the strike whose |delta| is nearest the target (0.40) but
            never above it (put delta in [−0.40, 0), call delta in (0, 0.40]); sold at the bid (paper; the mark with no bid)
  exits     first hit, judged on the option's mark every ~5 s: stop mark ≥ stop × sell (2×) · target mark ≤ target $ (the
            premium quoted per 1 BTC, never multiplied by the size; $1 by default) · time exit (17:28 IST) · the expiry as a
            last resort · kill · "Exit now" · the day loss cap (0 = off). Paper buys back at the ask (the mark with none)
  one a day no re-entry after an exit; a window with no sale writes "no trade today · <why>"
  real      only with DELTA_API_KEY / DELTA_API_SECRET in .env and the Real switch on: as the Strangle seller — the sell goes
            with its stop + target resting on Delta (pebuy_delta.enter_protected: bracket on entry → bracket after the fill →
            standalone stop orders → "app_watch"), Delta-side fills close the leg "stop (Delta)" / "target (Delta)", any exit
            the app starts cancels the resting orders first. An entry error → the leg runs on paper with a red line.
  fees      as the PE buyer / Strangle seller (pebuy.fee: Delta's options fee + GST)
Every default lives in RULES / SWITCHES; the saved values sit in crypto_daily_config (validated). Records never deleted."""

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
from backend.crypto import strangle as st
from backend.database.models import get_db
from backend.logging_config.logger import setup_logger
from backend.timefmt import ampm

logger = setup_logger("crypto")

SYMBOL = pb.SYMBOL
CHAIN_URL = pb.PUTS_URL
CHAIN_PARAMS = {"contract_types": "call_options,put_options", "underlying_asset_symbols": "BTC"}
CONTRACT_BTC = pb.CONTRACT_BTC
LETTER = {"call": "C", "put": "P"}
DAYS = pb.DAYS
DAYS_LONG = st.DAYS_LONG
WATCH_S = 5.0
MARKET_EVERY_S = 55
MARKET_IDLE_S = 600
REASONS = {"stop": "stop", "target": "target", "time": "time", "expiry": "expiry", "loss_cap": "loss cap", "kill": "kill",
           "exit_now": "exit now", "stop_delta": "stop (Delta)", "target_delta": "target (Delta)"}

RULES = {"win_start": "16:00", "win_end": "16:04", "ema_len": 200, "ema_tf": "1h", "target_delta": 0.40, "size": 200, "stop_mult": 2.0,
         "target_usd": 1.0, "time_exit": "17:28", "loss_cap_usd": 0.0, "days": [True, False, True, True, True, True, True],
         "capital_usd": 3000.0, "usd_inr": 85.0}
SWITCHES = {"enabled": False, "paper": True, "real": False, "telegram": True, "kill": False}
INTS = ("ema_len", "size")
FLOATS = ("target_delta", "stop_mult", "target_usd", "loss_cap_usd", "capital_usd", "usd_inr")
TRADE_COLS = ("day", "mode", "side", "trend", "symbol", "product_id", "strike", "expiry_at", "size", "contract_value", "entry_at", "entry_px",
              "entry_bid", "entry_ask", "entry_mark", "delta_in", "btc_in", "ema_in", "stop_px", "target_px", "time_exit_at", "fees_usd",
              "usd_inr", "entry_order_ids", "state", "rules_json", "events_json", "sl_mode", "sl_order_ids", "tp_order_ids", "bracket_id",
              "delta_sl", "delta_tp", "sl_log")

ist, fmt, at_ist, _f = pb.ist, pb.fmt, pb.at_ist, pb._f
_dm, _dmt, _in, _dec = pb._dm, pb._dmt, pb._in, pb._dec


def _now() -> float:
    return _time.time()


# --- settings ----------------------------------------------------------------------------------------------------------------------

def _load(key: str, base: dict) -> tuple[dict, set]:
    with get_db() as conn:
        r = conn.execute("SELECT value FROM crypto_daily_config WHERE key = ?", (key,)).fetchone()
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
        conn.execute("INSERT INTO crypto_daily_config (key, value, updated) VALUES (?, ?, ?) ON CONFLICT(key) DO UPDATE SET "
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
    for k in ("win_start", "win_end", "time_exit"):
        if not isinstance(r.get(k), str) or not pb.HM.match(r[k]):
            return f"{k} must be HH:MM (24-hour IST)"
    if r["win_start"] > r["win_end"]:
        return "the check window must start before it ends"
    if r["win_end"] >= "17:30":
        return "the check window must end before 17:30 IST (today's expiry)"
    if not r["win_end"] < r["time_exit"] < "17:30":
        return "time exit must be after the window and before 17:30 IST (the expiry)"
    for k in INTS:
        if not isinstance(r[k], int) or isinstance(r[k], bool):
            return f"{k} must be a whole number"
    for k in FLOATS:
        if not isinstance(r[k], (int, float)) or isinstance(r[k], bool):
            return f"{k} must be a number"
    if not 2 <= r["ema_len"] <= 500:
        return "EMA length must be 2 … 500"
    if r.get("ema_tf") not in pb.TIMEFRAMES:
        return f"EMA timeframe must be one of {list(pb.TIMEFRAMES)}"
    if not 0 < r["target_delta"] < 1:
        return "target delta (absolute) must be between 0 and 1"
    if not 1 <= r["size"] <= 100000:
        return "size must be 1 … 100,000 contracts"
    if not 1.1 <= r["stop_mult"] <= 20:
        return "stop multiple must be 1.1 … 20 × the sell price"
    if not 0 < r["target_usd"] <= 10000:
        return "target must be above $0 (the option premium, per 1 BTC)"
    if not 0 <= r["loss_cap_usd"] <= 1_000_000:
        return "day loss cap must be 0 (off) … $1,000,000"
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
        logger.warning("₿ Daily seller: saved rules rejected (%s); using the defaults", validate(r))
        return base
    return r


def save_rules(values: dict, reset: bool = False) -> dict:
    bad = sorted(k for k in values if k not in RULES)
    if bad:
        raise ValueError(f"not a Daily seller rule: {bad}")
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

def day_of(now: float) -> str:
    return ist(now).date().isoformat()


def trend(btc: Optional[float], ema: Optional[float]) -> tuple[Optional[str], Optional[str]]:
    """(trend up|down|flat|None, the side to sell put|call|None)."""
    if btc is None or ema is None:
        return None, None
    if btc > ema:
        return "up", "put"
    if btc < ema:
        return "down", "call"
    return "flat", None


def pick(tickers: list[dict], now: float, side: str, target: float) -> Optional[dict]:
    """The nearest live expiry's strike on `side` whose |delta| is nearest the target without going above it (with a bid
    and a delta); ties: the higher bid."""
    ps = [p for p in (st.parse(t) for t in tickers) if p and p["side"] == side and p["expiry_at"] and p["expiry_at"] > now]
    if not ps:
        return None
    exp = min(p["expiry_at"] for p in ps)
    ok = [p for p in ps if p["expiry_at"] == exp and p["delta"] is not None and p["bid"] and p["bid"] > 0
          and (0 < p["delta"] <= target + 1e-9 if side == "call" else -target - 1e-9 <= p["delta"] < 0)]
    return max(ok, key=lambda p: (abs(p["delta"]), p["bid"])) if ok else None


def leg_reason(t: dict, mark: Optional[float], now: float) -> Optional[str]:
    return st.leg_reason(t, mark, now)


def leg_pnl(t: dict, px: Optional[float] = None) -> Optional[float]:
    return st.leg_pnl(t, px)


def day_net(ls: list[dict]) -> float:
    return st.night_net(ls)


# --- the store ------------------------------------------------------------------------------------------------------------------------

def legs(where: str = "1", args: tuple = (), order: str = "id DESC") -> list[dict]:
    with get_db() as conn:
        return [_dec(r) for r in conn.execute(f"SELECT * FROM crypto_daily_trades WHERE {where} ORDER BY {order}", args).fetchall()]


def open_legs() -> list[dict]:
    return legs("state = 'open'", order="id")


def day_rows(where: str = "1", args: tuple = ()) -> list[dict]:
    with get_db() as conn:
        return [dict(r) for r in conn.execute(f"SELECT * FROM crypto_daily_days WHERE {where} ORDER BY day DESC", args).fetchall()]


def _update(tid: int, **kw) -> None:
    kw = {k: (json.dumps(v) if isinstance(v, (dict, list)) else v) for k, v in kw.items()}
    with get_db() as conn:
        conn.execute(f"UPDATE crypto_daily_trades SET {', '.join(f'{k} = ?' for k in kw)} WHERE id = ?", (*kw.values(), tid))


def record_day(day: str, now: float, mode: str, decision: str, reason: str) -> bool:
    with get_db() as conn:
        return conn.execute("INSERT OR IGNORE INTO crypto_daily_days (day, decided_at, mode, decision, reason) VALUES (?,?,?,?,?)",
                            (day, now, mode, decision, reason)).rowcount > 0


# --- the engine (one instance per app: the service thread and the routes share it) ---------------------------------------------------

class DailySell(dh.DeltaErrors):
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
        self.mk: dict = {}
        self.mk_at = 0.0
        self.checked_minute: Optional[int] = None
        self.last_why: Optional[str] = None
        self.real_error: Optional[dict] = None
        self.last_error: Optional[str] = None
        self.running = False
        self.ticks: dict = {}

    ERR_NAME = "Daily seller"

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
            logger.exception("₿ Daily seller Telegram failed")
            return False

    # market data (Delta public)
    def market(self, now: float, r: dict) -> dict:
        out: dict = {"at": now}
        try:
            res = self.client.get(pb.TICKER_URL.format(symbol=SYMBOL), {}, timeout=sc.TICKER_TIMEOUT_S).get("result") or {}
            out["btc"] = _f(res.get("mark_price")) or _f(res.get("close"))
            s = pb.TF_SECONDS[r["ema_tf"]]
            cs = self.client.candles(SYMBOL, r["ema_tf"], int(now) - s * (r["ema_len"] * 3 + 10), int(now))
            out["ema"], out["ema_t"] = pb.ema_closed(cs, r["ema_tf"], r["ema_len"], now)
            out["trend"], out["side"] = trend(out["btc"], out["ema"])
            if out["side"]:
                body = self.client.get(CHAIN_URL, dict(CHAIN_PARAMS), timeout=10)
                chain = (body.get("result") or []) if isinstance(body, dict) else []
                out["cand"] = pick(chain, now, out["side"], r["target_delta"])
                out["chain_n"] = len(chain)
        except Exception as exc:
            out["error"] = f"{type(exc).__name__}: {dh.clean_error(str(exc))[:100]}"
            self.last_error = out["error"]
        else:
            self.error_cleared(now)
        self.mk, self.mk_at = out, now
        return out

    def option(self, symbol: str) -> Optional[dict]:
        try:
            out = st.parse(self.client.get(pb.TICKER_URL.format(symbol=symbol), {}, timeout=sc.TICKER_TIMEOUT_S).get("result") or {})
        except Exception as exc:
            self.last_error = f"option ticker: {type(exc).__name__}: {dh.clean_error(str(exc))[:100]}"
            return None
        self.error_cleared()
        return out

    def tick(self, symbol: str) -> float:
        if symbol not in self.ticks:
            try:
                res = self.client.get(pb.PRODUCT_URL.format(symbol=symbol), {}, timeout=sc.TICKER_TIMEOUT_S).get("result") or {}
                self.ticks[symbol] = _f(res.get("tick_size")) or dx.DEFAULT_TICK
            except Exception:
                return dx.DEFAULT_TICK
        return self.ticks[symbol]

    def mode_now(self) -> str:
        return "real" if switches().get("real") and dx.keys_state()["ready"] else "paper"

    # the step (every ~5 s while enabled or a leg is open)
    def step(self, now: Optional[float] = None) -> dict:
        now = self.clock() if now is None else float(now)
        with self._lock:
            out: dict = {"exits": [], "entry": None, "decided": None, "capped": []}
            for t in open_legs():
                x = self.watch(t, now)
                if x:
                    out["exits"].append(x)
            out["capped"] = self.cap_check(now)
            sw, r = switches(), rules()
            if not sw["enabled"]:
                return out
            day, wd = day_of(now), ist(now).weekday()
            ws = pb.window_state(now, r)
            if ws in ("before", "after") or day_rows("day = ?", (day,)) or legs("day = ?", (day,)):
                if ws == "after" and not day_rows("day = ?", (day,)) and not legs("day = ?", (day,)) and self.last_why:
                    out["decided"] = self.no_trade(day, now, self.last_why)       # the last minute was missed: decided with the last reason
                soon = ws == "before" and at_ist(day, r["win_start"]) - now <= 7200
                if now - self.mk_at >= (MARKET_EVERY_S if soon else MARKET_IDLE_S):
                    self.market(now, r)
                return out
            minute = int(now) // 60
            if minute == self.checked_minute:
                return out
            self.checked_minute = minute
            if sw["kill"]:
                return out
            mode = self.mode_now()
            if not r["days"][wd]:
                if record_day(day, now, mode, "off", f"{DAYS_LONG[wd]} · day off"):
                    self.send(f"dailysell|off|{day}", [f"₿ Daily seller · {ist(now):%a} {ist(now).day} {ist(now):%b}", f"{DAYS_LONG[wd]} · day off"])
                out["decided"] = "off"
                return out
            if open_legs():
                self.last_why = "a leg is still open"
            else:
                mk = self.market(now, r)
                why = self.why_not(mk, r)
                if why is None:
                    res = self.enter(now, day, mk["cand"], mk, r)
                    if isinstance(res, dict):
                        out["entry"], out["decided"] = res, "trade"
                        self.last_why = None
                        return out
                    why = res
                self.last_why = why
                if mk.get("trend") == "flat":                # exactly on the EMA: decided at once
                    out["decided"] = self.no_trade(day, now, why)
                    return out
            if ws == "last":
                out["decided"] = self.no_trade(day, now, self.last_why or "nothing to sell")
            return out

    @staticmethod
    def why_not(mk: dict, r: dict) -> Optional[str]:
        if mk.get("btc") is None or mk.get("ema") is None:
            return f"no data for the {r['ema_tf']} EMA {r['ema_len']}{(' · ' + mk['error']) if mk.get('error') else ''}"
        if mk.get("trend") == "flat":
            return f"BTC {fmt(mk['btc'], 1)} = EMA {r['ema_len']} {fmt(mk['ema'], 1)} · no side"
        if not mk.get("cand"):
            d = fmt(r["target_delta"], 2)
            return f"no {mk['side']} with |delta| ≤ {d} and a bid on the next expiry"
        return None

    def no_trade(self, day: str, now: float, why: str) -> str:
        text = f"no trade today · {why}"
        mode = self.mode_now()
        if record_day(day, now, mode, "no_trade", text):
            logger.info("₿ Daily seller %s: %s", day, text)
            self.send(f"dailysell|day|{day}", [f"₿ Daily seller · {mode.upper()} · {ist(now):%a} {ist(now).day} {ist(now):%b}", text])
        return "no_trade"

    def _real_failed(self, now: float, what: str, exc: dx.DeltaError) -> None:
        self.real_error = {"at": now, "reason": exc.reason, "what": what, "auth": exc.auth}
        logger.warning("₿ Daily seller: Delta real %s failed (%s)", what, exc.reason)
        self.send(f"dailysell|realerr|{int(now)}", [f"Delta real: {exc.reason} · paper used" if what == "entry" else
                                                    f"Delta real: {exc.reason} · exit not done, the leg is still open"])

    def enter(self, now: float, day: str, c: dict, mk: dict, r: dict):
        """Sells the leg at the bid (paper) or on Delta with its stop + target (real); returns the leg."""
        mode, px, fees, ids, prot = self.mode_now(), c["bid"], None, [], None
        if mode == "real":
            tick = self.tick(c["symbol"])
            try:
                prot = dx.enter_protected(self.private(), c["product_id"], r["size"], "sell", c["bid"],
                                          lambda x: (dx.round_tick(x * r["stop_mult"], tick), max(tick, dx.round_tick(r["target_usd"], tick))), tick)
                f = prot["fill"]
                px, ids, fees = f["px"], f["order_ids"], (f["fees"] or None)
            except dx.DeltaError as exc:
                self._real_failed(now, "entry", exc)
                mode, prot = "paper", None
        if fees is None:
            fees = pb.fee(px, r["size"], c["spot"] or mk.get("btc"))
        stop_px, target_px = round(px * r["stop_mult"], 2), round(float(r["target_usd"]), 2)
        if prot:
            stop_px, target_px = prot["sl"], prot["tp"]
        te = at_ist(day, r["time_exit"])
        t = {"day": day, "mode": mode, "side": mk["side"], "trend": mk.get("trend"), "symbol": c["symbol"], "product_id": c["product_id"],
             "strike": c["strike"], "expiry_at": c["expiry_at"], "size": r["size"], "contract_value": CONTRACT_BTC, "entry_at": now, "entry_px": px,
             "entry_bid": c["bid"], "entry_ask": c["ask"], "entry_mark": c["mark"], "delta_in": c["delta"], "btc_in": mk.get("btc") or c["spot"],
             "ema_in": mk.get("ema"), "stop_px": stop_px, "target_px": target_px,
             "time_exit_at": min(te, c["expiry_at"]) if c["expiry_at"] else te, "fees_usd": round(fees, 4), "usd_inr": usd_inr(),
             "entry_order_ids": json.dumps(ids), "state": "open", "rules_json": json.dumps(r),
             "events_json": json.dumps([[int(now), c["mark"], mk.get("btc")]]), "sl_mode": None, "sl_order_ids": None, "tp_order_ids": None,
             "bracket_id": None, "delta_sl": None, "delta_tp": None, "sl_log": None}
        if prot:
            t.update({"sl_mode": prot["sl_mode"], "sl_order_ids": json.dumps(prot["sl_order_ids"]), "tp_order_ids": json.dumps(prot["tp_order_ids"]),
                      "bracket_id": None if prot["bracket_id"] is None else str(prot["bracket_id"]), "delta_sl": prot["sl"],
                      "delta_tp": prot["tp"], "sl_log": json.dumps(pb.sl_log_add([], now, prot["log"]))})
        with get_db() as conn:
            cur = conn.execute(f"INSERT INTO crypto_daily_trades ({', '.join(TRADE_COLS)}) VALUES ({', '.join('?' * len(TRADE_COLS))})",
                               tuple(t[k] for k in TRADE_COLS))
            t["id"] = cur.lastrowid
        for k in ("sl_order_ids", "tp_order_ids", "sl_log", "rules_json", "events_json"):
            t[k] = json.loads(t[k]) if t[k] else ([] if k != "rules_json" else {})
        side = mk["side"]
        logger.info("₿ Daily seller %s: sold %s × %s @ %s (bid)", mode, r["size"], c["symbol"], px)
        self.send(f"dailysell|entry|{t['id']}", [f"₿ Daily seller · {mode.upper()} · sold {fmt(c['strike'])} {LETTER[side]} · exp "
                                                 f"{ist(c['expiry_at']).day} {ist(c['expiry_at']):%b} {ampm(ist(c['expiry_at']))}",
                                                 f"BTC {fmt(t['btc_in'])} vs EMA {r['ema_len']} {fmt(mk.get('ema'))} → {mk.get('trend')}trend · "
                                                 f"delta {fmt(c['delta'], 2)}",
                                                 f"{r['size']} @ ${fmt(px, 2)} (bid) · stop ${fmt(stop_px, 2)} · target ${fmt(target_px, 2)} · "
                                                 f"time exit {ampm(ist(t['time_exit_at']))}"])
        if prot and prot["alert"]:
            self.send(f"dailysell|slalert|{t['id']}", [f"₿ Daily seller · REAL · {fmt(c['strike'])} {LETTER[side]}: {prot['alert']} (SL ${fmt(stop_px, 2)})"])
        return t

    def watch(self, t: dict, now: float, force: Optional[str] = None) -> Optional[dict]:
        if force is None and dx.on_delta(t) and not t.get("exit_error"):
            x = self.delta_fill(t, now)
            if x:
                return x
        q = self.option(t["symbol"])
        if q:
            kw: dict = {"last_mark": q["mark"], "last_bid": q["bid"], "last_ask": q["ask"], "last_btc": q["spot"], "last_at": now}
            ev = t.get("events_json") or []
            if not ev or int(now) // 60 > int(ev[-1][0]) // 60:
                ev.append([int(now), q["mark"], q["spot"]])
                kw["events_json"] = ev
            _update(t["id"], **kw)
            t.update(kw)
        reason = force or (None if t.get("exit_error") else leg_reason(t, q["mark"] if q else None, now))
        if reason is None and t.get("mode") != "real":            # paper: a touch between the checks (1m mark candles)
            hit = dx.paper_touch(t, dx.mark_extremes(self.client, t, now), short=True)
            if hit:
                reason, lvl = hit
                q = {**(q or {}), "bid": lvl, "ask": lvl, "mark": lvl}
        if reason is None and t.get("mode") == "real":
            m = q["mark"] if q else None
            reason = pb.delta_guard(self, t, now, m, f"dailysell:{t['id']}", "buy", t["size"], t.get("stop_px"),
                                    m is not None and m >= t["stop_px"], _update, f"₿ Daily seller · REAL · #{t['id']}")
        if reason is None:
            return None
        return self.close(t, now, reason, q)

    def delta_fill(self, t: dict, now: float) -> Optional[dict]:
        try:
            c = self.private()
            hit = dx.poll_protection(c, t)
        except dx.DeltaError as exc:
            self.last_error = f"#{t['id']} Delta order check: {exc.reason}"
            return None
        if not hit:
            return None
        kind = hit["kind"]
        if kind is None:
            m = t.get("last_mark")
            kind = "stop" if m is not None and abs(m - t["stop_px"]) < abs(m - t["target_px"]) else "target" if m is not None else "stop"
        px = hit["px"] if hit["px"] is not None else (t["stop_px"] if kind == "stop" else t["target_px"])
        log = [f"{kind} filled on Delta @ {fmt(px, 2)}"]
        for oid in hit.get("siblings") or []:
            try:
                c.cancel(oid, t["product_id"])
                log.append(f"sibling #{oid} cancelled ✓")
            except dx.DeltaError as exc:
                log.append(f"sibling #{oid} cancel failed: {exc.reason}")
        t["sl_log"] = pb.sl_log_add(t.get("sl_log"), now, log)
        _update(t["id"], sl_log=t["sl_log"])
        return self.finish(t, now, f"{kind}_delta", px, hit.get("fees"), [hit["order_id"]] if hit.get("order_id") else [], None)

    def close(self, t: dict, now: float, reason: str, q: Optional[dict]) -> Optional[dict]:
        ask = (q or {}).get("ask") or (q or {}).get("mark") or t.get("last_ask") or t.get("last_mark")
        if ask is None:
            self.last_error = f"#{t['id']}: no price to buy back at"
            return None
        px, fees_out, ids = ask, None, []
        if t["mode"] == "real":
            c = self.private()
            if dx.on_delta(t):
                t["sl_log"] = pb.sl_log_add(t.get("sl_log"), now, dx.cancel_protection(c, t))
                t["sl_mode"] = "app_watch"
                _update(t["id"], sl_log=t["sl_log"], sl_mode="app_watch")
            try:
                f = c.fill(t["product_id"], t["size"], "buy", ask)
                px, ids, fees_out = f["px"], f["order_ids"], (f["fees"] or None)
            except dx.DeltaError as exc:
                self._real_failed(now, "exit", exc)
                _update(t["id"], exit_error=exc.reason)
                t["exit_error"] = exc.reason
                return None
        return self.finish(t, now, reason, px, fees_out, ids, q)

    def finish(self, t: dict, now: float, reason: str, px: float, fees_out: Optional[float], ids: list, q: Optional[dict]) -> dict:
        spot = (q or {}).get("spot") or t.get("last_btc")
        if fees_out is None:
            fees_out = pb.fee(px, t["size"], spot, t["contract_value"])
        fees = float(t["fees_usd"] or 0) + fees_out
        pnl = (t["entry_px"] - px) * t["size"] * t["contract_value"] - fees
        kw = {"exit_at": now, "exit_px": px, "exit_ask": (q or {}).get("ask"), "exit_mark": (q or {}).get("mark", t.get("last_mark")),
              "exit_reason": reason, "btc_out": spot, "fees_usd": round(fees, 4), "pnl_usd": round(pnl, 4),
              "pnl_inr": round(pnl * float(t["usd_inr"] or usd_inr()), 2), "exit_order_ids": json.dumps(ids), "exit_error": None, "state": "closed"}
        _update(t["id"], **kw)
        t.update(kw)
        logger.info("₿ Daily seller %s #%s exit %s @ %s · P&L $%.2f", t["mode"], t["id"], reason, px, pnl)
        sg = "+" if pnl >= 0 else "−"
        self.send(f"dailysell|exit|{t['id']}", [f"₿ Daily seller · {t['mode'].upper()} · out · {REASONS.get(reason, reason)} · "
                                                f"{fmt(t['strike'])} {LETTER[t['side']]}", f"sold ${fmt(t['entry_px'], 2)} → bought ${fmt(px, 2)} · fees ${fees:.2f}",
                                                f"P&L {sg}${abs(pnl):,.2f} · {sg}₹{abs(kw['pnl_inr']):,.0f}"])
        return t

    def cap_check(self, now: float) -> list[dict]:
        """The day loss cap: realised + open after fees ≤ −cap buys back the open leg of that day (reason "loss cap")."""
        out = []
        for day in sorted({t["day"] for t in open_legs()}):
            ls = legs("day = ?", (day,), order="id")
            cap = float(((ls[0].get("rules_json") or {}) if ls else {}).get("loss_cap_usd", rules()["loss_cap_usd"]) or 0)
            if cap <= 0 or day_net(ls) > -cap:
                continue
            logger.info("₿ Daily seller %s: day loss cap $%s hit", day, cap)
            for t in [x for x in ls if x["state"] == "open"]:
                x = self.watch(t, now, force="loss_cap")
                out.append({"id": t["id"], "closed": bool(x)})
        return out

    # the owner's actions
    def exit_leg(self, tid: int, reason: str = "exit_now", now: Optional[float] = None) -> dict:
        now = self.clock() if now is None else float(now)
        with self._lock:
            t = next((x for x in open_legs() if x["id"] == int(tid)), None)
            if t is None:
                raise ValueError(f"no open leg #{tid}")
            x = self.watch(t, now, force=reason)
            return {"id": t["id"], "closed": bool(x), "why": None if x else (self.last_error or "not closed")}

    def exit_all(self, reason: str, now: Optional[float] = None) -> list[dict]:
        now = self.clock() if now is None else float(now)
        with self._lock:
            out = []
            for t in open_legs():
                x = self.watch(t, now, force=reason)
                out.append({"id": t["id"], "closed": bool(x), "why": None if x else (self.last_error or "not closed")})
            return out

    def edit_sl(self, tid: int, price: float, now: Optional[float] = None) -> dict:
        """Moves an open REAL leg's SL (a sold option: above the mark). {ok, reason, sl}. Rejected: the old SL stays."""
        now = self.clock() if now is None else float(now)
        with self._lock:
            t = next((x for x in open_legs() if x["id"] == int(tid)), None)
            if t is None:
                raise ValueError(f"no open leg #{tid}")
            if t["mode"] != "real" or not t.get("sl_mode"):
                raise ValueError("the SL box is for REAL legs (paper: the app watches the rules)")
            new = dx.round_tick(float(price), self.tick(t["symbol"]))
            mark = t.get("last_mark")
            if new <= 0:
                raise ValueError("the SL must be above 0")
            if mark is not None and new <= mark:
                raise ValueError(f"a sold leg's SL must be above the mark (${fmt(mark, 2)})")
            old = t["stop_px"]
            try:
                dx.edit_sl(self.private(), {**t, "delta_tp": t.get("delta_tp") or t["target_px"]}, new)
            except dx.DeltaError as exc:
                _update(t["id"], sl_log=pb.sl_log_add(t.get("sl_log"), now, [f"SL {dx.money(old)} → {dx.money(new)} rejected: {exc.reason}"]))
                return {"ok": False, "reason": exc.reason, "sl": old}
            where = "Delta ✓" if dx.on_delta(t) else "app"
            _update(t["id"], stop_px=new, delta_sl=new, sl_log=pb.sl_log_add(t.get("sl_log"), now, [f"SL {dx.money(old)} → {dx.money(new)} ({where})"]))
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
        logger.info("₿ Daily seller switch %s → %s", name, "on" if on else "off")
        if name == "kill" and on:
            self.exit_all("kill")
        self._wake.set()
        return switches()

    # the thread (inside the crypto services: BP_NO_CRYPTO=1 keeps it stopped)
    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="crypto-dailysell", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                act = switches()["enabled"] or bool(open_legs())
            except Exception:
                act = False
            self.running = act
            if act:
                try:
                    self.step()
                except Exception as exc:
                    if dh.db_locked(exc):               # the weekly archive holds the database: retry next tick
                        logger.debug("₿ Daily seller step: database busy (%s); retrying next tick", exc)
                    else:
                        self.last_error = f"{type(exc).__name__}: {dh.clean_error(str(exc))[:160]}"
                        logger.exception("₿ Daily seller step failed")
                self.error_watch()
            self._wake.wait(WATCH_S if act else 30)
            self._wake.clear()


# --- the views ---------------------------------------------------------------------------------------------------------------------

def health(svc, now: float) -> dict:
    info = svc.error_info() if svc is not None and hasattr(svc, "error_info") else None
    return {"running": bool(svc and svc.running), "last_error": info, "line": dh.health_line(info, now, WATCH_S)}


def leg_view(t: dict, now: float) -> dict:
    rj = t.get("rules_json") or {}
    mark, sp, stop = t.get("last_mark"), float(t["entry_px"] or 0), t.get("stop_px")
    g = leg_pnl(t)
    k = float(t.get("usd_inr") or usd_inr())
    btc_in = t.get("btc_in")
    return {"id": t["id"], "mode": t["mode"], "side": t["side"], "trend": t.get("trend"), "label": f"{t['side'].upper()} {fmt(t['strike'])}",
            "symbol": t["symbol"], "strike": t["strike"], "day": t["day"], "expiry_label": _dmt(t["expiry_at"]),
            "entered_label": ampm(ist(t["entry_at"])), "entered_full": _dmt(t["entry_at"]), "entry_px": t["entry_px"], "mark": mark,
            "ask": t.get("last_ask"), "size": t["size"], "btc_qty": round(t["size"] * t["contract_value"], 4), "delta_in": t.get("delta_in"),
            "stop_px": stop, "target_px": t["target_px"], "stop_mult": rj.get("stop_mult"), "target_usd": rj.get("target_usd"),
            "pnl_usd": None if g is None else round(g, 2), "pnl_inr": None if g is None else round(g * k, 0),
            "fees_so_far": round(float(t["fees_usd"] or 0), 2), "time_exit_label": ampm(ist(t["time_exit_at"])),
            "time_exit_in": _in(t["time_exit_at"] - now), "exit_error": t.get("exit_error"),
            "kept_pct": None if mark is None or not sp else round((sp - mark) / sp * 100, 1),
            "stop_away_usd": None if mark is None or stop is None else round(stop - mark, 2),
            "stop_away_pct": None if mark is None or stop is None or not mark else round((stop / mark - 1) * 100, 0),
            "btc_in": btc_in, "btc_now": t.get("last_btc"),
            "strike_vs_btc_pct": None if not btc_in else round(abs(t["strike"] / btc_in - 1) * 100, 1),
            "strike_side": "above" if (btc_in and t["strike"] >= btc_in) else "below", **pb.sl_view(t)}


def state(svc: Optional[DailySell] = None, now: Optional[float] = None) -> dict:
    now = _now() if now is None else float(now)
    r, sw = rules(), switches()
    keys = dx.keys_state()
    mk = (svc.mk if svc else {}) or {}
    day = day_of(now)
    d = ist(now)
    wd = d.weekday()
    opens = open_legs()
    today = legs("day = ?", (day,))
    dec = day_rows("day = ?", (day,))
    a, b = ampm(r["win_start"]), ampm(r["win_end"])
    win_label = f"{a.replace(' PM', '').replace(' AM', '')}–{b}" if a[-2:] == b[-2:] else f"{a}–{b}"
    ws = pb.window_state(now, r)
    tr_, side = trend(mk.get("btc"), mk.get("ema"))
    rows = [{"key": "trend", "label": f"BTC vs EMA {r['ema_len']} · {r['ema_tf']} (last closed)",
             "value": "—" if tr_ is None else f"{fmt(mk['btc'])} {'>' if tr_ == 'up' else '<' if tr_ == 'down' else '='} {fmt(mk['ema'])} → "
                                             f"{'uptrend' if tr_ == 'up' else 'downtrend' if tr_ == 'down' else 'no side'}",
             "ok": None if tr_ is None else tr_ != "flat"},
            {"key": "side", "label": "Sells", "value": side.upper() if side else "—", "ok": True if side else None if tr_ is None else False}]
    if today:
        t = sorted(today, key=lambda x: x["id"])[-1]
        val = f"sold {fmt(t['strike'])} {LETTER[t['side']]} · {fmt(t['delta_in'], 2)} · ${t['entry_px']:,.2f} · {ampm(ist(t['entry_at']))}"
        if t["state"] == "closed" and t.get("exit_at"):
            val += f" · bought back ${float(t['exit_px'] or 0):,.2f} ({REASONS.get(t['exit_reason'], t['exit_reason'])})"
        rows.append({"key": "pick", "label": "Today's leg", "value": val, "ok": True})
    else:
        c = mk.get("cand")
        rows.append({"key": "pick", "label": f"Strike · |delta| nearest {fmt(r['target_delta'], 2)}, not beyond",
                     "value": f"{fmt(c['strike'])} {LETTER[side]} · {fmt(c['delta'], 2)} · ${fmt(c['bid'], 2)} bid" if c and side else "—",
                     "ok": True if c else False if (side and mk.get("at")) else None})
    rows.append({"key": "flat", "label": "No position open", "value": "flat" if not opens else f"{len(opens)} open", "ok": not opens})
    rows.append({"key": "day", "label": "Trading day switch", "value": f"{DAYS[wd]} {'on' if r['days'][wd] else 'off'}", "ok": bool(r["days"][wd])})
    rows.append({"key": "trades", "label": "Trades today", "value": f"{len(today)} of 1", "ok": len(today) < 1})
    rows.append({"key": "window", "label": "Inside the window", "value": {"before": f"opens {a}", "open": "open", "last": "last minute",
                                                                         "after": f"closed · {b} passed"}[ws],
                 "ok": True if ws in ("open", "last") else None if ws == "before" else False})
    loss = day_net(today) if today else 0.0
    rows.append({"key": "loss", "label": "Day loss so far / cap", "value": f"${fmt(max(0.0, -loss))} / " + (f"${fmt(r['loss_cap_usd'])}" if r["loss_cap_usd"] > 0 else "off"),
                 "ok": r["loss_cap_usd"] <= 0 or loss > -r["loss_cap_usd"]})
    if sw.get("kill"):
        rows.append({"key": "kill", "label": "Kill switch", "value": "on · no entries", "ok": False})
    nc = pb.next_check(now, r)
    exp_t = at_ist(day, "17:30") if now < at_ist(day, "17:30") else at_ist(day, "17:30", 1)
    return {"now": now, "now_label": _dmt(now), "switches": sw, "keys": keys, "mode": "real" if sw["real"] and keys["ready"] else "paper",
            "rules": r, "defaults": defaults(), "days": list(DAYS), "timeframes": list(pb.TIMEFRAMES), "btc": mk.get("btc"), "ema": mk.get("ema"),
            "market_label": _dmt(mk.get("at")) if mk.get("at") else None, "market_error": mk.get("error"), "window_label": win_label,
            "next_check_label": ampm(ist(nc)), "next_check_in": _in(nc - now),
            "expiry_label": f"{'today' if exp_t - now < 86400 and ist(exp_t).date() == d.date() else 'tomorrow'} {ampm(ist(exp_t))}",
            "time_exit_label": ampm(r["time_exit"]),
            "check": {"date_label": f"{d:%a} {d.day} {d:%b}", "rows": rows,
                      "decided": {"decision": dec[0]["decision"], "reason": dec[0]["reason"]} if dec else None,
                      "note": f"If {b} passes with nothing sold: “no trade today · <why>” (logged + Telegram). One leg a day; no re-entry."},
            "legs": [leg_view(t, now) for t in opens], "usd_inr": usd_inr(), "contract_btc": CONTRACT_BTC,
            "sl_alerts": [f"{x['side'].upper()} {fmt(x['strike'])}: SL not on Delta — app watching" for x in opens
                          if x["mode"] == "real" and x.get("sl_mode") == "app_watch"],
            "real_error": ({**svc.real_error, "at_label": _dmt(svc.real_error["at"])} if svc and svc.real_error else None),
            "health": health(svc, now)}


def _period(mode: str, days_n: int, now: float) -> tuple[list[dict], list[dict]]:
    since = now - max(1, int(days_n)) * 86400
    w, a = "entry_at >= ?", [since]
    dw, da = "decided_at >= ?", [since]
    if mode in ("paper", "real"):
        w += " AND mode = ?"
        a.append(mode)
        dw += " AND mode = ?"
        da.append(mode)
    return legs(w, tuple(a)), day_rows(dw, tuple(da))


def totals(ts: list[dict], ds: list[dict]) -> dict:
    """Closed legs only (their fees in and out); the open leg on its own line (unrealised before fees · entry fees)."""
    c = [t for t in ts if t["state"] == "closed"]
    o = [t for t in ts if t["state"] != "closed"]
    p = [float(t["pnl_usd"] or 0) for t in c]
    won = sum(1 for x in p if x > 0)
    why = [t.get("exit_reason") for t in c]
    return {"trades": len(c), "open": len(o), "won": won, "lost": sum(1 for x in p if x <= 0),
            "win_pct": round(won / len(c) * 100, 1) if c else None, "net_usd": round(sum(p), 2),
            "net_inr": round(sum(float(t["pnl_inr"] or 0) for t in c), 0), "fees_usd": round(sum(float(t["fees_usd"] or 0) for t in c), 2),
            "open_unreal_usd": round(sum(leg_pnl(t) or 0.0 for t in o), 2), "open_fees_usd": round(sum(float(t["fees_usd"] or 0) for t in o), 2),
            "avg_usd": round(sum(p) / len(c), 2) if c else None, "best_usd": round(max(p), 2) if p else None,
            "worst_usd": round(min(p), 2) if p else None, "stops": sum(1 for x in why if x in ("stop", "stop_delta")),
            "targets": sum(1 for x in why if x in ("target", "target_delta")), "time_exits": sum(1 for x in why if x in ("time", "expiry")),
            "no_trade_days": sum(1 for d in ds if d["decision"] == "no_trade")}


def leg_row(t: dict) -> dict:
    return {"id": t["id"], "kind": "leg", "day": t["day"], "day_label": _dm(at_ist(t["day"], "12:00")), "mode": t["mode"], "side": t["side"],
            "trend": t.get("trend"), "strike": t["strike"], "symbol": t["symbol"], "delta_in": t.get("delta_in"), "entry_label": ampm(ist(t["entry_at"])),
            "entry_px": t["entry_px"], "btc_in": t["btc_in"], "exit_label": ampm(ist(t["exit_at"])) if t.get("exit_at") else "open",
            "exit_px": t.get("exit_px"), "exit_reason": t.get("exit_reason"), "why": REASONS.get(t.get("exit_reason"), t.get("exit_reason")),
            "fees_usd": t.get("fees_usd"), "pnl_usd": t.get("pnl_usd"), "pnl_inr": t.get("pnl_inr"), "state": t["state"], "sort": t["entry_at"],
            "open_pnl_usd": None if t["state"] == "closed" or leg_pnl(t) is None else round(leg_pnl(t), 2)}


def trades_view(mode: str = "all", days_n: int = 30, now: Optional[float] = None) -> dict:
    now = _now() if now is None else float(now)
    mode = mode if mode in ("paper", "real") else "all"
    ts, ds = _period(mode, days_n, now)
    rows = [leg_row(t) for t in ts] + [{"kind": d["decision"], "day": d["day"], "day_label": _dm(at_ist(d["day"], "12:00")), "mode": d["mode"],
                                        "reason": d["reason"], "sort": d["decided_at"]} for d in ds]
    rows.sort(key=lambda x: (x["day"], x["sort"]), reverse=True)
    return {"mode": mode, "days": int(days_n), "rows": rows, "totals": {m: totals(*_period(m, days_n, now)) for m in ("all", "paper", "real")}}


CSV_COLS = ("kind", "id", "day", "mode", "side", "trend", "symbol", "product_id", "strike", "expiry", "size", "contract_value", "entry_time",
            "entry_px", "entry_bid", "entry_ask", "entry_mark", "delta_in", "btc_in", "ema_in", "stop_px", "target_px", "time_exit", "exit_time",
            "exit_px", "exit_ask", "exit_mark", "exit_reason", "btc_out", "fees_usd", "pnl_usd", "pnl_inr", "usd_inr", "sl_mode", "delta_sl",
            "delta_tp", "entry_order_ids", "exit_order_ids", "state", "reason")


def csv_text(mode: str = "all", days_n: int = 30, now: Optional[float] = None) -> tuple[str, str]:
    now = _now() if now is None else float(now)
    ts, ds = _period(mode if mode in ("paper", "real") else "all", days_n, now)
    t_ = lambda v: ist(v).strftime("%Y-%m-%d %H:%M:%S") if v else ""     # noqa: E731
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=list(CSV_COLS), extrasaction="ignore")
    w.writeheader()
    for t in sorted(ts, key=lambda x: x["entry_at"]):
        w.writerow({**t, "kind": "leg", "expiry": t_(t["expiry_at"]), "entry_time": t_(t["entry_at"]), "time_exit": t_(t["time_exit_at"]),
                    "exit_time": t_(t.get("exit_at"))})
    for d in sorted(ds, key=lambda x: x["day"]):
        w.writerow({"kind": d["decision"], "day": d["day"], "mode": d["mode"], "reason": d["reason"]})
    return buf.getvalue(), f"btc_daily_seller_{mode}_{int(days_n)}d_{ist(now):%Y%m%d}.csv"
