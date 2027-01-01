"""₿ Strangle seller: one BTC call + one put sold each night on Delta Exchange India, each leg on its own stop / target.

  entry     every minute inside the entry window (21:30–21:45 IST by default), once a night: for each side (call, put) on
            its own, the next daily expiry (17:30 IST the next day), the strike with the highest BID that is ≤ the premium
            cap ($70 by default). A side with none by the window's last minute is skipped (a "no call ≤ $70" row); a side
            already open, or done for the night (trades per side per night, 1 by default), is never entered again.
            Entry-day switches are the evening's weekday (Mon–Sat on, Sun off by default); the kill switch blocks entries
  exits     per leg, from that leg's own sell price, on the option's mark every ~5 s: stop mark ≥ stop × sell (3×) ·
            target mark ≤ target % of sell (15 %) · time exit (17:25 IST the next day) · the expiry as a last resort ·
            the owner's "Exit now" on that leg · kill. One leg's exit never closes the other.
  night cap the two legs' combined realised + open P&L (after fees) ≤ −cap ($300, 0 = off) buys back every open leg of
            that night (reason "loss cap")
  paper     sells at the bid, buys back at the ask (the mark when there is no ask); fees as the PE buyer (pebuy.fee)
  real      only with DELTA_API_KEY / DELTA_API_SECRET in .env and the Real switch on: the sell goes with its stop + target
            resting on Delta (pebuy_delta.enter_protected: bracket on entry → bracket after the fill → standalone stop
            orders → "app_watch"); Delta-side fills close the leg "stop (Delta)" / "target (Delta)"; any exit the app starts
            cancels the resting orders first. An entry error → the leg runs on paper with a red line (as the PE buyer).
Every default lives in RULES / SWITCHES; the saved values sit in crypto_strangle_config (validated). Records never deleted."""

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

SYMBOL = pb.SYMBOL
CHAIN_URL = pb.PUTS_URL
CHAIN_PARAMS = {"contract_types": "call_options,put_options", "underlying_asset_symbols": "BTC"}
CONTRACT_BTC = pb.CONTRACT_BTC
SIDES = ("call", "put")
LETTER = {"call": "C", "put": "P"}
DAYS = pb.DAYS
DAYS_LONG = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
WATCH_S = 5.0
MARKET_EVERY_S = 55
MARKET_IDLE_S = 600
REASONS = {"stop": "stop", "target": "target", "time": "time", "expiry": "expiry", "loss_cap": "loss cap", "kill": "kill",
           "exit_now": "exit now", "stop_delta": "stop (Delta)", "target_delta": "target (Delta)"}

RULES = {"win_start": "21:30", "win_end": "21:45", "premium_cap": 70.0, "stop_mult": 3.0, "target_pct": 15.0, "time_exit": "17:25",
         "size": 1000, "loss_cap_usd": 300.0, "max_per_side": 1, "days": [True, True, True, True, True, True, False],
         "capital_usd": 3000.0, "usd_inr": 85.0}
SWITCHES = {"enabled": False, "paper": True, "real": False, "telegram": True, "kill": False}
INTS = ("size", "max_per_side")
FLOATS = ("premium_cap", "stop_mult", "target_pct", "loss_cap_usd", "capital_usd", "usd_inr")
TRADE_COLS = ("night", "mode", "side", "symbol", "product_id", "strike", "expiry_at", "size", "contract_value", "entry_at", "entry_px",
              "entry_bid", "entry_ask", "entry_mark", "btc_in", "stop_px", "target_px", "time_exit_at", "fees_usd", "usd_inr",
              "entry_order_ids", "state", "rules_json", "events_json", "sl_mode", "sl_order_ids", "tp_order_ids", "bracket_id",
              "delta_sl", "delta_tp", "sl_log")


def _now() -> float:
    return _time.time()


ist, fmt, at_ist, _f = pb.ist, pb.fmt, pb.at_ist, pb._f


# --- settings ----------------------------------------------------------------------------------------------------------------------

def _load(key: str, base: dict) -> tuple[dict, set]:
    with get_db() as conn:
        r = conn.execute("SELECT value FROM crypto_strangle_config WHERE key = ?", (key,)).fetchone()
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
        conn.execute("INSERT INTO crypto_strangle_config (key, value, updated) VALUES (?, ?, ?) ON CONFLICT(key) DO UPDATE SET "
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
        return "the entry window must start before it ends"
    if r["win_start"] < "17:30":
        return "the entry window must start at or after 17:30 IST (after the daily expiry, so the next expiry is tomorrow's)"
    if r["time_exit"] >= "17:30":
        return "time exit must be before 17:30 IST (the expiry)"
    for k in INTS:
        if not isinstance(r[k], int) or isinstance(r[k], bool):
            return f"{k} must be a whole number"
    for k in FLOATS:
        if not isinstance(r[k], (int, float)) or isinstance(r[k], bool):
            return f"{k} must be a number"
    if not 1 <= r["premium_cap"] <= 10000:
        return "premium cap must be $1 … $10,000"
    if not 1.1 <= r["stop_mult"] <= 20:
        return "stop multiple must be 1.1 … 20 × the sell price"
    if not 0 < r["target_pct"] < 100:
        return "target % must be in (0, 100)"
    if not 1 <= r["size"] <= 100000:
        return "size must be 1 … 100,000 contracts"
    if not 0 <= r["loss_cap_usd"] <= 1_000_000:
        return "night loss cap must be 0 (off) … $1,000,000"
    if not 1 <= r["max_per_side"] <= 5:
        return "trades per side per night must be 1 … 5"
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
        logger.warning("₿ Strangle: saved rules rejected (%s); using the defaults", validate(r))
        return base
    return r


def save_rules(values: dict, reset: bool = False) -> dict:
    bad = sorted(k for k in values if k not in RULES)
    if bad:
        raise ValueError(f"not a Strangle seller rule: {bad}")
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

def night_of(now: float) -> str:
    """The evening an entry belongs to: the IST calendar date (the window is 17:30 … 23:59)."""
    return ist(now).date().isoformat()


def parse(t: dict) -> Optional[dict]:
    p = pb.parse_put(t)
    if not p:
        return None
    s = p["symbol"]
    p["side"] = "call" if s.startswith("C-") else "put" if s.startswith("P-") else None
    p["ask"] = p["ask"] if p["ask"] else None
    return p if p["side"] else None


def pick(tickers: list[dict], now: float, side: str, cap: float) -> tuple[Optional[dict], Optional[dict]]:
    """The next expiry's strike on `side` with the highest bid ≤ cap (ties: the farther out of the money), and the
    cheapest one above the cap (for the "nearest" note)."""
    ps = [p for p in (parse(t) for t in tickers) if p and p["side"] == side and p["expiry_at"] and p["expiry_at"] > now]
    if not ps:
        return None, None
    exp = min(p["expiry_at"] for p in ps)
    q = [p for p in ps if p["expiry_at"] == exp and p["bid"] and p["bid"] > 0]
    under = [p for p in q if p["bid"] <= cap]
    over = [p for p in q if p["bid"] > cap]
    otm = (lambda p: p["strike"]) if side == "call" else (lambda p: -p["strike"])
    best = max(under, key=lambda p: (p["bid"], otm(p))) if under else None
    near = min(over, key=lambda p: (p["bid"], -otm(p))) if over else None
    return best, near


def leg_reason(t: dict, mark: Optional[float], now: float) -> Optional[str]:
    """The first exit hit on this tick. Paper and app_watch legs: stop / target on the mark. A REAL leg with its stop on
    Delta: Delta holds the stop (and the target when it rests there); the app keeps time / expiry."""
    if mark is not None:
        if not (dx.on_delta(t) and dx.tp_on_delta(t)) and mark <= t["target_px"]:
            return "target"
        if not dx.on_delta(t) and mark >= t["stop_px"]:
            return "stop"
    if now >= t["time_exit_at"]:
        return "time"
    if t.get("expiry_at") and now >= t["expiry_at"]:
        return "expiry"
    return None


def leg_pnl(t: dict, px: Optional[float] = None) -> Optional[float]:
    """Before fees: (sell − buy-back) × size × contract (px = the mark for an open leg)."""
    px = t.get("exit_px") if px is None and t["state"] == "closed" else px if px is not None else t.get("last_mark")
    return None if px is None else (t["entry_px"] - px) * t["size"] * t["contract_value"]


def night_net(legs: list[dict]) -> float:
    """Realised (after fees) + open (mark, less the fees paid so far) for one night's legs."""
    tot = 0.0
    for t in legs:
        if t["state"] == "closed":
            tot += float(t.get("pnl_usd") or 0)
        else:
            tot += (leg_pnl(t) or 0.0) - float(t.get("fees_usd") or 0)
    return tot


# --- the store ------------------------------------------------------------------------------------------------------------------------

_dec = pb._dec


def legs(where: str = "1", args: tuple = (), order: str = "id DESC") -> list[dict]:
    with get_db() as conn:
        return [_dec(r) for r in conn.execute(f"SELECT * FROM crypto_strangle_trades WHERE {where} ORDER BY {order}", args).fetchall()]


def open_legs() -> list[dict]:
    return legs("state = 'open'", order="id")


def day_rows(where: str = "1", args: tuple = ()) -> list[dict]:
    with get_db() as conn:
        return [dict(r) for r in conn.execute(f"SELECT * FROM crypto_strangle_days WHERE {where} ORDER BY night DESC", args).fetchall()]


def _update(tid: int, **kw) -> None:
    kw = {k: (json.dumps(v) if isinstance(v, (dict, list)) else v) for k, v in kw.items()}
    with get_db() as conn:
        conn.execute(f"UPDATE crypto_strangle_trades SET {', '.join(f'{k} = ?' for k in kw)} WHERE id = ?", (*kw.values(), tid))


def record_day(night: str, side: str, now: float, mode: str, decision: str, reason: str) -> bool:
    with get_db() as conn:
        return conn.execute("INSERT OR IGNORE INTO crypto_strangle_days (night, side, decided_at, mode, decision, reason) VALUES (?,?,?,?,?,?)",
                            (night, side, now, mode, decision, reason)).rowcount > 0


def side_state(night: str, side: str, r: dict) -> dict:
    """Open on this side (any night) · legs done tonight · skipped tonight · can it enter."""
    op = [t for t in open_legs() if t["side"] == side]
    done = len(legs("night = ? AND side = ?", (night, side)))
    skipped = bool(day_rows("night = ? AND side = ?", (night, side)))
    return {"open": bool(op), "done": done, "skipped": skipped, "can": not op and done < r["max_per_side"] and not skipped}


# --- the engine (one instance per app: the service thread and the routes share it) ---------------------------------------------------

class Strangle(dh.DeltaErrors):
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
        self.real_error: Optional[dict] = None
        self.last_error: Optional[str] = None      # Delta errors: text + since / cleared (delta_health.DeltaErrors)
        self.running = False
        self.ticks: dict = {}

    ERR_NAME = "Strangle"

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
            logger.exception("₿ Strangle Telegram failed")
            return False

    # market data (Delta public)
    def market(self, now: float, r: dict) -> dict:
        out: dict = {"at": now, "cand": {}, "near": {}}
        try:
            res = self.client.get(pb.TICKER_URL.format(symbol=SYMBOL), {}, timeout=sc.TICKER_TIMEOUT_S).get("result") or {}
            out["btc"] = _f(res.get("mark_price")) or _f(res.get("close"))
            body = self.client.get(CHAIN_URL, dict(CHAIN_PARAMS), timeout=10)
            chain = (body.get("result") or []) if isinstance(body, dict) else []
            for side in SIDES:
                out["cand"][side], out["near"][side] = pick(chain, now, side, r["premium_cap"])
            out["chain_n"] = len(chain)
        except Exception as exc:
            out["error"] = f"{type(exc).__name__}: {dh.clean_error(str(exc))[:100]}"
            self.last_error = out["error"]
        else:
            self.error_cleared(now)                     # a good market read: the last error is "recovered"
        self.mk, self.mk_at = out, now
        return out

    def option(self, symbol: str) -> Optional[dict]:
        try:
            out = parse(self.client.get(pb.TICKER_URL.format(symbol=symbol), {}, timeout=sc.TICKER_TIMEOUT_S).get("result") or {})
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
            out: dict = {"exits": [], "entries": [], "skipped": [], "capped": []}
            for t in open_legs():
                x = self.watch(t, now)
                if x:
                    out["exits"].append(x)
            out["capped"] = self.cap_check(now)
            sw, r = switches(), rules()
            if not sw["enabled"]:
                return out
            ws = pb.window_state(now, r)
            if ws in ("before", "after"):
                soon = ws == "before" and at_ist(night_of(now), r["win_start"]) - now <= 7200
                if now - self.mk_at >= (MARKET_EVERY_S if soon else MARKET_IDLE_S):
                    self.market(now, r)
                return out
            minute = int(now) // 60
            if minute == self.checked_minute:
                return out
            self.checked_minute = minute
            mk = self.market(now, r)
            if sw["kill"]:
                return out
            night, wd = night_of(now), ist(now).weekday()
            mode = self.mode_now()
            if not r["days"][wd]:
                record_day(night, "night", now, mode, "off", f"{DAYS_LONG[wd]} evening · entry day off")
                return out
            for side in SIDES:
                if side_state(night, side, r)["can"] and (mk.get("cand") or {}).get(side):
                    res = self.enter(now, night, side, mk["cand"][side], mk, r)
                    if isinstance(res, dict):
                        out["entries"].append(res)
            if ws == "last":
                for side in SIDES:
                    st = side_state(night, side, r)
                    if st["can"] and not st["done"]:
                        out["skipped"].append(self.skip(now, night, side, mk, r, mode))
            return out

    def skip(self, now: float, night: str, side: str, mk: dict, r: dict, mode: str) -> str:
        n = (mk.get("near") or {}).get(side)
        cap = fmt(r["premium_cap"])
        why = f"no {side} ≤ ${cap}" + (f" (nearest {fmt(n['strike'])} {LETTER[side]} at ${fmt(n['bid'])})" if n else
                                        " (no quotes)" if mk.get("error") else "")
        other = "put" if side == "call" else "call"
        if legs("night = ? AND side = ?", (night, other)):
            why += f" · {other} only"
        if record_day(night, side, now, mode, "skipped", why):
            logger.info("₿ Strangle %s %s: %s", night, side, why)
            self.send(f"strangle|skip|{night}|{side}", [f"₿ Strangle · {mode.upper()} · {ist(now):%a} {ist(now).day} {ist(now):%b}", why])
        return why

    def _real_failed(self, now: float, what: str, exc: dx.DeltaError) -> None:
        self.real_error = {"at": now, "reason": exc.reason, "what": what, "auth": exc.auth}
        logger.warning("₿ Strangle: Delta real %s failed (%s)", what, exc.reason)
        self.send(f"strangle|realerr|{int(now)}", [f"Delta real: {exc.reason} · paper used" if what == "entry" else
                                                   f"Delta real: {exc.reason} · exit not done, the leg is still open"])

    def enter(self, now: float, night: str, side: str, c: dict, mk: dict, r: dict):
        """Sells one leg at the bid (paper) or on Delta with its stop + target (real); returns the leg."""
        mode, px, fees, ids, prot = self.mode_now(), c["bid"], None, [], None
        if mode == "real":
            tick = self.tick(c["symbol"])
            try:
                prot = dx.enter_protected(self.private(), c["product_id"], r["size"], "sell", c["bid"],
                                          lambda x: dx.levels_short(x, r["stop_mult"], r["target_pct"], tick), tick)
                f = prot["fill"]
                px, ids, fees = f["px"], f["order_ids"], (f["fees"] or None)
            except dx.DeltaError as exc:
                self._real_failed(now, "entry", exc)
                mode, prot = "paper", None
        if fees is None:
            fees = pb.fee(px, r["size"], c["spot"] or mk.get("btc"))
        stop_px, target_px = round(px * r["stop_mult"], 2), round(px * r["target_pct"] / 100.0, 2)
        if prot:
            stop_px, target_px = prot["sl"], prot["tp"]
        te = at_ist(night, r["time_exit"], 1)
        t = {"night": night, "mode": mode, "side": side, "symbol": c["symbol"], "product_id": c["product_id"], "strike": c["strike"],
             "expiry_at": c["expiry_at"], "size": r["size"], "contract_value": CONTRACT_BTC, "entry_at": now, "entry_px": px,
             "entry_bid": c["bid"], "entry_ask": c["ask"], "entry_mark": c["mark"], "btc_in": mk.get("btc") or c["spot"], "stop_px": stop_px,
             "target_px": target_px, "time_exit_at": min(te, c["expiry_at"]) if c["expiry_at"] else te, "fees_usd": round(fees, 4),
             "usd_inr": usd_inr(), "entry_order_ids": json.dumps(ids), "state": "open", "rules_json": json.dumps(r),
             "events_json": json.dumps([[int(now), c["mark"], mk.get("btc")]]), "sl_mode": None, "sl_order_ids": None, "tp_order_ids": None,
             "bracket_id": None, "delta_sl": None, "delta_tp": None, "sl_log": None}
        if prot:
            t.update({"sl_mode": prot["sl_mode"], "sl_order_ids": json.dumps(prot["sl_order_ids"]), "tp_order_ids": json.dumps(prot["tp_order_ids"]),
                      "bracket_id": None if prot["bracket_id"] is None else str(prot["bracket_id"]), "delta_sl": prot["sl"],
                      "delta_tp": prot["tp"], "sl_log": json.dumps(pb.sl_log_add([], now, prot["log"]))})
        with get_db() as conn:
            cur = conn.execute(f"INSERT INTO crypto_strangle_trades ({', '.join(TRADE_COLS)}) VALUES ({', '.join('?' * len(TRADE_COLS))})",
                               tuple(t[k] for k in TRADE_COLS))
            t["id"] = cur.lastrowid
        for k in ("sl_order_ids", "tp_order_ids", "sl_log", "rules_json", "events_json"):
            t[k] = json.loads(t[k]) if t[k] else ([] if k != "rules_json" else {})
        logger.info("₿ Strangle %s: sold %s × %s @ %s (bid)", mode, r["size"], c["symbol"], px)
        self.send(f"strangle|entry|{t['id']}", [f"₿ Strangle · {mode.upper()} · sold {fmt(c['strike'])} {LETTER[side]} · exp {ist(c['expiry_at']).day} "
                                                f"{ist(c['expiry_at']):%b} 5:30 PM", f"{r['size']} @ ${fmt(px, 1)} (bid) · BTC {fmt(t['btc_in'])}",
                                                f"stop ${fmt(stop_px, 1)} · target ${fmt(target_px, 2)} · time exit "
                                                f"{ist(t['time_exit_at']).day} {ist(t['time_exit_at']):%b} {ampm(ist(t['time_exit_at']))}"])
        if prot and prot["alert"]:
            self.send(f"strangle|slalert|{t['id']}", [f"₿ Strangle · REAL · {fmt(c['strike'])} {LETTER[side]}: {prot['alert']} (SL ${fmt(stop_px, 1)})"])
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
            reason = pb.delta_guard(self, t, now, m, f"strangle:{t['id']}", "buy", t["size"], t.get("stop_px"),
                                    m is not None and m >= t["stop_px"], _update, f"₿ Strangle · REAL · #{t['id']}")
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
        log = [f"{kind} filled on Delta @ {fmt(px, 1)}"]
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
        logger.info("₿ Strangle %s #%s %s exit %s @ %s · P&L $%.2f", t["mode"], t["id"], t["side"], reason, px, pnl)
        sg = lambda v: "+" if v >= 0 else "−"    # noqa: E731
        self.send(f"strangle|exit|{t['id']}", [f"₿ Strangle · {t['mode'].upper()} · {t['side']} out · {REASONS.get(reason, reason)} · "
                                               f"{fmt(t['strike'])} {LETTER[t['side']]}", f"sold ${fmt(t['entry_px'], 1)} → bought ${fmt(px, 1)} · fees ${fees:.2f}",
                                               f"P&L {sg(pnl)}${abs(pnl):,.2f} · {sg(pnl)}₹{abs(kw['pnl_inr']):,.0f}"])
        night = legs("night = ?", (t["night"],))
        if night and all(x["state"] == "closed" for x in night):
            net = sum(float(x["pnl_usd"] or 0) for x in night)
            parts = " · ".join(f"{x['side']} {sg(float(x['pnl_usd'] or 0))}${abs(float(x['pnl_usd'] or 0)):,.2f} "
                               f"({REASONS.get(x['exit_reason'], x['exit_reason'])})" for x in sorted(night, key=lambda x: x["id"]))
            self.send(f"strangle|night|{t['night']}", [f"₿ Strangle · night {pb._dm(at_ist(t['night'], '12:00'))} · net {sg(net)}${abs(net):,.2f}", parts])
        return t

    def cap_check(self, now: float) -> list[dict]:
        """The night loss cap: realised + open after fees ≤ −cap buys back every open leg of that night."""
        out = []
        for night in sorted({t["night"] for t in open_legs()}):
            ls = legs("night = ?", (night,), order="id")
            cap = float(((ls[0].get("rules_json") or {}) if ls else {}).get("loss_cap_usd", rules()["loss_cap_usd"]) or 0)
            if cap <= 0 or night_net(ls) > -cap:
                continue
            logger.info("₿ Strangle %s: night loss cap $%s hit", night, cap)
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
                raise ValueError(f"a sold leg's SL must be above the mark (${fmt(mark, 1)})")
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
        logger.info("₿ Strangle switch %s → %s", name, "on" if on else "off")
        if name == "kill" and on:
            self.exit_all("kill")
        self._wake.set()
        return switches()

    # the thread (inside the crypto services: BP_NO_CRYPTO=1 keeps it stopped)
    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="crypto-strangle", daemon=True)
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
                        logger.debug("₿ Strangle step: database busy (%s); retrying next tick", exc)
                    else:
                        self.last_error = f"{type(exc).__name__}: {dh.clean_error(str(exc))[:160]}"
                        logger.exception("₿ Strangle step failed")
                self.error_watch()
            self._wake.wait(WATCH_S if act else 30)
            self._wake.clear()


# --- the views ---------------------------------------------------------------------------------------------------------------------

_dm, _dmt, _in = pb._dm, pb._dmt, pb._in


def leg_extra(t: dict) -> dict:
    """The card's derived lines for a short leg: premium kept (sell − mark as % of the sell), the stop's distance from the
    mark ($ and % of the mark), the strike against BTC at entry (% above for a call, below for a put) and BTC now."""
    sp, mark, stop = float(t["entry_px"] or 0), t.get("last_mark"), t.get("stop_px")
    btc_in, btc_now = t.get("btc_in"), t.get("last_btc")
    rj = t.get("rules_json") or {}
    tp = rj.get("target_pct")
    return {"kept_pct": None if mark is None or not sp else round((sp - mark) / sp * 100, 1),
            "kept_target_pct": None if tp is None else round(100 - float(tp), 1),
            "stop_away_usd": None if mark is None or stop is None else round(stop - mark, 2),
            "stop_away_pct": None if mark is None or stop is None or not mark else round((stop / mark - 1) * 100, 0),
            "btc_in": btc_in, "btc_now": btc_now,
            "strike_vs_btc_pct": None if not btc_in else round(abs(t["strike"] / btc_in - 1) * 100, 1),
            "strike_side": "above" if (btc_in and t["strike"] >= btc_in) else "below"}


def leg_view(t: dict, now: float) -> dict:
    rj = t.get("rules_json") or {}
    mark = t.get("last_mark")
    g = leg_pnl(t)
    k = float(t.get("usd_inr") or usd_inr())
    return {"id": t["id"], "mode": t["mode"], "side": t["side"], "label": f"{t['side'].upper()} {fmt(t['strike'])}", "symbol": t["symbol"],
            "strike": t["strike"], "night": t["night"], "expiry_label": _dmt(t["expiry_at"]), "entered_label": ampm(ist(t["entry_at"])),
            "entered_full": _dmt(t["entry_at"]), "entry_px": t["entry_px"], "mark": mark, "ask": t.get("last_ask"), "size": t["size"],
            "stop_px": t["stop_px"], "target_px": t["target_px"], "stop_mult": rj.get("stop_mult"), "target_pct": rj.get("target_pct"),
            "pnl_usd": None if g is None else round(g, 2), "pnl_inr": None if g is None else round(g * k, 0),
            "fees_so_far": round(float(t["fees_usd"] or 0), 2), "time_exit_label": _dmt(t["time_exit_at"]), "time_exit_in": _in(t["time_exit_at"] - now),
            "exit_error": t.get("exit_error"), **leg_extra(t), **pb.sl_view(t)}


def target_net(ls: list[dict]) -> float:
    """The night's net if every open leg is bought back at its target (fees in and out), plus the closed legs' P&L."""
    tot = 0.0
    for t in ls:
        if t["state"] == "closed":
            tot += float(t.get("pnl_usd") or 0)
        else:
            out = pb.fee(t["target_px"], t["size"], t.get("last_btc") or t.get("btc_in"), t["contract_value"])
            tot += (t["entry_px"] - t["target_px"]) * t["size"] * t["contract_value"] - float(t.get("fees_usd") or 0) - out
    return tot


def nights_view(opens: list[dict], now: float) -> list[dict]:
    out = []
    for night in sorted({t["night"] for t in opens}):
        ls = legs("night = ?", (night,), order="id")
        cap = float(((ls[0].get("rules_json") or {}) if ls else {}).get("loss_cap_usd", rules()["loss_cap_usd"]) or 0)
        net = night_net(ls)
        te = min(t["time_exit_at"] for t in ls if t["state"] == "open")
        k = float(ls[0].get("usd_inr") or usd_inr())
        out.append({"night": night, "night_label": _dm(at_ist(night, "12:00")), "net_usd": round(net, 2), "net_inr": round(net * k, 0),
                    "cap_usd": cap, "cap_used_pct": None if cap <= 0 else round(max(0.0, -net) / cap * 100, 0),
                    "premium_usd": round(sum(t["entry_px"] * t["size"] * t["contract_value"] for t in ls), 2),
                    "target_net_usd": round(target_net(ls), 2),
                    "time_exit_label": _dmt(te), "time_exit_in": _in(te - now), "open": sum(1 for t in ls if t["state"] == "open")})
    return out


def state(svc: Optional[Strangle] = None, now: Optional[float] = None) -> dict:
    now = _now() if now is None else float(now)
    r, sw = rules(), switches()
    keys = dx.keys_state()
    mk = (svc.mk if svc else {}) or {}
    night = night_of(now)
    d = ist(now)
    wd = d.weekday()
    opens = open_legs()
    a, b = ampm(r["win_start"]), ampm(r["win_end"])
    win_label = f"{a.replace(' PM', '').replace(' AM', '')}–{b}" if a[-2:] == b[-2:] else f"{a}–{b}"
    ws = pb.window_state(now, r)
    cap = fmt(r["premium_cap"])
    rows = [{"key": "day", "label": f"Day switch ({DAYS[wd]})", "value": "on" if r["days"][wd] else "off", "ok": bool(r["days"][wd])},
            {"key": "window", "label": "Inside the window", "value": {"before": f"opens {a}", "open": "open", "last": "last minute",
                                                                      "after": f"closed · {b} passed"}[ws],
             "ok": True if ws in ("open", "last") else None if ws == "before" else False}]
    for side in SIDES:
        st = side_state(night, side, r)
        rows.append({"key": f"{side}_side", "label": f"{side.capitalize()} side · open / done tonight",
                     "value": f"{'open' if st['open'] else 'skipped' if st['skipped'] else 'none'} · {st['done']} of {r['max_per_side']}", "ok": st["can"]})
    tonight = legs("night = ?", (night,))
    for side in SIDES:
        mine = sorted((t for t in tonight if t["side"] == side), key=lambda t: t["id"])
        if mine:                                       # entered tonight: what was sold (and its exit), not a live candidate
            t = mine[-1]
            val = f"sold {fmt(t['strike'])} {LETTER[side]} @ ${t['entry_px']:,.2f} · {ampm(ist(t['entry_at']))}"
            if t["state"] == "closed":
                val += (f" · bought back ${float(t['exit_px'] or 0):,.2f} ({REASONS.get(t['exit_reason'], t['exit_reason'])})"
                        f" · {ampm(ist(t['exit_at']))}" if t.get("exit_at") else "")
            rows.append({"key": f"{side}_pick", "label": side.capitalize(), "value": val, "ok": True})
            continue
        c, n = (mk.get("cand") or {}).get(side), (mk.get("near") or {}).get(side)
        val = (f"{fmt(c['strike'])} {LETTER[side]} · ${fmt(c['bid'])} bid" if c else
               f"none · nearest {fmt(n['strike'])} {LETTER[side]} ${fmt(n['bid'])}" if n else "—")
        rows.append({"key": f"{side}_pick", "label": f"{side.capitalize()} it would sell (≤ ${cap})", "value": val,
                     "ok": True if c else False if (n or mk.get("cand")) else None})
    loss = night_net(tonight) if tonight else 0.0
    rows.append({"key": "loss", "label": "Night loss so far / cap", "value": f"${fmt(max(0.0, -loss))} / " + (f"${fmt(r['loss_cap_usd'])}" if r["loss_cap_usd"] > 0 else "off"),
                 "ok": r["loss_cap_usd"] <= 0 or loss > -r["loss_cap_usd"]})
    if sw.get("kill"):
        rows.append({"key": "kill", "label": "Kill switch", "value": "on · no entries", "ok": False})
    nc = pb.next_check(now, r)
    exp_t = at_ist(night, "17:30", 1)                  # tonight's entries expire 5:30 PM the next day
    return {"now": now, "now_label": _dmt(now), "switches": sw, "keys": keys, "mode": "real" if sw["real"] and keys["ready"] else "paper",
            "rules": r, "defaults": defaults(), "days": list(DAYS), "btc": mk.get("btc"), "market_label": _dmt(mk.get("at")) if mk.get("at") else None,
            "market_error": mk.get("error"), "window_label": win_label, "next_entry_label": ampm(ist(nc)), "next_entry_in": _in(nc - now),
            "expiry_label": f"{ampm(ist(exp_t))} tomorrow",
            "time_exit_label": ampm(r["time_exit"]),
            "check": {"date_label": f"{d:%a} {d.day} {d:%b}", "rows": rows,
                      "note": f"A side with no strike ≤ ${cap} is skipped (“no call ≤ ${cap} · put only”). After an exit, that side is done for the night."},
            "legs": [leg_view(t, now) for t in opens], "nights": nights_view(opens, now), "usd_inr": usd_inr(), "contract_btc": CONTRACT_BTC,
            "sl_alerts": [f"{x['side'].upper()} {fmt(x['strike'])}: SL not on Delta — app watching" for x in opens
                          if x["mode"] == "real" and x.get("sl_mode") == "app_watch"],
            "real_error": ({**svc.real_error, "at_label": _dmt(svc.real_error["at"])} if svc and svc.real_error else None),
            "health": pb.health(svc, now)}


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


def totals(ts: list[dict]) -> dict:
    """Closed legs only (their fees in and out); the open legs on their own line: unrealised (mark, before fees) and the
    entry fees paid so far, counted in the results when the leg closes."""
    c = [t for t in ts if t["state"] == "closed"]
    o = [t for t in ts if t["state"] != "closed"]
    p = [float(t["pnl_usd"] or 0) for t in c]
    won = sum(1 for x in p if x > 0)
    why = [t.get("exit_reason") for t in c]
    return {"nights": len({t["night"] for t in c}), "legs": len(c), "open": len(ts) - len(c), "won": won, "lost": sum(1 for x in p if x <= 0),
            "win_pct": round(won / len(c) * 100, 1) if c else None, "net_usd": round(sum(p), 2),
            "net_inr": round(sum(float(t["pnl_inr"] or 0) for t in c), 0), "fees_usd": round(sum(float(t["fees_usd"] or 0) for t in c), 2),
            "open_unreal_usd": round(sum(leg_pnl(t) or 0.0 for t in o), 2), "open_fees_usd": round(sum(float(t["fees_usd"] or 0) for t in o), 2),
            "avg_usd": round(sum(p) / len(c), 2) if c else None, "best_usd": round(max(p), 2) if p else None,
            "worst_usd": round(min(p), 2) if p else None, "stops": sum(1 for x in why if x in ("stop", "stop_delta")),
            "targets": sum(1 for x in why if x in ("target", "target_delta")), "time_exits": sum(1 for x in why if x in ("time", "expiry")),
            "cap_hits": len({t["night"] for t in c if t.get("exit_reason") == "loss_cap"}),
            "other": sum(1 for x in why if x in ("kill", "exit_now"))}


SIDE_ORDER = {"night": 0, "call": 1, "put": 2}


def leg_row(t: dict) -> dict:
    return {"id": t["id"], "kind": "leg", "night": t["night"], "night_label": _dm(at_ist(t["night"], "12:00")), "mode": t["mode"], "side": t["side"],
            "strike": t["strike"], "symbol": t["symbol"], "entry_label": ampm(ist(t["entry_at"])), "entry_px": t["entry_px"], "btc_in": t["btc_in"],
            "exit_label": _dmt(t["exit_at"]) if t.get("exit_at") else "open", "exit_px": t.get("exit_px"), "exit_reason": t.get("exit_reason"),
            "why": REASONS.get(t.get("exit_reason"), t.get("exit_reason")), "btc_out": t.get("btc_out"), "fees_usd": t.get("fees_usd"),
            "pnl_usd": t.get("pnl_usd"), "pnl_inr": t.get("pnl_inr"), "state": t["state"], "sl_mode": t.get("sl_mode"), "sort": t["entry_at"],
            "open_pnl_usd": None if t["state"] == "closed" or leg_pnl(t) is None else round(leg_pnl(t), 2)}


def trades_view(mode: str = "all", days_n: int = 30, now: Optional[float] = None) -> dict:
    now = _now() if now is None else float(now)
    mode = mode if mode in ("paper", "real") else "all"
    ts, ds = _period(mode, days_n, now)
    rows = [leg_row(t) for t in ts] + [{"kind": "off" if d["side"] == "night" else "skipped", "night": d["night"],
                                        "night_label": _dm(at_ist(d["night"], "12:00")), "mode": d["mode"], "side": d["side"], "reason": d["reason"],
                                        "sort": d["decided_at"]} for d in ds]
    rows.sort(key=lambda x: (x["night"], -SIDE_ORDER.get(x["side"], 3), x["sort"]), reverse=True)
    return {"mode": mode, "days": int(days_n), "rows": rows, "totals": {m: totals(_period(m, days_n, now)[0]) for m in ("all", "paper", "real")}}


CSV_COLS = ("kind", "id", "night", "mode", "side", "symbol", "product_id", "strike", "expiry", "size", "contract_value", "entry_time", "entry_px",
            "entry_bid", "entry_ask", "entry_mark", "btc_in", "stop_px", "target_px", "time_exit", "exit_time", "exit_px", "exit_ask", "exit_mark",
            "exit_reason", "btc_out", "fees_usd", "pnl_usd", "pnl_inr", "usd_inr", "sl_mode", "delta_sl", "delta_tp", "entry_order_ids",
            "exit_order_ids", "state", "reason")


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
    for d in sorted(ds, key=lambda x: (x["night"], x["side"])):
        w.writerow({"kind": "off" if d["side"] == "night" else "skipped", "night": d["night"], "mode": d["mode"],
                    "side": "" if d["side"] == "night" else d["side"], "reason": d["reason"]})
    return buf.getvalue(), f"btc_strangle_{mode}_{int(days_n)}d_{ist(now):%Y%m%d}.csv"

