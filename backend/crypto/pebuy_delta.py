"""₿ PE buyer · Delta Exchange India's private REST, thin (only what the PE buyer sends).

  base       https://api.india.delta.exchange
  signature  HMAC-SHA256(secret, method + timestamp + path + query string ("?a=b" or "") + body) as hex
  headers    api-key, timestamp (unix seconds), signature, User-Agent (generic), Content-Type application/json
  order      POST /v2/orders {product_id, size, side buy|sell, order_type limit_order, limit_price, time_in_force ioc};
             what the IOC limit did not fill goes once as a market_order (never chased further, never retried blindly)
  fill       the order reply's average_fill_price / unfilled_size / paid_commission, else GET /v2/orders/{id}

The keys come from .env (DELTA_API_KEY, DELTA_API_SECRET) and never leave this module: no log line or API reply carries
them. `http(method, url, headers, data) -> (status, json)` is injectable (the tests mock it; they never hit the network)."""

import hashlib
import hmac
import json
import os
import time as _time
from typing import Callable, Optional
from urllib.parse import urlencode

BASE = "https://api.india.delta.exchange"
USER_AGENT = "python-rest-client"
AUTH_CODES = ("ip_not_whitelisted", "invalid_api_key", "unauthorized", "signature", "expired_signature", "forbidden")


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

    def order(self, product_id: int, size: int, side: str, limit_price: Optional[float]) -> dict:
        b = {"product_id": int(product_id), "size": int(size), "side": side}
        if limit_price is None:
            b["order_type"] = "market_order"
        else:
            b.update({"order_type": "limit_order", "limit_price": f"{float(limit_price):g}", "time_in_force": "ioc"})
        return self.request("POST", "/v2/orders", body=b)

    def get_order(self, oid) -> dict:
        return self.request("GET", f"/v2/orders/{oid}")

    def fill(self, product_id: int, size: int, side: str, limit_price: float) -> dict:
        """One IOC limit at `limit_price`, then a market order for what it left. {px (average), size, fees, order_ids}."""
        legs, ids = [], []
        left = int(size)
        for lp in (limit_price, None):
            if left <= 0:
                break
            o = self.order(product_id, left, side, lp)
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
                "unfilled": max(0, left)}
