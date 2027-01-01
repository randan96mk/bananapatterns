"""🧩 NIFTY range breakout · the gap range (pure: no Kite, no database).

When NIFTY opens at least `gap_min_pts` past an edge of the saved range, the range used that day moves to the side of
the gap. Each side is the nearest chart level on that side of the open, `gap_level_min`-`gap_level_max` points away
(day highs / lows, 15-minute swings, yesterday's close, pivots, round 100s, each with its own switch). No level in that
band: the first 5 minutes' high / low (when at least `gap_level_min` from the open), else the open ± `gap_fallback_pts`.
The width is kept within `gap_width_min`-`gap_width_max` by moving the far side (the one the gap went away from).
A side the owner edited is never moved (rangebrk passes it in `fixed`).
"""
from __future__ import annotations

from typing import Optional

from backend.options import candles_util

MODES = ("off", "levels", "first5")
KINDS = {"days": "gap_lv_days", "swings": "gap_lv_swings", "close": "gap_lv_close", "pivots": "gap_lv_pivots",
         "round": "gap_lv_round"}


def levels(daily: list[dict], minute_days: dict[str, list[dict]], on: dict, spot: float, reach: float = 400) -> list[dict]:
    """Chart levels near `spot`: [{px, name, kind}], from the past sessions' daily candles (oldest first, the last one
    is yesterday) and their 1-minute bars ({day: bars}). `on` holds the five kind switches."""
    out: list[dict] = []

    def add(px, name, kind):
        if px and on.get(kind) and abs(float(px) - spot) <= reach:
            out.append({"px": round(float(px), 2), "name": name, "kind": kind})

    for r in daily:
        lab = _dlabel(r["date"])
        add(r["high"], f"{lab} high", "days")
        add(r["low"], f"{lab} low", "days")
    if daily:
        y = daily[-1]
        h, lo, c = float(y["high"]), float(y["low"]), float(y["close"])
        add(c, f"{_dlabel(y['date'])} close", "close")
        p = (h + lo + c) / 3
        for name, v in (("R1", 2 * p - lo), ("S1", 2 * p - h), ("R2", p + (h - lo)), ("S2", p - (h - lo))):
            add(v, name, "pivots")
    for day, bars in sorted(minute_days.items()):
        ks = candles_util.resample(bars, 15, "09:15")
        for i in range(2, len(ks) - 2):
            win = ks[i - 2:i + 3]
            if ks[i]["h"] == max(k["h"] for k in win):
                add(ks[i]["h"], f"swing high {_dlabel(day)} {ks[i]['t']}", "swings")
            if ks[i]["l"] == min(k["l"] for k in win):
                add(ks[i]["l"], f"swing low {_dlabel(day)} {ks[i]['t']}", "swings")
    if on.get("round"):
        base = int(spot // 100) * 100
        for k in range(-4, 6):
            add(base + 100 * k, f"round {base + 100 * k:,}", "round")
    seen, uniq = set(), []
    for lv in sorted(out, key=lambda x: x["px"]):
        key = round(lv["px"])
        if key not in seen:
            seen.add(key)
            uniq.append(lv)
    return uniq


def _dlabel(d) -> str:
    from datetime import date, datetime
    s = str(d)[:10]
    try:
        return date.fromisoformat(s).strftime("%a")
    except ValueError:
        return datetime.fromisoformat(s).strftime("%a")


def decide(c, saved: dict, open_px: float, lv: list[dict], first5: Optional[dict] = None, fixed: tuple = ()) -> dict:
    """The range to use from the open. `c` is the OptionsConfig; `saved` {high, low}; `first5` {high, low} or None (not
    known yet); `fixed` the sides the owner edited. {move, dir, gap, high, low, src: {high, low}, why, pending_first5}."""
    hi, lo = float(saved["high"]), float(saved["low"])
    gmin = float(c.gap_min_pts)
    if open_px >= hi + gmin:
        d, gap = "up", open_px - hi
    elif open_px <= lo - gmin:
        d, gap = "down", open_px - lo
    else:
        edge = "inside" if lo <= open_px <= hi else f"{abs(open_px - (hi if open_px > hi else lo)):.0f} pts past the edge"
        return {"move": False, "dir": None, "gap": round(open_px - (hi if open_px > hi else lo if open_px < lo else open_px), 2),
                "high": hi, "low": lo, "src": {}, "why": f"opened {edge} (under {gmin:g}) · the saved range stays"}
    near, far = ("high", "low") if d == "up" else ("low", "high")
    out = {"high": None, "low": None}
    src: dict = {}
    pending = False
    for side in ("high", "low"):
        if side in fixed:
            out[side], src[side] = (hi if side == "high" else lo), "yours (edited)"
            continue
        px, why, pend = _side(c, side, open_px, lv, first5)
        out[side], src[side], pending = px, why, pending or pend
    top, bot = out["high"], out["low"]
    wmin, wmax = float(c.gap_width_min), float(c.gap_width_max)
    if far not in fixed and top - bot < wmin:
        if far == "low":
            nxt = [x for x in lv if x["px"] <= top - wmin and open_px - x["px"] <= float(c.gap_level_max)]
            bot, src["low"] = (max(nxt, key=lambda x: x["px"])["px"], f"{max(nxt, key=lambda x: x['px'])['name']} (next out, width)") if nxt \
                else (top - wmin, f"{top:,.0f} − {wmin:g} (min width)")
        else:
            nxt = [x for x in lv if x["px"] >= bot + wmin and x["px"] - open_px <= float(c.gap_level_max)]
            top, src["high"] = (min(nxt, key=lambda x: x["px"])["px"], f"{min(nxt, key=lambda x: x['px'])['name']} (next out, width)") if nxt \
                else (bot + wmin, f"{bot:,.0f} + {wmin:g} (min width)")
    if far not in fixed and top - bot > wmax:
        if far == "low":
            bot, src["low"] = top - wmax, f"trimmed: top − {wmax:g} (width {top - bot:.0f} > {wmax:g})"
        else:
            top, src["high"] = bot + wmax, f"trimmed: bottom + {wmax:g} (width {top - bot:.0f} > {wmax:g})"
    return {"move": True, "dir": d, "gap": round(gap, 2), "high": round(top, 2), "low": round(bot, 2), "src": src,
            "pending_first5": pending, "near": near,
            "why": f"gap {d} {abs(gap):.0f} pts (≥ {gmin:g}) · range {bot:,.0f} – {top:,.0f}"}


def _side(c, side: str, open_px: float, lv: list[dict], first5: Optional[dict]) -> tuple[float, str, bool]:
    """One side: (price, where it came from, waiting for the first 5 minutes)."""
    lmin, lmax, fb = float(c.gap_level_min), float(c.gap_level_max), float(c.gap_fallback_pts)
    up = side == "high"
    if str(c.gap_mode) == "levels":
        cand = [x for x in lv if lmin <= ((x["px"] - open_px) if up else (open_px - x["px"])) <= lmax]
        if cand:
            x = min(cand, key=lambda x: abs(x["px"] - open_px))
            return x["px"], f"{x['name']} ({abs(x['px'] - open_px):.0f} away)", False
        far = [x for x in lv if ((x["px"] - open_px) if up else (open_px - x["px"])) > lmax]
        note = f" · {min(far, key=lambda x: abs(x['px'] - open_px))['name']} {abs(min(far, key=lambda x: abs(x['px'] - open_px))['px'] - open_px):.0f} away ✗" if far else ""
    else:
        note = ""
    if first5 is None:
        return round(open_px + (fb if up else -fb), 2), f"open {'+' if up else '−'} {fb:g} until the first 5 min{note}", True
    v = float(first5["high" if up else "low"])
    if abs(v - open_px) >= lmin:
        return v, f"9:15–9:20 {'high' if up else 'low'}{note}", False
    return round(open_px + (fb if up else -fb), 2), f"open {'+' if up else '−'} {fb:g} (first 5 min too close){note}", False


def first5(bars: list[dict], until: str = "09:20") -> Optional[dict]:
    """The 9:15 up to `until` high / low from 1-minute bars (None until a bar is in)."""
    b = [x for x in bars if "09:15" <= x["t"] < until]
    if not b:
        return None
    return {"high": max(x["h"] for x in b), "low": min(x["l"] for x in b), "open": b[0]["o"]}
