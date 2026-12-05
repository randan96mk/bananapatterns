"""₿ What the scalper v2 page reads: GET /api/crypto/scalp2 (+ the stream topic "crypto_scalp2"), /scalp2/candles and the
CSV. Read-only views of crypto_scalp_accounts / _trades / _skips and the stored 1m candles; every number from code; 12-hour
IST labels (the candles and the trading day are UTC)."""

import csv
import io
import json
import time as _time
from datetime import datetime
from typing import Optional

from backend.alerts.messages import inr
from backend.config import IST
from backend.crypto import feed
from backend.crypto import pivots as pv
from backend.crypto import scalp2 as s2
from backend.crypto import scalp2_candles as cdl
from backend.crypto import scalp2_config as cfgm
from backend.crypto import scalp2_costs as cost
from backend.crypto import scalper as sc
from backend.timefmt import ampm

STALE_CANDLES_S = 180
STALE_TICKER_S = 30
PHASE_WORD = {"order": "order resting", "open": "before partial", "partial": "runner", "closed": "closed", "cancelled": "cancelled"}


def _now() -> float:
    return _time.time()


def label(ts: Optional[float]) -> Optional[str]:
    return ampm(datetime.fromtimestamp(float(ts), IST)) if ts is not None else None


def day_label(ts: Optional[float]) -> Optional[str]:
    if ts is None:
        return None
    d = datetime.fromtimestamp(float(ts), IST)
    return f"{d:%a} {d.day} {d:%b}"


def rfmt(v: Optional[float]) -> Optional[str]:
    return None if v is None else f"{float(v):+.2f}R".replace("-", "−")


def inr_fmt(v: Optional[float]) -> Optional[str]:
    return None if v is None else inr(round(float(v)), 0, sign=True)


def next_funding(now: float) -> int:
    return (int(now) // cost.FUNDING_EVERY_S + 1) * cost.FUNDING_EVERY_S


def live_numbers(t: dict, ltp: Optional[float], now: float) -> dict:
    """For an open position: R now (before costs, at the last price), the costs so far (entry fee + GST, funding) and the
    estimated exit cost (taker + GST + slippage on what is open), the next funding time."""
    st = t.get("state_json") or {}
    p = st.get("cfg") or cfgm.DEFAULTS
    out = {"ltp": ltp, "r_now": None, "pts_now": None, "unrealised_usd": None, "unrealised_inr": None, "costs_so_far_usd": None,
           "costs_so_far_r": None, "exit_cost_est_usd": None, "r_now_after_costs": None, "next_funding_at": None, "next_funding_label": None,
           "funding_est_usd": None, "bars_held": t.get("bars_held"), "pts_to_partial": None, "pts_to_be": None}
    if t.get("state") not in ("open", "partial") or t.get("entry_fill") is None:
        if t.get("state") == "order" and ltp is not None and t.get("entry_limit") is not None:
            out["pts_to_fill"] = round((ltp - t["entry_limit"]) * s2.SGN[t["side"]], 2)
        return out
    s = s2.SGN[t["side"]]
    cv = float(t["contract_value"])
    lvl = float(st.get("entry_level") or t["entry_fill"])
    q_open = int(st.get("qty_open") or 0) * cv
    q_all = int(t["qty"]) * cv
    r_usd = float(t["r_pts"]) * q_all
    done = sum((x["level"] - lvl) * s * x["qty"] * cv for x in st.get("exits") or [])
    nf = next_funding(now)
    out.update({"next_funding_at": nf, "next_funding_label": label(nf)})
    if ltp is not None:
        pts = (ltp - lvl) * s
        un = pts * q_open + done
        f_in, g_in = cost.fee(float(t["entry_fill"]) * q_all, st.get("entry_maker", True), p)
        so_far = f_in + g_in + float(st.get("funding_usd") or 0) + (float(t["entry_fill"]) - lvl) * s * q_all
        for x in st.get("exits") or []:
            f, g = cost.fee(x["fill"] * x["qty"] * cv, x["maker"], p)
            so_far += f + g + (x["level"] - x["fill"]) * s * x["qty"] * cv
        f_out, g_out = cost.fee(ltp * q_open, False, p)
        ex = f_out + g_out + ltp * q_open * p["slippage_pct"] / 100.0
        rate = cost.funding_rate(t["symbol"], now)
        out.update({"pts_now": round(pts, 2), "r_now": round(un / r_usd, 3) if r_usd else None, "unrealised_usd": round(un, 2),
                    "unrealised_inr": round(un * p["usd_inr"], 0), "costs_so_far_usd": round(so_far, 2),
                    "costs_so_far_r": round(so_far / r_usd, 3) if r_usd else None, "exit_cost_est_usd": round(ex, 2),
                    "r_now_after_costs": round((un - so_far) / r_usd, 3) if r_usd else None,
                    "funding_est_usd": round(s * ltp * q_open * rate / 100.0, 2) if rate is not None else None,
                    "pts_to_partial": round((float(t["partial_target"]) - ltp) * s, 2) if t["state"] == "open" and t.get("partial_target") else None,
                    "pts_to_be": round(lvl + s * p["breakeven_trigger_r"] * float(t["r_pts"]) - ltp, 2) * s if not t.get("be_at") else None})
    return out


def trade_view(t: dict, ltp: Optional[float] = None, now: Optional[float] = None) -> dict:
    """The row + 12-hour IST labels, tone, R / ₹ formatted, the exit reason word, the trigger word."""
    d = {k: v for k, v in t.items() if k != "state_json"}
    st = t.get("state_json") or {}
    p = st.get("cfg") or {}
    side = d["side"]
    d.update({
        "side_word": side.upper(),
        "trigger_word": s2.TRIGGER_WORD.get((d.get("trigger"), side), d.get("trigger")),
        "signal_label": label((d.get("signal_t") or 0) + cfgm.TF_SECONDS.get(d.get("timeframe"), 0)) if d.get("signal_t") else None,
        "order_label": label(d.get("order_at")), "entry_label": label(d.get("entry_at")), "be_label": label(d.get("be_at")),
        "partial_label": label(d.get("partial_at")), "exit_label": label(d.get("exit_at")),
        "day_label": day_label(d.get("entry_at") or d.get("order_at")),
        "exit_reason_word": s2.EXIT_WORD.get(d.get("exit_reason"), d.get("exit_reason")),
        "phase_word": PHASE_WORD.get(d.get("state"), d.get("state")),
        "r_before_fmt": rfmt(d.get("r_before")), "r_after_fmt": rfmt(d.get("r_after")),
        "cost_r_fmt": None if d.get("cost_r") is None else f"−{float(d['cost_r']):.2f}R" if d["cost_r"] >= 0 else f"+{-float(d['cost_r']):.2f}R",
        "net_inr_fmt": inr_fmt(d.get("net_inr")), "net_usd_fmt": None if d.get("net_usd") is None else f"{float(d['net_usd']):+,.2f}".replace("-", "−"),
        "r_pct_fmt": None if d.get("r_pct") is None else f"{float(d['r_pct']):.2f} %",
        "entry_fill_fmt": sc.px(round(float(d["entry_fill"]), 2)) if d.get("entry_fill") is not None else None,
        "entry_limit_fmt": sc.px(d.get("entry_limit")) if d.get("entry_limit") is not None else None,
        "entry_maker": st.get("entry_maker"), "qty_open": st.get("qty_open"), "sl_kind": st.get("sl_kind"),
        "expires_at": st.get("expires_at"), "expires_label": label(st.get("expires_at")),
        "exits": [{**x, "at_label": label(x.get("at")), "reason_word": s2.EXIT_WORD.get(x.get("reason"), x.get("reason"))} for x in st.get("exits") or []],
        "events": [{"t": e.get("t"), "at_label": label(e.get("t")), "text": e.get("text"), "kind": e.get("kind")} for e in d.get("events_json") or []],
        "max_hold_bars": p.get("max_hold_bars"), "target_r": p.get("target_r"), "breakeven_trigger_r": p.get("breakeven_trigger_r"),
        "be_trigger_px": (round(float(st["entry_level"]) + s2.SGN[side] * p["breakeven_trigger_r"] * float(d["r_pts"]), 2)
                          if st.get("entry_level") is not None and p else None),
        "open": d.get("state") in s2.OPEN_STATES, "mode_word": "PAPER",
    })
    d.pop("events_json", None)
    if d["open"]:
        d["tone"] = "open"
    elif d.get("state") == "cancelled":
        d["tone"] = "dim"
    else:
        ra = float(d.get("r_after") or 0)
        d["tone"] = "win" if ra > 0 else ("loss" if ra < 0 else "flat")
    if d["open"]:
        d.update(live_numbers(t, ltp, _now() if now is None else now))
    return d


def skip_view(x: dict) -> dict:
    g = x.get("gate_json") or {}
    reason = x["reason"]
    if reason == "min_r_pct":
        text = f"1R {float(x.get('r_pct') or 0):.2f} % < min {float(x.get('min_r_pct') or 0):.2f} % · cost {float(x.get('cost_r') or 0):.2f}R"
    elif reason == "max_cost_r":
        text = f"costs {float(x.get('cost_r') or 0):.2f}R > max"
    elif reason == "data_gap":
        text = f"data gap · {g.get('n_1m', 0)} of {g.get('need', '?')} 1m candles"
    elif reason.startswith("gate:"):
        text = f"gate {g.get('why') or reason[5:]}"
    else:
        text = f"{reason.replace('_', ' ')}" + (f" · {g['why']}" if g.get("why") else "")
    tf_s = cfgm.TF_SECONDS.get(x.get("timeframe"), 0)
    return {**{k: v for k, v in x.items() if k != "gate_json"}, "gate": g, "text": text, "time_label": label(x["t"] + tf_s),
            "day_label": day_label(x["t"] + tf_s), "side_word": (x.get("side") or "").upper() or None,
            "trigger_word": s2.TRIGGER_WORD.get((x.get("trigger"), x.get("side"))) if x.get("trigger") else None,
            "reason_group": "gate" if reason.startswith("gate:") else reason}


def _ltp(service, symbol: str, account: str) -> tuple[Optional[float], Optional[float]]:
    b = (getattr(service, "books", None) or {}).get(account)
    if b is not None and b.ltp is not None:
        return b.ltp, b.ltp_at
    t = sc.last_tick(symbol)
    return (t["ltp"], float(t["t"])) if t else (None, None)


def health(config, service, account: str, now: float) -> dict:
    sym = config.crypto.symbol
    _, hi, n = feed.bounds(sym, "1m")
    cand_age = int(now - (hi + 60)) if hi is not None else None
    at = getattr(service, "ticker_at", None) if service is not None else None
    if at is None:
        _, at = _ltp(service, sym, account)
    tick_age = int(now - at) if at is not None else None
    on = cfgm.enabled(account)
    busy = s2.DbStore(account).open_trade() is not None
    if not on and not busy:
        state = "off"
    elif cand_age is None or cand_age > STALE_CANDLES_S:
        state = "no data"
    elif service is not None and getattr(service, "running", False):
        state = "running" if getattr(service, "backfilled", False) else "warming"
    else:
        state = "idle"
    b = (getattr(service, "books", None) or {}).get(account)
    return {"candles_age_s": cand_age, "ticker_age_s": tick_age, "clock_offset_s": round(float(getattr(service, "clock_offset", 0.0) or 0.0), 2),
            "state": state, "candles_1m": n, "last_error": getattr(service, "last_error", None), "why": getattr(b, "last_why", None)}


def account_view(config, service, a: str, now: float) -> dict:
    row = cfgm.account_row(a)
    p = cfgm.effective(a)
    store = s2.DbStore(a)
    ltp, _ = _ltp(service, config.crypto.symbol, a)
    day0 = s2.utc_day0(now)
    closed_all = s2.trades("account = ? AND state = 'closed'", (a,), order="id")
    eq = p["equity_inr"] + sum(float(x.get("net_inr") or 0) for x in closed_all)
    today_closed = store.day_closed(day0)
    loss_r = round(sum(float(x.get("r_after") or 0) for x in today_closed), 4)
    book = (getattr(service, "books", None) or {}).get(a) or s2.Book(a, store, config.crypto.symbol)
    live = store.open_trade()
    rows = s2.trades("account = ? AND state != 'cancelled'", (a,), limit=50)
    sk = s2.skips("account = ? AND reason != 'gate:trigger'", (a,), limit=50)
    ec = cost.expected_cost_pct(p)
    return {"id": a, "name": f"{p['timeframe']} account", "stored_name": row.get("name"), "enabled": bool(row.get("enabled")), "mode": "paper",
            "timeframe": p["timeframe"], "effective": p, "overrides": row.get("overrides") or {}, "config_hash": cfgm.config_hash(p),
            "expected_cost_pct": ec, "be_offset_pct": round(cost.be_offset_pct(p), 6),
            "equity_inr": round(eq, 2), "equity_fmt": inr(eq),
            "today": {"trades": len(store.day_trades(day0)), "max_trades": p["max_trades_per_day"], "loss_r": loss_r,
                      "loss_limit_r": p["daily_loss_limit_r"], "cooldown_bars_left": book.cooldown_bars_left(p, now),
                      "realised_inr": round(sum(float(x.get("net_inr") or 0) for x in today_closed), 2),
                      "skips": len(s2.skips("account = ? AND t >= ?", (a, day0 - cfgm.TF_SECONDS[p["timeframe"]])))},
            "live": trade_view(live, ltp, now) if live else None,
            "trades": [trade_view(t, ltp if t["state"] in s2.OPEN_STATES else None, now) for t in rows],
            "skips": [skip_view(x) for x in sk],
            "health": health(config, service, a, now)}


def payload(config, service=None, now: Optional[float] = None) -> dict:
    """GET /api/crypto/scalp2."""
    now = _now() if now is None else float(now)
    prod = cost.cached_product(config.crypto.symbol)
    pa = cfgm.effective("A")
    ltp, ltp_at = _ltp(service, config.crypto.symbol, "A")
    return {"accounts": [account_view(config, service, a, now) for a in cfgm.ACCOUNTS], "usd_inr": pa["usd_inr"],
            "contract_value": prod["contract_value"], "tick_size": prod["tick_size"], "product_source": prod.get("source"),
            "symbol": config.crypto.symbol, "mode": "paper", "ltp": ltp, "ltp_label": label(ltp_at), "now": now, "now_label": label(now),
            "timeframes": list(cfgm.TIMEFRAMES), "tf_table": cfgm.TF_TABLE, "choices": {k: list(v) for k, v in cfgm.CHOICES.items()},
            "defaults": {a: cfgm.merged({}, a) for a in cfgm.ACCOUNTS}}


def candles(config, account: str = "A", n: int = 200, tid: Optional[int] = None, now: Optional[float] = None) -> dict:
    """GET /api/crypto/scalp2/candles: the account's timeframe candles (time = unix + the IST offset), EMA9 / EMA21 / the
    VWAP (its anchor), the marks of the live (or `id`) trade and the day's other trades."""
    now = _now() if now is None else float(now)
    p = cfgm.effective(account)
    tf, s = p["timeframe"], cfgm.TF_SECONDS[p["timeframe"]]
    n = max(10, min(int(n), 1000))
    allc = cdl.load_tf(config.crypto.symbol, tf, p["vwap_anchor"], int(now) + s, n=n)
    off = pv.IST_OFFSET
    keep = list(range(max(0, len(allc) - n), len(allc)))
    closes = [b["c"] for b in allc]
    e9, e21 = sc.ema_series(closes, 9), sc.ema_series(closes, 21)
    vw = cdl.vwap_line(allc, p["vwap_anchor"])
    line = lambda xs: [{"time": allc[i]["t"] + off, "value": round(xs[i], 2)} for i in keep if xs[i] is not None]   # noqa: E731
    t = s2.load_trade(tid) if tid else s2.DbStore(account).open_trade()
    if t is None and not tid:
        last = s2.trades("account = ? AND state != 'cancelled'", (account,), limit=1)
        t = last[0] if last else None
    t0 = allc[keep[0]]["t"] if keep else now
    others = s2.trades("account = ? AND state = 'closed' AND entry_at >= ?", (account, t0), order="id")
    return {"account": account, "symbol": config.crypto.symbol, "tf": tf, "offset": off, "vwap_anchor": p["vwap_anchor"],
            "candles": [{"time": allc[i]["t"] + off, "open": allc[i]["o"], "high": allc[i]["h"], "low": allc[i]["l"], "close": allc[i]["c"],
                         "volume": allc[i].get("v"), "gap": bool(allc[i].get("gap")), "closed": allc[i]["t"] + s <= now} for i in keep],
            "ema9": line(e9), "ema21": line(e21), "vwap": line(vw),
            "trade_id": t["id"] if t else None, "marks": marks(t, now, off) if t else [],
            "past": [{"id": x["id"], "side": x["side"], "entry_time": int(x["entry_at"]) + off, "entry": x["entry_fill"],
                      "exit_time": int(x["exit_at"]) + off, "exit": x["exit_fill"], "r_after": x["r_after"], "exit_reason": x["exit_reason"]}
                     for x in others if t is None or x["id"] != t["id"]]}


def marks(t: dict, now: float, off: int = pv.IST_OFFSET) -> list[dict]:
    """[{kind order | entry | exit | sl | be | partial | trail …}] in chart time: points {time, price, text}, segments
    {from, to, price}, the trail {points}."""
    out = []
    side = t["side"]
    st = t.get("state_json") or {}
    end = int(t.get("exit_at") or now)
    t_ord = int(t.get("order_at") or now)
    if t.get("entry_limit") is not None:
        out.append({"kind": "order", "from": t_ord + off, "to": int(t.get("entry_at") or st.get("expires_at") or end) + off, "price": t["entry_limit"],
                    "text": f"{side.upper()} limit {sc.px(t['entry_limit'])}"})
    if t.get("entry_at") is None:
        return out
    t0 = int(t["entry_at"])
    out.append({"kind": "entry", "time": t0 + off, "price": t["entry_fill"], "side": side, "text": f"{side.upper()} #{t['id']}"})
    be = t.get("be_at")
    out.append({"kind": "sl", "from": t0 + off, "to": int(be or end) + off, "price": t["sl_initial"]})
    if be:
        bel = next((e.get("level") for e in t.get("events_json") or [] if e.get("kind") == "be"), None)
        if bel is not None:
            out.append({"kind": "be", "from": int(be) + off, "to": end + off, "price": bel})
    if t.get("partial_target") is not None:
        out.append({"kind": "partial", "from": t0 + off, "to": int(t.get("partial_at") or end) + off, "price": t["partial_target"]})
    for x in st.get("exits") or []:
        out.append({"kind": "exit", "time": int(x["at"]) + off, "price": x["fill"], "level": x["level"], "reason": x["reason"],
                    "text": f"{s2.EXIT_WORD.get(x['reason'], x['reason'])} {sc.px(round(x['fill'], 2))}"})
    pts = [{"time": int(e["t"]) + off, "value": e["level"]} for e in t.get("events_json") or [] if e.get("kind") == "trail" and e.get("level") is not None]
    if pts:
        pts = list({x["time"]: x for x in pts}.values())
        if end + off > pts[-1]["time"]:
            pts.append({"time": end + off, "value": pts[-1]["value"]})
        out.append({"kind": "trail", "points": pts})
    return out


# --- the CSV -------------------------------------------------------------------------------------------------------------------------

def _t(ts) -> str:
    try:
        return datetime.fromtimestamp(float(ts), IST).strftime("%Y-%m-%d %H:%M:%S") if ts not in (None, "") else ""
    except (TypeError, ValueError, OSError):
        return ""


TIME_COLS = ("order_at", "entry_at", "be_at", "partial_at", "exit_at")
CSV_COLS = ("id",) + tuple(c for c in s2.TRADE_COLS if c not in ("gate_json", "events_json", "state_json")) + (
    "signal_candle_ist", "trigger_word", "exits", "gate", "timeline")


def csv_text(account: Optional[str] = None, days: int = 7, now: Optional[float] = None) -> tuple[str, str]:
    """Every trade field, one row per trade (orders cancelled included), oldest first; times as IST text."""
    now = _now() if now is None else float(now)
    d = max(1, int(days))
    q, a = "order_at >= ?", [now - d * 86400]
    if account:
        q += " AND account = ?"
        a.append(account)
    rows = s2.trades(q, tuple(a), order="id")
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=list(CSV_COLS), extrasaction="ignore")
    w.writeheader()
    for r in rows:
        out = {k: r.get(k) for k in CSV_COLS if k in r}
        for k in TIME_COLS:
            out[k] = _t(r.get(k))
        out["signal_candle_ist"] = _t(r.get("signal_t"))
        out["trigger_word"] = s2.TRIGGER_WORD.get((r.get("trigger"), r.get("side")))
        out["exits"] = json.dumps((r.get("state_json") or {}).get("exits") or [])
        out["gate"] = json.dumps(r.get("gate_json") or {})
        out["timeline"] = " | ".join(f"{_t(e.get('t'))[11:]} {e.get('text', '')}" for e in r.get("events_json") or [])
        w.writerow(out)
    name = f"btc_scalp2_{account or 'all'}_{d}d_{datetime.now(IST):%Y%m%d}.csv"
    return buf.getvalue(), name
