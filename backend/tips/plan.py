"""💡 The plan of a hint and the rules that run it, by code, on quotes only:

  entry   "when comes" zone / at: wait until the premium is in the zone (a buy fills at or under the top, a sell at or
          over the bottom); "above x" / "below x": a trigger; otherwise at the market on the first quote. A waiting hint
          that never fills by the time stop is "no fill" (skipped), unless the channel later says enter / active / cmp.
  stop    a premium stop on the option's own quote, or a spot stop on 15-minute closes of the underlying ("stop: spot
          43,450 (15-min close)"); no stop at all = "stop missing", no plan (the card says so) — unless
          tips.kite_default_stop (25 %) puts a provisional stop N % under the entry level (src "provisional"), which the
          channel's SL replaces when it comes. A stop you set on the card is src "owner"; the channel's SL replaces it too.
  targets half at T1 (partial_at_t1), the stop to cost (trail_to_cost_after_t1), the rest at T2; with "trail" on (the
          channel says trail, or you trail) the rest rides target to target with the stop one target behind.
  time    option buys: the intraday time stop (tips.intraday_time_stop, 3:14 PM; MCX 11:20 PM). Option sells with
          "Target 0" are held to expiry unless the stop / an exit says otherwise.
  after hours  a hint posted after the close (or on a holiday) is planned for the next open.
`step` is one quote's worth of that machine; the record replays stored quotes through the same function."""

import re
from datetime import date, datetime, time, timedelta
from typing import Optional

from backend.config import IST
from backend.ingest.holidays import is_trading_day
from backend.timefmt import ampm

NSE_OPEN, NSE_CLOSE = time(9, 15), time(15, 30)
MCX_OPEN, MCX_CLOSE, MCX_TIME_STOP = time(9, 0), time(23, 30), "23:20"
ZONE_SLACK = 0.0                     # a "when comes" zone fills exactly at its edge (the quote decides)


def hm(s: str) -> time:
    h, m = str(s).split(":")[:2]
    return time(int(h), int(m))


def fmt(v) -> str:
    """320 / 46.2 / 43,450 (no trailing .0)."""
    if v is None:
        return "—"
    f = float(v)
    return f"{f:,.0f}" if f.is_integer() else f"{f:,.2f}".rstrip("0").rstrip(".")


def session(exchange: Optional[str]) -> tuple[time, time]:
    return (MCX_OPEN, MCX_CLOSE) if exchange == "MCX" else (NSE_OPEN, NSE_CLOSE)


def trading_day(d: date, exchange: Optional[str] = None) -> bool:
    return d.weekday() < 5 if exchange == "MCX" else is_trading_day(d)


def plan_day(posted: datetime, exchange: Optional[str] = None) -> tuple[date, bool]:
    """(the day the plan runs, queued for the next open?): the posting day when it is a trading day and the post came
    before the close, else the next trading day."""
    _, close = session(exchange)
    d = posted.date()
    if trading_day(d, exchange) and posted.time() < close:
        return d, False
    d += timedelta(days=1)
    while not trading_day(d, exchange):
        d += timedelta(days=1)
    return d, True


def is_spot(e: Optional[dict]) -> bool:
    """An entry level on the index / underlying (not the option's own price)."""
    return (e or {}).get("level_kind") == "spot" and (e or {}).get("mode") not in (None, "market")


def entry_text(e: dict) -> str:
    """"above 370" (the option's premium) / "SENSEX above 82,400" (the index level) / "near 95–100" / "at market"."""
    e = e or {}
    m = e.get("mode") or "market"
    wc = " when comes" if e.get("when_comes") and m in ("at", "zone") else ""
    pre = f"{e.get('index') or 'spot'} " if is_spot(e) else ""
    if m == "zone":
        return f"{pre}near {fmt(e['lo'])}–{fmt(e['hi'])}{wc}"
    if m == "at":
        return f"{pre}at {fmt(e['lo'])}{wc}"
    if m in ("above", "below"):
        return f"{pre}{m} {fmt(e['lo'])}"
    return "at market"


REPLACEABLE = ("provisional", "owner")      # stops the channel's SL replaces when it comes (never from the channel itself)


def stop_src(s: Optional[dict]) -> Optional[str]:
    """provisional (the app's −N %) · owner (set by you) · channel (the post / a follow-up) · None (no stop)."""
    s = s or {}
    if (s.get("kind") or "none") == "none" or s.get("value") is None:
        return None
    return s.get("src") or "channel"


def entry_level(h: dict) -> Optional[float]:
    """The option's own entry level (a zone's top for a buy, its bottom for a sell; the level for above / below / at),
    None for a market entry or an index level."""
    e = h.get("entry") or {}
    m = e.get("mode") or "market"
    if m == "market" or is_spot(e) or e.get("lo") is None:
        return None
    lo, hi = float(e["lo"]), float(e.get("hi") or e["lo"])
    if m == "zone":
        return hi if h.get("side") != "SELL" else lo
    return lo


def provisional_stop(h: dict, cfg) -> Optional[dict]:
    """🛑 tips.kite_default_stop: the post names no SL → a stop N % under the entry level (over it for a sell), or None
    (off, no premium level, no side)."""
    try:
        pct = int(getattr(cfg, "kite_default_stop", 0) or 0)
    except (TypeError, ValueError):
        pct = 0
    lvl = entry_level(h)
    if pct <= 0 or lvl is None or not h.get("side"):
        return None
    raw = lvl * (1 - pct / 100) if h.get("side") != "SELL" else lvl * (1 + pct / 100)
    v = round(round(raw / 0.05) * 0.05, 2)             # on the option's 0.05 tick: a valid SL trigger
    if v <= 0 or (h.get("side") != "SELL" and v >= lvl) or (h.get("side") == "SELL" and v <= lvl):
        return None
    return {"kind": "premium", "value": v, "src": "provisional", "pct": pct, "level": lvl}


SUSPECT_WHY = "level looks truncated · waiting for a correction"


def _ref_val(v) -> Optional[float]:
    if isinstance(v, dict):
        if (v.get("kind") or "premium") != "premium" or v.get("src") == "provisional":
            return None                                  # a provisional stop is built from the level itself
        v = v.get("value")
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f > 0 else None


def level_suspect(entry: Optional[dict], ltp: Optional[float] = None, ref=None, cfg=None) -> Optional[str]:
    """🔎 A premium entry level that cannot be right (27 Nov: "ABOVE 27" with the premium at 276, a typo for 272): under
    a quarter of the live premium `ltp`, or more than four times it. With no LTP the channel's own figures are the
    reference (`ref`: a hint-like dict with stop / targets, or {"stop": 250, "targets": [285]}): a level under a quarter
    of its SL or its first target. The reason ("level 27 looks truncated (premium 276)"), else None. `cfg`
    (TipsConfig): kite_level_check off → never suspect. Index levels and market entries are never suspect."""
    if cfg is not None and not bool(getattr(cfg, "kite_level_check", True)):
        return None
    e = entry or {}
    if (e.get("mode") or "market") == "market" or is_spot(e) or e.get("lo") is None:
        return None
    lo = float(e["lo"])
    hi = float(e.get("hi") or lo)
    if lo <= 0:
        return None
    if ltp:
        p = float(ltp)
        if hi < p / 4:
            return f"level {fmt(lo)} looks truncated (premium {fmt(p)})"
        if lo > p * 4:
            return f"level {fmt(lo)} looks too high (premium {fmt(p)})"
        return None
    r = ref if isinstance(ref, dict) else {}
    st = _ref_val(r.get("stop"))
    if st and hi < st / 4:
        return f"level {fmt(lo)} looks truncated (SL {fmt(st)})"
    tg = [x for x in (r.get("targets") or []) if x is not None]
    t1 = _ref_val(tg[0]) if tg else None
    if t1 and hi < t1 / 4:
        return f"level {fmt(lo)} looks truncated (target {fmt(t1)})"
    return None


def suspect_line(why: str) -> str:
    """"⚠ level 27 looks truncated · waiting for the channel's correction"."""
    return "⚠ " + re.sub(r"\s*\([^)]*\)\s*$", "", why or "") + " · waiting for the channel's correction"


def stop_text(s: dict) -> str:
    k = (s or {}).get("kind")
    if k == "premium" and (s or {}).get("src") == "provisional":
        return f"stop {fmt(s['value'])} (provisional −{s.get('pct')} %)"
    if k == "premium" and (s or {}).get("src") == "owner":
        return f"SL {fmt(s['value'])} (yours)"
    if k == "premium":
        return f"SL {fmt(s['value'])}"
    if k == "spot":
        return f"stop: spot {fmt(s['value'])} ({s.get('tf') or 15}-min close {s.get('dir') or ''})".replace(" )", ")")
    return "stop missing"


def wrong_side_targets(tg: list, side: Optional[str], ref) -> tuple[list, Optional[str]]:
    """🎯 After the sort: a target on the wrong side of the entry `ref` (≤ it for a BUY, ≥ it for a SELL) is dropped,
    the rest stay. (the kept list, the note "T1 640 under the entry 652 · dropped" | None). No side / no ref: unchanged."""
    if side not in ("BUY", "SELL") or not ref or not tg:
        return list(tg or []), None
    r = float(ref)
    sell = side == "SELL"
    bad = [(i, t) for i, t in enumerate(tg) if t is not None and ((float(t) >= r) if sell else (float(t) <= r))]
    if not bad:
        return list(tg), None
    keep = [t for i, t in enumerate(tg) if i not in {j for j, _ in bad}]
    names = ", ".join(f"T{i + 1} {fmt(t)}" for i, t in bad)
    return keep, f"{names} {'over' if sell else 'under'} the entry {fmt(r)} · dropped"


def targets_text(tg: list, open_ended: bool) -> str:
    if not tg:
        return "no target"
    return "Tgt " + " / ".join(fmt(t) for t in tg) + ("++" if open_ended else "")


def build(h: dict, cfg, posted: datetime) -> dict:
    """The plan of a decoded hint: {ok, why, side, entry, wait, stop, targets, partial_at_t1, trail_to_cost, time_stop,
    hold_to_expiry, day, queued, expiry, text, lines}. ok=False ("stop missing" / "no side") still tracks the record."""
    side = h.get("side")
    e = h.get("entry") or {"mode": "market"}
    st = h.get("stop") or {"kind": "none", "value": None}
    sus = e.get("suspect")                           # 🔎 a level that cannot be right: no provisional stop, waits
    if (st.get("kind") in (None, "none") or st.get("value") is None) and not sus:
        pv = provisional_stop(h, cfg)                # 🛑 no SL in the post: the provisional stop (tips.kite_default_stop)
        if pv:
            h["stop"] = st = pv
    tg = [t for t in (h.get("targets") or []) if t is not None]
    exch = h.get("exchange")
    day, queued = plan_day(posted, exch)
    sell_to_zero = side == "SELL" and tg and tg[-1] == 0
    hold = bool(sell_to_zero)
    ts = None if hold else (MCX_TIME_STOP if exch == "MCX" else cfg.intraday_time_stop)
    wait = e.get("mode") in ("above", "below") or (e.get("mode") in ("at", "zone") and bool(e.get("when_comes"))) or is_spot(e)
    needs_act = bool(e.get("needs_activation"))
    ok, why = True, None
    if st.get("kind") == "none" or st.get("value") is None:
        ok, why = False, "stop missing"
    if not side:
        ok, why = False, "side missing"
    if sus:
        ok, why = False, SUSPECT_WHY
    partial = bool(cfg.partial_at_t1) and len(tg) > 1 and not hold
    lines = []
    if queued:
        lines.append(f"for the next open ({day:%a %d %b})")
    if needs_act:
        lines.append("wait for the channel's activation" + (f" · then {entry_text(e)}" if e.get("mode") in ("at", "zone") else ""))
    elif is_spot(e):
        lines.append(f"wait for {entry_text(e)} (index)")
    else:
        lines.append("wait for the zone" if wait and e.get("mode") in ("at", "zone") else
                     f"wait for a trade {e['mode']} {fmt(e['lo'])}" if wait else "enter at the market")
    if e.get("wait_words") and not needs_act:
        lines.append("activation words · the level decides")
    if st.get("src") == "provisional" and st.get("value") is not None:
        lines.append(f"provisional stop {fmt(st['value'])} (−{st.get('pct')} %) · the channel's SL replaces it")
    if hold:
        lines.append("target 0 · hold to expiry unless the stop or an exit comes")
    elif tg:
        if partial:
            lines.append(f"half out at {fmt(tg[0])}" + (", SL to cost" if cfg.trail_to_cost_after_t1 else "") +
                         f", rest to {fmt(tg[1])} / trail")
        else:
            lines.append(f"out at {fmt(tg[0])}")
    if ts:
        lines.append(f"time stop {ampm(ts)}")
    if wait:
        lines.append("skipped if the zone never comes" if e.get("mode") in ("at", "zone") else
                     f"skipped at {ampm(ts)} if it never comes" if ts else "skipped if it never comes")
    if sus:
        lines.append(suspect_line(sus))
    if not ok:
        lines.append(f"no plan: {why}")
    return {"ok": ok, "why": why, "suspect": sus or None, "side": side, "entry": e, "wait": wait, "stop": st, "targets": tg,
            "open_ended": bool(h.get("open_ended")), "partial_at_t1": partial, "trail_to_cost": bool(cfg.trail_to_cost_after_t1),
            "time_stop": ts, "hold_to_expiry": hold, "day": day.isoformat(), "queued": queued, "expiry": h.get("expiry"),
            "expiry_kind": "monthly" if h.get("expiry_src") == "series" else None, "adds": h.get("adds") or [],
            "exchange": exch, "opt_type": h.get("opt_type"), "needs_activation": needs_act,
            "level_kind": e.get("level_kind") if e.get("mode") not in (None, "market") else None, "entry_text": entry_text(e), "stop_text": stop_text(st), "targets_text": targets_text(tg, bool(h.get("open_ended"))),
            "text": " · ".join(lines), "lines": lines}


# --- the machine ----------------------------------------------------------------------------------------------------

def new_run(plan: dict) -> dict:
    """A fresh path through the plan: waiting until the entry fills."""
    st = plan.get("stop") or {}
    return {"state": "waiting", "entry_px": None, "entry_t": None, "stop": st.get("value") if st.get("kind") == "premium" else None,
            "spot_stop": dict(st) if st.get("kind") == "spot" else None, "stop_moved": False, "open_frac": 1.0, "hits": [],
            "best": None, "worst": None, "end": None, "exit_px": None, "exit_t": None, "pnl_pts": 0.0, "allowed": False,
            "paused": False, "trail": False, "last_ltp": None, "first": None, "first_t": None}


def _sign(plan: dict) -> int:
    return 1 if plan.get("side") != "SELL" else -1


def spot_hit(e: dict, side: Optional[str], opt_type: Optional[str], spot: Optional[float]) -> bool:
    """An index-level entry crossed by the index quote: above / below as written; at / zone in the option's favour (a
    CE buy / PE sell when the index is at or under the top, a PE buy / CE sell at or over the bottom)."""
    if spot is None:
        return False
    m = e.get("mode")
    if m == "above":
        return spot >= e["lo"]
    if m == "below":
        return spot <= e["lo"]
    up = (side != "SELL") == (opt_type != "PE")          # the trade gains when the index rises
    return spot <= e["hi"] if up else spot >= e["lo"]


def entry_hit(plan: dict, run: dict, ltp: float, spot: Optional[float] = None) -> bool:
    """Does this quote fill the entry? (market / not "when comes": the first quote; zone / at when comes: inside or
    through the zone in the trade's favour; above / below: the trigger; an index level: the index quote `spot`.)
    Activation words never gate an entry that has a level: only an at / zone / market entry with wait words waits for
    the channel's "active" (run.allowed). The channel's "active" (run.allowed) fills at once only a market / at / zone
    entry (and an index level); an above / below premium entry still waits for its trigger (30 Nov: "active" under
    "above 578" is not a fill at 539). A suspect level (level_suspect) never fills: it waits for the correction."""
    if (plan.get("entry") or {}).get("suspect"):
        return False
    e = plan.get("entry") or {}
    m = e.get("mode") or "market"
    allowed = bool(run.get("allowed"))
    if allowed and (is_spot(e) or m not in ("above", "below") or e.get("lo") is None):
        return True
    if is_spot(e):
        return spot_hit(e, plan.get("side"), plan.get("opt_type"), spot)
    if e.get("needs_activation") and not allowed:
        return False
    if m == "market" or (m in ("at", "zone") and not e.get("when_comes")):
        return True
    if m == "above":
        return ltp >= e["lo"]
    if m == "below":
        return ltp <= e["lo"]
    if plan.get("side") == "SELL":
        return ltp >= e["lo"] * (1 - ZONE_SLACK)
    return ltp <= e["hi"] * (1 + ZONE_SLACK)


def _close(run: dict, plan: dict, frac: float, px: float, now: datetime, kind: str) -> dict:
    frac = min(frac, run["open_frac"])
    run["pnl_pts"] = round(run["pnl_pts"] + frac * (px - run["entry_px"]) * _sign(plan), 4)
    run["open_frac"] = round(run["open_frac"] - frac, 6)
    if run["first"] is None and kind in ("t1", "stop", "trail", "time", "expired", "channel_exit", "owner_exit"):
        run["first"], run["first_t"] = kind, now.isoformat(timespec="seconds")
    if run["open_frac"] <= 1e-9:
        run.update(state="closed", end=kind, exit_px=px, exit_t=now.isoformat(timespec="seconds"))
    return {"kind": kind, "px": px, "frac": frac}


def close_all(run: dict, plan: dict, px: Optional[float], now: datetime, kind: str) -> list[dict]:
    """Close what is open (a waiting run ends as `kind` without a fill)."""
    if run["state"] == "closed":
        return []
    if run["state"] == "waiting" or px is None:
        if run["state"] == "active" and px is None:
            px = run.get("last_ltp") or run["entry_px"]
        else:
            run.update(state="closed", end=kind if kind != "time" else "no_fill", exit_t=now.isoformat(timespec="seconds"))
            return [{"kind": run["end"], "px": None, "frac": 0.0}]
    return [_close(run, plan, run["open_frac"], px, now, kind)]


def spot_breached(stop: dict, spot15: Optional[float]) -> bool:
    """A spot stop past its level on the 15-minute close; tf 0 (🛑 the channel's index stop): any trade at or through it."""
    if not stop or spot15 is None:
        return False
    if stop.get("tf") == 0:
        return spot15 >= stop["value"] if stop.get("dir") == "above" else spot15 <= stop["value"]
    return spot15 > stop["value"] if stop.get("dir") == "above" else spot15 < stop["value"]


def step(run: dict, plan: dict, ltp: Optional[float], now: datetime, spot15: Optional[float] = None,
         spot: Optional[float] = None) -> list[dict]:
    """One quote through the plan. Returns the events: fill, t1, t2, ..., stop, trail, time, expired, no_fill (each
    {kind, px, frac}); `run` is updated in place. `spot` is the index quote (an index-level entry fills on its cross,
    at the option's LTP at that moment)."""
    ev: list[dict] = []
    if run["state"] == "closed":
        return ev
    day = date.fromisoformat(plan["day"])
    _, close_t = session(plan.get("exchange"))
    expiry = date.fromisoformat(plan["expiry"]) if plan.get("expiry") else None
    if now.date() < day:
        return ev
    ts = hm(plan["time_stop"]) if plan.get("time_stop") else None
    if ltp is not None:
        run["last_ltp"] = ltp
    if run["state"] == "waiting":
        if expiry and now.date() > expiry:
            return close_all(run, plan, None, now, "expired")
        past_day = now.date() > day
        if past_day or (ts and now.time() >= ts) or (not ts and now.time() >= close_t and expiry and now.date() >= expiry):
            return close_all(run, plan, None, now, "no_fill")
        if ltp is None or run.get("paused") or not (session(plan.get("exchange"))[0] <= now.time() < close_t):
            return ev
        if not entry_hit(plan, run, ltp, spot):
            return ev
        run.update(state="active", entry_px=ltp, entry_t=now.isoformat(timespec="seconds"), best=0.0, worst=0.0)
        ev.append({"kind": "fill", "px": ltp, "frac": 0.0})
        return ev                                       # exits from the next quote on
    # active
    sign = _sign(plan)
    if ltp is not None:
        move = (ltp - run["entry_px"]) * sign
        run["best"] = max(run["best"] or 0.0, move)
        run["worst"] = min(run["worst"] or 0.0, move)
    if expiry and (now.date() > expiry or (now.date() == expiry and now.time() >= close_t)):
        return close_all(run, plan, ltp, now, "expired")
    if ltp is not None:
        stopk = None
        if run.get("stop") is not None and (ltp <= run["stop"] if sign > 0 else ltp >= run["stop"]):
            stopk = "trail" if run.get("stop_moved") else "stop"
        elif run.get("spot_stop") and spot_breached(run["spot_stop"], spot if run["spot_stop"].get("tf") == 0 else spot15):
            stopk = "stop"
        if stopk:
            return close_all(run, plan, ltp, now, stopk)
        tg = plan.get("targets") or []
        while run["state"] == "active" and len(run["hits"]) < len(tg):
            k = len(run["hits"])
            t = tg[k]
            if not (ltp >= t if sign > 0 else ltp <= max(t, 0.05)):
                break
            run["hits"].append({"k": k + 1, "t": now.isoformat(timespec="seconds"), "px": ltp})
            kind = f"t{k + 1}"
            last = k + 1 >= len(tg)
            if k == 0 and plan.get("partial_at_t1") and not last:
                ev.append(_close(run, plan, 0.5, ltp, now, kind))
                if plan.get("trail_to_cost"):
                    run["stop"] = max(run["stop"] or 0, run["entry_px"]) if sign > 0 else min(run["stop"] or 1e12, run["entry_px"])
                    run["spot_stop"], run["stop_moved"] = None, True
            elif last or not run.get("trail"):
                ev.append(_close(run, plan, run["open_frac"], ltp, now, kind))
            else:                                       # trail: the rest rides, the stop one target behind
                prev = tg[k - 1] if k >= 1 else run["entry_px"]
                run["stop"] = max(run["stop"] or 0, prev) if sign > 0 else min(run["stop"] or 1e12, prev)
                run["spot_stop"], run["stop_moved"] = None, True
                ev.append({"kind": kind, "px": ltp, "frac": 0.0})
                if run["first"] is None:
                    run["first"], run["first_t"] = kind, now.isoformat(timespec="seconds")
        if run["state"] == "closed":
            return ev
    if ts and now.time() >= ts and now.date() >= day:
        ev += close_all(run, plan, ltp, now, "time")
    return ev


def result(run: dict, plan: dict, lot_size: Optional[int]) -> dict:
    """The record of one path: entry reached, the first of T1 / stop / time, minutes to it, best / worst move (points),
    P&L per lot at the plan, R (risk = entry to the premium stop)."""
    risk = abs(run["entry_px"] - plan["stop"]["value"]) if run.get("entry_px") is not None and (plan.get("stop") or {}).get("kind") == "premium" else None
    mins = None
    if run.get("first_t") and run.get("entry_t"):
        mins = round((datetime.fromisoformat(run["first_t"]) - datetime.fromisoformat(run["entry_t"])).total_seconds() / 60)
    pts = run.get("pnl_pts") or 0.0
    first = run.get("first")
    if first and first.startswith("t") and first[1:].isdigit():
        first = "t1"
    return {"entry_reached": run.get("entry_px") is not None, "entry_px": run.get("entry_px"), "entry_t": run.get("entry_t"),
            "first": first if run.get("entry_px") is not None else ("no_fill" if run["state"] == "closed" else None),
            "minutes_to_first": mins, "mfe": run.get("best"), "mae": run.get("worst"), "end": run.get("end"),
            "exit_px": run.get("exit_px"), "pnl_pts": round(pts, 2), "pnl_lot": round(pts * lot_size, 2) if lot_size else None,
            "r": round(pts / risk, 2) if risk else None, "open": run["state"] != "closed"}


def spot_close15(samples: list[tuple[str, Optional[float]]], now: datetime) -> Optional[float]:
    """The last completed 15-minute close of the underlying from (t, spot) samples: the last spot inside the newest
    15-minute bucket that has ended by `now`."""
    edge = now.replace(minute=now.minute - now.minute % 15, second=0, microsecond=0)
    best = None
    for t, s in samples:
        if s is None:
            continue
        dt = datetime.fromisoformat(t)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=IST)
        if dt < edge:
            best = s
    return best


# --- the channel's follow-ups ------------------------------------------------------------------------------------------

_NUM = r"(\d+(?:\.\d+)?)"
_SLW = r"(?:t?sl|stop\s*loss|stoploss)"
# the stop of the REMAINDER after a part is booked: "rest sl 440", "sl for rest 440", "balance sl 440", "remaining sl 440"
REST_STOP_RE = re.compile(r"\b(?:rest|balance|remaining)\s*(?:the\s*)?(?:qty\s*|quantity\s*|lots?\s*)?" + _SLW + r"\s*(?:to|at|now|is|:|-)?\s*" + _NUM
                          + r"|\b" + _SLW + r"\s*(?:for|of)\s*(?:the\s*)?(?:rest|balance|remaining)(?:\s*(?:qty|quantity|lots?))?\s*(?:to|at|is|:|-)?\s*" + _NUM)
STOP_RES = (
    re.compile(r"\b(?:rest|revise|revised|new)\s*(?:the\s*)?" + _SLW + r"\s*(?:to|at|now|is)?\s*" + _NUM
               + r"|\b" + _SLW + r"\s*(?:now|is\s*now)\s*(?:at|to)?\s*" + _NUM),
    re.compile(r"\b(?:modify|modified|change|changed|move|moved|revise|revised|trail)\s*(?:the\s*)?(?:sl|stop\s*loss)\s*(?:to|at)?\s*" + _NUM
               + r"|\b(?:sl|stop\s*loss)\s*(?:modified|changed|moved|revised)\s*(?:to|at)?\s*" + _NUM),
    REST_STOP_RE,
)
# 🪜 a numeric trailing stop: "tsl at 569" · "keep tsl at 569" · "all keep tsl at 569" · "tsl 569" · "trail sl to 569" ·
# "tsl now 569" → a stop (trail) through the usual stop path; "tsl at cost" stays a trail to cost
TSL_RE = re.compile(r"\b(?:tsl|trail(?:ing)?\s*(?:the\s*)?(?:sl|stop\s*loss|stoploss))\s*(?:is\s*)?(?:now\s*)?(?:to|at|@|:|-)?\s*(\d{2,}(?:\.\d+)?)\b")
EXIT_RE = re.compile(r"\b(exit|exited|close (it|all)|book\s*(all|full|fully|everything|entire|complete|profits?(\s*fully)?)|"
                     r"book\s*(?:at\s*)?\d+(?:\.\d+)?\s*(?:full|fully)|"            # "Der can book 156 full" (23 Nov): the whole position
                     r"square\s*off|cost\s*(?:to|2)\s*cost|cost2cost|c2c|exit near cost|"
                     r"(?<!day )(?<!market )(?<!not )closed)\b")                 # "cmp 268, cost 2 cost closed" (25 Nov): closed at cost
# 📏 the channel's add: "ADD MORE NEAR 125" · "Add 2 lots near 660 if comes after activation" · "we will add 2 more near 125"
ADD_LEVEL_RE = re.compile(r"\badd\s+(?:(\d+)\s*(?:-\s*\d+\s*)?(?:lots?\s*)?(?:more\s*)?(?:lots?\s*)?|more\s*(?:(\d+)\s*lots?\s*)?)"
                          r"(?:if\s+(?:it\s+)?comes?\s+)?(?:near|at|around|below|@)\s*(\d+(?:\.\d+)?)"
                          r"(?:\s*(?:-|–|/|to)\s*(\d+(?:\.\d+)?))?")      # 📏 a range "620-625" / "620–625" / "620/625" / "620 to 625"
ADD_LOTS_RE = re.compile(r"(?<![\d.])(\d{1,2})\s*lots?\b")                    # 📏 "…AFTER ACTIVATION\n3 LOTS": the lots after the level
ADD_ANY_RE = re.compile(r"^\W*add\b|\badd\s+(?:more|\d+\s*(?:-\s*\d+\s*)?(?:lots?|more))\b")
ADD_COND_RE = re.compile(r"\bafter\s+(?:the\s+)?(?:breakout\s+)?activation\b|\bif\s+(?:it\s+)?comes?\s+after\s+activation\b")
PAIR_LOTS_RE = re.compile(r"(?<![\d.])(\d{1,2})\s*-\s*\1\s*lots?\b")            # "2-2 lots" / "3-3 lots"
SIZE_RE = re.compile(r"^\W*(?:buy\s+)?(\d{1,2})\s*(?:-\s*\d{1,2}\s*)?lots?\b(?:\s*(?:buy\s+)?here\b)?")
PART_RE = re.compile(r"\b(part(ly|ial)?\s*book|book\s*(part|partly|partial|half)|half\s*book)")
BOOK_RE = re.compile(r"\bbook(ing)?\b")             # "book" alone ("defensive traders book", "book it", "book now"): a part
DAY_CLOSE_RE = re.compile(r"\b(?:temporarily\s+)?clos(?:e|ing)\s+(?:the\s+|for\s+the\s+)?day\b|\bdone\s+for\s+(?:the\s+)?(?:day|today)\b|"
                          r"\bno\s+more\s+(?:trades?|calls?|positions?)\s+(?:for\s+)?today\b|\bthat'?s\s+it\s+for\s+today\b|"
                          r"\bthat\s+is\s+it\s+for\s+today\b")


# ↔ "Ce got activated , so PE trade is cancelled" / "pe cancelled" (1 Dec): an avoid for the open call of that type
CANCEL_TYPE_RE = re.compile(r"\b(ce|pe)\s+(?:trade\s+)?(?:is\s+)?cancel+ed\b")
# 📏 "550 active" / "near 550 active" / "550 add" / "550 activated": a figure with an activation / add word
ADD_ACT_RE = re.compile(r"(?<![\d.])(\d+(?:\.\d+)?)\s*(?:is\s+)?(?:active|activated|add)\b")
AVOID_RE = re.compile(r"\b(avoid|don'?t (enter|take)|not now|cancel|not\s+activ(?:e|ated))\b")
WAIT_RE = re.compile(r"\s*wait(?:ing)?(?:\s+for\s+(?:the\s+)?(?:next|right)?\s*level(?:\s+to\s+activ(?:e|ate))?)?\W*")
# ⏳ wait words inside a longer post ("Cmp near 550  Wait for level to cross", 30 Nov): a "cmp N" with one of these is a
# wait, never an activation (plan.followup_action and filter.strong_kind share it)
WAIT_WORDS = re.compile(r"\bwait(?:ing)?\b|\bto cross\b|\bif (?:it )?sustains?\b|\babove .* (?:only|then)\b|\bnot yet\b|\bhold on\b")
ACTIVE_WORDS = re.compile(r"(?<!not )\b(active|activated|triggered|start taking|enter now|entry done|take it)\b")
# 🟢 "buy now" / "buy kiya .. if not, buy now" / "enter now" / "take it now" / "go long now": an explicit activation (never
# from_cmp); a question ("buy now?") is not one
BUY_NOW_RE = re.compile(r"(?<!not )(?<!don't )\b(?:buy|enter|take\s+it|go\s+long)\s+now\b(?!\s*\?)")


def add_of(text: str, side: Optional[str] = None) -> Optional[dict]:
    """The add a post names, by code: {lots N | None, level X | None, cond "after activation" | None}, or None. A range
    ("near 620-625", 3 Dec) adds level_lo / level_hi and the level is its top (a SELL `side`: its bottom); the lots may
    follow the level ("…AFTER ACTIVATION\n3 LOTS")."""
    low = (text or "").lower()
    m = ADD_LEVEL_RE.search(low)
    if m:
        lo, hi = _val(m.group(3)), _val(m.group(4)) if m.group(4) else None
        rng = hi is not None and hi != lo and 0.8 <= hi / lo <= 1.25 if lo else False   # "near 520/30" / "620 - 3 lots": no range
        n = m.group(1) or m.group(2)
        if not n:
            p = PAIR_LOTS_RE.search(low)
            n = p.group(1) if p else None
        if not n:
            q = ADD_LOTS_RE.search(low, m.end(4) if rng else m.end(3))
            n = q.group(1) if q else None
        out = {"lots": int(n) if n and int(n) > 0 else None, "level": lo,
               "cond": "after activation" if ADD_COND_RE.search(low) else None}
        if rng:
            lo, hi = min(lo, hi), max(lo, hi)
            out.update(level=lo if side == "SELL" else hi, level_lo=lo, level_hi=hi)
        return out
    if ADD_ANY_RE.search(low):
        return {"lots": None, "level": None, "cond": None}
    return None


def adds_of(text: str, side: Optional[str] = None) -> list:
    """📏 7 Dec: the adds a post names, one per level. "ADD MORE NEAR 675/650\n2-2 LOTS" (two levels split by "/" and the
    "N-N lots" form) -> [{lots 2, level 675}, {lots 2, level 650}] (the order a BUY fills in: the higher level first; a
    SELL: the lower), each marked split. Anything else -> [add_of(...)] as before (a single level, a zone "620-625", "add 2
    lots near 675/650" without the N-N form), or [] when the post names no add."""
    a = add_of(text, side)
    if not a:
        return []
    low = (text or "").lower()
    m = ADD_LEVEL_RE.search(low)
    p = PAIR_LOTS_RE.search(low)
    if a.get("level_lo") is None or not m or not m.group(4) or not p or "/" not in low[m.end(3):m.start(4)]:
        return [a]
    n = int(p.group(1))
    if n < 1:
        return [a]
    lv = sorted({_val(m.group(3)), _val(m.group(4))}, reverse=side != "SELL")
    return [{"lots": n, "level": x, "cond": a.get("cond"), "split": True} for x in lv]


def size_of(text: str) -> Optional[dict]:
    """A follow-up's size: "buy 2 lots here" / "2 lots here" -> {active, lots 2}; "2-2 lots" / "3 lots" -> {size, lots}."""
    low = (text or "").lower().strip()
    p = PAIR_LOTS_RE.search(low)
    m = SIZE_RE.search(low)
    n = int(p.group(1)) if p else int(m.group(1)) if m else None
    if not n:
        return None
    if re.search(r"\bhere\b", low):
        return {"action": "active", "lots": n, "value": None}
    return {"action": "size", "lots": n}


def _val(v: str):
    f = float(v)
    return int(f) if f.is_integer() else f


def stop_typo(h: dict, value, fill=None, ltp=None) -> Optional[str]:
    """🛑 An SL on the wrong side is a typo. Before the fill: for a buy a figure at or above the entry level (above / at:
    the level; a zone: its top, where a buy fills), for a sell at or below it (a zone: its bottom). After the fill
    (`fill`): at or above the fill for a buy (below for a sell), unless the price (`ltp`) is past it: a stop moved
    to cost / into profit is a trail, not a typo. "SL 540 looks wrong (above the entry 525)", else None."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    side = h.get("side")
    if side not in ("BUY", "SELL"):
        return None
    sell = side == "SELL"
    if fill is not None:
        if ltp is not None and ((not sell and v < float(ltp)) or (sell and v > float(ltp))):
            return None
        name, ref = "the fill", float(fill)
    else:
        lvl = None if (h.get("entry") or {}).get("suspect") else entry_level(h)   # 🔎 a truncated level is no reference
        if lvl is None:
            return None
        name, ref = "the entry", float(lvl)
    if (not sell and v >= ref) or (sell and v <= ref):
        return f"SL {fmt(v)} looks wrong ({'below' if sell else 'above'} {name} {fmt(ref)})"
    return None


def stop_typo_line(h: dict, note: str) -> str:
    """The typo's line: "… · provisional stop kept · waiting for the correction" (the stop as it stands)."""
    st = h.get("stop") or {}
    src = stop_src(st)
    kept = "provisional stop kept" if src == "provisional" else f"stop {fmt(st.get('value'))} kept" if src else "no stop yet"
    return f"{note} · {kept} · waiting for the correction"


# 🛑 10 Dec: an index-level ("cash level") SL: "sl keep at 84400 cash level" · "sl 84450 cash" · "sl 84500 spot"
IDX_SL_RE = re.compile(r"\b(?:t?sl|stop\s*loss|stoploss)\s*(?:keep\s*)?(?:at|@|to|:|-)?\s*(\d{4,6}(?:\.\d+)?)(?![\d.])\s*(cash|spot|index)?")


def idx_dir(h: dict) -> str:
    """The side of an index stop that hurts: a long CE / short PE exits with the index at or under it ("below")."""
    up = (h.get("side") == "BUY") == (h.get("opt_type") == "PE")
    return "above" if up else "below"


def index_stop(h: dict, text: str) -> Optional[float]:
    """🛑 The index-level SL a follow-up names for hint `h`: the words cash / spot / index after the figure, or any SL
    figure index-sized for the hint's underlying (0.5× – 1.5× its INDEX_LEVELS figure); else None ("sl 720" stays a
    premium stop; a bare "cmp" / price post is a price note)."""
    m = IDX_SL_RE.search((text or "").lower())
    if not m:
        return None
    v = _val(m.group(1))
    if m.group(2):
        return v
    from backend.tips.decode import INDEX_LEVELS
    ref = INDEX_LEVELS.get(h.get("symbol") or "")
    return v if ref and 0.5 * ref <= float(v) <= 1.5 * ref else None


def idx_text(st: Optional[dict]) -> str:
    """"SENSEX 84,400 (index)"."""
    st = st or {}
    return f"{st.get('index') or 'index'} {fmt(st.get('value'))} (index)"


def stop_figure(low: str):
    """The stop figure a post names ("rest sl 440", "modify SL to 230", "sl now 520"), or None."""
    for rx in STOP_RES:
        m = rx.search(low)
        if m:
            return _val(next(g for g in m.groups() if g))
    return None


def day_closed(text: str) -> bool:
    """The channel closes the day ("temporarily close the day", "done for the day", "no more trades today", "that's it
    for today"). "trade slow only" is not a close."""
    return bool(DAY_CLOSE_RE.search((text or "").lower().replace("’", "'")))


def followup_action(text: str) -> dict:
    """What a follow-up says, by code: {action: exit|sl_hit|stop|trail|partial|add|active|avoid|wait|targets|price|note,
    n, value, spot, cost, rest_stop, lots, level, size_lots}. "wait" / "wait for next level" = wait (logged, no action);
    "cmp N" with a wait phrase (WAIT_WORDS: "Cmp near 550  Wait for level to cross") = wait with value N, never active
    (an explicit "active" / "enter now" / "take it" wins; a bare "cmp 550" stays active, marked from_cmp: it never
    un-pauses an avoided call);
    "not active" = avoid; "Century done" = a result (targets); "2 lots\n\nAdd 2 lots near 700" = the add with size_lots 2. Precedence inside ONE post: SL hit / exit (full; "book 156 full") > partial
    (book part / half / "book" alone) > stop change > add (lots, level) > size ("2-2 lots"; "buy 2 lots here" = active
    with lots) > trail > targets > avoid > active > price > note. A booking with a stop figure is a partial whose
    remainder takes that stop ("book part ... rest sl 440" -> {partial, rest_stop 440}); a stop figure alone is a stop.
    "add more near 440" is an add-on (never averaged); bare numbers are price notes. Words only: the channel's "target
    done" never sets a price or a P&L."""
    low = (text or "").lower()
    if re.search(r"\b(t?sl|stop\s*loss|stoploss)\s*(hit|triggered|done|gone)\b", low):
        return {"action": "sl_hit"}
    if EXIT_RE.search(low):
        return {"action": "exit"}
    cx = CANCEL_TYPE_RE.search(low)
    if cx:                                              # "Ce got activated , so PE trade is cancelled": the PE avoided
        return {"action": "avoid", "opt_type": cx.group(1).upper()}
    cost = bool(re.search(r"\bcost\b", low))
    fig = stop_figure(low)
    trail = bool(re.search(r"\b(trail|trailing)\b", low))
    if (PART_RE.search(low) or BOOK_RE.search(low)) and not (trail and fig is None and not re.search(r"\bbook\b", low)):
        # "keep trailing sl and part booking" names the booking as a noun beside the trail: the trail is the instruction
        if fig is None and TSL_RE.search(low):          # 🪜 "book part, tsl at 569 for the rest": the rest's stop
            fig = _val(TSL_RE.search(low).group(1))
        return {"action": "partial", "cost": cost, "rest_stop": fig}
    ix = IDX_SL_RE.search(low)
    if ix and ix.group(2):                              # 🛑 "sl keep at 84400 cash level": an index stop (reader.index_stop)
        return {"action": "stop", "value": _val(ix.group(1)), "spot": True, "index": True}
    tsl = TSL_RE.search(low)
    if tsl:                                             # 🪜 "All keep tsl at 569": the stop to 569, never loosened (reader)
        return {"action": "stop", "value": _val(tsl.group(1)), "trail": True, **({"spot": True} if "spot" in low else {})}
    if fig is not None:
        return {"action": "stop", "value": fig, "spot": "spot" in low}
    ad = add_of(low)
    if ad:                                              # "add more near 440": logged; acted on only with kite_follow_adds
        out = {"action": "add", "lots": ad["lots"], "level": ad["level"], "cond": ad["cond"]}
        both = adds_of(low)
        if len(both) > 1:                               # 📏 7 Dec: "ADD MORE NEAR 675/650  2-2 LOTS": two adds, one per level
            out.update(lots=both[0]["lots"], level=both[0]["level"], adds=both)
        elif ad.get("level_lo") is not None:            # 📏 a range add: its bounds ride along (keep_add picks the side's end)
            out.update(level_lo=ad["level_lo"], level_hi=ad["level_hi"])
        lead = SIZE_RE.match(low.split("\n", 1)[0]) if "\n" in low.strip() else None
        if lead and not ADD_ANY_RE.search(low.split("\n", 1)[0]):     # 📏 "2 lots\n\nAdd 2 lots near 700 …": the size, then the add
            out["size_lots"] = int(lead.group(1))
        return out
    sz = size_of(low)
    if sz:                                              # "buy 2 lots here" / "2-2 lots": the size before the fill
        return sz
    if trail:
        return {"action": "trail", "cost": cost}
    if re.search(r"\b(t?sl|stop\s*loss|stoploss)\s*(?:to|at)\s*cost\b", low):
        return {"action": "trail", "cost": True}
    m = re.search(r"\b(\d|all)\s*(?:targets?|tgts?)\s*(?:done|hit|achieved)|\b(?:target|tgt)s?\s*(\d)\s*(?:(?:and|&|,|/)\s*(\d)\s*)?(?:done|hit|achieved)|"
                  r"hit\s*tgt\s*(\d)", low)
    if m:
        n = m.group(1) or m.group(3) or m.group(2) or m.group(4)       # "Target 1 and 2 done": the higher one
        return {"action": "targets", "n": None if n == "all" else int(n)}
    if re.search(r"\bcentury\b", low):                  # "Century done": a result (+100 points), never a level
        return {"action": "targets", "n": None, "century": True}
    if AVOID_RE.search(low):
        return {"action": "avoid"}
    if WAIT_RE.fullmatch(low):                          # "wait" / "wait for next level": no action, logged
        return {"action": "wait"}
    explicit = ACTIVE_WORDS.search(low) or BUY_NOW_RE.search(low)
    if explicit or re.search(r"\bcmp\b", low):
        m = re.search(r"\bcmp\b\D{0,20}(\d+(?:\.\d+)?)", low)
        val = float(m.group(1)) if m else None
        if not explicit and WAIT_WORDS.search(low):     # ⏳ "Cmp near 550  Wait for level to cross" (30 Nov): a wait, the figure logged
            return {"action": "wait", "value": val}
        if not explicit:                                # 3 Dec: a bare "Cmp 663" is a price note: never un-pauses an avoided call
            return {"action": "active", "value": val, "from_cmp": True}
        return {"action": "active", "value": val}
    if re.search(r"\d", low):
        return {"action": "price"}
    return {"action": "note"}


# --- 📚 the booking style (tips.kite_follow_style) ------------------------------------------------------------------------

STYLES = ("defensive", "aggressive", "part_trail")
DEF_LINE_RE = re.compile(r"^\W*defensive\s+traders?\b", re.I)
AGG_LINE_RE = re.compile(r"^\W*aggressive\s+traders?\b", re.I)
PART_TRAIL_RE = re.compile(r"\b(?:book|booking)\s*(?:part|partly|partial|half)\b.*\b(?:rest|balance|remaining)\b.*\btrail|"
                           r"\b(?:book|booking)\s*(?:part|partly|partial|half)\b.*\btrail\w*\b.*\b(?:rest|balance|remaining)\b", re.I | re.S)


def split_advice(text: str) -> Optional[dict]:
    """📚 "DEFENSIVE TRADERS: … \nAGGRESSIVE TRADERS: …": {defensive, aggressive, common} (each branch is its own line;
    every other line is common to both), else None."""
    lines = (text or "").split("\n")
    d = [i for i, x in enumerate(lines) if DEF_LINE_RE.match(x)]
    a = [i for i, x in enumerate(lines) if AGG_LINE_RE.match(x)]
    if not d or not a:
        return None
    common = "\n".join(x for i, x in enumerate(lines) if i not in (d[0], a[0]))
    return {"defensive": lines[d[0]], "aggressive": lines[a[0]], "common": common}


def styled_action(text: str, style: Optional[str]) -> tuple[dict, Optional[str]]:
    """📚 followup_action under the booking style: (the action, the style followed | None). A post that splits its
    advice (split_advice) or says "book part … rest trail" is read for the style: defensive = the defensive branch as
    read today (the whole post) · aggressive = the aggressive branch (+ the common lines): book part, the rest trails at
    NPNL / cost · part_trail = book part (kite_book_part), the rest trails at cost. A full exit the post's own reading
    gives (a plain "book full" / "exit", or the defensive branch's "book full") stays an exit, except under aggressive
    with a split post (the aggressive branch is followed). Any other post: followup_action as is, None."""
    act = followup_action(text)
    st = style if style in STYLES else None
    sp = split_advice(text)
    if st is None or not (sp or PART_TRAIL_RE.search((text or "").lower())):
        return act, None
    if st == "defensive":
        return act, st
    if st == "aggressive" and sp:
        act = followup_action(sp["common"] + "\n" + sp["aggressive"])
    if act.get("action") == "partial":
        act = {**act, "cost": True} if act.get("rest_stop") is None else act
    return act, st
