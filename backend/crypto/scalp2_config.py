"""₿ Scalper v2 settings: every parameter has its default here (a fresh DB runs with nothing saved). The effective settings
of an account = DEFAULTS ⊕ ACCOUNT_BASE[account] ⊕ the per-timeframe table (for the keys left None) ⊕ the account's
overrides_json (crypto_scalp_accounts). validate() rejects a bad set with the reason; config_hash() is the short sha1 of
the effective settings JSON, stored on every trade and skip. The account switches (enabled) live in the same table; both
accounts ship OFF."""

import hashlib
import json
from typing import Optional

from backend.database.models import get_db

ACCOUNTS = ("A", "B")
TIMEFRAMES = ("1m", "3m", "5m", "15m", "30m", "1h", "2h", "4h", "1d")
TF_SECONDS = {"1m": 60, "3m": 180, "5m": 300, "15m": 900, "30m": 1800, "1h": 3600, "2h": 7200, "4h": 14400, "1d": 86400}

# per timeframe: limit_valid_bars, max_hold_bars, cooldown_bars, vwap_anchor (the owner's table, in candles of the timeframe)
TF_TABLE = {
    "1m": {"limit_valid_bars": 2, "max_hold_bars": 60, "cooldown_bars": 3, "vwap_anchor": "day"},
    "3m": {"limit_valid_bars": 2, "max_hold_bars": 40, "cooldown_bars": 2, "vwap_anchor": "day"},
    "5m": {"limit_valid_bars": 2, "max_hold_bars": 36, "cooldown_bars": 2, "vwap_anchor": "day"},
    "15m": {"limit_valid_bars": 2, "max_hold_bars": 24, "cooldown_bars": 1, "vwap_anchor": "day"},
    "30m": {"limit_valid_bars": 2, "max_hold_bars": 16, "cooldown_bars": 1, "vwap_anchor": "day"},
    "1h": {"limit_valid_bars": 2, "max_hold_bars": 12, "cooldown_bars": 1, "vwap_anchor": "day"},
    "2h": {"limit_valid_bars": 1, "max_hold_bars": 12, "cooldown_bars": 1, "vwap_anchor": "week"},
    "4h": {"limit_valid_bars": 1, "max_hold_bars": 12, "cooldown_bars": 1, "vwap_anchor": "week"},
    "1d": {"limit_valid_bars": 1, "max_hold_bars": 10, "cooldown_bars": 1, "vwap_anchor": "week"},
}
TF_KEYS = ("limit_valid_bars", "max_hold_bars", "cooldown_bars", "vwap_anchor")

CHOICES = {
    "timeframe": TIMEFRAMES,
    "entry_order": ("limit", "market"),
    "sizing_mode": ("fixed_qty", "risk"),
    "stop_mode": ("atr", "today"),
    "stop_fill": ("worse", "level"),
    "lots_mode": ("single_with_runner", "two_lots"),
    "vwap_anchor": ("day", "week", "rolling120"),
    "alerts": ("all", "signal", "day", "off"),
}

DEFAULTS = {
    "timeframe": "5m",                 # one timeframe drives every candle, indicator, lookback and *_bars limit
    # entry
    "entry_order": "limit",            # limit at the signal candle's close (maker), never chased | market (taker, next trade)
    "limit_valid_bars": None,          # None = the timeframe's table value
    "max_hold_bars": None,
    "cooldown_bars": None,
    "vwap_anchor": None,               # day (00:00 UTC) | week (Monday 00:00 UTC) | rolling120 (v1's)
    # size
    "sizing_mode": "fixed_qty",        # fixed_qty | risk (risk_per_trade_inr ÷ (entry − stop))
    "qty": 1000,                       # contracts (1,000 × 0.001 BTC = 1 BTC)
    "risk_per_trade_inr": 10000.0,
    # stop
    "stop_mode": "atr",                # atr: stop_atr_mult × ATR14 · today: min(swing3 ∓ buffer, ATR14) clamped
    "stop_atr_mult": 1.5,
    "stop_buffer_atr": 0.05,           # "today" buffer as an ATR multiple …
    "stop_clamp_min_atr": 0.25,        # … and its clamps
    "stop_clamp_max_atr": 1.5,
    "stop_buffer_pts": None,           # set (v1 compatibility: 5 / 30 / 150) = points instead of the ATR multiples
    "stop_min_pts": None,
    "stop_max_pts": None,
    "stop_fill": "worse",              # worse: a stop fills at the worse of its level and the next trade (+ slippage) · level
    # exits
    "lots_mode": "single_with_runner",  # single_with_runner | two_lots (v1's phase 1 / phase 2)
    "partial_pct": 50.0,               # % of the qty that exits at target_r with a resting limit (maker)
    "target_r": 1.5,
    "runner_trail_atr": 2.0,           # the rest trails 2 × ATR14 from the best CLOSE since entry (after the partial)
    "breakeven_trigger_r": 1.2,
    "breakeven_offset_pct": None,      # None = the round-trip expected cost %
    "two_lots_time_stop_bars": 6,      # two_lots only (v1's minutes, in candles)
    "two_lots_runner_max_bars": 20,
    "two_lots_floor_r": 0.5,
    "two_lots_trail_atr": 1.0,
    # costs
    "fee_taker_pct": 0.05,
    "fee_maker_pct": 0.02,
    "gst_on_fees_pct": 18.0,
    "slippage_pct": 0.01,              # market / stop fills only
    "funding": True,                   # charge / credit Delta's 8-hourly funding while open
    "max_cost_r": 0.15,                # min 1R % = expected cost % ÷ max_cost_r
    # risk & limits
    "max_leverage": 3.0,
    "maintenance_pct": 0.5,
    "allow_reverse": False,
    "max_trades_per_day": 6,           # per UTC day
    "daily_loss_limit_r": 3.0,         # realised R after costs per UTC day
    # money
    "usd_inr": 85.0,
    "equity_inr": 2000000.0,           # paper equity per account
    "alerts": "all",                   # Telegram: all | signal (one per closed trade) | day (the day summary) | off
}

ACCOUNT_BASE = {"A": {"timeframe": "5m"}, "B": {"timeframe": "15m"}}

# v1's engine as v2 settings (the replay / compatibility path)
COMPAT = {"timeframe": "1m", "lots_mode": "two_lots", "breakeven_trigger_r": 0.8, "breakeven_offset_pct": 0.0, "max_cost_r": 999.0,
          "entry_order": "market", "slippage_pct": 0.0, "gst_on_fees_pct": 0.0, "fee_maker_pct": 0.05, "cooldown_bars": 0,
          "max_trades_per_day": 999, "daily_loss_limit_r": 999.0, "stop_mode": "today", "stop_buffer_pts": 5.0, "stop_min_pts": 30.0,
          "stop_max_pts": 150.0, "vwap_anchor": "rolling120", "sizing_mode": "fixed_qty", "qty": 2, "stop_fill": "level",
          "funding": False, "two_lots_time_stop_bars": 6, "two_lots_runner_max_bars": 20, "two_lots_floor_r": 0.5,
          "two_lots_trail_atr": 1.0, "target_r": 1.5, "max_hold_bars": 10 ** 6, "limit_valid_bars": 1}

NUMERIC = {k for k, v in DEFAULTS.items() if isinstance(v, (int, float)) and not isinstance(v, bool)} | {
    "limit_valid_bars", "max_hold_bars", "cooldown_bars", "breakeven_offset_pct", "stop_buffer_pts", "stop_min_pts", "stop_max_pts"}
INTS = {"qty", "limit_valid_bars", "max_hold_bars", "cooldown_bars", "max_trades_per_day", "two_lots_time_stop_bars",
        "two_lots_runner_max_bars"}
BOOLS = {"funding", "allow_reverse"}
NULLABLE = {"breakeven_offset_pct", "stop_buffer_pts", "stop_min_pts", "stop_max_pts"}


def merged(overrides: Optional[dict] = None, account: Optional[str] = None) -> dict:
    """DEFAULTS ⊕ the account's base ⊕ the per-timeframe table (keys still None) ⊕ overrides, coerced."""
    out = dict(DEFAULTS)
    out.update(ACCOUNT_BASE.get(account or "", {}))
    ov = dict(overrides or {})
    if "timeframe" in ov:
        out["timeframe"] = ov["timeframe"]
    row = TF_TABLE.get(out["timeframe"], {})
    for k in TF_KEYS:
        out[k] = row.get(k)
    out.update(ov)
    return coerce(out)


def coerce(d: dict) -> dict:
    out = dict(d)
    for k, v in d.items():
        if v is None:
            continue
        try:
            if k in BOOLS:
                out[k] = v if isinstance(v, bool) else str(v).strip().lower() in ("1", "true", "yes", "on")
            elif k in INTS:
                out[k] = int(float(v))
            elif k in NUMERIC:
                out[k] = float(v)
        except (TypeError, ValueError):
            out[k] = v                                # validate() names it
    return out


def validate(s: dict) -> Optional[str]:
    """The reason a set of effective settings is rejected, or None."""
    for k in s:
        if k not in DEFAULTS:
            return f"unknown setting: {k}"
    for k, opts in CHOICES.items():
        if s.get(k) not in opts:
            return f"{k} must be one of {list(opts)}"
    for k in NUMERIC:
        v = s.get(k)
        if v is None and k in NULLABLE:
            continue
        if not isinstance(v, (int, float)) or isinstance(v, bool):
            return f"{k} must be a number"
    if s["target_r"] <= s["breakeven_trigger_r"]:
        return "target_r must be above breakeven_trigger_r"
    if not 0 < s["partial_pct"] <= 100:
        return "partial_pct must be in (0, 100]"
    if s["max_cost_r"] <= 0:
        return "max_cost_r must be above 0"
    if s["sizing_mode"] == "fixed_qty" and s["qty"] <= 0:
        return "qty must be above 0"
    if s["sizing_mode"] == "risk" and s["risk_per_trade_inr"] <= 0:
        return "risk_per_trade_inr must be above 0"
    for k in ("limit_valid_bars", "max_hold_bars"):
        if s[k] < 1:
            return f"{k} must be at least 1"
    for k in ("cooldown_bars", "fee_taker_pct", "fee_maker_pct", "gst_on_fees_pct", "slippage_pct", "maintenance_pct",
              "two_lots_floor_r"):
        if s[k] < 0:
            return f"{k} must be 0 or more"
    for k in ("stop_atr_mult", "stop_clamp_max_atr", "runner_trail_atr", "two_lots_trail_atr", "max_leverage", "usd_inr", "equity_inr",
              "max_trades_per_day", "daily_loss_limit_r", "two_lots_time_stop_bars", "two_lots_runner_max_bars", "breakeven_trigger_r"):
        if s[k] <= 0:
            return f"{k} must be above 0"
    if s["stop_clamp_min_atr"] < 0 or s["stop_clamp_min_atr"] > s["stop_clamp_max_atr"]:
        return "stop_clamp_min_atr must be 0 … stop_clamp_max_atr"
    if (s["stop_min_pts"] is not None and s["stop_max_pts"] is not None) and s["stop_min_pts"] > s["stop_max_pts"]:
        return "stop_min_pts must be ≤ stop_max_pts"
    if s["breakeven_offset_pct"] is not None and s["breakeven_offset_pct"] < 0:
        return "breakeven_offset_pct must be 0 or more"
    return None


def config_hash(s: dict) -> str:
    return hashlib.sha1(json.dumps(s, sort_keys=True, default=str).encode()).hexdigest()[:6]


# --- the accounts table ------------------------------------------------------------------------------------------------------------

def account_row(account: str) -> dict:
    with get_db() as conn:
        r = conn.execute("SELECT * FROM crypto_scalp_accounts WHERE id = ?", (account,)).fetchone()
    if not r:
        return {"id": account, "name": f"{ACCOUNT_BASE.get(account, {}).get('timeframe', '')} account", "enabled": 0, "overrides": {}}
    d = dict(r)
    try:
        d["overrides"] = json.loads(d.get("overrides_json") or "{}") or {}
    except ValueError:
        d["overrides"] = {}
    return d


def effective(account: str) -> dict:
    """The account's effective settings (a saved set that no longer validates falls back to the defaults, logged)."""
    s = merged(account_row(account)["overrides"], account)
    if validate(s):
        from backend.logging_config.logger import setup_logger
        setup_logger("crypto").warning("₿ scalp2 %s: saved settings rejected (%s); using the defaults", account, validate(s))
        s = merged({}, account)
    return s


def enabled(account: str) -> bool:
    return bool(account_row(account).get("enabled"))


def set_enabled(account: str, on: bool) -> None:
    with get_db() as conn:
        conn.execute("UPDATE crypto_scalp_accounts SET enabled = ? WHERE id = ?", (1 if on else 0, account))


def save_overrides(account: str, values: dict, reset: bool = False) -> dict:
    """Merge `values` into the account's overrides (None removes a key; reset = back to the defaults), validated first.
    Raises ValueError with the reason. Returns the new effective settings."""
    bad = sorted(k for k in values if k not in DEFAULTS)
    if bad:
        raise KeyError(f"not a scalper setting: {bad}")
    ov = {} if reset else dict(account_row(account)["overrides"])
    for k, v in values.items():
        if v is None and k not in NULLABLE:
            ov.pop(k, None)
        else:
            ov[k] = v
    if "timeframe" in values and not any(k in values for k in TF_KEYS):
        for k in TF_KEYS:                             # a new timeframe brings its table values
            ov.pop(k, None)
    s = merged(ov, account)
    why = validate(s)
    if why:
        raise ValueError(why)
    ov = {k: s[k] for k in ov}
    with get_db() as conn:
        conn.execute("UPDATE crypto_scalp_accounts SET overrides_json = ? WHERE id = ?", (json.dumps(ov), account))
    return s
