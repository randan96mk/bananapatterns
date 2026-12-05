"""₿ The scalper's records as CSV: one row per signal with every stored field (entry, the conditions at entry, both
lots' exits with both prices, the runner, the results, the timeline as text), for one session or the last N days.
Read only; nothing is changed or deleted."""

import csv
import io
import json
from datetime import datetime
from typing import Optional

from backend.config import IST
from backend.crypto import scalper as sc

GATE = ("trigger", "ema9", "ema21", "vwap", "rsi7", "atr14", "hi5", "lo5", "swing_hi3", "swing_lo3", "o", "h", "l", "c")
COLS = ("id", "session_id", "session_started", "mode", "symbol", "side", "signal_candle", "entry_time", "entry_seen", "entry_level",
        "entry_slip", "qty_total", "qty_a", "qty_b", "risk_1r_pts", "sl_initial", "sl_final", "target", "breakeven_at") \
    + tuple(f"gate_{k}" for k in GATE) \
    + ("a_exit_time", "a_exit_seen", "a_exit_level", "a_reason", "a_pts", "b_exit_time", "b_exit_seen", "b_exit_level", "b_reason",
       "b_pts", "runner_sl", "runner_floor", "runner_best", "pts_total", "pts_fixed_only", "runner_edge", "fees", "net", "r",
       "is_loss", "closed_at", "phase", "timeline")


def _t(ts) -> str:
    """'2026-12-05 11:27:04' IST, or '' (unix seconds in the store)."""
    try:
        return datetime.fromtimestamp(float(ts), IST).strftime("%Y-%m-%d %H:%M:%S") if ts not in (None, "") else ""
    except (TypeError, ValueError, OSError):
        return ""


def _row(s: dict, started: Optional[float]) -> dict:
    g = s.get("gate_json") or {}
    if isinstance(g, str):
        try:
            g = json.loads(g)
        except ValueError:
            g = {}
    ev = s.get("events_json") or []
    if isinstance(ev, str):
        try:
            ev = json.loads(ev)
        except ValueError:
            ev = []
    side = 1 if s.get("side") == "long" else -1
    dist = s.get("dist")
    sl0 = (s["entry_level"] - side * dist) if (s.get("entry_level") is not None and dist is not None) else None
    slip = (s["entry_seen"] - s["entry_level"]) * side if (s.get("entry_seen") is not None and s.get("entry_level") is not None) else None
    out = {"id": s.get("id"), "session_id": s.get("session_id"), "session_started": _t(started), "mode": s.get("mode"),
           "symbol": s.get("symbol"), "side": s.get("side"), "signal_candle": _t(s.get("t_signal")), "entry_time": _t(s.get("entry_at")),
           "entry_seen": s.get("entry_seen"), "entry_level": s.get("entry_level"), "entry_slip": None if slip is None else round(slip, 2) + 0.0,
           "qty_total": s.get("qty_total"), "qty_a": s.get("qty_a"), "qty_b": s.get("qty_b"), "risk_1r_pts": dist,
           "sl_initial": None if sl0 is None else round(sl0, 2), "sl_final": s.get("sl"), "target": s.get("target"),
           "breakeven_at": _t(s.get("be_moved_at")),
           "a_exit_time": _t(s.get("a_exit_at")), "a_exit_seen": s.get("a_exit_seen"), "a_exit_level": s.get("a_exit_level"),
           "a_reason": s.get("a_reason"), "a_pts": s.get("a_pts"), "b_exit_time": _t(s.get("b_exit_at")), "b_exit_seen": s.get("b_exit_seen"),
           "b_exit_level": s.get("b_exit_level"), "b_reason": s.get("b_reason"), "b_pts": s.get("b_pts"), "runner_sl": s.get("runner_sl"),
           "runner_floor": s.get("runner_floor"), "runner_best": s.get("runner_best"), "pts_total": s.get("pts_total"),
           "pts_fixed_only": s.get("pts_fixed_only"), "runner_edge": s.get("runner_edge"), "fees": s.get("fees"), "net": s.get("net"),
           "r": s.get("r"), "is_loss": s.get("is_loss"), "closed_at": _t(s.get("closed_at")), "phase": s.get("phase"),
           "timeline": " | ".join(f"{_t(e.get('t'))[11:]} {e.get('text', '')}" for e in ev if isinstance(e, dict))}
    for k in GATE:
        out[f"gate_{k}"] = g.get(k)
    return out


def csv_text(session_id: Optional[int] = None, days: Optional[int] = None, now: Optional[float] = None) -> tuple[str, str]:
    """(the CSV text, a file name): one session's signals, or every signal whose session started in the last `days` days
    (oldest first)."""
    import time
    if session_id is not None:
        ses = sc.sessions("id = ?", (int(session_id),))
        name = f"btc_scalp_session_{int(session_id)}.csv"
    else:
        d = max(1, int(days or 1))
        ses = sc.sessions("started >= ?", ((now or time.time()) - d * 86400,))
        name = f"btc_scalp_{d}d_{datetime.now(IST):%Y%m%d}.csv"
    started = {s["id"]: s.get("started") for s in ses}
    rows = []
    for sid in sorted(started):
        rows += sorted(sc.signals("session_id = ?", (sid,)), key=lambda r: r.get("id") or 0)
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=list(COLS), extrasaction="ignore")
    w.writeheader()
    for r in rows:
        w.writerow(_row(r, started.get(r.get("session_id"))))
    return buf.getvalue(), name
