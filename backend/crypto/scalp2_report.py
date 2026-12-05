"""₿ Scalper v2 report, compare and replay (read only; nothing stored is changed).

  report(account, period)   §11 per account and period (1d / 7d / all, by exit time): trades, win rate after costs, avg R
                            before costs, avg costs R, avg R after, total R after, max drawdown R, exits by reason, the
                            runner's extra R against all-at-partial, skips by reason (and per UTC day), avg 1R %; split by
                            side and by trigger; the timeframe and the effective settings on top
  compare(period)           account A vs B vs "old settings" (v1's engine as v2 settings, scalp2_config.COMPAT) replayed
                            over the same stored 1m candles (the last REPLAY_MAX_DAYS days at most)
  replay(m1, settings)      the pure replay: the same Book over a MemStore, each 1m candle walked as ticks (tick_path)"""

import time as _time
from collections import Counter
from typing import Optional

from backend.crypto import feed
from backend.crypto import scalp2 as s2
from backend.crypto import scalp2_candles as cdl
from backend.crypto import scalp2_config as cfgm
from backend.crypto import scalp2_costs as cost

PERIODS = {"1d": 86400, "7d": 7 * 86400, "all": None}
REPLAY_MAX_DAYS = 7
_cache: dict = {}


def tick_path(b: dict) -> list[tuple[int, float]]:
    """A 1m candle as trades: open, then the low and the high (low first on a green candle, high first on a red one), close."""
    o, h, lo, c = b["o"], b["h"], b["l"], b["c"]
    mid = [(20, lo), (40, h)] if c >= o else [(20, h), (40, lo)]
    return [(b["t"] + 1, o)] + [(b["t"] + dt, v) for dt, v in mid] + [(b["t"] + 59, c)]


def replay(m1: list[dict], settings: dict, product: Optional[dict] = None, funding_rate=None, account: str = "replay") -> s2.MemStore:
    """Walk the stored 1m candles (oldest first) through a Book with `settings` (effective, validated by the caller)."""
    p = dict(settings)
    tf, tfs = p["timeframe"], cfgm.TF_SECONDS[p["timeframe"]]
    store = s2.MemStore(account)
    book = s2.Book(account, store, product=product or {"contract_value": 0.001, "tick_size": 0.01},
                   funding_rate=funding_rate or (lambda at: None))
    agg: list[dict] = []
    need = tfs // 60
    keep = cdl.WINDOW + (1440 * 60 // tfs if p["vwap_anchor"] == "day" else (7 * 1440 * 60 // tfs if p["vwap_anchor"] == "week" else 0)) + 2
    for b in m1:
        for at, px in tick_path(b):
            book.on_tick(at, px)
        t = cdl.bucket(b["t"], tf)
        if agg and agg[-1]["t"] == t:
            x = agg[-1]
            x.update({"h": max(x["h"], b["h"]), "l": min(x["l"], b["l"]), "c": b["c"], "v": x["v"] + float(b.get("v") or 0), "n": x["n"] + 1})
        else:
            agg.append({"t": t, "o": b["o"], "h": b["h"], "l": b["l"], "c": b["c"], "v": float(b.get("v") or 0), "n": 1})
            if len(agg) > keep:
                del agg[0]
        close = b["t"] + 60
        if close == t + tfs:
            agg[-1]["gap"] = agg[-1]["n"] < need
            for x in agg[:-1]:
                x.setdefault("gap", x["n"] < need)
            book.on_candle(close, agg, p)
    return store


def compat_settings() -> dict:
    return cfgm.merged(cfgm.COMPAT)


# --- the numbers -------------------------------------------------------------------------------------------------------------

def _avg(xs: list[float]) -> Optional[float]:
    return round(sum(xs) / len(xs), 4) if xs else None


def max_dd(rs: list[float]) -> float:
    peak = cum = dd = 0.0
    for r in rs:
        cum += r
        peak = max(peak, cum)
        dd = min(dd, cum - peak)
    return round(dd, 4)


def stats(rows: list[dict]) -> dict:
    ra = [float(r.get("r_after") or 0) for r in rows]
    rb = [float(r.get("r_before") or 0) for r in rows]
    cr = [float(r.get("cost_r") or 0) for r in rows]
    wins = sum(1 for x in ra if x > 0)
    return {"trades": len(rows), "wins_after": wins, "win_rate_after": round(100 * wins / len(rows), 1) if rows else None,
            "wins_before": sum(1 for x in rb if x > 0), "avg_r_before": _avg(rb), "avg_cost_r": _avg(cr), "avg_r_after": _avg(ra),
            "total_r_after": round(sum(ra), 4), "max_dd_r": max_dd(ra), "net_inr": round(sum(float(r.get("net_inr") or 0) for r in rows), 2),
            "avg_r_pct": _avg([float(r["r_pct"]) for r in rows if r.get("r_pct") is not None])}


def runner_extra(rows: list[dict]) -> dict:
    """R the runner made beyond all-at-partial (the whole qty out at target_r), over the trades whose partial filled."""
    xs = []
    for r in rows:
        if r.get("partial_at") is None:
            continue
        tr = float(((r.get("state_json") or {}).get("cfg") or {}).get("target_r") or 0)
        xs.append(float(r.get("r_before") or 0) - tr)
    return {"r": round(sum(xs), 4), "runners": len(xs), "avg": _avg(xs)}


def _closed(account: str, since: Optional[float]) -> list[dict]:
    if since is None:
        return s2.trades("account = ? AND state = 'closed'", (account,), order="exit_at, id")
    return s2.trades("account = ? AND state = 'closed' AND exit_at >= ?", (account, since), order="exit_at, id")


def _skips(account: str, since: Optional[float]) -> list[dict]:
    if since is None:
        return s2.skips("account = ?", (account,), order="id")
    return s2.skips("account = ? AND t >= ?", (account, since), order="id")


def skip_summary(sk: list[dict]) -> dict:
    by = Counter(x["reason"] for x in sk)
    days: dict = {}
    for x in sk:
        d = s2.utc_day0(x["t"])
        days.setdefault(d, Counter())[x["reason"]] += 1
    from datetime import datetime, timezone
    per_day = [{"day": datetime.fromtimestamp(d, timezone.utc).strftime("%Y-%m-%d"), "counts": dict(c)} for d, c in sorted(days.items())]
    return {"total": len(sk), "by_reason": dict(by.most_common()), "per_day": per_day}


def report(account: str, period: str = "7d", now: Optional[float] = None) -> dict:
    if period not in PERIODS:
        raise ValueError(f"period must be one of {list(PERIODS)}")
    now = _time.time() if now is None else float(now)
    since = None if PERIODS[period] is None else now - PERIODS[period]
    p = cfgm.effective(account)
    rows = _closed(account, since)
    sk = _skips(account, since)
    side = {sd: stats([r for r in rows if r["side"] == sd]) for sd in ("long", "short")}
    trig = {tg: stats([r for r in rows if r.get("trigger") == tg]) for tg in ("A", "B")}
    ec = cost.expected_cost_pct(p)
    return {"account": account, "period": period, "since": since, "until": now, "timeframe": p["timeframe"], "config_hash": cfgm.config_hash(p),
            "effective": p, "expected_cost_pct": ec, "results": stats(rows),
            "exits_by_reason": dict(Counter(r.get("exit_reason") for r in rows).most_common()),
            "runner_extra": runner_extra(rows), "skips": skip_summary(sk),
            "split": {"side": side, "trigger": trig},
            "open_not_counted": [t["id"] for t in s2.trades("account = ? AND state IN ('order', 'open', 'partial')", (account,))]}


def old_replay(since: Optional[float], now: float, symbol: str = "BTCUSD") -> dict:
    """The "old settings" row: v1's engine (COMPAT) over the stored 1m candles in the period (≤ REPLAY_MAX_DAYS), cached by
    (since, the newest candle)."""
    start = max(since or 0, now - REPLAY_MAX_DAYS * 86400)
    _, hi, _ = feed.bounds(symbol, "1m")
    key = (int(start) // 60, hi)
    if key in _cache:
        return _cache[key]
    m1 = [b for b in feed.load(symbol, "1m", start=int(start) - 180 * 60, end=int(now)) if b["t"] + 60 <= now]
    st = replay(m1, compat_settings(), {"contract_value": cost.cached_product(symbol)["contract_value"], "tick_size": 0.01})
    rows = [t for t in st.rows if t["state"] == "closed" and (t.get("entry_at") or 0) >= start]
    out = {**stats(rows), "candles": len(m1), "from": start, "config_hash": cfgm.config_hash(compat_settings())}
    _cache.clear()
    _cache[key] = out
    return out


def compare(period: str = "7d", now: Optional[float] = None, symbol: str = "BTCUSD") -> dict:
    if period not in PERIODS:
        raise ValueError(f"period must be one of {list(PERIODS)}")
    now = _time.time() if now is None else float(now)
    since = None if PERIODS[period] is None else now - PERIODS[period]
    rows = []
    for a in cfgm.ACCOUNTS:
        p = cfgm.effective(a)
        rows.append({"key": a, "label": f"{p['timeframe']}", "timeframe": p["timeframe"], "config_hash": cfgm.config_hash(p), **stats(_closed(a, since))})
    old = old_replay(since, now, symbol)
    rows.append({"key": "old", "label": "old settings", "timeframe": "1m", **old})
    return {"period": period, "since": since, "until": now, "rows": rows, "replay_max_days": REPLAY_MAX_DAYS,
            "note": f"old settings = v1's engine (1m, two lots, market entry, v1 stop) replayed over the stored 1m candles of the last "
                    f"{REPLAY_MAX_DAYS} days at most"}
