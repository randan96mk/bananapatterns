"""🧩 NIFTY range breakout → Kite (Real). Self-contained: the strategy (rangebrk.py) decides, this module sends and
follows the orders. Only the app's own orders are read (the order book once per pass, our order ids only); positions and
holdings are never read. Every order carries tag "bprange" and is kept in nrange_orders (never deleted).

  switch     Real on needs confirm "REAL" and a Kite login (rangebrk.set_switch). With Real on, new entries are real;
             with it off again an open real position keeps its Kite stop and is still managed here.
  guards     a new real entry needs: the Kite login, market hours (9:15 AM-3:30 PM), kill off, enabled, the day on, not
             skipped, the day loss cap (realised real net today ≤ −day_loss_cap → none), lots ≥ 1 (rangebrk._gate).
  entry      MARKET BUY of the picked option, lots = min(lots, kite_lots_max), product kite_product (MIS), the Tips
             market protection. Refused → no trade, a red log line and Telegram with Kite's words.
  fill       entry_px = Kite's average price; premium stop = fill − prem_stop_pts → an SL SELL for the whole quantity
             (trigger, limit tips.sl_price). SL refused → sl_mode "app_watch": the app's own premium-stop check exits.
  exits      NIFTY stop / target, time exit, kill, Exit now (and the app-watched premium stop): cancel the SL, then a
             MARKET SELL of the quantity. Its fill → exit_px = Kite's average, net after charges. Exit refused → the SL
             goes back (same trigger), Telegram "exit by hand", a red card line (Exit now tries again). The Kite SL
             filling on its own → closed as "prem_stop" at the SL's average.
  logged out no new entries; an open stop stays on Kite."""

from datetime import datetime, time
from typing import Optional

from backend.database.models import get_db
from backend.logging_config.logger import setup_logger
from backend.options import rangebrk as rb
from backend.tips.kite_orders import kite_status, sl_price
from backend.timefmt import ampm

logger = setup_logger("options")

TAG = "bprange"
EXCHANGE = "NFO"
LIVE = ("placed", "open")
OPEN_T, CLOSE_T = time(9, 15), time(15, 30)
COLS = ("day", "trade_id", "leg", "side", "qty", "order_type", "price", "trigger", "order_id", "status", "avg_price", "filled_qty",
        "note", "tradingsymbol", "placed_at", "updated_at")


def _tick(px: float) -> float:
    return round(round(float(px) / 0.05) * 0.05, 2)


def t12s(iso: Optional[str]) -> str:
    """'2026-11-17T10:39:04' -> '10:39:04 AM'."""
    if not iso:
        return ""
    dt = datetime.fromisoformat(iso)
    a = ampm(dt)
    return f"{a[:-3]}:{dt.second:02d} {a[-2:]}"


def has_token(client) -> bool:
    return client is not None and bool(getattr(client, "has_token", False))


# --- the order rows ------------------------------------------------------------------------------------------------------------

def _insert(row: dict) -> int:
    with get_db() as conn:
        cur = conn.execute(f"INSERT INTO nrange_orders ({', '.join(COLS)}) VALUES ({', '.join('?' for _ in COLS)})",
                           tuple(row.get(k) for k in COLS))
        return cur.lastrowid


def _update(rid: int, **kw) -> None:
    keys = [k for k in kw if k in COLS]
    if not keys:
        return
    with get_db() as conn:
        conn.execute(f"UPDATE nrange_orders SET {', '.join(f'{k} = ?' for k in keys)} WHERE id = ?", (*[kw[k] for k in keys], rid))


def rows(where: str = "1", args: tuple = ()) -> list[dict]:
    with get_db() as conn:
        conn.row_factory = None
        cur = conn.execute(f"SELECT id, {', '.join(COLS)} FROM nrange_orders WHERE {where} ORDER BY id", args)
        return [dict(zip(("id",) + COLS, r)) for r in cur.fetchall()]


def row(rid: Optional[int]) -> Optional[dict]:
    rs = rows("id = ?", (rid,)) if rid else []
    return rs[0] if rs else None


def live_rows() -> list[dict]:
    return rows("status IN ('placed', 'open') AND order_id IS NOT NULL")


def rows_for_trade(tid: int) -> list[dict]:
    return rows("trade_id = ?", (tid,))


def trade(tid: int) -> Optional[dict]:
    ts = rb.trades("id = ?", (tid,))
    return ts[0] if ts else None


# --- the guards ---------------------------------------------------------------------------------------------------------------------

def market_open(now: datetime) -> bool:
    return rb._trading(now.date()) and OPEN_T <= now.time() < CLOSE_T


def realised_today(day: str) -> float:
    return round(sum(float(t.get("net") or 0) for t in rb.trades("day = ? AND mode = 'real' AND state = 'closed'", (day,))), 2)


def lots_for(config) -> int:
    return max(0, min(int(config.options.lots), int(config.options.kite_lots_max)))


def gate(config, client, now: datetime) -> Optional[str]:
    """The Real-only guards of a new entry (None: fine). Kill / enabled / day on / skip are rangebrk._gate's."""
    c = config.options
    if not has_token(client):
        return "Kite logged out (Real) · no new entries"
    if not market_open(now):
        return "market closed (Real)"
    cap = float(c.day_loss_cap or 0)
    used = realised_today(now.date().isoformat())
    if cap > 0 and used <= -cap:
        return f"day loss cap reached · real net today −₹{abs(used):,.0f} of ₹{cap:,.0f}"
    if lots_for(config) < 1:
        return "lots on Kite under 1"
    return None


# --- saying it: the day log (red for a problem) and a Telegram line ------------------------------------------------------------

def _say(d: dict, now: datetime, text: str, bad: bool = False) -> None:
    rb._log(d, now, ("🔴 " if bad else "") + "Kite: " + text)
    rb._alert(d, f"kite|{now.isoformat(timespec='seconds')}|{text[:60]}", "kite", {"text": text, "bad": bad, "day": d["day"]})


def _sym(t: dict) -> str:
    return f"{rb.num(t['strike'])} {t['side']}"


# --- placing ---------------------------------------------------------------------------------------------------------------------

def _place(config, client, day: str, trade_id: Optional[int], leg: str, side: str, qty: int, order_type: str, now: datetime,
           tradingsymbol: str, price: Optional[float] = None, trigger: Optional[float] = None) -> dict:
    """One order to Kite (tag bprange) and its row; a refusal is stored as status "failed" with Kite's words."""
    at = now.isoformat(timespec="seconds")
    r = {"day": day, "trade_id": trade_id, "leg": leg, "side": side, "qty": int(qty), "order_type": order_type, "price": price,
         "trigger": trigger, "order_id": None, "status": "placed", "avg_price": None, "filled_qty": 0, "note": None,
         "tradingsymbol": tradingsymbol, "placed_at": at, "updated_at": at}
    try:
        oid = client.place_order(exchange=EXCHANGE, tradingsymbol=tradingsymbol, transaction_type=side, quantity=int(qty),
                                 product=config.options.kite_product, order_type=order_type, price=price, trigger_price=trigger,
                                 tag=TAG, market_protection=float(config.tips.kite_market_protection) if order_type == "MARKET" else None)
        r["order_id"] = str(oid)
    except Exception as exc:
        r.update(status="failed", note=str(exc)[:200])
    r["id"] = _insert(r)
    return r


def enter(config, client, d: dict, t: dict, now: datetime) -> Optional[str]:
    """A real entry: the MARKET BUY goes out; the trade is booked at its fill (sync)."""
    lots = lots_for(config)
    t.update(mode="real", lots=lots, qty=lots * int(t["lot_size"]))
    r = _place(config, client, d["day"], None, "entry", "BUY", t["qty"], "MARKET", now, t["tradingsymbol"])
    if r["status"] == "failed":
        _say(d, now, f"entry refused · BUY {t['qty']} {_sym(t)} MARKET · {r['note']} · no trade", bad=True)
        return None
    d["pending_entry"] = {"row": r["id"], "trade": t, "t": ampm(now)}
    _say(d, now, f"entry {t['n']} · BUY {t['qty']} {_sym(t)} MARKET sent · order {r['order_id']}")
    sync(config, client, now, d)
    return f"entry:{t['side']}"


def _place_sl(config, client, t: dict, now: datetime, d: dict, trigger: Optional[float] = None) -> None:
    trig = _tick(trigger if trigger is not None else t["prem_stop"])
    if trig <= 0.05:
        t.update(sl_mode="app_watch", sl_row=None, kite_note="No stop on Kite · app watching (the stop is under 0.05)")
        _say(d, now, f"no stop placed for {_sym(t)}: the premium stop {trig:.2f} is too low · the app watches it", bad=True)
        return
    lim = sl_price(config, "SELL", trig)
    r = _place(config, client, t["day"], t["id"], "stop", "SELL", t["qty"], "SL", now, t["tradingsymbol"], price=lim, trigger=trig)
    if r["status"] == "failed":
        t.update(sl_mode="app_watch", sl_row=None, kite_note=f"No stop on Kite · app watching ({r['note'][:80]})")
        _say(d, now, f"stop refused · SL SELL {t['qty']} {_sym(t)} trigger {trig:.2f} · {r['note']} · the app watches the premium stop", bad=True)
        return
    t.update(sl_mode="kite", sl_row=r["id"], sl_trigger=trig, sl_limit=lim, kite_note=None)
    _say(d, now, f"stop on Kite · SL SELL {t['qty']} {_sym(t)} trigger {trig:.2f} limit {lim:.2f} · order {r['order_id']}")


# --- the order book ------------------------------------------------------------------------------------------------------------------

def sync(config, client, now: datetime, d: Optional[dict] = None) -> int:
    """Read the order book ONCE (our ids only) and take the consequences: the entry fill (trade + its SL), the exit
    fill, the SL filled on Kite, a refusal. The number of orders that changed."""
    live = live_rows()
    if not live or not has_token(client):
        return 0
    try:
        book = {str(o.get("order_id")): o for o in (client.orders() or [])}
    except Exception as exc:
        logger.info("Options Kite order book failed: %s", exc)
        return 0
    n = 0
    for r in live:
        o = book.get(str(r["order_id"]))
        if not o:
            continue
        st = kite_status(o.get("status"))
        if st == "open":
            if r["status"] != "open":
                _update(r["id"], status="open", updated_at=now.isoformat(timespec="seconds"))
            continue
        avg = rb._f(o.get("average_price"))
        fq = int(o.get("filled_quantity") or 0)
        note = o.get("status_message") or r.get("note")
        _update(r["id"], status=st, avg_price=avg, filled_qty=fq, note=note, updated_at=now.isoformat(timespec="seconds"))
        r.update(status=st, avg_price=avg, filled_qty=fq, note=note)
        n += 1
        own = d is None or d["day"] != r["day"]
        dd = rb.ensure_day(r["day"], now) if own else d
        try:
            {"entry": _on_entry, "stop": _on_stop, "exit": _on_exit}.get(r["leg"], lambda *a: None)(config, client, r, now, dd)
        except Exception:
            logger.exception("Options Kite: handling order %s failed", r["order_id"])
        if own:
            rb._save_day(dd)
    return n


def _on_entry(config, client, r: dict, now: datetime, d: dict) -> None:
    p = d.get("pending_entry") or {}
    if p.get("row") != r["id"]:
        rb._log(d, now, f"Kite: entry order {r['order_id']} {r['status']} (no pending entry)")
        return
    d["pending_entry"] = None
    t = p["trade"]
    if r["status"] != "complete" or not r.get("avg_price"):
        _say(d, now, f"entry {r['status']} · BUY {r['qty']} {_sym(t)} · {r.get('note') or 'no reason given'} · no trade", bad=True)
        return
    fill, qty = float(r["avg_price"]), int(r.get("filled_qty") or r["qty"])
    pts = float(t["prem_stop_pts"])
    t.update(entry_px=round(fill, 2), qty=qty, prem_stop=round(fill - pts, 2), charges_in=rb.charges(fill * qty, False), last_px=fill,
             fill_t=t12s(now.isoformat(timespec="seconds")), entry_order=r["order_id"], sl_mode=None,
             series=[[t.get("signal_e") or now.strftime("%H:%M"), round(fill, 2), t.get("nifty_in")]])
    t["id"] = rb._insert_trade(t)
    _update(r["id"], trade_id=t["id"])
    rb._entered(d, t, now)
    _say(d, now, f"entry filled · {_sym(t)} {qty} @ {fill:.2f} (Kite avg)")
    _place_sl(config, client, t, now, d)
    rb._update_trade(t)


def _on_stop(config, client, r: dict, now: datetime, d: dict) -> None:
    t = trade(r["trade_id"]) if r.get("trade_id") else None
    if not t or t["state"] != "open":
        return
    if r["status"] == "complete" and r.get("avg_price"):
        t["exiting"] = None
        _say(d, now, f"stop filled on Kite · SELL {r['filled_qty'] or r['qty']} {_sym(t)} @ {float(r['avg_price']):.2f}")
        rb._book(config, t, float(r["avg_price"]), now, "prem_stop", d)
        return
    if t.get("sl_row") == r["id"]:                    # cancelled / refused by Kite, not by the app
        t.update(sl_mode="app_watch", sl_row=None, kite_note=f"No stop on Kite · app watching (stop {r['status']})")
        _say(d, now, f"the stop on Kite was {r['status']} ({r.get('note') or 'no reason given'}) · the app watches the premium stop", bad=True)
        rb._update_trade(t)


def _on_exit(config, client, r: dict, now: datetime, d: dict) -> None:
    t = trade(r["trade_id"]) if r.get("trade_id") else None
    if not t or t["state"] != "open":
        return
    if r["status"] == "complete" and r.get("avg_price"):
        why = (t.get("exiting") or {}).get("why") or "exit_now"
        t["exiting"] = None
        _say(d, now, f"exit filled · SELL {r['filled_qty'] or r['qty']} {_sym(t)} @ {float(r['avg_price']):.2f} (Kite avg)")
        rb._book(config, t, float(r["avg_price"]), now, why, d)
        return
    _exit_refused(config, client, t, r.get("note") or r["status"], now, d)
    rb._update_trade(t)


def _exit_refused(config, client, t: dict, why: str, now: datetime, d: dict) -> None:
    """The exit did not go: the stop goes back on Kite (same trigger), Telegram "exit by hand", a red card line."""
    t["exiting"] = None
    t["hand"] = True
    back = ""
    if t.get("sl_mode") == "cancelled" and t.get("sl_trigger"):
        _place_sl(config, client, t, now, d, trigger=t["sl_trigger"])
        back = " · stop re-placed on Kite" if t.get("sl_mode") == "kite" else " · the stop could not be re-placed"
    t["kite_note"] = f"Exit refused ({str(why)[:80]}){back} · exit by hand"
    _say(d, now, f"exit refused · {_sym(t)} · {why}{back} · EXIT BY HAND (Exit now tries again)", bad=True)


# --- the exit -----------------------------------------------------------------------------------------------------------------------

def exit_position(config, client, t: dict, now: datetime, why: str, d: Optional[dict] = None, force: bool = False) -> dict:
    """Close a real position: cancel the SL, then MARKET SELL the quantity; booked at the fill (sync). Returns the trade
    as it stands (still open while the sell waits, or after a refusal)."""
    own = d is None
    d = d if d is not None else rb.ensure_day(t["day"], now)
    try:
        return _exit(config, client, t, now, why, d, force)
    finally:
        if own:
            rb._save_day(d)


def _exit(config, client, t: dict, now: datetime, why: str, d: dict, force: bool) -> dict:
    if t.get("exiting"):
        return t
    if t.get("hand") and not force:
        return t
    if not has_token(client):
        key = f"logout|{t['id']}"
        if key not in (d.get("kite_once") or []):
            d.setdefault("kite_once", []).append(key)
            _say(d, now, f"logged out · cannot exit {_sym(t)} ({rb.WHY.get(why, why)}) · the stop stays on Kite · log in or exit by hand", bad=True)
        return t
    t["hand"] = False
    if t.get("sl_mode") == "kite" and t.get("sl_row"):
        sr = row(t["sl_row"])
        try:
            client.cancel_order(sr["order_id"])
            _update(sr["id"], status="cancelled", note="cancelled by the app before the exit", updated_at=now.isoformat(timespec="seconds"))
            t["sl_mode"] = "cancelled"
        except Exception as exc:
            rb._update_trade(t)
            sync(config, client, now, d)              # the stop may have filled already
            fresh = trade(t["id"])
            if fresh and fresh["state"] == "closed":
                return fresh
            t = fresh or t
            t.update(hand=True, kite_note=f"Could not cancel the stop ({str(exc)[:80]}) · exit by hand")
            _say(d, now, f"could not cancel the stop of {_sym(t)} ({str(exc)[:120]}) · no sell sent · EXIT BY HAND", bad=True)
            rb._update_trade(t)
            return t
    r = _place(config, client, t["day"], t["id"], "exit", "SELL", t["qty"], "MARKET", now, t["tradingsymbol"])
    if r["status"] == "failed":
        _exit_refused(config, client, t, r["note"], now, d)
        rb._update_trade(t)
        return t
    t["exiting"] = {"why": why, "row": r["id"], "t": ampm(now)}
    rb._update_trade(t)
    _say(d, now, f"exit ({rb.WHY.get(why, why)}) · SELL {t['qty']} {_sym(t)} MARKET sent · order {r['order_id']}")
    sync(config, client, now, d)
    return trade(t["id"]) or t


def cancel_pending(config, client, d: dict, now: datetime) -> None:
    """The kill switch: a real entry still waiting on Kite is cancelled."""
    p = d.get("pending_entry") or {}
    r = row(p.get("row"))
    if not r or r["status"] not in LIVE or not has_token(client):
        return
    try:
        client.cancel_order(r["order_id"])
        _update(r["id"], status="cancelled", note="cancelled by the kill switch", updated_at=now.isoformat(timespec="seconds"))
        d["pending_entry"] = None
        _say(d, now, f"kill switch · the waiting entry order {r['order_id']} cancelled")
    except Exception as exc:
        _say(d, now, f"kill switch · could not cancel the entry order {r['order_id']} ({str(exc)[:100]})", bad=True)


# --- the views ---------------------------------------------------------------------------------------------------------------------

def order_line(r: dict) -> dict:
    typ = r["order_type"] + (f" @ {float(r['trigger']):.2f}" if r.get("trigger") else "")
    st = {"complete": "filled" + (f" {float(r['avg_price']):.2f}" if r.get("avg_price") else ""), "failed": "refused", "placed": "sent"}.get(r["status"], r["status"])
    tone = "ok" if r["status"] in ("complete", "open", "placed") else "bad" if r["status"] in ("failed", "rejected") else ""
    return {"text": f"{t12s(r['placed_at'])} {r['side']} {r['qty']} {typ}", "status": st, "tone": tone, "leg": r["leg"], "note": r.get("note")}


def position_kite(t: dict) -> dict:
    """The Kite part of the open-position card: the stop's state and the orders."""
    mode = t.get("sl_mode")
    if mode == "kite":
        sl = f"SL on Kite ✓ · trigger {float(t['sl_trigger']):.2f} · limit {float(t['sl_limit']):.2f}"
    elif mode in ("app_watch", "cancelled"):
        sl = "No stop on Kite · app watching"
    else:
        sl = "stop: waiting for the fill"
    return {"sl": sl, "sl_ok": mode == "kite", "note": t.get("kite_note"), "hand": bool(t.get("hand")),
            "exiting": (t.get("exiting") or {}).get("t"), "orders": [order_line(r) for r in rows_for_trade(t["id"])]}
