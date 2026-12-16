"""🏠 Home · "₿ Delta · REAL · running": every REAL position the four Delta strategies hold open right now, in one list.

  rows      PE buyer (pebuy), Strangle seller (strangle), Gold breakout (goldbrk), Daily seller (dailysell): the OPEN trades
            with mode 'real' only (paper never appears). One row per open leg (the Gold breakout: one per position, its open
            units in the instrument text)
  numbers   each module's own view helpers (pebuy.position_view, strangle / dailysell leg_view, goldbrk.position_view): the
            stored mark (last_mark, written by the running strategy), the P&L after the fees paid so far, the stop the app
            or Delta holds, the target, the time exit. ₹ = the row's own USD→INR (the trade's, else the strategy's setting)
  read-only nothing here calls Delta or places / changes an order; GET /api/crypto/real_open, stream topic `crypto_real_open`."""

import time as _time
from typing import Optional

from backend.crypto import dailysell as dsl
from backend.crypto import goldbrk as gb
from backend.crypto import pebuy as pb
from backend.crypto import pebuy_delta as dx
from backend.crypto import strangle as st
from backend.timefmt import ampm

LABELS = {"pebuy": "PE buyer", "strangle": "Strangle seller", "goldbrk": "Gold breakout", "dailysell": "Daily seller"}
ORDER = ("pebuy", "strangle", "goldbrk", "dailysell")
fmt = pb.fmt


def href(key: str) -> str:
    """The strategy's BTC sub-tab (CryptoPage.jsx: #/strategies/crypto/<key>)."""
    return f"#/strategies/crypto/{key}"


def usd(v: Optional[float]) -> str:
    """An option premium: '$204' from $100 up, else '$10.20'."""
    return "—" if v is None else f"${fmt(v, 0 if abs(float(v)) >= 100 else 2)}"


def px2(v: Optional[float]) -> str:
    """An option price in the instrument line: always '$68.00' / '$121.00'."""
    return "—" if v is None else f"${fmt(v, 2)}"


def money(v: Optional[float]) -> str:
    """'+$12.0' / '−$7.3'."""
    if v is None:
        return "—"
    return f"{'+' if v > 0 else '−' if v < 0 else ''}${abs(float(v)):,.1f}"


def _stop(level: Optional[float], on: bool, text: str) -> dict:
    return {"stop_px": level, "on_delta": on, "stop_text": f"{'SL on Delta' if on else 'App watching'} {text}"}


def _row(key: str, t: dict, now: float, **kw) -> dict:
    te = t.get("time_exit_at")
    return {"key": key, "label": LABELS[key], "href": href(key), "id": t["id"],
            "time_exit_label": ampm(pb.ist(te)) if te else "—", "time_left": pb._in(te - now) if te else "—", **kw}


def _after_fees(g: Optional[float], t: dict) -> Optional[float]:
    """An option leg's open P&L after the fees paid so far (as strangle.night_net)."""
    return None if g is None else round(g - float(t.get("fees_usd") or 0), 2)


def _pebuy(now: float) -> list[dict]:
    r = pb.rules()
    out = []
    for t in pb.open_trades():
        if t.get("mode") != "real":
            continue
        v = pb.position_view(t, now, r)
        on = dx.on_delta(t)
        lvl = (t.get("delta_sl") or t["stop_px"]) if on else max(t["stop_px"], t.get("max_loss_px") or t["stop_px"])
        g = _after_fees(v["pnl_usd"], t)
        k = float(t.get("usd_inr") or pb.usd_inr())
        tgt = (t.get("delta_tp") if on and dx.tp_on_delta(t) and t.get("delta_tp") else None) or t["target_px"]
        out.append(_row("pebuy", t, now, instrument=f"PUT {fmt(t['strike'])} · bought {px2(t['entry_px'])} · now {px2(v['mark'])}",
                        entry_px=t["entry_px"], now_px=v["mark"], pnl_usd=g, pnl_inr=None if g is None else round(g * k, 0),
                        target_text=f"target {usd(tgt)} · +{fmt(v['target_pct'], 0)} %" if v.get("target_pct") is not None else f"target {usd(tgt)}",
                        **_stop(lvl, on, usd(lvl))))
    return out


def _seller(key: str, mod, now: float) -> list[dict]:
    """Strangle / Daily seller legs (the same columns, the same leg_view shape)."""
    out = []
    for t in mod.open_legs():
        if t.get("mode") != "real":
            continue
        v = mod.leg_view(t, now)
        on = dx.on_delta(t)
        lvl = (t.get("delta_sl") or t["stop_px"]) if on else t["stop_px"]
        g = _after_fees(v["pnl_usd"], t)
        k = float(t.get("usd_inr") or mod.usd_inr())
        tgt = (t.get("delta_tp") if on and dx.tp_on_delta(t) and t.get("delta_tp") else None) or t["target_px"]
        tp = v.get("target_pct")
        out.append(_row(key, t, now, instrument=f"{v['label']} · sold {px2(t['entry_px'])} · now {px2(v['mark'])}",
                        entry_px=t["entry_px"], now_px=v["mark"], pnl_usd=g, pnl_inr=None if g is None else round(g * k, 0),
                        target_text=f"target {usd(tgt)}" + (f" · {fmt(tp, 0)} %" if tp is not None else ""), **_stop(lvl, on, usd(lvl))))
    return out


def _gold(now: float) -> list[dict]:
    out = []
    for p in gb.positions("state = 'open' AND mode = 'real'", order="id"):
        v = gb.position_view(p, now)
        on = dx.on_delta(p)
        lvl = (p.get("delta_sl") or p["stop_px"]) if on else p["stop_px"]
        opn = [u for u in v["units"] if u["state"] == "open"]
        a = next((u for u in v["units"] if u["unit"] == "A"), None)
        kind = v["stop_kind"]
        parts = ["trailing" if kind == "trail" else "break-even" if kind == "break-even" else ""]
        if a and a["state"] == "open" and p.get("target_px"):
            parts.append(f"A target {fmt(p['target_px'], 2)}")
        elif a and a["state"] == "closed":
            parts.append(f"A closed {money(a['pnl_usd'])}")
        k = float(p.get("usd_inr") or gb.usd_inr())
        units = " + ".join(f"{u['unit']} {u['size']}" for u in opn) or "—"
        out.append(_row("goldbrk", p, now, instrument=f"{p['side'].upper()} XAUT · {units} · {fmt(p['fill_px'], 2)} → {fmt(v['mark'], 2)}",
                        entry_px=p["fill_px"], now_px=v["mark"], pnl_usd=v["pnl_usd"], pnl_inr=round(v["pnl_usd"] * k, 0),
                        target_text=" · ".join(x for x in parts if x) or "stop only", **_stop(lvl, on, fmt(lvl, 2))))
    return out


def real_open(now: Optional[float] = None) -> dict:
    """{count, strategies, pnl_usd, pnl_inr, rows}: the REAL open positions of the four Delta strategies (read-only)."""
    now = _time.time() if now is None else float(now)
    rows = _pebuy(now) + _seller("strangle", st, now) + _gold(now) + _seller("dailysell", dsl, now)
    rows.sort(key=lambda x: (ORDER.index(x["key"]), x["id"]))
    known = [x for x in rows if x["pnl_usd"] is not None]
    return {"count": len(rows), "strategies": len({x["key"] for x in rows}),
            "pnl_usd": round(sum(x["pnl_usd"] for x in known), 2), "pnl_inr": round(sum(x["pnl_inr"] or 0 for x in known), 0),
            "priced": len(known), "rows": rows}
