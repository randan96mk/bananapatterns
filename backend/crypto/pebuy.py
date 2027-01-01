"""₿ PE buyer: one ITM BTC put a day on Delta Exchange India, bought only while BTC trades under its EMAs.

  check     every minute inside the check window (18:00–18:04 IST by default); the first minute that passes every rule
            enters, a failing last minute writes "no trade today · <the first failing rule with its values>"; either way
            the trading day (17:30 → 17:29 IST) is then decided
  rules     BTC (Delta BTCUSD perpetual: mark, else last) < EMA(fast len) of the last CLOSED fast-TF candle close and
            < EMA(slow len) of the last CLOSED slow-TF candle · open puts < max open · trades this trading day < max ·
            today's day switch on (the IST calendar date of the check) · kill switch off
  the put   the nearest daily expiry after now (Delta's options expire 17:30 IST), the strike whose put delta (Delta's
            public tickers, greeks in the ticker) is closest to the target delta; size in contracts (contract 0.001 BTC);
            refused when ask × size × contract > capital ("no trade · premium $X > capital")
  exits     on the option's mark every ~5 s, first hit: target mark ≥ entry × (1 + target %) · stop mark ≤ entry ×
            (1 − stop %) · max loss (entry − mark) × size × contract ≥ max loss $ · time exit (time_exit IST on the day
            after the trading day of entry, before the 17:30 expiry) · kill switch · the owner's "Exit now"
  paper     fills at the ask in, the bid out (the mark when there is no bid); fees = Delta's options fee (OPT_FEE_PCT of
            the underlying notional, capped at OPT_FEE_CAP_PCT of the premium) + GST (GST_ON_FEES_PCT)
  real      only with DELTA_API_KEY / DELTA_API_SECRET in .env and the Real switch on (pebuy_delta.py: one IOC limit at
            the ask / bid, then a market order for the rest); an error → the trade runs on paper, a red line on screen and
            a Telegram line "Delta real: <reason> · paper used"; never retried blindly
  SL on Delta (real only) the put goes in with its stop + target resting on Delta (pebuy_delta.enter_protected: bracket on
            entry → bracket after the fill → standalone stop orders → "app_watch"); SL = the closer of entry × (1 − stop %)
            and entry − max loss / BTC size, TP = entry × (1 + target %), on the product's tick. Each ~5 s the app reads
            Delta's stop / target orders: a fill there closes the trade "stop (Delta)" / "target (Delta)". Before any exit
            the app starts itself, the resting orders are cancelled first. The SL can be moved from the card (PUT …/sl).
Every default lives in RULES / SWITCHES; the saved values sit in crypto_pe_config (validated). Records never deleted."""

import csv
import io
import json
import re
import threading
import time as _time
from datetime import datetime, timedelta, timezone
from html import escape
from typing import Callable, Optional

from backend.config import IST
from backend.crypto import feed
from backend.crypto import delta_health as dh
from backend.crypto import pebuy_delta as dx
from backend.crypto import scalper as sc
from backend.database.models import get_db
from backend.logging_config.logger import setup_logger
from backend.timefmt import ampm

logger = setup_logger("crypto")

SYMBOL = "BTCUSD"
TICKER_URL = sc.TICKER_URL
PUTS_URL = "https://api.india.delta.exchange/v2/tickers"
PUTS_PARAMS = {"contract_types": "put_options", "underlying_asset_symbols": "BTC"}
PRODUCT_URL = "https://api.india.delta.exchange/v2/products/{symbol}"
CONTRACT_BTC = sc.BTC_PER_CONTRACT          # 1 contract = 0.001 BTC
EXPIRY_UTC = (12, 0)                       # Delta's daily options expire 12:00 UTC = 5:30 PM IST
DAY_START = (17, 30)                       # the trading day: 17:30 → 17:29 IST
OPT_FEE_PCT = 0.03                         # Delta's options fee: % of the underlying notional …
OPT_FEE_CAP_PCT = 10.0                     # … capped at this % of the premium
GST_ON_FEES_PCT = 18.0                     # GST on the fees
TIMEFRAMES = ("1m", "3m", "5m", "15m", "30m", "1h", "2h", "4h", "1d")
TF_SECONDS = {"1m": 60, "3m": 180, "5m": 300, "15m": 900, "30m": 1800, "1h": 3600, "2h": 7200, "4h": 14400, "1d": 86400}
WATCH_S = 5.0
MARKET_EVERY_S = 55
DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
EXPIRIES = {"next_daily": "next daily (5:30 PM)"}
REASONS = {"target": "target", "stop": "stop", "max_loss": "max loss", "time": "time", "kill": "kill", "exit_now": "exit now",
           "expiry": "expiry", "stop_delta": "stop (Delta)", "target_delta": "target (Delta)"}

RULES = {"win_start": "18:00", "win_end": "18:04", "ema_fast_len": 21, "ema_fast_tf": "5m", "ema_slow_len": 21, "ema_slow_tf": "1h",
         "target_delta": -0.70, "expiry": "next_daily", "size": 1000, "target_pct": 50.0, "stop_pct": 50.0, "max_loss_usd": 1000.0,
         "time_exit": "17:25", "days": [False, True, True, True, True, False, True], "max_trades_day": 1, "max_open": 1,
         "capital_usd": 3000.0, "usd_inr": 85.0}
SWITCHES = {"enabled": False, "paper": True, "real": False, "telegram": True, "kill": False}
INTS = ("ema_fast_len", "ema_slow_len", "size", "max_trades_day", "max_open")
FLOATS = ("target_delta", "target_pct", "stop_pct", "max_loss_usd", "capital_usd", "usd_inr")
HM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
TRADE_COLS = ("day", "mode", "symbol", "product_id", "strike", "expiry_at", "size", "contract_value", "entry_at", "entry_px", "entry_bid",
              "entry_ask", "entry_mark", "delta_in", "btc_in", "ema_fast", "ema_slow", "target_px", "stop_px", "max_loss_usd",
              "max_loss_px", "time_exit_at", "fees_usd", "usd_inr", "entry_order_ids", "state", "rules_json", "events_json",
              "sl_mode", "sl_order_ids", "tp_order_ids", "bracket_id", "delta_sl", "delta_tp", "sl_log")


def _now() -> float:
    return _time.time()


# --- settings ----------------------------------------------------------------------------------------------------------------------

def _load(key: str, base: dict) -> dict:
    with get_db() as conn:
        r = conn.execute("SELECT value FROM crypto_pe_config WHERE key = ?", (key,)).fetchone()
    out = dict(base)
    try:
        out.update({k: v for k, v in json.loads(r[0]).items() if k in base} if r else {})
    except ValueError:
        pass
    return out


def _save(key: str, d: dict) -> None:
    with get_db() as conn:
        conn.execute("INSERT INTO crypto_pe_config (key, value, updated) VALUES (?, ?, ?) ON CONFLICT(key) DO UPDATE SET "
                     "value = excluded.value, updated = excluded.updated", (key, json.dumps(d), _now()))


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
        if not isinstance(r.get(k), str) or not HM.match(r[k]):
            return f"{k} must be HH:MM (24-hour IST)"
    if r["win_start"] > r["win_end"]:
        return "the check window must start before it ends"
    if not (f"{DAY_START[0]:02d}:{DAY_START[1]:02d}" <= r["win_start"]):
        return "the check window must start at or after 17:30 IST (the trading day's start, after the daily expiry)"
    if r["time_exit"] >= f"{DAY_START[0]:02d}:{DAY_START[1]:02d}":
        return "time exit must be before 17:30 IST (the expiry)"
    for k in INTS:
        if not isinstance(r[k], int) or isinstance(r[k], bool):
            return f"{k} must be a whole number"
    for k in FLOATS:
        if not isinstance(r[k], (int, float)) or isinstance(r[k], bool):
            return f"{k} must be a number"
    for k in ("ema_fast_len", "ema_slow_len"):
        if not 2 <= r[k] <= 500:
            return f"{k} must be 2 … 500"
    for k in ("ema_fast_tf", "ema_slow_tf"):
        if r[k] not in TIMEFRAMES:
            return f"{k} must be one of {list(TIMEFRAMES)}"
    if not -1 < r["target_delta"] < 0:
        return "target put delta must be between −1 and 0"
    if r["expiry"] not in EXPIRIES:
        return f"expiry must be one of {list(EXPIRIES)}"
    if r["size"] < 1:
        return "size must be at least 1 contract"
    if r["target_pct"] <= 0:
        return "target % must be above 0"
    if not 0 < r["stop_pct"] < 100:
        return "stop % must be in (0, 100)"
    for k in ("max_loss_usd", "capital_usd"):
        if r[k] <= 0:
            return f"{k} must be above 0"
    if not 50 <= r["usd_inr"] <= 200:
        return "USD → ₹ must be 50 … 200"
    if not 1 <= r["max_trades_day"] <= 10 or not 1 <= r["max_open"] <= 10:
        return "trades a day and open at once must be 1 … 10"
    if not isinstance(r.get("days"), list) or len(r["days"]) != 7:
        return "days must be 7 switches (Mon … Sun)"
    return None


def rules() -> dict:
    r = coerce(_load("rules", RULES))
    if validate(r):
        logger.warning("₿ PE buyer: saved rules rejected (%s); using the defaults", validate(r))
        return dict(RULES)
    return r


def save_rules(values: dict, reset: bool = False) -> dict:
    """Merge `values` into the saved rules (or back to the defaults); validated first (ValueError with the reason)."""
    bad = sorted(k for k in values if k not in RULES)
    if bad:
        raise ValueError(f"not a PE buyer rule: {bad}")
    r = coerce({**(RULES if reset else rules()), **values})
    why = validate(r)
    if why:
        raise ValueError(why)
    _save("rules", r)
    return r


def switches() -> dict:
    s = _load("switches", SWITCHES)
    s["paper"] = not s.get("real")                 # paper whenever real is off
    return s


def usd_inr() -> float:
    return float(rules()["usd_inr"])


# --- the pure pieces -------------------------------------------------------------------------------------------------------------

def ist(t: float) -> datetime:
    return datetime.fromtimestamp(float(t), IST)


def _hm(s: str) -> int:
    h, m = s.split(":")
    return int(h) * 60 + int(m)


def trading_day(now: float) -> str:
    return (ist(now) - timedelta(hours=DAY_START[0], minutes=DAY_START[1])).date().isoformat()


def window_state(now: float, r: dict) -> str:
    """'before' · 'open' · 'last' (the window's final minute) · 'after' (by the IST clock of `now`)."""
    d = ist(now)
    m = d.hour * 60 + d.minute
    a, b = _hm(r["win_start"]), _hm(r["win_end"])
    return "before" if m < a else "after" if m > b else "last" if m == b else "open"


def at_ist(day: str, hm: str, plus_days: int = 0) -> float:
    y, mo, dd = (int(x) for x in day.split("-"))
    h, m = hm.split(":")
    return (datetime(y, mo, dd, int(h), int(m), tzinfo=IST) + timedelta(days=plus_days)).timestamp()


def next_check(now: float, r: dict) -> float:
    d = ist(now).date().isoformat()
    t = at_ist(d, r["win_start"])
    return t if now < t + (_hm(r["win_end"]) - _hm(r["win_start"]) + 1) * 60 else at_ist(d, r["win_start"], 1)


def ema_closed(cs: list[dict], tf: str, n: int, now: float) -> tuple[Optional[float], Optional[int]]:
    """EMA(n) (SMA seed) of the closes of the CLOSED candles of tf at `now`, and the last closed candle's open time."""
    s = TF_SECONDS[tf]
    c = [b for b in sorted(cs, key=lambda b: b["t"]) if b["t"] + s <= now]
    e = sc.ema_series([float(b["c"]) for b in c], n)
    return (e[-1], c[-1]["t"]) if c and e[-1] is not None else (None, None)


def fmt(v: Optional[float], nd: int = 0) -> str:
    return "—" if v is None else f"{float(v):,.{nd}f}"


def checks(now: float, mk: dict, r: dict, sw: dict, open_n: int, trades_today: int) -> list[dict]:
    """The rules as rows {key, label, value, ok (True / False / None = no data), why (the no-trade text when not ok)}."""
    btc = mk.get("btc")
    rows = []
    for k, tf, n in (("ema_fast", r["ema_fast_tf"], r["ema_fast_len"]), ("ema_slow", r["ema_slow_tf"], r["ema_slow_len"])):
        e = mk.get(k)
        ok = None if btc is None or e is None else btc < e
        rows.append({"key": k, "label": f"BTC < EMA {n} · {tf} (last closed)", "value": f"{fmt(btc)} {'≥' if ok is False else '<'} {fmt(e)}",
                     "ok": ok, "why": f"BTC above the {tf} EMA ({fmt(btc)} ≥ {fmt(e)})" if ok is False
                     else f"no data for the {tf} EMA{(' · ' + mk['error']) if mk.get('error') else ''}"})
    rows.append({"key": "position", "label": "No position open", "value": "flat" if not open_n else f"{open_n} open",
                 "ok": open_n < r["max_open"], "why": f"a put is already open ({open_n} of {r['max_open']})"})
    wd = ist(now).weekday()
    on = bool(r["days"][wd])
    rows.append({"key": "day", "label": "Trading day switch on", "value": DAYS[wd] if on else f"{DAYS[wd]} · off", "ok": on,
                 "why": f"{DAYS[wd]} is switched off"})
    rows.append({"key": "trades", "label": "Trades today", "value": f"{trades_today} of {r['max_trades_day']}",
                 "ok": trades_today < r["max_trades_day"], "why": f"already {trades_today} trade{'s' if trades_today != 1 else ''} today"})
    rows.append({"key": "kill", "label": "Kill switch off", "value": "on" if sw.get("kill") else "off", "ok": not sw.get("kill"),
                 "why": "kill switch on"})
    return rows


def first_fail(rows: list[dict]) -> Optional[str]:
    for x in rows:
        if x["ok"] is not True:
            return x["why"]
    return None


def expiry_of(symbol: str) -> Optional[float]:
    """'P-BTC-92000-111226' → 11 Dec 2026 12:00 UTC (unix)."""
    try:
        d = symbol.split("-")[-1]
        return datetime(2000 + int(d[4:6]), int(d[2:4]), int(d[0:2]), *EXPIRY_UTC, tzinfo=timezone.utc).timestamp()
    except (ValueError, IndexError):
        return None


def _f(v) -> Optional[float]:
    try:
        return None if v in (None, "") else float(v)
    except (TypeError, ValueError):
        return None


def parse_put(t: dict) -> Optional[dict]:
    """One option ticker → {symbol, product_id, strike, expiry_at, delta, bid, ask, mark, spot}, or None."""
    if not isinstance(t, dict) or not t.get("symbol"):
        return None
    q, g = t.get("quotes") or {}, t.get("greeks") or {}
    strike = _f(t.get("strike_price"))
    if strike is None:
        try:
            strike = float(t["symbol"].split("-")[2])
        except (ValueError, IndexError):
            return None
    return {"symbol": t["symbol"], "product_id": t.get("product_id"), "strike": strike, "expiry_at": expiry_of(t["symbol"]),
            "delta": _f(g.get("delta")), "bid": _f(q.get("best_bid")), "ask": _f(q.get("best_ask")), "mark": _f(t.get("mark_price")),
            "spot": _f(t.get("spot_price"))}


def pick_put(tickers: list[dict], now: float, target_delta: float) -> Optional[dict]:
    """The nearest expiry after `now`, then the put whose delta is closest to the target (with an ask and a delta)."""
    ps = [p for p in (parse_put(t) for t in tickers) if p and p["expiry_at"] and p["expiry_at"] > now and p["symbol"].startswith("P-")]
    if not ps:
        return None
    exp = min(p["expiry_at"] for p in ps)
    ok = [p for p in ps if p["expiry_at"] == exp and p["delta"] is not None and p["ask"]]
    return min(ok, key=lambda p: (abs(p["delta"] - target_delta), p["strike"])) if ok else None


def fee(px: float, size: int, spot: Optional[float], cv: float = CONTRACT_BTC) -> float:
    """One fill's fee + GST in USD: min(notional × OPT_FEE_PCT, premium × OPT_FEE_CAP_PCT)."""
    prem = px * size * cv
    f = prem * OPT_FEE_CAP_PCT / 100.0 if not spot else min(spot * size * cv * OPT_FEE_PCT / 100.0, prem * OPT_FEE_CAP_PCT / 100.0)
    return f * (1 + GST_ON_FEES_PCT / 100.0)


def exit_reason(t: dict, mark: Optional[float], now: float) -> Optional[str]:
    """The first exit hit on this tick: target · stop · max loss · time (the expiry as a last resort)."""
    if mark is not None:
        if mark >= t["target_px"]:
            return "target"
        if mark <= t["stop_px"]:
            return "stop"
        if (t["entry_px"] - mark) * t["size"] * t["contract_value"] >= t["max_loss_usd"]:
            return "max_loss"
    if now >= t["time_exit_at"]:
        return "time"
    if t.get("expiry_at") and now >= t["expiry_at"]:
        return "expiry"
    return None


# --- the store ------------------------------------------------------------------------------------------------------------------------

def _dec(r) -> dict:
    d = dict(r)
    for k in ("rules_json", "events_json", "checks_json", "sl_log", "sl_order_ids", "tp_order_ids"):
        if k in d:
            try:
                d[k] = json.loads(d[k]) if d[k] else ({} if k in ("rules_json", "checks_json") else [])
            except ValueError:
                d[k] = {} if k in ("rules_json", "checks_json") else []
    return d


def sl_log_add(log: list, now: float, lines: list[str]) -> list:
    return list(log or []) + [[int(now), x] for x in lines]


def trades(where: str = "1", args: tuple = (), order: str = "id DESC") -> list[dict]:
    with get_db() as conn:
        return [_dec(r) for r in conn.execute(f"SELECT * FROM crypto_pe_trades WHERE {where} ORDER BY {order}", args).fetchall()]


def days(where: str = "1", args: tuple = ()) -> list[dict]:
    with get_db() as conn:
        return [_dec(r) for r in conn.execute(f"SELECT * FROM crypto_pe_days WHERE {where} ORDER BY day DESC", args).fetchall()]


def open_trades() -> list[dict]:
    return trades("state = 'open'", order="id")


def delta_guard(svc, t: dict, now: float, mark: Optional[float], key: str, exit_side: str, size: int, sl: Optional[float],
                beyond: bool, update: Callable, label: str) -> Optional[str]:
    """A REAL leg whose SL should rest on Delta: once a minute, check it is really resting there (missing → re-placed, else
    app_watch + alert); and the app's own backup: the price past the SL for dx.BACKUP_S with the leg still open → "stop"."""
    if not dx.on_delta(t) or t.get("exit_error"):
        return None
    try:
        v = dx.verify_stop(svc.private(), t, key, now, exit_side, size, sl)
    except dx.DeltaError:
        v = None
    if v:
        t.update(v["upd"])
        t["sl_log"] = sl_log_add(t.get("sl_log"), now, v["log"])
        update(t["id"], sl_log=t["sl_log"], **v["upd"])
        logger.warning("%s: %s", label, v["alert"])
        svc.send(f"{key}|slmiss|{int(now)}", [f"{label}: {v['alert']}"])
        if not dx.on_delta(t):
            return None                                 # app_watch now: the normal app stop check takes over
    if mark is not None and dx.backup_due(key, beyond, now):
        msg = f"price past the SL {fmt(sl, 2)} for {int(dx.BACKUP_S)} s with the leg still open · app backup closes it"
        t["sl_log"] = sl_log_add(t.get("sl_log"), now, [msg])
        update(t["id"], sl_log=t["sl_log"])
        logger.warning("%s: %s", label, msg)
        svc.send(f"{key}|backup|{int(now)}", [f"{label}: Delta's stop did not fire · {msg}"])
        return "stop"
    return None


def _update(tid: int, **kw) -> None:
    kw = {k: (json.dumps(v) if isinstance(v, (dict, list)) else v) for k, v in kw.items()}
    with get_db() as conn:
        conn.execute(f"UPDATE crypto_pe_trades SET {', '.join(f'{k} = ?' for k in kw)} WHERE id = ?", (*kw.values(), tid))


def decide(day: str, now: float, mode: str, decision: str, reason: Optional[str], rows: list, trade_id: Optional[int] = None) -> None:
    with get_db() as conn:
        conn.execute("INSERT OR IGNORE INTO crypto_pe_days (day, decided_at, mode, decision, reason, checks_json, trade_id) VALUES (?,?,?,?,?,?,?)",
                     (day, now, mode, decision, reason, json.dumps(rows), trade_id))


# --- the engine (one instance per app: the service thread and the routes share it) ---------------------------------------------------

class PeBuy(dh.DeltaErrors):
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
        self.checked_day: Optional[str] = None
        self.last_rows: list = []
        self.real_error: Optional[dict] = None
        self.last_error: Optional[str] = None      # Delta errors: text + since / cleared (delta_health.DeltaErrors)
        self.running = False
        self.ticks: dict = {}

    ERR_NAME = "PE buyer"

    # telegram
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
            logger.exception("₿ PE buyer Telegram failed")
            return False

    # market data (Delta public)
    def market(self, now: float, r: dict) -> dict:
        out: dict = {"at": now}
        try:
            res = self.client.get(TICKER_URL.format(symbol=SYMBOL), {}, timeout=sc.TICKER_TIMEOUT_S).get("result") or {}
            out["btc"] = _f(res.get("mark_price")) or _f(res.get("close"))
            for k, tf, n in (("ema_fast", r["ema_fast_tf"], r["ema_fast_len"]), ("ema_slow", r["ema_slow_tf"], r["ema_slow_len"])):
                s = TF_SECONDS[tf]
                cs = self.client.candles(SYMBOL, tf, int(now) - s * (n * 4 + 10), int(now))
                out[k], out[f"{k}_t"] = ema_closed(cs, tf, n, now)
        except Exception as exc:
            out["error"] = f"{type(exc).__name__}: {dh.clean_error(str(exc))[:100]}"
            self.last_error = out["error"]
        else:
            self.error_cleared(now)                     # a good market read: the last error is "recovered"
        self.mk, self.mk_at = out, now
        return out

    def option(self, symbol: str) -> Optional[dict]:
        try:
            out = parse_put(self.client.get(TICKER_URL.format(symbol=symbol), {}, timeout=sc.TICKER_TIMEOUT_S).get("result") or {})
        except Exception as exc:
            self.last_error = f"option ticker: {type(exc).__name__}: {dh.clean_error(str(exc))[:100]}"
            return None
        self.error_cleared()
        return out

    def tick(self, symbol: str) -> float:
        """The product's tick size (Delta public products), else pebuy_delta.DEFAULT_TICK."""
        if symbol not in self.ticks:
            try:
                res = self.client.get(PRODUCT_URL.format(symbol=symbol), {}, timeout=sc.TICKER_TIMEOUT_S).get("result") or {}
                self.ticks[symbol] = _f(res.get("tick_size")) or dx.DEFAULT_TICK
            except Exception:
                return dx.DEFAULT_TICK
        return self.ticks[symbol]

    def puts(self) -> list[dict]:
        body = self.client.get(PUTS_URL, dict(PUTS_PARAMS), timeout=10)
        return body.get("result") or [] if isinstance(body, dict) else []

    # the step (every ~5 s while enabled or a put is open)
    def step(self, now: Optional[float] = None) -> dict:
        now = self.clock() if now is None else float(now)
        with self._lock:
            out = {"exits": [], "entry": None, "decided": None}
            for t in open_trades():
                x = self.watch(t, now)
                if x:
                    out["exits"].append(x)
            sw, r = switches(), rules()
            if not sw["enabled"]:
                return out
            day, ws = trading_day(now), window_state(now, r)
            if ws == "before" or days("day = ?", (day,)):
                if now - self.mk_at >= MARKET_EVERY_S:
                    self.market(now, r)
                return out
            if ws == "after":
                if self.checked_day == day:                 # the last minute's check was missed: decided with the last rows
                    out["decided"] = self.no_trade(day, now, first_fail(self.last_rows) or "the window passed", self.last_rows)
                return out
            minute = int(now) // 60
            if minute == self.checked_minute:
                return out
            self.checked_minute, self.checked_day = minute, day
            mk = self.market(now, r)
            rows = checks(now, mk, r, sw, len(open_trades()), len(trades("day = ?", (day,))))
            self.last_rows = rows
            why = first_fail(rows)
            if why is None:
                res = self.enter(now, day, mk, r, sw, rows)
                if isinstance(res, dict):
                    out["entry"] = res
                    out["decided"] = "trade"
                    return out
                why = res
                if why.startswith("no trade · premium"):
                    out["decided"] = self.no_trade(day, now, why, rows, prefixed=True)
                    return out
            if ws == "last":
                out["decided"] = self.no_trade(day, now, why, rows)
            return out

    def mode_now(self) -> str:
        return "real" if switches().get("real") and dx.keys_state()["ready"] else "paper"

    def no_trade(self, day: str, now: float, why: str, rows: list, prefixed: bool = False) -> str:
        text = why if prefixed else f"no trade today · {why}"
        mode = self.mode_now()
        decide(day, now, mode, "no_trade", text, rows)
        logger.info("₿ PE buyer %s: %s", day, text)
        self.send(f"pebuy|day|{day}", [f"₿ PE buyer · {mode.upper()} · {ist(now):%a} {ist(now).day} {ist(now):%b}", text])
        return "no_trade"

    def _real_failed(self, now: float, what: str, exc: dx.DeltaError) -> None:
        self.real_error = {"at": now, "reason": exc.reason, "what": what, "auth": exc.auth}
        logger.warning("₿ PE buyer: Delta real %s failed (%s)", what, exc.reason)
        self.send(f"pebuy|realerr|{int(now)}", [f"Delta real: {exc.reason} · paper used" if what == "entry" else
                                                 f"Delta real: {exc.reason} · exit not done, the put is still open"])

    def enter(self, now: float, day: str, mk: dict, r: dict, sw: dict, rows: list):
        """Buys the put; returns the trade, or the reason it was not bought."""
        try:
            p = pick_put(self.puts(), now, r["target_delta"])
        except Exception as exc:
            return f"no put quotes ({type(exc).__name__})"
        if p is None:
            return "no put with a quote and a delta for the next expiry"
        cost = p["ask"] * r["size"] * CONTRACT_BTC
        if cost > r["capital_usd"]:
            return f"no trade · premium ${cost:,.0f} > capital ${r['capital_usd']:,.0f}"
        mode, px, fees, ids, prot = self.mode_now(), p["ask"], None, [], None
        if mode == "real":
            tick = self.tick(p["symbol"])
            try:
                prot = dx.enter_protected(self.private(), p["product_id"], r["size"], "buy", p["ask"],
                                          lambda x: dx.levels_long(x, r["stop_pct"], r["max_loss_usd"], r["size"], r["target_pct"], tick, CONTRACT_BTC), tick)
                f = prot["fill"]
                px, ids = f["px"], f["order_ids"]
                fees = f["fees"] or None
            except dx.DeltaError as exc:
                self._real_failed(now, "entry", exc)
                mode, prot = "paper", None
        if fees is None:
            fees = fee(px, r["size"], p["spot"] or mk.get("btc"))
        cv = CONTRACT_BTC
        time_exit = at_ist(day, r["time_exit"], 1)
        t = {"day": day, "mode": mode, "symbol": p["symbol"], "product_id": p["product_id"], "strike": p["strike"], "expiry_at": p["expiry_at"],
             "size": r["size"], "contract_value": cv, "entry_at": now, "entry_px": px, "entry_bid": p["bid"], "entry_ask": p["ask"],
             "entry_mark": p["mark"], "delta_in": p["delta"], "btc_in": mk.get("btc"), "ema_fast": mk.get("ema_fast"), "ema_slow": mk.get("ema_slow"),
             "target_px": round(px * (1 + r["target_pct"] / 100.0), 2), "stop_px": round(px * (1 - r["stop_pct"] / 100.0), 2),
             "max_loss_usd": r["max_loss_usd"], "max_loss_px": round(px - r["max_loss_usd"] / (r["size"] * cv), 2),
             "time_exit_at": min(time_exit, p["expiry_at"]) if p["expiry_at"] else time_exit, "fees_usd": round(fees, 4), "usd_inr": usd_inr(),
             "entry_order_ids": json.dumps(ids), "state": "open", "rules_json": json.dumps(r), "events_json": json.dumps([[int(now), p["mark"], mk.get("btc")]]),
             "sl_mode": None, "sl_order_ids": None, "tp_order_ids": None, "bracket_id": None, "delta_sl": None, "delta_tp": None, "sl_log": None}
        if prot:
            t.update({"sl_mode": prot["sl_mode"], "sl_order_ids": json.dumps(prot["sl_order_ids"]), "tp_order_ids": json.dumps(prot["tp_order_ids"]),
                      "bracket_id": None if prot["bracket_id"] is None else str(prot["bracket_id"]), "delta_sl": prot["sl"], "delta_tp": prot["tp"],
                      "sl_log": json.dumps(sl_log_add([], now, prot["log"]))})
        with get_db() as conn:
            cur = conn.execute(f"INSERT INTO crypto_pe_trades ({', '.join(TRADE_COLS)}) VALUES ({', '.join('?' * len(TRADE_COLS))})",
                               tuple(t[k] for k in TRADE_COLS))
            t["id"] = cur.lastrowid
        decide(day, now, mode, "trade", None, rows, t["id"])
        logger.info("₿ PE buyer %s: bought %s × %s @ %s (%s) · delta %s · BTC %s", mode, r["size"], p["symbol"], px, "ask", p["delta"], mk.get("btc"))
        self.send(f"pebuy|entry|{t['id']}", [f"₿ PE buyer · {mode.upper()} · bought {fmt(p['strike'])} P · exp {ist(p['expiry_at']):%d %b} 5:30 PM",
                                             f"{r['size']} @ ${fmt(px, 1)} (ask) · delta {fmt(p['delta'], 2)} · BTC {fmt(mk.get('btc'))}",
                                             f"target ${fmt(t['target_px'], 1)} · stop ${fmt(t['stop_px'], 1)} · max loss ${fmt(r['max_loss_usd'])} · "
                                             f"time exit {ist(t['time_exit_at']).day} {ist(t['time_exit_at']):%b} {ampm(ist(t['time_exit_at']))}"])
        if prot and prot["alert"]:
            self.send(f"pebuy|slalert|{t['id']}", [f"₿ PE buyer · REAL · {fmt(p['strike'])} P: {prot['alert']} (SL ${fmt(prot['sl'], 1)})"])
        return t

    def watch(self, t: dict, now: float, force: Optional[str] = None) -> Optional[dict]:
        if force is None and dx.on_delta(t) and not t.get("exit_error"):
            x = self.delta_fill(t, now)
            if x:
                return x
        q = self.option(t["symbol"])
        kw: dict = {}
        if q:
            kw = {"last_mark": q["mark"], "last_bid": q["bid"], "last_delta": q["delta"], "last_btc": q["spot"], "last_at": now}
            ev = t.get("events_json") or []
            if not ev or int(now) // 60 > int(ev[-1][0]) // 60:              # the minute-by-minute path
                ev.append([int(now), q["mark"], q["spot"]])
                kw["events_json"] = ev
            _update(t["id"], **kw)
            t.update(kw)
        reason = force or (None if t.get("exit_error") else self._reason(t, q["mark"] if q else None, now))
        if reason is None and t.get("mode") != "real":            # paper: a touch between the checks (1m mark candles)
            hit = dx.paper_touch(t, dx.mark_extremes(self.client, t, now), short=False)
            if hit:
                reason, lvl = hit
                q = {**(q or {}), "bid": lvl, "ask": lvl, "mark": lvl}
        if reason is None and t.get("mode") == "real":
            m = q["mark"] if q else None
            reason = delta_guard(self, t, now, m, f"pebuy:{t['id']}", "sell", t["size"], t.get("delta_sl"),
                                 m is not None and t.get("delta_sl") is not None and m <= t["delta_sl"], _update,
                                 f"₿ PE buyer · REAL · #{t['id']}")
        if reason is None:
            return None
        return self.close(t, now, reason, q)

    @staticmethod
    def _reason(t: dict, mark: Optional[float], now: float) -> Optional[str]:
        """Paper: exit_reason. Real with the SL on Delta: Delta holds the stop (and the target when it rests there); the
        app keeps time / expiry. app_watch: the app's SL is delta_sl (the closer of the stop and the max loss)."""
        if t.get("mode") != "real" or not t.get("sl_mode"):
            return exit_reason(t, mark, now)
        if mark is not None:
            if not (dx.on_delta(t) and dx.tp_on_delta(t)) and mark >= t["target_px"]:
                return "target"
            if not dx.on_delta(t) and t.get("delta_sl") is not None and mark <= t["delta_sl"]:
                return "stop"
        if now >= t["time_exit_at"]:
            return "time"
        if t.get("expiry_at") and now >= t["expiry_at"]:
            return "expiry"
        return None

    def delta_fill(self, t: dict, now: float) -> Optional[dict]:
        """A real put whose stop / target rests on Delta: did it fill there? Then the trade closes at Delta's fill."""
        try:
            c = self.private()
            hit = dx.poll_protection(c, t)
        except dx.DeltaError as exc:
            self.last_error = f"#{t['id']} Delta order check: {exc.reason}"
            return None
        if not hit:
            return None
        kind = hit["kind"]
        if kind is None:                                # flat on Delta: the nearer level is the one that filled
            m = t.get("last_mark")
            kind = "stop" if m is not None and t.get("delta_tp") is not None and abs(m - (t.get("delta_sl") or 0)) < abs(m - t["delta_tp"]) else \
                "target" if m is not None else "stop"
        px = hit["px"] if hit["px"] is not None else (t.get("delta_sl") if kind == "stop" else t.get("delta_tp"))
        log = [f"{kind} filled on Delta @ {fmt(px, 1)}"]
        for oid in hit.get("siblings") or []:
            try:
                c.cancel(oid, t["product_id"])
                log.append(f"sibling #{oid} cancelled ✓")
            except dx.DeltaError as exc:
                log.append(f"sibling #{oid} cancel failed: {exc.reason}")
        _update(t["id"], sl_log=sl_log_add(t.get("sl_log"), now, log))
        t["sl_log"] = sl_log_add(t.get("sl_log"), now, log)
        return self.finish(t, now, f"{kind}_delta", px, hit.get("fees"), [hit["order_id"]] if hit.get("order_id") else [], None)

    def edit_sl(self, tid: int, price: float, now: Optional[float] = None) -> dict:
        """Moves an open REAL put's SL (below the mark). {ok, reason, sl}. Rejected by Delta: the old SL stays."""
        now = self.clock() if now is None else float(now)
        with self._lock:
            ts = [t for t in open_trades() if t["id"] == int(tid)]
            if not ts:
                raise ValueError(f"no open trade #{tid}")
            t = ts[0]
            if t["mode"] != "real" or not t.get("sl_mode"):
                raise ValueError("the SL box is for REAL trades (paper: the app watches the rules)")
            new = dx.round_tick(float(price), self.tick(t["symbol"]))
            mark = t.get("last_mark")
            if new <= 0:
                raise ValueError("the SL must be above 0")
            if mark is not None and new >= mark:
                raise ValueError(f"a long put's SL must be below the mark (${fmt(mark, 1)})")
            old = t.get("delta_sl")
            try:
                dx.edit_sl(self.private(), t, new)
            except dx.DeltaError as exc:
                _update(t["id"], sl_log=sl_log_add(t.get("sl_log"), now, [f"SL {dx.money(old)} → {dx.money(new)} rejected: {exc.reason}"]))
                return {"ok": False, "reason": exc.reason, "sl": old}
            where = "Delta ✓" if dx.on_delta(t) else "app"
            _update(t["id"], delta_sl=new, sl_log=sl_log_add(t.get("sl_log"), now, [f"SL {dx.money(old)} → {dx.money(new)} ({where})"]))
            return {"ok": True, "reason": None, "sl": new}

    def close(self, t: dict, now: float, reason: str, q: Optional[dict]) -> Optional[dict]:
        bid = (q or {}).get("bid") or (q or {}).get("mark") or t.get("last_bid") or t.get("last_mark")
        if bid is None:
            self.last_error = f"#{t['id']}: no price to exit at"
            return None
        px, fees_out, ids = bid, None, []
        if t["mode"] == "real":
            c = self.private()
            if dx.on_delta(t):                          # the resting stop / target go first; a failed cancel is logged, the exit goes on
                log = dx.cancel_protection(c, t)
                t["sl_log"] = sl_log_add(t.get("sl_log"), now, log)
                _update(t["id"], sl_log=t["sl_log"], sl_mode="app_watch")
                t["sl_mode"] = "app_watch"
            try:
                f = c.fill(t["product_id"], t["size"], "sell", bid)
                px, ids, fees_out = f["px"], f["order_ids"], (f["fees"] or None)
            except dx.DeltaError as exc:
                self._real_failed(now, "exit", exc)
                _update(t["id"], exit_error=exc.reason)
                return None
        return self.finish(t, now, reason, px, fees_out, ids, q)

    def finish(self, t: dict, now: float, reason: str, px: float, fees_out: Optional[float], ids: list, q: Optional[dict]) -> dict:
        spot = (q or {}).get("spot") or t.get("last_btc")
        if fees_out is None:
            fees_out = fee(px, t["size"], spot, t["contract_value"])
        fees = float(t["fees_usd"] or 0) + fees_out
        pnl = (px - t["entry_px"]) * t["size"] * t["contract_value"] - fees
        risk = min((t["entry_px"] - t["stop_px"]) * t["size"] * t["contract_value"], t["max_loss_usd"])
        kw = {"exit_at": now, "exit_px": px, "exit_bid": (q or {}).get("bid"), "exit_mark": (q or {}).get("mark", t.get("last_mark")), "exit_reason": reason,
              "btc_out": spot, "delta_out": (q or {}).get("delta"), "fees_usd": round(fees, 4), "pnl_usd": round(pnl, 4),
              "pnl_inr": round(pnl * float(t["usd_inr"] or usd_inr()), 2), "r": round(pnl / risk, 3) if risk > 0 else None,
              "exit_order_ids": json.dumps(ids), "exit_error": None, "state": "closed"}
        _update(t["id"], **kw)
        t.update(kw)
        logger.info("₿ PE buyer %s #%s exit %s @ %s · P&L $%.2f", t["mode"], t["id"], reason, px, pnl)
        self.send(f"pebuy|exit|{t['id']}", [f"₿ PE buyer · {t['mode'].upper()} · exit {REASONS.get(reason, reason)} · {fmt(t['strike'])} P",
                                            f"${fmt(t['entry_px'], 1)} → ${fmt(px, 1)} · fees ${fees:.2f}",
                                            f"P&L {'+' if pnl >= 0 else '−'}${abs(pnl):,.2f} · {'+' if pnl >= 0 else '−'}₹{abs(kw['pnl_inr']):,.0f}"])
        return t

    # the owner's actions
    def exit_all(self, reason: str, now: Optional[float] = None) -> list[dict]:
        now = self.clock() if now is None else float(now)
        with self._lock:
            out = []
            for t in open_trades():
                x = self.watch(t, now, force=reason)
                out.append({"id": t["id"], "closed": bool(x), "why": None if x else (self.last_error or "not closed")})
            return out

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
        logger.info("₿ PE buyer switch %s → %s", name, "on" if on else "off")
        if name == "kill" and on:
            self.exit_all("kill")
        self._wake.set()
        return switches()

    # the thread (inside the crypto services: BP_NO_CRYPTO=1 keeps it stopped)
    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="crypto-pebuy", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                act = switches()["enabled"] or bool(open_trades())
            except Exception:
                act = False
            self.running = act
            if act:
                try:
                    self.step()
                except Exception as exc:
                    if dh.db_locked(exc):               # the weekly archive holds the database: retry next tick
                        logger.debug("₿ PE buyer step: database busy (%s); retrying next tick", exc)
                    else:
                        self.last_error = f"{type(exc).__name__}: {dh.clean_error(str(exc))[:160]}"
                        logger.exception("₿ PE buyer step failed")
                self.error_watch()
            self._wake.wait(WATCH_S if act else 30)
            self._wake.clear()


# --- the views ---------------------------------------------------------------------------------------------------------------------

def _dm(t: Optional[float]) -> str:
    return "" if t is None else f"{ist(t).day} {ist(t):%b}"


def _dmt(t: Optional[float]) -> str:
    return "" if t is None else f"{_dm(t)} {ampm(ist(t))}"


def _in(sec: float) -> str:
    sec = max(0, int(sec))
    h, m = sec // 3600, sec % 3600 // 60
    return f"{h}h {m}m" if h else f"{m}m"


def position_view(t: dict, now: float, r: dict) -> dict:
    cv, n = t["contract_value"], t["size"]
    mark = t.get("last_mark")
    pnl = None if mark is None else (mark - t["entry_px"]) * n * cv
    k = float(t.get("usd_inr") or usd_inr())
    first = "stop" if t["stop_px"] >= t["max_loss_px"] else "max loss"
    return {"id": t["id"], "mode": t["mode"], "symbol": t["symbol"], "strike": t["strike"], "expiry_label": _dmt(t["expiry_at"]),
            "entered_label": _dmt(t["entry_at"]), "entry_px": t["entry_px"], "delta_in": t["delta_in"], "btc_in": t["btc_in"], "size": n,
            "btc_qty": n * cv, "premium_usd": round(t["entry_px"] * n * cv, 2), "mark": mark, "delta_now": t.get("last_delta"),
            "btc_now": t.get("last_btc"), "pnl_usd": None if pnl is None else round(pnl, 2),
            "pnl_pct": None if mark is None else round((mark / t["entry_px"] - 1) * 100, 1),
            "pnl_inr": None if pnl is None else round(pnl * k, 0), "fees_so_far": round(float(t["fees_usd"] or 0), 2),
            "target_pct": (t.get("rules_json") or r).get("target_pct"), "stop_pct": (t.get("rules_json") or r).get("stop_pct"),
            "target_px": t["target_px"], "stop_px": t["stop_px"], "max_loss_usd": t["max_loss_usd"], "max_loss_px": t["max_loss_px"],
            "time_exit_label": _dmt(t["time_exit_at"]), "time_exit_in": _in(t["time_exit_at"] - now), "exit_error": t.get("exit_error"),
            "stop_away_usd": None if mark is None else round(mark - max(t["stop_px"], t["max_loss_px"]), 2),
            "stop_away_pct": None if not mark else round((max(t["stop_px"], t["max_loss_px"]) / mark - 1) * 100, 0),
            "itm_pct": None if not t.get("btc_in") else round((t["strike"] / t["btc_in"] - 1) * 100, 1),
            "first": first, "note": f"max loss ${fmt(t['max_loss_px'])} sits {'under' if first == 'stop' else 'above'} the stop, so the "
                                    f"{first} comes first at {fmt(n * cv, 3).rstrip('0').rstrip('.')} BTC",
            **sl_view(t)}


def sl_view(t: dict) -> dict:
    """The SL-on-Delta part of a REAL card: the chip, the levels, the last log lines, the red alert (app watching)."""
    real = t.get("mode") == "real" and bool(t.get("sl_mode"))
    log = t.get("sl_log") or []
    return {"sl_mode": t.get("sl_mode") if real else None, "sl_chip": dx.SL_MODES.get(t.get("sl_mode")) if real else None,
            "delta_sl": t.get("delta_sl"), "delta_tp": t.get("delta_tp"), "sl_editable": real,
            "sl_alert": "SL not on Delta — app watching" if real and t.get("sl_mode") == "app_watch" else None,
            "sl_log": [{"label": ampm(ist(x[0])), "text": x[1]} for x in log[-6:] if isinstance(x, list) and len(x) == 2]}


def state(svc: Optional[PeBuy] = None, now: Optional[float] = None) -> dict:
    now = _now() if now is None else float(now)
    r, sw = rules(), switches()
    day = trading_day(now)
    dec = days("day = ?", (day,))
    opens = open_trades()
    mk = (svc.mk if svc else {}) or {}
    rows = checks(now, mk, r, sw, len(opens), len(trades("day = ?", (day,))))
    ws = window_state(now, r)
    a, b = ampm(r["win_start"]), ampm(r["win_end"])
    win = {"before": (f"opens {a}", None), "open": ("open", True), "last": ("last minute", True),
           "after": (f"closed · {b} passed", False)}[ws]
    rows.append({"key": "window", "label": "Inside the window", "value": win[0], "ok": win[1], "why": ""})
    nc = next_check(now, r)
    keys = dx.keys_state()
    d = ist(now)
    return {"now": now, "now_label": _dmt(now), "switches": sw, "keys": keys, "mode": "real" if sw["real"] and keys["ready"] else "paper",
            "rules": r, "defaults": RULES, "days": list(DAYS), "timeframes": list(TIMEFRAMES), "expiries": EXPIRIES,
            "btc": mk.get("btc"), "market_label": _dmt(mk.get("at")) if mk.get("at") else None, "market_error": mk.get("error"),
            "next_check_label": ampm(ist(nc)), "next_check_in": _in(nc - now), "day_label": f"{ampm('17:30')} → {ampm('17:29')} IST",
            "window_label": f"{a.replace(' PM', '').replace(' AM', '')}–{b}" if a[-2:] == b[-2:] else f"{a}–{b}",
            "check": {"date_label": f"{d:%a} {d.day} {d:%b}", "rows": rows, "decided": ({"decision": dec[0]["decision"], "reason": dec[0]["reason"]} if dec else None),
                      "note": f"If {b} passes with a ✗: “no trade today · <the first failing rule>” (logged + Telegram)."},
            "positions": [position_view(t, now, r) for t in opens], "usd_inr": usd_inr(), "contract_btc": CONTRACT_BTC,
            "real_error": ({**svc.real_error, "at_label": _dmt(svc.real_error["at"])} if svc and svc.real_error else None),
            "health": health(svc, now)}


def health(svc, now: float) -> dict:
    """{running, last_error {text, at, cleared_at} | None, line {tone, text, detail} | None} (delta_health.health_line)."""
    info = svc.error_info() if svc is not None and hasattr(svc, "error_info") else None
    return {"running": bool(svc and svc.running), "last_error": info, "line": dh.health_line(info, now, WATCH_S)}


def _period(mode: str, days_n: int, now: float) -> tuple[list[dict], list[dict]]:
    since = now - max(1, int(days_n)) * 86400
    w, a = "entry_at >= ?", [since]
    if mode in ("paper", "real"):
        w += " AND mode = ?"
        a.append(mode)
    dw, da = "decision = 'no_trade' AND decided_at >= ?", [since]
    if mode in ("paper", "real"):
        dw += " AND mode = ?"
        da.append(mode)
    return trades(w, tuple(a)), days(dw, tuple(da))


def totals(ts: list[dict], nt: list[dict]) -> dict:
    """Closed trades only (their fees in and out); an open put on its own line: unrealised (mark, before fees) and the
    entry fees paid so far, counted in the results when it closes."""
    c = [t for t in ts if t["state"] == "closed"]
    o = [t for t in ts if t["state"] != "closed"]
    p = [float(t["pnl_usd"] or 0) for t in c]
    won = sum(1 for x in p if x > 0)
    return {"trades": len(c), "open": len(ts) - len(c), "won": won, "lost": sum(1 for x in p if x <= 0),
            "win_pct": round(won / len(c) * 100, 1) if c else None, "net_usd": round(sum(p), 2),
            "net_inr": round(sum(float(t["pnl_inr"] or 0) for t in c), 0), "fees_usd": round(sum(float(t["fees_usd"] or 0) for t in c), 2),
            "avg_usd": round(sum(p) / len(c), 2) if c else None, "best_usd": round(max(p), 2) if p else None,
            "worst_usd": round(min(p), 2) if p else None, "no_trade_days": len(nt),
            "open_unreal_usd": round(sum((t["last_mark"] - t["entry_px"]) * t["size"] * t["contract_value"] for t in o
                                         if t.get("last_mark") is not None), 2),
            "open_fees_usd": round(sum(float(t["fees_usd"] or 0) for t in o), 2)}


def trade_row(t: dict) -> dict:
    return {"id": t["id"], "kind": "trade", "day": t["day"], "day_label": _dm(at_ist(t["day"], "12:00")), "mode": t["mode"], "symbol": t["symbol"],
            "strike": t["strike"], "entry_label": ampm(ist(t["entry_at"])), "entry_px": t["entry_px"], "delta_in": t["delta_in"], "btc_in": t["btc_in"],
            "exit_label": _dmt(t["exit_at"]) if t.get("exit_at") else "open", "exit_px": t.get("exit_px"), "exit_reason": t.get("exit_reason"),
            "why": REASONS.get(t.get("exit_reason"), t.get("exit_reason")), "btc_out": t.get("btc_out"), "fees_usd": t.get("fees_usd"),
            "pnl_usd": t.get("pnl_usd"), "pnl_inr": t.get("pnl_inr"), "r": t.get("r"), "state": t["state"], "sort": t["entry_at"],
            "path": [{"label": ampm(ist(e[0])), "day": _dm(e[0]), "mark": e[1], "btc": e[2]} for e in (t.get("events_json") or []) if isinstance(e, list) and len(e) >= 3]}


def trades_view(mode: str = "all", days_n: int = 30, now: Optional[float] = None) -> dict:
    now = _now() if now is None else float(now)
    mode = mode if mode in ("paper", "real") else "all"
    ts, nt = _period(mode, days_n, now)
    rows = [trade_row(t) for t in ts] + [{"kind": "no_trade", "day": d["day"], "day_label": _dm(at_ist(d["day"], "12:00")), "mode": d["mode"],
                                          "reason": d["reason"], "sort": d["decided_at"]} for d in nt]
    rows.sort(key=lambda x: (x["day"], x["sort"]), reverse=True)
    out = {}
    for m in ("all", "paper", "real"):
        a, b = _period(m, days_n, now)
        out[m] = totals(a, b)
    return {"mode": mode, "days": int(days_n), "rows": rows, "totals": out}


CSV_COLS = ("kind", "id", "day", "mode", "symbol", "product_id", "strike", "expiry", "size", "contract_value", "entry_time", "entry_px",
            "entry_bid", "entry_ask", "entry_mark", "delta_in", "btc_in", "ema_fast", "ema_slow", "target_px", "stop_px", "max_loss_usd",
            "max_loss_px", "time_exit", "exit_time", "exit_px", "exit_bid", "exit_mark", "exit_reason", "btc_out", "delta_out", "fees_usd",
            "pnl_usd", "pnl_inr", "usd_inr", "r", "entry_order_ids", "exit_order_ids", "state", "reason")


def csv_text(mode: str = "all", days_n: int = 30, now: Optional[float] = None) -> tuple[str, str]:
    now = _now() if now is None else float(now)
    ts, nt = _period(mode if mode in ("paper", "real") else "all", days_n, now)
    t_ = lambda v: ist(v).strftime("%Y-%m-%d %H:%M:%S") if v else ""     # noqa: E731
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=list(CSV_COLS), extrasaction="ignore")
    w.writeheader()
    for t in sorted(ts, key=lambda x: x["entry_at"]):
        w.writerow({**t, "kind": "trade", "expiry": t_(t["expiry_at"]), "entry_time": t_(t["entry_at"]), "time_exit": t_(t["time_exit_at"]),
                    "exit_time": t_(t.get("exit_at"))})
    for d in sorted(nt, key=lambda x: x["day"]):
        w.writerow({"kind": "no_trade", "day": d["day"], "mode": d["mode"], "reason": d["reason"]})
    return buf.getvalue(), f"btc_pe_buyer_{mode}_{int(days_n)}d_{ist(now):%Y%m%d}.csv"
