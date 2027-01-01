"""₿ PE buyer + Strangle seller · Delta Exchange India's private REST, thin (only what the two strategies send).

  base       https://api.india.delta.exchange
  signature  HMAC-SHA256(secret, method + timestamp + path + query string ("?a=b" or "") + body) as hex
  headers    api-key, timestamp (unix seconds), signature, User-Agent (generic), Content-Type application/json
  order      POST /v2/orders {product_id, size, side buy|sell, order_type limit_order, limit_price, time_in_force ioc};
             what the IOC limit did not fill goes once as a market_order (never chased further, never retried blindly)
  fill       the order reply's average_fill_price / unfilled_size / paid_commission, else GET /v2/orders/{id}
  stops      (REAL legs only) the exchange-side stop + target, tried in this order (enter_protected):
               1. bracket on entry: the entry order carries bracket_stop_loss_price / bracket_take_profit_price,
                  bracket_stop_trigger_method mark_price (market stop + market target: no *_limit_price)
               2. after the fill: POST /v2/orders/bracket {product_id, stop_loss_order, take_profit_order, trigger}
               3. standalone reduce-only stop orders: POST /v2/orders stop_order_type stop_loss_order / take_profit_order
               all three fail → sl_mode "app_watch": the app closes the leg itself when the mark reaches the SL
             edit: PUT /v2/orders/bracket (brackets) · PUT /v2/orders (standalone) · cancel: DELETE /v2/orders {id,
             product_id} per order, else DELETE /v2/orders/all {product_id, cancel_stop_orders} · a Delta-side fill is
             read with GET /v2/orders/{id} (state closed + a fill), else GET /v2/positions (size 0)
             NOTE: Delta's bracket support on BTC options is not verified against the live API.

The keys come from .env (DELTA_API_KEY, DELTA_API_SECRET) and never leave this module: no log line or API reply carries
them. `http(method, url, headers, data) -> (status, json)` is injectable (the tests mock it; they never hit the network)."""

import hashlib
import hmac
import json
import os
import time as _time
from typing import Callable, Optional, Union
from urllib.parse import urlencode

BASE = "https://api.india.delta.exchange"
USER_AGENT = "python-rest-client"
AUTH_CODES = ("ip_not_whitelisted", "invalid_api_key", "unauthorized", "signature", "expired_signature", "forbidden")
TRIGGER = "mark_price"
DEFAULT_TICK = 0.1                            # BTC options' tick when the product's tick_size is not known
SL_MODES = {"bracket_entry": "SL on Delta (bracket)", "bracket_attach": "SL on Delta (bracket)", "standalone": "SL on Delta (stop order)",
            "app_watch": "App watching"}


class DeltaError(RuntimeError):
    def __init__(self, reason: str, status: Optional[int] = None, auth: bool = False):
        super().__init__(reason)
        self.reason, self.status, self.auth = reason, status, auth


def keys() -> tuple[str, str]:
    return os.getenv("DELTA_API_KEY", "").strip(), os.getenv("DELTA_API_SECRET", "").strip()


def keys_state() -> dict:
    k, s = keys()
    return {"api_key": "set" if k else "not set", "api_secret": "set" if s else "not set", "ready": bool(k and s)}


def sign(secret: str, method: str, ts: str, path: str, query: str = "", body: str = "") -> str:
    return hmac.new(secret.encode(), (method + ts + path + query + body).encode(), hashlib.sha256).hexdigest()


def _httpx(method: str, url: str, headers: dict, data: Optional[str]):
    import httpx
    r = httpx.request(method, url, headers=headers, content=data, timeout=10)
    try:
        body = r.json()
    except ValueError:
        body = {"error": {"code": r.text[:120]}}
    return r.status_code, body


def _reason(status: int, body) -> str:
    err = body.get("error") if isinstance(body, dict) else None
    if isinstance(err, dict):
        return str(err.get("code") or err.get("message") or f"HTTP {status}")
    return str(err or f"HTTP {status}")


class Client:
    def __init__(self, key: Optional[str] = None, secret: Optional[str] = None, http: Optional[Callable] = None,
                 clock: Callable[[], float] = _time.time, base: str = BASE):
        k, s = keys()
        self.key, self.secret = key if key is not None else k, secret if secret is not None else s
        self.http = http or _httpx
        self.clock = clock
        self.base = base

    def request(self, method: str, path: str, query: Optional[dict] = None, body: Optional[dict] = None) -> dict:
        if not (self.key and self.secret):
            raise DeltaError("DELTA_API_KEY / DELTA_API_SECRET not set", auth=True)
        qs = ("?" + urlencode(query)) if query else ""
        data = json.dumps(body, separators=(",", ":")) if body is not None else ""
        ts = str(int(self.clock()))
        headers = {"api-key": self.key, "timestamp": ts, "signature": sign(self.secret, method, ts, path, qs, data),
                   "User-Agent": USER_AGENT, "Content-Type": "application/json"}
        try:
            status, res = self.http(method, self.base + path + qs, headers, data or None)
        except Exception as exc:
            raise DeltaError(f"network: {type(exc).__name__}")
        if status >= 400 or (isinstance(res, dict) and res.get("success") is False):
            why = _reason(status, res)
            raise DeltaError(why, status, auth=status in (401, 403) or any(c in why.lower() for c in AUTH_CODES))
        return (res or {}).get("result") or {}

    def order(self, product_id: int, size: int, side: str, limit_price: Optional[float], bracket: Optional[dict] = None) -> dict:
        b = {"product_id": int(product_id), "size": int(size), "side": side}
        if limit_price is None:
            b["order_type"] = "market_order"
        else:
            b.update({"order_type": "limit_order", "limit_price": f"{float(limit_price):g}", "time_in_force": "ioc"})
        if bracket:                                   # market stop + market target: no *_limit_price fields
            if bracket.get("sl") is not None:
                b["bracket_stop_loss_price"] = px_str(bracket["sl"])
            if bracket.get("tp") is not None:
                b["bracket_take_profit_price"] = px_str(bracket["tp"])
            b["bracket_stop_trigger_method"] = TRIGGER
        return self.request("POST", "/v2/orders", body=b)

    def get_order(self, oid) -> dict:
        return self.request("GET", f"/v2/orders/{oid}")

    def fill(self, product_id: int, size: int, side: str, limit_price: float, bracket: Optional[dict] = None) -> dict:
        """One IOC limit at `limit_price`, then a market order for what it left. {px (average), size, fees, order_ids}.
        A failure after a part has filled returns that part (with `error`): a real position is never recorded as a paper one"""
        legs, ids = [], []
        left = int(size)
        err = None
        for lp in (limit_price, None):
            if left <= 0:
                break
            try:
                o = self.order(product_id, left, side, lp, bracket)
            except DeltaError as exc:
                if not legs:
                    raise
                err = exc.reason
                break
            if o.get("id") is not None:
                ids.append(o["id"])
            if o.get("average_fill_price") in (None, "") and o.get("id") is not None:
                o = {**o, **self.get_order(o["id"])}
            got = int(o.get("size") or left) - int(o.get("unfilled_size") or 0)
            if got > 0 and o.get("average_fill_price") not in (None, ""):
                legs.append((got, float(o["average_fill_price"]), float(o.get("paid_commission") or 0)))
            left -= max(0, got)
        n = sum(x[0] for x in legs)
        if n <= 0:
            raise DeltaError("no fill")
        return {"px": sum(q * p for q, p, _ in legs) / n, "size": n, "fees": sum(f for _, _, f in legs), "order_ids": ids,
                "unfilled": max(0, left), "error": err}

    # --- the exchange-side stop / target ------------------------------------------------------------------------------------------
    def attach_bracket(self, product_id: int, sl: Optional[float], tp: Optional[float]) -> dict:
        b: dict = {"product_id": int(product_id), "bracket_stop_trigger_method": TRIGGER}
        if sl is not None:
            b["stop_loss_order"] = {"order_type": "market_order", "stop_price": px_str(sl)}
        if tp is not None:
            b["take_profit_order"] = {"order_type": "market_order", "stop_price": px_str(tp)}
        return self.request("POST", "/v2/orders/bracket", body=b)

    def stop_order(self, product_id: int, size: int, side: str, stop_price: float, kind: str = "stop_loss_order") -> dict:
        return self.request("POST", "/v2/orders", body={"product_id": int(product_id), "size": int(size), "side": side,
                                                         "order_type": "market_order", "stop_order_type": kind,
                                                         "stop_price": px_str(stop_price), "stop_trigger_method": TRIGGER,
                                                         "reduce_only": True})

    def stop_entry(self, product_id: int, size: int, side: str, stop_price: float, bracket_sl: Optional[float] = None) -> dict:
        """🥇 Gold breakout: a resting stop-market ENTRY (not reduce-only) that triggers on the mark at stop_price, with an
        optional bracket stop attached (market, mark-triggered). NOTE: not verified against Delta's live API for XAUTUSD."""
        b = {"product_id": int(product_id), "size": int(size), "side": side, "order_type": "market_order",
             "stop_order_type": "stop_loss_order", "stop_price": px_str(stop_price), "stop_trigger_method": TRIGGER}
        if bracket_sl is not None:
            b["bracket_stop_loss_price"] = px_str(bracket_sl)
            b["bracket_stop_trigger_method"] = TRIGGER
        return self.request("POST", "/v2/orders", body=b)

    def limit_reduce(self, product_id: int, size: int, side: str, price: float) -> dict:
        """🥇 A resting reduce-only limit (good till cancelled): the Gold breakout's Unit A take-profit."""
        return self.request("POST", "/v2/orders", body={"product_id": int(product_id), "size": int(size), "side": side,
                                                         "order_type": "limit_order", "limit_price": px_str(price),
                                                         "time_in_force": "gtc", "reduce_only": True})

    def edit_bracket(self, oid, product_id: int, sl: Optional[float], tp: Optional[float]) -> dict:
        b: dict = {"id": oid, "product_id": int(product_id), "bracket_stop_trigger_method": TRIGGER}
        if sl is not None:
            b["bracket_stop_loss_price"] = px_str(sl)
        if tp is not None:
            b["bracket_take_profit_price"] = px_str(tp)
        return self.request("PUT", "/v2/orders/bracket", body=b)

    def edit_stop(self, oid, product_id: int, stop_price: float, size: int) -> dict:
        return self.request("PUT", "/v2/orders", body={"id": oid, "product_id": int(product_id), "stop_price": px_str(stop_price), "size": int(size)})

    def cancel(self, oid, product_id: int) -> dict:
        return self.request("DELETE", "/v2/orders", body={"id": oid, "product_id": int(product_id)})

    def cancel_all(self, product_id: int) -> dict:
        return self.request("DELETE", "/v2/orders/all", body={"product_id": int(product_id), "cancel_stop_orders": True})

    def open_orders(self, product_id: int) -> list:
        res = self.request("GET", "/v2/orders", query={"product_ids": int(product_id), "states": "open,pending"})
        return res if isinstance(res, list) else []

    def position(self, product_id: int) -> dict:
        res = self.request("GET", "/v2/positions", query={"product_id": int(product_id)})
        return res if isinstance(res, dict) else {}


# --- the stop / target levels and their life on Delta (shared by the PE buyer and the Strangle seller) -------------------------------

def px_str(x: float) -> str:
    return ("%.8f" % float(x)).rstrip("0").rstrip(".")


def round_tick(x: float, tick: Optional[float] = None) -> float:
    t = float(tick or DEFAULT_TICK)
    return round(round(float(x) / t) * t, 8)


def levels_short(fill: float, stop_mult: float, target_pct: float, tick: Optional[float] = None) -> tuple[float, float]:
    """A sold option: the buy-back stop above (stop_mult × fill), the buy-back target below (target_pct % of fill)."""
    t = float(tick or DEFAULT_TICK)
    return round_tick(fill * stop_mult, t), max(t, round_tick(fill * target_pct / 100.0, t))


def levels_long(entry: float, stop_pct: float, max_loss_usd: float, size: int, target_pct: float, tick: Optional[float] = None,
                cv: float = 0.001) -> tuple[float, float]:
    """A bought option: SL = the closer of entry × (1 − stop %) and entry − max_loss / size_btc (never under a tick);
    TP = entry × (1 + target %)."""
    t = float(tick or DEFAULT_TICK)
    size_btc = max(1, int(size)) * cv
    sl = max(entry * (1 - stop_pct / 100.0), entry - max_loss_usd / size_btc)
    return max(t, round_tick(sl, t)), round_tick(entry * (1 + target_pct / 100.0), t)


def _ids(v) -> list:
    if isinstance(v, list):
        return v
    try:
        x = json.loads(v) if v else []
        return x if isinstance(x, list) else []
    except (TypeError, ValueError):
        return []


def enter_protected(c: Client, product_id: int, size: int, side: str, limit_px: float,
                    levels: Callable[[float], tuple[float, float]], tick: Optional[float] = None) -> dict:
    """The real entry with its exchange-side stop + target: bracket on entry → bracket after the fill → standalone
    reduce-only stop orders → app_watch. The fill itself failing raises DeltaError (the caller runs it on paper).
    {fill, sl_mode, sl, tp, sl_order_ids, tp_order_ids, bracket_id, log, alert (None or the red line)}"""
    exit_side = "buy" if side == "sell" else "sell"
    sl0, tp0 = levels(limit_px)
    log: list[str] = []
    mode, bracket_id = None, None
    try:
        f = c.fill(product_id, size, side, limit_px, bracket={"sl": sl0, "tp": tp0})
        mode = "bracket_entry"
        bracket_id = (f.get("order_ids") or [None])[0]
        log.append(f"bracket on entry ✓ SL {px_str(sl0)} · TP {px_str(tp0)}")
    except DeltaError as exc:
        if exc.auth:
            raise
        log.append(f"bracket on entry rejected: {exc.reason}")
        f = c.fill(product_id, size, side, limit_px)
    if f.get("error"):
        log.append(f"entry part-filled ({f['size']} of {size}): {f['error']}")
    sl, tp = levels(f["px"])
    sl_ids: list = []
    tp_ids: list = []
    if mode == "bracket_entry":
        if (sl, tp) != (sl0, tp0):
            try:
                c.edit_bracket(bracket_id, product_id, sl, tp)
                log.append(f"bracket moved to the fill: SL {px_str(sl)} · TP {px_str(tp)}")
            except DeltaError as exc:
                log.append(f"bracket move to the fill rejected ({exc.reason}): SL {px_str(sl0)} · TP {px_str(tp0)} stay")
                sl, tp = sl0, tp0
    else:
        try:
            r = c.attach_bracket(product_id, sl, tp)
            mode, bracket_id = "bracket_attach", (r or {}).get("id")
            log.append(f"bracket attached ✓ SL {px_str(sl)} · TP {px_str(tp)}")
        except DeltaError as exc:
            log.append(f"bracket attach rejected: {exc.reason}")
            try:
                o = c.stop_order(product_id, f["size"], exit_side, sl, "stop_loss_order")
                mode = "standalone"
                if o.get("id") is not None:
                    sl_ids.append(o["id"])
                log.append(f"stop order ✓ SL {px_str(sl)}")
                try:
                    o = c.stop_order(product_id, f["size"], exit_side, tp, "take_profit_order")
                    if o.get("id") is not None:
                        tp_ids.append(o["id"])
                    log.append(f"target order ✓ TP {px_str(tp)}")
                except DeltaError as exc3:
                    log.append(f"target order rejected: {exc3.reason} · the app watches the target")
            except DeltaError as exc2:
                mode = "app_watch"
                log.append(f"stop order rejected: {exc2.reason} · SL not on Delta — app watching")
    if mode in ("bracket_entry", "bracket_attach"):
        try:                                           # the bracket's own stop / target orders, for the fill check and the cancel
            for o in c.open_orders(product_id):
                k = o.get("stop_order_type") if isinstance(o, dict) else None
                if k == "stop_loss_order" and o.get("id") is not None:
                    sl_ids.append(o["id"])
                elif k == "take_profit_order" and o.get("id") is not None:
                    tp_ids.append(o["id"])
        except DeltaError as exc:
            log.append(f"bracket orders not read: {exc.reason}")
    return {"fill": f, "sl_mode": mode, "sl": sl, "tp": tp, "sl_order_ids": sl_ids, "tp_order_ids": tp_ids, "bracket_id": bracket_id,
            "log": log, "alert": "SL not on Delta — app watching" if mode == "app_watch" else None,
            "tp_on_delta": mode in ("bracket_entry", "bracket_attach") or bool(tp_ids)}


def on_delta(leg: dict) -> bool:
    return leg.get("mode") == "real" and leg.get("sl_mode") in ("bracket_entry", "bracket_attach", "standalone")


def tp_on_delta(leg: dict) -> bool:
    return leg.get("sl_mode") in ("bracket_entry", "bracket_attach") or bool(_ids(leg.get("tp_order_ids")))


def cancel_protection(c: Client, leg: dict) -> list[str]:
    """Cancels the leg's resting stop / target on Delta (before any app-initiated exit). Never raises: what failed is logged."""
    if not on_delta(leg):
        return []
    log = []
    ids = _ids(leg.get("sl_order_ids")) + _ids(leg.get("tp_order_ids"))
    if ids:
        for oid in ids:
            try:
                c.cancel(oid, leg["product_id"])
                log.append(f"cancelled #{oid} ✓")
            except DeltaError as exc:
                log.append(f"cancel #{oid} failed: {exc.reason} · closing anyway")
    else:
        try:
            c.cancel_all(leg["product_id"])
            log.append("cancelled the stop orders on the product ✓")
        except DeltaError as exc:
            log.append(f"cancel all failed: {exc.reason} · closing anyway")
    return log


def poll_protection(c: Client, leg: dict) -> Optional[dict]:
    """Has Delta's stop or target filled? {kind stop|target|None (flat, kind unknown), px, fees, order_id, siblings} or None."""
    sl_ids, tp_ids = _ids(leg.get("sl_order_ids")), _ids(leg.get("tp_order_ids"))
    for oid, kind in [(i, "stop") for i in sl_ids] + [(i, "target") for i in tp_ids]:
        o = c.get_order(oid) or {}
        filled = int(float(o.get("size") or 0)) - int(float(o.get("unfilled_size") or 0))
        if o.get("state") == "closed" and filled > 0 and o.get("average_fill_price") not in (None, ""):
            sib = [i for i in sl_ids + tp_ids if i != oid]
            return {"kind": kind, "px": float(o["average_fill_price"]), "fees": _num(o.get("paid_commission")), "order_id": oid, "siblings": sib}
    if not sl_ids and not tp_ids or leg.get("sl_mode") == "standalone" and leg.get("bracket_id") not in (None, ""):
        p = c.position(leg["product_id"])               # no order to read (or a re-placed stop after a bracket): flat = closed there
        if p.get("size") is not None and int(float(p["size"])) == 0:
            return {"kind": None, "px": None, "fees": None, "order_id": None, "siblings": []}
    return None


# --- the backup: the app never trusts a resting stop blindly ---------------------------------------------------------------------------
BACKUP_S = 10.0                                # price past the SL this long with the leg still open → the app closes it itself
VERIFY_S = 60.0                                # how often a real leg's stop is checked to be resting on Delta
_beyond: dict = {}
_verified: dict = {}


def backup_due(key: str, beyond: bool, now: float) -> bool:
    """True once the price has stayed past the SL for BACKUP_S while Delta's stop has not closed the leg."""
    if not beyond:
        _beyond.pop(key, None)
        return False
    return now - _beyond.setdefault(key, now) >= BACKUP_S


def stop_resting(c: Client, product_id: int, exit_side: str) -> bool:
    """Is any stop-loss order (the bracket's or a standalone one) resting on Delta for this product, on the exit side?"""
    for o in c.open_orders(product_id):
        if isinstance(o, dict) and o.get("stop_order_type") == "stop_loss_order" and str(o.get("side") or exit_side) == exit_side:
            return True
    return False


def verify_stop(c: Client, leg: dict, key: str, now: float, exit_side: str, size: int, sl: Optional[float]) -> Optional[dict]:
    """Every VERIFY_S for a leg whose SL should rest on Delta: still there? If not, a fresh reduce-only stop order
    (sl_mode standalone), else app_watch. None when all is well (or Delta could not be read this time);
    else {upd (leg fields), log, alert}."""
    if not on_delta(leg) or sl is None or now - _verified.get(key, 0.0) < VERIFY_S:
        return None
    _verified[key] = now
    try:
        if stop_resting(c, leg["product_id"], exit_side):
            return None
    except DeltaError:
        return None
    log = ["SL missing on Delta"]
    try:
        o = c.stop_order(leg["product_id"], int(size), exit_side, sl, "stop_loss_order")
        upd = {"sl_mode": "standalone", "sl_order_ids": [o["id"]] if o.get("id") is not None else []}
        log.append(f"stop order re-placed ✓ SL {px_str(sl)}")
        alert = f"SL was missing on Delta · re-placed at {px_str(sl)}"
    except DeltaError as exc:
        upd = {"sl_mode": "app_watch"}
        log.append(f"stop re-place rejected: {exc.reason} · app watching")
        alert = "SL missing on Delta — app watching"
    return {"upd": upd, "log": log, "alert": alert}


# --- paper legs: the mark's high / low between the ~5 s checks ------------------------------------------------------------
# Delta's 1-minute MARK candles (MARK:<symbol>) since the entry, read at most every MX_EVERY_S per leg: a touch of the stop /
# target between two checks still closes the paper leg, at that level (what Delta's resting order would have done).
MX_EVERY_S = 15
_mx: dict = {}


def mark_extremes(client, t: dict, now: float) -> Optional[tuple]:
    """(high, low) of the leg's mark over the whole minutes since its entry, or None (a REAL leg, nothing yet, a failed read)."""
    if t.get("mode") == "real" or not t.get("symbol") or not t.get("entry_at"):
        return None
    key = (t.get("symbol"), t.get("id"))
    c = _mx.get(key)
    if c and now - c[0] < MX_EVERY_S:
        return c[1]
    start = int(float(t["entry_at"])) // 60 * 60 + 60              # the first whole minute after the entry
    out = None
    if now >= start:
        try:
            cs = [x for x in client.candles(f"MARK:{t['symbol']}", "1m", start, int(now) + 60) if x["t"] >= start]
            if cs:
                out = (max(x["h"] for x in cs), min(x["l"] for x in cs))
        except Exception:
            out = None
    if len(_mx) > 500:
        _mx.clear()
    _mx[key] = (now, out)
    return out


def paper_touch(t: dict, ext: Optional[tuple], short: bool) -> Optional[tuple]:
    """(reason, level) when the mark's high / low reached the stop (checked first) or the target, else None."""
    if not ext:
        return None
    hi, lo = ext
    if short:                                                       # a sold option: the stop is above, the target below
        if hi >= t["stop_px"]:
            return "stop", t["stop_px"]
        if lo <= t["target_px"]:
            return "target", t["target_px"]
        return None
    if lo <= t["stop_px"]:                                          # a bought option: the stop is below, the target above
        return "stop", t["stop_px"]
    ml = t.get("max_loss_px")
    if ml is not None and lo <= ml:
        return "max_loss", ml
    if hi >= t["target_px"]:
        return "target", t["target_px"]
    return None


def _num(v) -> Optional[float]:
    try:
        return None if v in (None, "") else float(v)
    except (TypeError, ValueError):
        return None


def edit_sl(c: Client, leg: dict, sl: float) -> None:
    """Moves the leg's SL on Delta (raises DeltaError with Delta's reason). app_watch legs: nothing to send."""
    if not on_delta(leg):
        return
    if leg["sl_mode"] in ("bracket_entry", "bracket_attach") and leg.get("bracket_id") not in (None, ""):
        bid = leg["bracket_id"]
        c.edit_bracket(int(bid) if str(bid).isdigit() else bid, leg["product_id"], sl, leg.get("delta_tp"))
        return
    ids = _ids(leg.get("sl_order_ids"))
    if not ids:
        raise DeltaError("no stop order id to edit")
    c.edit_stop(ids[0], leg["product_id"], sl, int(leg["size"]))


def money(v: Union[int, float, None]) -> str:
    return "—" if v is None else px_str(round(float(v), 2))
