"""₿ Scalper v2 costs and contract facts (pure, every number from the settings):

  fee per fill      value × fee % (maker for a resting limit, taker for market / stop), + GST gst_on_fees_pct on the fee
  slippage          slippage_pct on market / stop fills (0 for a limit), applied to the fill price
  funding           Delta charges every 8 h (00:00, 08:00, 16:00 UTC): value × rate (the % 8-h rate in crypto_ticks.funding);
                    longs pay a positive rate, shorts receive it (and the mirror)
  expected cost %   entry fee (maker for the limit entry, taker for market) + exit fee (taker: the stop case) + GST on both
                    + slippage (exit; + entry for a market entry) + the expected funding when max_hold spans a funding time
                    (only when the side would pay)
  min 1R %          expected cost % ÷ max_cost_r: a signal whose 1R % is below it is skipped (the stop is never widened)

Contract size and tick from Delta's public product info (GET /v2/products/BTCUSD: contract_value, tick_size), cached;
fallback 0.001 BTC / 0.5 with a logged warning. Prices round to the tick in the safe direction (a stop or target never
closer to the entry)."""

import math
import threading
import time as _time
from typing import Optional

from backend.database.models import get_db
from backend.logging_config.logger import setup_logger

logger = setup_logger("crypto")

PRODUCT_URL = "https://api.india.delta.exchange/v2/products/{symbol}"
FALLBACK = {"contract_value": 0.001, "tick_size": 0.5, "source": "fallback"}
FUNDING_EVERY_S = 8 * 3600
SGN = {"long": 1, "short": -1}

_product: dict = {}
_plock = threading.Lock()


def product(client=None, symbol: str = "BTCUSD", refresh: bool = False) -> dict:
    """{contract_value, tick_size, source}: Delta's product info (cached per process), else the fallback (logged)."""
    with _plock:
        if _product.get(symbol) and not refresh:
            return _product[symbol]
        out = dict(FALLBACK)
        if client is not None:
            try:
                body = client.get(PRODUCT_URL.format(symbol=symbol), {}, timeout=5)
                res = body.get("result") if isinstance(body, dict) else None
                cv, ts = float(res["contract_value"]), float(res["tick_size"])
                if cv > 0 and ts > 0:
                    out = {"contract_value": cv, "tick_size": ts, "source": "delta"}
            except Exception as exc:
                logger.warning("₿ scalp2: Delta product info failed (%s); using contract 0.001 BTC, tick 0.5", f"{type(exc).__name__}: {str(exc)[:120]}")
        else:
            logger.warning("₿ scalp2: no Delta product info yet; using contract 0.001 BTC, tick 0.5")
        if client is not None or symbol not in _product:
            _product[symbol] = out
        return out


def cached_product(symbol: str = "BTCUSD") -> dict:
    return _product.get(symbol) or dict(FALLBACK)


def round_tick(px: float, tick: float, mode: str = "nearest") -> float:
    """Round to the tick: 'down' / 'up' / 'nearest' (a tiny epsilon keeps exact multiples exact)."""
    if not tick:
        return float(px)
    q = px / tick
    if mode == "down":
        n = math.floor(q + 1e-9)
    elif mode == "up":
        n = math.ceil(q - 1e-9)
    else:
        n = round(q)
    nd = max(0, -int(math.floor(math.log10(tick))) + 2) if tick < 1 else 2
    return round(n * tick, nd)


def away(px: float, side: str, tick: float, beyond: str) -> float:
    """Round a level so it is never closer to the entry: beyond='stop' (long down, short up) | 'target' (long up, short down)."""
    s = SGN[side]
    if beyond == "stop":
        return round_tick(px, tick, "down" if s > 0 else "up")
    return round_tick(px, tick, "up" if s > 0 else "down")


def gst_mult(p: dict) -> float:
    return 1.0 + p["gst_on_fees_pct"] / 100.0


def fee(value: float, maker: bool, p: dict) -> tuple[float, float]:
    """(fee, gst) in USD for one fill of `value` USD."""
    f = value * (p["fee_maker_pct"] if maker else p["fee_taker_pct"]) / 100.0
    return f, f * p["gst_on_fees_pct"] / 100.0


def slip_px(px: float, side: str, buy: bool, p: dict) -> float:
    """The fill price after slippage: a buy fills higher, a sell lower."""
    k = p["slippage_pct"] / 100.0
    return px * (1 + k) if buy else px * (1 - k)


def funding_times(a: float, b: float) -> list[int]:
    """The funding times F with a < F ≤ b."""
    first = (int(a) // FUNDING_EVERY_S + 1) * FUNDING_EVERY_S
    return list(range(first, int(b) + 1, FUNDING_EVERY_S))


def funding_rate(symbol: str, at: float) -> Optional[float]:
    """The latest % 8-h funding rate stored at or before `at` (crypto_ticks.funding), or None."""
    with get_db() as conn:
        r = conn.execute("SELECT funding FROM crypto_ticks WHERE symbol = ? AND t <= ? AND funding IS NOT NULL ORDER BY t DESC LIMIT 1",
                         (symbol, int(at))).fetchone()
    return float(r[0]) if r else None


def cost_parts_pct(p: dict) -> dict:
    """The round trip's cost parts in % of value (no funding): entry fee, exit fee, GST, slippage."""
    maker_in = p["entry_order"] == "limit"
    fin = p["fee_maker_pct"] if maker_in else p["fee_taker_pct"]
    fout = p["fee_taker_pct"]
    gst = (fin + fout) * p["gst_on_fees_pct"] / 100.0
    slip = p["slippage_pct"] * (1 if maker_in else 2)
    return {"entry_fee": fin, "exit_fee": fout, "gst": gst, "slippage": slip}


def expected_cost_pct(p: dict, side: Optional[str] = None, at: Optional[float] = None, hold_s: Optional[float] = None,
                      rate: Optional[float] = None) -> dict:
    """{entry_fee, exit_fee, gst, slippage, funding, total, round_trip (no funding), min_r_pct} in % of value."""
    parts = cost_parts_pct(p)
    fund = 0.0
    if p.get("funding") and side and at is not None and hold_s and rate is not None and funding_times(at, at + hold_s):
        fund = max(0.0, SGN[side] * rate)             # only when this side would pay
    rt = sum(parts.values())
    total = rt + fund
    return {**{k: round(v, 6) for k, v in parts.items()}, "funding": round(fund, 6), "total": round(total, 6),
            "round_trip": round(rt, 6), "min_r_pct": round(total / p["max_cost_r"], 6)}


def be_offset_pct(p: dict) -> float:
    v = p.get("breakeven_offset_pct")
    return float(v) if v is not None else expected_cost_pct(p)["round_trip"]


def liquidation(entry: float, side: str, qty_btc: float, p: dict) -> float:
    """Isolated margin = value / leverage; liquidation ≈ entry ∓ (margin − maintenance % of value) / qty_btc."""
    value = entry * qty_btc
    margin = value / p["max_leverage"]
    maint = value * p["maintenance_pct"] / 100.0
    return entry - SGN[side] * (margin - maint) / qty_btc


def now_s() -> float:
    return _time.time()
