"""₿ What the "1-min scalper" sub-tab reads: GET /api/crypto/scalp (+ the stream topic "crypto_scalp"),
/api/crypto/scalp/sessions, /api/crypto/scalp/candles. Read-only views of crypto_scalp_sessions / _signals / _ticks and
the stored 1m candles; every number from code; times as 12-hour IST labels."""

import time as _time
from datetime import datetime
from typing import Optional

from backend.config import IST
from backend.crypto import feed
from backend.crypto import pivots as pv
from backend.crypto import scalper as sc
from backend.timefmt import ampm

PARAM_KEYS = ("scalper", "scalp_trail", "scalp_qty", "scalp_session_min", "scalp_max_signals", "scalp_max_losses", "scalp_cooldown_s",
              "scalp_no_entry_last_min", "scalp_rr", "scalp_be_r", "scalp_time_stop_min", "scalp_floor_r", "scalp_trail_atr",
              "scalp_runner_max_min", "scalp_sl_min", "scalp_sl_max", "scalp_fee_pct", "scalp_filter_min_target",
              "scalp_filter_extension", "scalp_telegram", "scalp_alerts", "sweep_alerts")
PHASE_WORD = {"phase1": "phase 1 · both lots", "phase2": "phase 2 · runner", "closed": "closed"}
STALE_CANDLES_S = 180
STALE_TICKER_S = 30


def _now() -> float:
    return _time.time()


def label(ts: Optional[float]) -> Optional[str]:
    return ampm(datetime.fromtimestamp(float(ts), IST)) if ts is not None else None


def day_label(ts: Optional[float]) -> Optional[str]:
    if ts is None:
        return None
    d = datetime.fromtimestamp(float(ts), IST)
    return f"{d:%a} {d.day} {d:%b}"


def _slip(side: str, level: Optional[float], seen: Optional[float], exit_: bool) -> Optional[float]:
    """Points the seen price was worse (+) or better (−) than the level, for this side."""
    if level is None or seen is None:
        return None
    s = sc.SGN[side]
    worse = (level - seen) * s if exit_ else (seen - level) * s
    return round(worse, 2) + 0.0                     # never −0.0


def row_view(r: dict, p: Optional[dict] = None, ltp: Optional[float] = None) -> dict:
    """The table columns plus labels: side_label 'SHORT · #17', the 12-hour IST times, the reason words, the slips, the
    points / fees / net / R formatted, state open | win | loss | flat; with `ltp` for an open signal also pts_now / r_now."""
    p = p or sc.DEFAULTS
    d = dict(r)
    side = d["side"]
    events = d.get("events_json") or []
    d["events"] = [{"t": e.get("t"), "at_label": label(e.get("t")), "text": e.get("text"), "kind": e.get("kind")} for e in events if e.get("kind") != "trail"]
    d["trail_path"] = [{"t": e["t"], "value": e.get("level")} for e in events if e.get("kind") in ("runner", "trail") and e.get("level") is not None]
    d.update({
        "side_label": f"{side.upper()} · #{d['id']}",
        "side_word": side.upper(),
        "time_label": label(d.get("entry_at")),
        "t_signal_label": label(d.get("t_signal")),
        "entry_label": label(d.get("entry_at")),
        "a_exit_label": label(d.get("a_exit_at")),
        "b_exit_label": label(d.get("b_exit_at")),
        "be_label": label(d.get("be_moved_at")),
        "closed_label": label(d.get("closed_at")),
        "day_label": day_label(d.get("entry_at")),
        "a_reason_word": sc.reason_word(d.get("a_reason"), p),
        "b_reason_word": sc.reason_word(d.get("b_reason"), p),
        "phase_word": PHASE_WORD.get(d.get("phase"), d.get("phase")),
        "open": d.get("phase") != "closed",
        "sl_orig": round(d["entry_level"] - sc.SGN[side] * d["dist"], 2) if d.get("entry_level") is not None and d.get("dist") else None,
        "entry_slip": _slip(side, d.get("entry_level"), d.get("entry_seen"), False),
        "a_slip": _slip(side, d.get("a_exit_level"), d.get("a_exit_seen"), True),
        "b_slip": _slip(side, d.get("b_exit_level"), d.get("b_exit_seen"), True),
        "pts_seen": sc.pts_seen(d),
        "a_pts_fmt": sc.fpts(d.get("a_pts")) if d.get("a_pts") is not None else None,
        "b_pts_fmt": sc.fpts(d.get("b_pts")) if d.get("b_pts") is not None else None,
        "pts_fmt": sc.fpts(d.get("pts_total")) if d.get("pts_total") is not None else None,
        "fees_fmt": sc.px(d.get("fees")) if d.get("fees") is not None else None,
        "net_fmt": sc.fpts(d.get("net")) if d.get("net") is not None else None,
        "r_fmt": f"{d['r']:+.2f} R".replace("-", "−") if d.get("r") is not None else None,
        "mode_word": "PAPER" if d.get("mode") == "paper" else "REAL",
    })
    if d["open"]:
        d["state"] = "open"
    else:
        tot = float(d.get("pts_total") or 0)
        d["state"] = "loss" if d.get("is_loss") else ("win" if tot > 0 else "flat")
    if d["open"]:
        d["sl_now"] = d.get("runner_sl") if d.get("phase") == "phase2" else d.get("sl")
        d["ltp"] = ltp
        if ltp is not None and d.get("entry_level") is not None:
            s = sc.SGN[side]
            per = (ltp - d["entry_level"]) * s
            qa, qb = int(d.get("qty_a") or 0), int(d.get("qty_b") or 0)
            now_pts = (qb * per if d.get("a_exit_at") is not None else (qa + qb) * per) + (qa * float(d.get("a_pts") or 0) if d.get("a_exit_at") is not None else 0)
            d["pts_now"] = round(now_pts, 2)
            d["pts_now_fmt"] = sc.fpts(now_pts)
            d["r_now"] = round(per / d["dist"], 2) if d.get("dist") else None
        else:
            d["pts_now"] = d["pts_now_fmt"] = d["r_now"] = None
    return d


def session_view(s: dict, now: float, p: dict) -> dict:
    """{id, number, active, started_label, ends_label, ended_label, minutes_left, signals, max_signals, losses, max_losses,
    cooldown_left_s, points_level, points_seen, fees, net, reason_end, mode, day_label} (+ the formatted strings)."""
    active = s.get("ended") is None
    t = sc.totals(s["id"]) if active else {k: s.get(k) for k in ("signals", "losses", "points_level", "points_seen", "fees", "net_level")}
    lc = sc.last_closed_at(s["symbol"]) if active else None
    cd = max(0, int(round(p["cooldown_s"] - (now - lc)))) if lc is not None and active else 0
    left = max(0, int(-(-(float(s["ends"]) - now) // 60))) if active else 0
    return {"id": s["id"], "number": sc.session_number(s), "active": active, "mode": s.get("mode") or "paper",
            "started": s["started"], "ends": s["ends"], "ended": s.get("ended"),
            "started_label": label(s["started"]), "ends_label": label(s["ends"]), "ended_label": label(s.get("ended")),
            "day_label": day_label(s["started"]), "minutes_left": left,
            "signals": int(t["signals"] or 0), "max_signals": p["max_signals"], "losses": int(t["losses"] or 0), "max_losses": p["max_losses"],
            "cooldown_left_s": cd, "points_level": t["points_level"], "points_seen": t["points_seen"], "fees": t["fees"], "net": t["net_level"],
            "points_fmt": sc.fpts(t["points_level"]), "points_seen_fmt": sc.fpts(t["points_seen"]), "fees_fmt": sc.px(t["fees"]),
            "net_fmt": sc.fpts(t["net_level"]), "reason_end": s.get("reason_end")}


def _ltp(service, symbol: str, now: float) -> tuple[Optional[float], Optional[float]]:
    """(ltp, at): the service's last ticker price, else the last stored tick."""
    eng = getattr(service, "engine", None)
    if eng is not None and eng.ltp is not None and eng.ltp_at is not None:
        return eng.ltp, eng.ltp_at
    t = sc.last_tick(symbol)
    return (t["ltp"], float(t["t"])) if t else (None, None)


def health(config, service, now: float) -> dict:
    c = config.crypto
    lo, hi, n = feed.bounds(c.symbol, sc.TF)
    cand_age = int(now - (hi + 60)) if hi is not None else None
    _, at = _ltp(service, c.symbol, now)
    tick_age = int(now - at) if at is not None else None
    busy = sc.active_session(c.symbol) is not None or sc.open_signal(c.symbol) is not None
    if not c.scalper and not busy:
        state = "off"
    elif cand_age is None or cand_age > STALE_CANDLES_S:
        state = "no data"
    elif service is not None and getattr(service, "running", False):
        state = "running"
    else:
        state = "idle"
    return {"candles_age_s": cand_age, "ticker_age_s": tick_age, "state": state, "candles": n,
            "last_error": getattr(service, "last_error", None), "why": getattr(getattr(service, "engine", None), "last_why", None)}


def payload(config, service=None, now: Optional[float] = None) -> dict:
    """GET /api/crypto/scalp: {on, trail, qty, mode, session, live, signals, sessions_past, params, health}."""
    now = _now() if now is None else float(now)
    c = config.crypto
    p = sc.params(c)
    s = sc.active_session(c.symbol)
    if s is None:
        last = sc.sessions("symbol = ?", (c.symbol,), limit=1)
        s = last[0] if last else None
    ltp, _ = _ltp(service, c.symbol, now)
    sig_open = sc.open_signal(c.symbol)
    rows = sc.signals("session_id = ?", (s["id"],)) if s else []
    past = sc.sessions("symbol = ? AND ended IS NOT NULL" + (" AND id != ?" if s else ""), (c.symbol, s["id"]) if s else (c.symbol,), limit=30)
    return {"on": bool(c.scalper), "trail": bool(c.scalp_trail), "qty": int(c.scalp_qty), "mode": "paper", "symbol": c.symbol,
            "session": session_view(s, now, p) if s else None,
            "live": row_view(sig_open, p, ltp) if sig_open else None,
            "signals": [row_view(r, p, ltp if r.get("phase") != "closed" else None) for r in rows],
            "sessions_past": [session_view(x, now, p) for x in past],
            "params": {k: getattr(c, k) for k in PARAM_KEYS},
            "ltp": ltp,
            "health": health(config, service, now)}


def sessions_list(config, days: int = 7, now: Optional[float] = None) -> dict:
    """GET /api/crypto/scalp/sessions?days=7: the sessions started in the last N days, newest first, with their signals."""
    now = _now() if now is None else float(now)
    c = config.crypto
    p = sc.params(c)
    out = []
    for s in sc.sessions("symbol = ? AND started >= ?", (c.symbol, now - int(days) * 86400)):
        v = session_view(s, now, p)
        v["signals_rows"] = [row_view(r, p) for r in sc.signals("session_id = ?", (s["id"],))]
        out.append(v)
    return {"days": int(days), "sessions": out}


def candles(config, n: int = 180, sid: Optional[int] = None, now: Optional[float] = None) -> dict:
    """GET /api/crypto/scalp/candles?n=180[&id=]: the 1m candles (time = unix + the IST offset, as the sweep chart), EMA9 /
    EMA21 / VWAP (rolling 120) lines, and the marks of the live signal (or `id`): entry, the exits, the SL / BE /
    target segments, the runner's stepped trail."""
    now = _now() if now is None else float(now)
    c = config.crypto
    n = max(10, min(int(n), 1500))
    warm = 140
    allc = feed.load(c.symbol, sc.TF, limit=n + warm)
    off = pv.IST_OFFSET
    keep = list(range(max(0, len(allc) - n), len(allc)))
    closes = [b["c"] for b in allc]
    e9, e21 = sc.ema_series(closes, 9), sc.ema_series(closes, 21)
    vw = sc.vwap_series(allc)
    line = lambda xs: [{"time": allc[i]["t"] + off, "value": round(xs[i], 2)} for i in keep if xs[i] is not None]   # noqa: E731
    sig = sc.load_signal(sid) if sid else sc.open_signal(c.symbol)
    if sig is None and not sid:
        last = sc.signals("symbol = ?", (c.symbol,), limit=1)
        sig = last[0] if last else None
    return {"symbol": c.symbol, "tf": sc.TF, "offset": off,
            "candles": [{"time": allc[i]["t"] + off, "open": allc[i]["o"], "high": allc[i]["h"], "low": allc[i]["l"], "close": allc[i]["c"],
                         "volume": allc[i].get("v")} for i in keep],
            "ema9": line(e9), "ema21": line(e21), "vwap": line(vw),
            "signal_id": sig["id"] if sig else None, "marks": marks(sig, now, off) if sig else []}


def marks(sig: dict, now: float, off: int = pv.IST_OFFSET) -> list[dict]:
    """[{kind entry | exit | sl | be | target | trail, …}] in chart time (unix + off): points {time, price, text} and
    segments {from, to, price} / the trail {points [{time, value}]}."""
    out = []
    side = sig["side"]
    t0 = int(sig["entry_at"])
    end = int(sig.get("closed_at") or now)
    out.append({"kind": "entry", "time": t0 + off, "price": sig["entry_level"], "seen": sig.get("entry_seen"), "side": side,
                "text": f"{side.upper()} #{sig['id']}"})
    sl0 = round(sig["entry_level"] - sc.SGN[side] * sig["dist"], 2)
    be = sig.get("be_moved_at")
    a_end = int(sig.get("a_exit_at") or end)
    out.append({"kind": "sl", "from": t0 + off, "to": int(be or a_end) + off, "price": sl0})
    if be:
        out.append({"kind": "be", "from": int(be) + off, "to": a_end + off, "price": sig["entry_level"]})
    out.append({"kind": "target", "from": t0 + off, "to": a_end + off, "price": sig["target"]})
    for lot in ("a", "b"):
        if sig.get(f"{lot}_exit_at") is not None:
            out.append({"kind": "exit", "lot": lot.upper(), "time": int(sig[f"{lot}_exit_at"]) + off, "price": sig[f"{lot}_exit_level"],
                        "seen": sig.get(f"{lot}_exit_seen"), "reason": sig.get(f"{lot}_reason"),
                        "text": f"{lot.upper()} {sc.reason_word(sig.get(f'{lot}_reason'))} {sc.fpts(sig.get(f'{lot}_pts'))}"})
    pts = [{"time": int(e["t"]) + off, "value": e["level"]} for e in (sig.get("events_json") or [])
           if e.get("kind") in ("runner", "trail") and e.get("level") is not None]
    if pts:
        pts = list({x["time"]: x for x in pts}.values())             # one point a second (the chart needs unique times)
        t_end = int(sig.get("b_exit_at") or end) + off
        if t_end > pts[-1]["time"]:
            pts.append({"time": t_end, "value": pts[-1]["value"]})
        out.append({"kind": "trail", "points": pts})
    return out
