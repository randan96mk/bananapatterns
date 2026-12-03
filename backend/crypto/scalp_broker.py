"""₿ The scalper's broker layer: the engine (backend/crypto/scalper.py) fills every entry and exit through one of these
and nothing else.

  Paper   PAPER only (the default and, for now, the only working mode). An entry fills at the last traded price; a stop /
          target / trail stop fills at its LEVEL (a resting order would fill there) with the price SEEN on the ticker
          recorded beside it; a market close (time stop, EMA9 break, runner max, session end, the owner's close) fills at
          the price seen. No key is read, nothing leaves this process.
  Delta   the real broker, NOT enabled: every method raises "real orders not enabled yet". The docstrings map each
          call to Delta Exchange India's private REST for later (an API key + secret, HMAC-signed requests).

A fill is {"level": price, "seen": price}: the official fill and the price the ticker showed."""

from typing import Optional

NOT_ENABLED = "real orders not enabled yet"


class Paper:
    mode = "paper"

    def open(self, side: str, qty: int, seen: float) -> dict:
        """A market entry: fills at the last traded price."""
        return {"level": float(seen), "seen": float(seen)}

    def exit_at_level(self, side: str, qty: int, level: float, seen: float) -> dict:
        """A stop / target / trail stop: fills at its level; the price seen is kept beside it."""
        return {"level": float(level), "seen": float(seen)}

    def exit_market(self, side: str, qty: int, seen: float) -> dict:
        """A market close: fills at the price seen."""
        return {"level": float(seen), "seen": float(seen)}

    def move_stop(self, side: str, qty: int, level: float) -> None:
        """The resting stop moved (breakeven, the runner's trail): nothing to do on a paper book (no order exists)."""
        return None


class Delta:
    """Delta Exchange India's private API (not enabled; every call raises). The mapping for later:

      open           POST /v2/orders {product_symbol, size, side buy|sell, order_type market_order}, then a bracket
                     (POST /v2/orders/bracket: stop_loss_order {order_type market_order, stop_price}, take_profit_order
                     {order_type limit_order, limit_price}) per lot
      exit_at_level  nothing to send: the resting stop / take-profit fills on the exchange; the fill is read back with
                     GET /v2/fills (the level = the order's stop / limit price, seen = the fill price)
      exit_market    POST /v2/orders {size, side, order_type market_order, reduce_only true} after cancelling the lot's
                     bracket (DELETE /v2/orders)
      move_stop      PUT /v2/orders/bracket (the stop_loss_order's stop_price) for breakeven and each trail tightening
    """
    mode = "real"

    def open(self, side: str, qty: int, seen: float) -> dict:
        raise RuntimeError(NOT_ENABLED)

    def exit_at_level(self, side: str, qty: int, level: float, seen: float) -> dict:
        raise RuntimeError(NOT_ENABLED)

    def exit_market(self, side: str, qty: int, seen: float) -> dict:
        raise RuntimeError(NOT_ENABLED)

    def move_stop(self, side: str, qty: int, level: float) -> Optional[dict]:
        raise RuntimeError(NOT_ENABLED)


def for_mode(mode: str = "paper"):
    """The broker for a mode; 'real' returns Delta (which refuses every call)."""
    return Delta() if mode == "real" else Paper()
