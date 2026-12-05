"""₿ Scalper v2 candles: the timeframe's candles built from the stored 1m candles (crypto_candles tf '1m'), aligned to UTC
(a 15m candle starts :00 / :15 / :30 / :45; 1d at 00:00 UTC), each flagged `gap` when any of its 1m candles is missing;
`closed_tf` keeps only candles whose period has ended. The indicators reuse backend/crypto/scalper.py (EMA9, EMA21, RSI7,
ATR14, HI5 / LO5, SWING3 over the last WINDOW candles of the timeframe) with the VWAP anchored by timeframe
(vwap_anchored: day = 00:00 UTC, week = Monday 00:00 UTC) or v1's rolling 120."""

from typing import Optional

from backend.crypto import feed
from backend.crypto import scalper as sc
from backend.crypto.scalp2_config import TF_SECONDS

WINDOW = sc.WINDOW                 # 180 closed candles of the timeframe feed the indicators (as v1)
WEEK0 = 4 * 86400                  # 1970-01-01 is a Thursday: Monday 00:00 UTC = (t − 4 d) aligned to 7 d, + 4 d


def bucket(t: int, tf: str) -> int:
    s = TF_SECONDS[tf]
    return int(t) - int(t) % s


def aggregate(m1: list[dict], tf: str) -> list[dict]:
    """1m candles (oldest first) → the timeframe's candles {t, o, h, l, c, v, n (1m candles in it), gap}."""
    s = TF_SECONDS[tf]
    need = s // 60
    out: list[dict] = []
    for b in m1:
        t = bucket(b["t"], tf)
        if out and out[-1]["t"] == t:
            x = out[-1]
            x["h"] = max(x["h"], b["h"])
            x["l"] = min(x["l"], b["l"])
            x["c"] = b["c"]
            x["v"] = float(x["v"] or 0) + float(b.get("v") or 0)
            x["n"] += 1
        else:
            out.append({"t": t, "o": b["o"], "h": b["h"], "l": b["l"], "c": b["c"], "v": float(b.get("v") or 0), "n": 1})
    for x in out:
        x["gap"] = x["n"] < need
    return out


def closed_tf(cs: list[dict], tf: str, now: float) -> list[dict]:
    s = TF_SECONDS[tf]
    return [b for b in cs if b["t"] + s <= now]


def anchor_start(t: int, anchor: str) -> int:
    if anchor == "week":
        return int(t) - (int(t) - WEEK0) % (7 * 86400)
    return int(t) - int(t) % 86400


def vwap_anchored(cs: list[dict], anchor: str) -> Optional[float]:
    """Σ(typical × volume) / Σ volume of the candles since the anchor of the latest candle (no volume: the mean typical)."""
    if not cs:
        return None
    a0 = anchor_start(cs[-1]["t"], anchor)
    w = [b for b in cs if b["t"] >= a0]
    tp = [(b["h"] + b["l"] + b["c"]) / 3.0 for b in w]
    vs = [float(b.get("v") or 0) for b in w]
    sv = sum(vs)
    if sv <= 0:
        return sum(tp) / len(tp)
    return sum(t * v for t, v in zip(tp, vs)) / sv


def vwap_line(cs: list[dict], anchor: str) -> list[Optional[float]]:
    """The VWAP at each candle (running sums, reset at each anchor; rolling120 = v1's)."""
    if anchor == "rolling120":
        return sc.vwap_series(cs)
    out, a0, pv, vv, tp_sum, n = [], None, 0.0, 0.0, 0.0, 0
    for b in cs:
        a = anchor_start(b["t"], anchor)
        if a != a0:
            a0, pv, vv, tp_sum, n = a, 0.0, 0.0, 0.0, 0
        tp = (b["h"] + b["l"] + b["c"]) / 3.0
        v = float(b.get("v") or 0)
        pv += tp * v
        vv += v
        tp_sum += tp
        n += 1
        out.append(pv / vv if vv > 0 else tp_sum / n)
    return out


def indicators(cs: list[dict], anchor: str) -> Optional[dict]:
    """v1's indicators on the last WINDOW closed candles of the timeframe, the VWAP by `anchor`. `cs` may reach further
    back (to the anchor) for the VWAP."""
    ind = sc.indicators(cs[-WINDOW:])
    if ind is None:
        return None
    if anchor != "rolling120":
        ind["vwap"] = vwap_anchored(cs, anchor)
    ind["anchor"] = anchor
    return ind


def span_s(tf: str, anchor: str) -> int:
    """Seconds of 1m history the indicators of one candle need (the window, or the anchor's reach when longer)."""
    s = TF_SECONDS[tf] * (WINDOW + 1)
    reach = {"day": 86400, "week": 7 * 86400}.get(anchor, 0)
    return max(s, reach + TF_SECONDS[tf])


def load_tf(symbol: str, tf: str, anchor: str, end: int, n: int = 0) -> list[dict]:
    """The timeframe's candles from the stored 1m candles, up to `end` (unix; the candles starting before it), enough
    for the indicators (+ n more for a chart)."""
    s = TF_SECONDS[tf]
    start = bucket(int(end), tf) - span_s(tf, anchor) - n * s
    m1 = feed.load(symbol, "1m", start=start, end=int(end) - 60)
    return aggregate(m1, tf)
