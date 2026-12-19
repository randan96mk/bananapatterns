"""🧩 NIFTY range breakout → Kite (Real; backend/options/rangebrk_kite.py) on the dry-run simulator (tips/kite_sim.py)
behind the options fake World: the Real switch's confirm, the MARKET entry (tag bprange, its nrange_orders row), the SL
at fill − 40 on the fill, an SL refusal (the app watches and exits at the stop), the NIFTY target (SL cancelled, MARKET
sell, net from Kite's average), the Kite SL filling (prem_stop), an exit refusal (SL re-placed), the loss cap, a logout,
positions / holdings never read, the chart endpoint."""

import inspect
from types import SimpleNamespace

import pytest

from backend.alerts import messages as msg
from backend.options import rangebrk as rb
from backend.options import rangebrk_kite as kx
from backend.tips.kite_orders import sl_price
from backend.tips.kite_sim import SimClient
from tests.options_world import DAY, LOT, World, at, cfg_for, minutes, path, seed_prev_day

D = DAY.isoformat()


class KWorld(World):
    """The options World with a Kite order book (the dry-run simulator filling from the World's premiums). The
    exchange side: every orders() read first fills what the current premium crosses (a resting SL)."""

    def __init__(self, spot, **kw):
        super().__init__(spot, **kw)
        self.sim = SimClient(ltp_for=self._ltp)
        self.placed = []
        self.refuse = {}                     # {"entry" | "stop" | "exit": "Kite's words"}
        self.reads = {"orders": 0}

    def _ltp(self, sym):
        v = self.by_symbol.get(sym)
        return self.premium(v["strike"], v["type"]) if v else None

    def place_order(self, **kw):
        leg = "entry" if kw["transaction_type"] == "BUY" else "stop" if kw["order_type"] == "SL" else "exit"
        if self.refuse.get(leg):
            raise RuntimeError(self.refuse[leg])
        self.placed.append(kw)
        return self.sim.place_order(**kw)

    def cancel_order(self, order_id):
        return self.sim.cancel_order(order_id)

    def orders(self):
        self.reads["orders"] += 1
        self.sim.mark({})
        return self.sim.orders()

    def positions(self):
        raise AssertionError("positions must never be read")

    def holdings(self):
        raise AssertionError("holdings must never be read")


@pytest.fixture
def prev():
    seed_prev_day()


def real_cfg(**kw):
    c = cfg_for(**kw)
    c.options.real = True
    return c


def run(c, w, start, end):
    for t in minutes(start, end):
        w.now = t
        rb.tick(c, w, at(t))
    return rb.day_row(D)


def trades():
    return rb.trades("day = ?", (D,))


def legs(tid=None):
    return [r for r in kx.rows() if tid is None or r["trade_id"] == tid]


# --- the switch --------------------------------------------------------------------------------------------------------------------

def test_real_switch_needs_confirm_and_a_login(prev):
    c = cfg_for()
    w = KWorld(path({}))
    with pytest.raises(ValueError, match="type REAL"):
        rb.set_switch(c, "real", True, w, at("09:20"))
    with pytest.raises(ValueError, match="type REAL"):
        rb.set_switch(c, "real", True, w, at("09:20"), confirm="real please")
    with pytest.raises(ValueError, match="not logged in"):
        rb.set_switch(c, "real", True, KWorld(path({}), has_token=False), at("09:20"), confirm="REAL")
    assert rb.switches(c)["real"] is False
    assert rb.set_switch(c, "real", True, w, at("09:20"), confirm="REAL")["real"] is True
    assert rb.set_switch(c, "real", False, w, at("09:21"))["real"] is False

    from fastapi import HTTPException

    from backend.api import routes
    orig = routes.S
    routes.S = lambda: SimpleNamespace(config=c, client=w)
    try:
        with pytest.raises(HTTPException) as e:
            routes.options_switch(routes.OptionsSwitch(name="real", on=True))
        assert e.value.status_code == 400
        assert routes.options_switch(routes.OptionsSwitch(name="real", on=True, confirm="REAL"))["switches"]["real"] is True
        with pytest.raises(HTTPException):
            routes.put_config("options", {"real": True})
    finally:
        routes.S = orig


# --- the entry and its stop ----------------------------------------------------------------------------------------------------

def test_entry_market_with_tag_row_and_the_sl_at_fill_minus_40(prev):
    c = real_cfg(lots=3, kite_lots_max=1)
    w = KWorld(path({"09:15": 25000, "09:40": 25100}))
    run(c, w, "09:15", "09:42")
    (t,) = trades()
    buy, sl = w.placed
    assert (buy["transaction_type"], buy["order_type"], buy["tag"], buy["product"], buy["quantity"]) == ("BUY", "MARKET", "bprange", "MIS", LOT)
    assert buy["market_protection"] == c.tips.kite_market_protection and buy["exchange"] == "NFO"
    assert (t["mode"], t["state"], t["lots"], t["qty"]) == ("real", "open", 1, LOT)            # min(lots 3, max on Kite 1)
    entry = [r for r in legs(t["id"]) if r["leg"] == "entry"][0]
    assert entry["status"] == "complete" and t["entry_px"] == round(entry["avg_price"], 2) and entry["order_id"] == t["entry_order"]
    trig = round(round((t["entry_px"] - 40) / 0.05) * 0.05, 2)
    assert t["prem_stop"] == round(t["entry_px"] - 40, 2)
    assert (sl["transaction_type"], sl["order_type"], sl["trigger_price"], sl["price"], sl["quantity"], sl["tag"]) == \
        ("SELL", "SL", trig, sl_price(c, "SELL", trig), LOT, "bprange")
    assert t["sl_mode"] == "kite" and t["sl_trigger"] == trig
    p = rb.state(c, at("09:43"), client=w)["position"]
    assert p["mode"] == "real" and p["kite"]["sl_ok"] is True and "SL on Kite ✓" in p["prem_stop"] and len(p["kite"]["orders"]) == 2
    d = rb.day_row(D)
    assert d["locked"] and d["entries"] == 1 and d["pending_entry"] is None
    texts = [msg.nrange_alert(a, c) for a in d["alerts"] if a["kind"] in ("kite", "entry")]
    assert all(texts) and any("Kite avg" in x for x in texts)


def test_entry_refused_is_no_trade_with_a_red_line(prev):
    c = real_cfg()
    w = KWorld(path({"09:15": 25000, "09:40": 25100}))
    w.refuse["entry"] = "Insufficient funds"
    d = run(c, w, "09:15", "09:42")
    assert trades() == [] and not d["locked"]
    assert any("🔴" in x["text"] and "Insufficient funds" in x["text"] for x in d["log"])
    a = [a for a in d["alerts"] if a["kind"] == "kite"][-1]
    assert a["data"]["bad"] and "Insufficient funds" in msg.nrange_alert(a, c)
    assert legs()[0]["status"] == "failed"


def test_sl_refused_app_watches_and_exits_at_the_premium_stop(prev):
    c = real_cfg(stop_pts=300.0)
    w = KWorld(path({"09:15": 25000, "09:40": 25100, "10:00": 25000}))
    w.refuse["stop"] = "Trigger price out of range"
    run(c, w, "09:15", "09:45")
    (t,) = trades()
    assert t["sl_mode"] == "app_watch" and "No stop on Kite" in rb.state(c, at("09:46"), client=w)["position"]["kite"]["sl"]
    run(c, w, "09:46", "10:02")
    (t,) = trades()
    ex = [r for r in legs(t["id"]) if r["leg"] == "exit"][0]
    assert (t["state"], t["why"]) == ("closed", "prem_stop") and ex["status"] == "complete" and t["exit_px"] == round(ex["avg_price"], 2)


def test_nifty_target_cancels_the_sl_then_sells_at_market(prev):
    c = real_cfg()
    w = KWorld(path({"09:15": 25000, "09:40": 25100, "10:00": 25175}))
    run(c, w, "09:15", "10:02")
    (t,) = trades()
    rs = {r["leg"]: r for r in legs(t["id"])}
    assert rs["stop"]["status"] == "cancelled" and rs["exit"]["status"] == "complete"
    sell = w.placed[-1]
    assert (sell["transaction_type"], sell["order_type"], sell["tag"], sell["quantity"]) == ("SELL", "MARKET", "bprange", LOT)
    assert (t["state"], t["why"]) == ("closed", "target") and t["exit_px"] == round(rs["exit"]["avg_price"], 2)
    gross = round((t["exit_px"] - t["entry_px"]) * t["qty"], 2)
    assert t["gross"] == gross and t["net"] == round(gross - t["charges"], 2) and t["net"] > 0
    v = rb.trades_view("real", 30, at("10:05"))
    assert v["rows"][0]["mode"] == "real" and v["totals"]["real"]["trades"] == 1 and v["totals"]["paper"]["trades"] == 0
    assert "real" in rb.csv_text("all", 30, at("10:05"))[0]


def test_kite_sl_fill_closes_as_premium_stop(prev):
    c = real_cfg(stop_pts=300.0)
    w = KWorld(path({"09:15": 25000, "09:40": 25100, "10:00": 24990}))
    run(c, w, "09:15", "10:02")
    (t,) = trades()
    rs = {r["leg"]: r for r in legs(t["id"])}
    assert (t["state"], t["why"]) == ("closed", "prem_stop") and "exit" not in rs
    assert rs["stop"]["status"] == "complete" and t["exit_px"] == round(rs["stop"]["avg_price"], 2) == t["sl_trigger"]


def test_exit_refused_puts_the_sl_back_and_exit_now_tries_again(prev):
    c = real_cfg()
    w = KWorld(path({"09:15": 25000, "09:40": 25100, "10:00": 25175}))
    run(c, w, "09:15", "09:59")
    w.refuse["exit"] = "RMS: blocked"
    run(c, w, "10:00", "10:03")
    (t,) = trades()
    stops = [r for r in legs(t["id"]) if r["leg"] == "stop"]
    assert t["state"] == "open" and t["hand"] is True and len(stops) == 2
    assert stops[0]["status"] == "cancelled" and stops[1]["status"] in ("placed", "open") and stops[1]["trigger"] == stops[0]["trigger"]
    assert t["sl_mode"] == "kite" and "exit by hand" in t["kite_note"]
    d = rb.day_row(D)
    assert any("EXIT BY HAND" in a["data"].get("text", "") for a in d["alerts"] if a["kind"] == "kite")
    assert [r["status"] for r in legs(t["id"]) if r["leg"] == "exit"] == ["failed"]       # kept, with Kite's words; no retry by itself
    w.refuse.pop("exit")
    out = rb.exit_now(c, w, at("10:04"))
    assert (out["state"], out["why"]) == ("closed", "exit_now")


# --- the guards ----------------------------------------------------------------------------------------------------------------------

def test_loss_cap_blocks_a_new_real_entry(prev):
    c = real_cfg(day_loss_cap=3000.0)
    rb._insert_trade({"day": D, "n": 1, "mode": "real", "state": "closed", "net": -3200.0, "side": "CE"})
    w = KWorld(path({"09:15": 25000, "09:40": 25100}))
    d = run(c, w, "09:15", "09:43")
    assert len(trades()) == 1 and w.placed == []
    assert any("day loss cap reached" in x["text"] for x in d["log"])
    c.options.day_loss_cap = 0.0                                             # 0 = off
    assert kx.gate(c, w, at("09:44")) is None


def test_logged_out_blocks_a_new_real_entry_and_paper_stays_the_default(prev):
    c = real_cfg()
    d = rb.ensure_day(D, at("09:40"))
    assert rb._gate(c, d, at("09:40"), KWorld(path({}), has_token=False)) == "Kite logged out (Real) · no new entries"
    assert rb._gate(c, d, at("15:35"), KWorld(path({}))) == "market closed (Real)"
    assert cfg_for().options.real is False and cfg_for().options.paper is True


def test_never_reads_positions_or_holdings(prev):
    c = real_cfg()
    w = KWorld(path({"09:15": 25000, "09:40": 25100, "10:00": 25175}))
    run(c, w, "09:15", "10:02")                                              # positions() / holdings() raise if touched
    assert w.reads["orders"] >= 1
    for mod in (kx, rb):
        src = inspect.getsource(mod)
        assert ".positions(" not in src and ".holdings(" not in src


# --- the chart -------------------------------------------------------------------------------------------------------------------------

def test_chart_endpoint_shape(prev):
    c = real_cfg()
    w = KWorld(path({"09:15": 25000, "09:40": 25100, "09:50": 25120}))
    run(c, w, "09:15", "09:55")
    ch = rb.chart_data(c, D, at("09:56"))
    assert set(ch) >= {"day", "day_label", "candles", "range", "trades", "now", "start", "end", "time_exit", "candle_min"}
    assert ch["start"] == "09:15" and ch["end"] == "09:56" and ch["candles"] and ch["range"]["high"] == 25080.0
    (t,) = ch["trades"]
    assert t["sl_on_kite"] is True and t["mode"] == "real" and len(t["series"]) >= 10
    assert all(len(p) == 3 for p in t["series"]) and t["series"][0][1] == t["entry_px"]
    dl = abs(t["delta"])
    assert t["prem_at_target"] == round(t["entry_px"] + 70 * dl, 2) and t["prem_at_stop"] == round(t["entry_px"] - 35 * dl, 2)
    s = rb.state(c, at("09:56"), client=w)
    assert s["chart_rev"].startswith(D) and s["mode"] == "real" and s["kite"]["login"] is True
    from backend.api import routes
    orig = routes.S
    routes.S = lambda: SimpleNamespace(config=c, client=w)
    try:
        assert routes.options_chart(D)["day"] == D
    finally:
        routes.S = orig
