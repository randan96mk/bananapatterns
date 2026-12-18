"""🥇 Gold breakout (backend/crypto/goldbrk.py): the box, long / short signals, the same side keeping the plan, a flip with a
fresh validity, expiry, the entry level with the ATR buffer, R from the fill and its cap, the A / B split (odd sizes, 1),
A's 3R target, break-even at 1R, the trail (only tighter, the current ATR), the shared stop after A, the 4 AM time exit, the
day switches, one trade a day; REAL: the resting stop entry + bracket, the cap edit after the fill, A's take-profit, throttled
stop edits, the stop size after A, cancel before exit, the fallbacks / app_watch; paper never calls Delta. Mocked HTTP only."""

import json

import pytest

from backend.crypto import feed
from backend.crypto import goldbrk as gb
from backend.crypto import pebuy as pb
from backend.crypto import pebuy_delta as dx

DAY = "2026-12-16"                                # a Wednesday (on)
AT = lambda hm, plus=0: pb.at_ist(DAY, hm, plus)  # noqa: E731
T_BOX = AT("06:00")


def bar(t, o, h, lo, c):
    return {"time": int(t), "open": o, "high": h, "low": lo, "close": c, "volume": 1}


def history(n=40):
    return [bar(T_BOX - 1800 * (n - i), 3980, 3983, 3977, 3980) for i in range(n)]       # TR 6 → ATR ≈ 6


class World:
    """Delta's public endpoints for XAUTUSD: 30m candles, the ticker, the product."""

    def __init__(self, c630=(3986, 3995, 3986, 3993), c700=(3993, 3998, 3990, 3997)):
        self.cs = history() + [bar(T_BOX, 3985, 3990, 3980, 3985), bar(T_BOX + 1800, *c630), bar(T_BOX + 3600, *c700)]
        self.q = {"mark": 3990.0, "bid": 3989.9, "ask": 3990.1}
        self.candle_calls = 0

    def __call__(self, url, params):
        if url.endswith("/history/candles"):
            self.candle_calls += 1
            return {"result": [c for c in self.cs if c["time"] <= params["end"]]}
        if url.endswith("/tickers/XAUTUSD"):
            return {"result": {"mark_price": str(self.q["mark"]), "quotes": {"best_bid": str(self.q["bid"]), "best_ask": str(self.q["ask"])}}}
        if url.endswith("/products/XAUTUSD"):
            return {"result": {"id": 131253, "contract_value": "0.001", "tick_size": "0.01"}}
        raise AssertionError(url)

    def px(self, mark, spread=0.1):
        self.q = {"mark": float(mark), "bid": round(mark - spread, 2), "ask": round(mark + spread, 2)}


class Delta:
    """A mocked Delta private REST for the gold orders: the stop entry (± bracket), the reduce-only TP limit, standalone stop
    orders, the bracket attach / edit, cancel, order reads. `fail` names the steps that reject: bracket_entry · entry · attach ·
    stop · tp · edit · cancel."""

    def __init__(self, fail=()):
        self.calls, self.fail, self.orders, self.n = [], set(fail), {}, 100
        self.open_list = []

    @staticmethod
    def ok(res):
        return 200, {"success": True, "result": res}

    @staticmethod
    def err(code):
        return 400, {"success": False, "error": {"code": code}}

    def __call__(self, method, url, headers, data):
        path = url.split("delta.exchange", 1)[1].split("?")[0]
        b = json.loads(data) if data else {}
        self.calls.append((method, path, b))
        if method == "POST" and path == "/v2/orders":
            if b.get("order_type") == "limit_order" and b.get("reduce_only"):
                if "tp" in self.fail:
                    return self.err("tp_rejected")
                kind = "tp"
            elif "stop_order_type" in b and b.get("reduce_only"):
                if "stop" in self.fail:
                    return self.err("stop_rejected")
                kind = "stop"
            elif "stop_order_type" in b:
                if "bracket_stop_loss_price" in b and "bracket_entry" in self.fail:
                    return self.err("bracket_order_not_supported")
                if "entry" in self.fail:
                    return self.err("entry_rejected")
                kind = "entry"
            else:                                            # a market / IOC exit: filled at once
                self.n += 1
                return self.ok({"id": self.n, "size": b["size"], "unfilled_size": 0, "average_fill_price": str(b.get("limit_price") or 4000),
                                "paid_commission": "0.2"})
            self.n += 1
            self.orders[self.n] = {"id": self.n, "state": "open", "size": b["size"], "unfilled_size": b["size"], "kind": kind}
            return self.ok({"id": self.n})
        if method == "POST" and path == "/v2/orders/bracket":
            return self.err("bracket_rejected") if "attach" in self.fail else self.ok({"id": 555})
        if method == "GET" and path == "/v2/orders":
            return self.ok(self.open_list)
        if method == "GET" and path.startswith("/v2/orders/"):
            return self.ok(self.orders.get(int(path.rsplit("/", 1)[1]), {"state": "open"}))
        if method == "PUT":
            return self.err("edit_rejected") if "edit" in self.fail else self.ok({"id": b.get("id")})
        if method == "DELETE":
            return self.err("cancel_failed") if "cancel" in self.fail else self.ok({})
        if method == "GET" and path == "/v2/positions":
            return self.ok({"size": 1})
        raise AssertionError((method, path))

    def by(self, method, path):
        return [b for m, p, b in self.calls if m == method and p == path]

    def fill(self, oid, px, size=None):
        o = self.orders[oid]
        self.orders[oid] = {**o, "state": "closed", "unfilled_size": 0, "size": size or o["size"], "average_fill_price": str(px), "paid_commission": "0.5"}


def engine(world=None, delta=None, sent=None):
    w = world or World()
    e = gb.GoldBreakout(None, client=feed.DeltaClient(get=w, sleep=lambda s: None),
                        private=(lambda: dx.Client("k3y", "s3cret", http=delta, clock=lambda: T_BOX)) if delta is not None else None,
                        notify=(lambda key, text: sent.append(text) or True) if sent is not None else None)
    return e, w


def on(**sw):
    s = {**gb.SWITCHES, "enabled": True, **sw}
    s.pop("paper", None)
    gb._save("switches", s)


@pytest.fixture
def keys(monkeypatch):
    monkeypatch.setenv("DELTA_API_KEY", "k3y")
    monkeypatch.setenv("DELTA_API_SECRET", "s3cret")


def day():
    return gb.day_row(DAY)


def planned(world=None, delta=None, sent=None, **sw):
    """Box at 6:30, the 7:00 close → the plan."""
    e, w = engine(world, delta, sent)
    on(**sw)
    e.step(AT("06:30") + 5)
    e.step(AT("07:00") + 5)
    return e, w


def filled(world=None, delta=None, sent=None, price=3996.0, **sw):
    e, w = planned(world, delta, sent, **sw)
    w.px(price)
    e.step(AT("07:05"))
    return e, w, gb.open_position()


# --- the box · signals · plan ---------------------------------------------------------------------------------------------------

def test_box_after_the_box_candle_closes():
    e, w = engine()
    on()
    e.step(AT("06:15"))
    assert day()["box_hi"] is None
    e.step(AT("06:30") + 5)
    assert (day()["box_hi"], day()["box_lo"]) == (3990, 3980)


def test_long_signal_plan_and_the_entry_level_with_the_atr_buffer():
    sent = []
    e, w = planned(sent=sent)
    p = day()["plan_json"]
    atr = gb.atr_at(gb.feed.parse({"result": w.cs}), 14, AT("07:00"))
    assert p["side"] == "long" and p["trigger"] == 3995 and p["struct_stop"] == 3986 and p["atr"] == pytest.approx(atr, abs=1e-3)
    assert p["entry"] == pytest.approx(round(3995 + 0.1 * atr, 2)) and p["valid_until"] == AT("08:00")
    assert day()["status"] == "plan" and any("LONG plan at 7:00 AM" in s for s in sent)


def test_short_signal_mirrored():
    e, w = planned(World(c630=(3984, 3985, 3972, 3975)))
    p = day()["plan_json"]
    assert p["side"] == "short" and p["trigger"] == 3972 and p["struct_stop"] == 3985 and p["entry"] < 3972


def test_same_side_again_keeps_the_plan():
    e, w = planned()
    before = day()["plan_json"]
    e.step(AT("07:30") + 5)
    d = day()
    assert d["plan_json"]["set_at"] == before["set_at"] and d["plan_json"]["entry"] == before["entry"]
    assert d["signals_json"][-1]["verdict"] == "same side · plan kept"


def test_flip_with_a_fresh_validity():
    e, w = planned(World(c700=(3993, 3994, 3970, 3974)))
    e.step(AT("07:30") + 5)
    d = day()
    p = d["plan_json"]
    assert p["side"] == "short" and p["set_at"] == AT("07:30") and p["valid_until"] == AT("08:30") and p["struct_stop"] == 3994
    assert d["plans_json"][0]["status"] == "flipped" and d["signals_json"][-1]["verdict"].startswith("flip")


def test_unfilled_plan_expires_with_a_no_trade_row():
    e, w = planned()
    e.step(AT("07:30") + 5)
    e.step(AT("08:00") + 1)
    d = day()
    assert d["status"] == "no_trade" and d["reason"] == "plan LONG at 7:00 AM · not filled by 8:00 AM · no trade"
    w.px(4010)
    e.step(AT("08:05"))
    assert gb.open_position() is None
    rows = gb.trades_view("all", 30, now=AT("09:00"))["rows"]
    assert rows[0]["kind"] == "no_trade"


def test_no_close_outside_the_box_is_no_trade():
    e, w = planned(World(c630=(3985, 3989, 3981, 3986), c700=(3986, 3989, 3982, 3984)))
    e.step(AT("07:30") + 5)
    assert day()["status"] == "no_trade" and day()["reason"].startswith("no close outside the box at 7:00 AM / 7:30 AM")


def test_day_switch_monday_off():
    e, w = engine()
    on()
    mon = pb.at_ist("2026-12-14", "06:30") + 5
    e.step(mon)
    d = gb.day_row("2026-12-14")
    assert d["status"] == "off" and d["reason"] == "Monday · day off"


# --- the position ------------------------------------------------------------------------------------------------------------

def test_paper_fill_at_the_ask_r_from_the_fill_and_the_units():
    e, w, p = filled(price=3996.0)
    assert p["mode"] == "paper" and p["side"] == "long" and p["fill_px"] == 3996.1      # the ask
    assert p["r"] == pytest.approx(10.1) and p["stop_px"] == pytest.approx(3986.0) and p["target_px"] == pytest.approx(3996.1 + 30.3)
    us = gb.units("position_id = ?", (p["id"],), order="unit")
    assert [(u["unit"], u["size"]) for u in us] == [("A", 500), ("B", 500)]
    assert us[0]["fees_usd"] == pytest.approx(3996.1 * 500 * 0.001 * 0.0005 * 1.18, abs=1e-4)
    assert day()["status"] == "filled"


def test_r_is_capped():
    e, w, p = filled(World(c630=(3975, 3995, 3970, 3993)), price=3996.0)
    assert p["r"] == 15 and p["r_capped"] == 1 and p["stop_px"] == pytest.approx(3996.1 - 15)


def test_split_odd_and_one():
    assert gb.split(1000) == (500, 500) and gb.split(999) == (499, 500) and gb.split(1) == (0, 1)
    gb.save_rules({"size": 1})
    e, w, p = filled()
    us = gb.units("position_id = ?", (p["id"],))
    assert [u["unit"] for u in us] == ["B"] and p["target_px"] is None


def test_a_takes_profit_at_3r_and_b_stays_on_the_shared_stop():
    e, w, p = filled()
    t = p["target_px"]
    w.px(t + 0.5)
    out = e.step(AT("07:10"))
    assert [(u["unit"], u["exit_reason"]) for u in out["exits"]] == [("A", "target")]
    assert out["exits"][0]["exit_px"] == pytest.approx(t + 0.4)                     # the bid
    p = gb.open_position()
    assert p and p["stop_kind"] == "trail" and p["stop_px"] >= p["fill_px"]
    w.px(p["stop_px"] - 0.2)
    out = e.step(AT("07:20"))
    assert [(u["unit"], u["exit_reason"]) for u in out["exits"]] == [("B", "stop")] and gb.open_position() is None


def test_break_even_at_1r_and_logged():
    sent = []
    e, w, p = filled(sent=sent)
    w.px(p["fill_px"] + p["r"] + 0.1)
    e.step(AT("07:06"))
    q = gb.open_position()
    assert q["stop_px"] == pytest.approx(p["fill_px"]) and q["stop_kind"] == "break-even"
    assert "(break-even)" in q["stop_log"][-1][1] and any("Stop 3,986.0 → 3,996.1 (break-even)" in s for s in sent)


def test_trail_only_tightens_never_looser_than_break_even_and_uses_the_current_atr():
    r = gb.rules()
    p = {"side": "long", "fill_px": 100.0, "r": 10.0, "stop_px": 100.0, "stop_kind": "break-even"}
    assert gb.next_stop(p, 131, 6.0, r) == (pytest.approx(122.0), "trail")              # 131 − 1.5 × 6
    assert gb.next_stop(p, 131, 2.0, r) == (pytest.approx(128.0), "trail")              # the current ATR
    p["stop_px"], p["stop_kind"] = 128.0, "trail"
    assert gb.next_stop(p, 131, 6.0, r) == (128.0, "trail")                             # never looser
    p2 = {"side": "long", "fill_px": 100.0, "r": 10.0, "stop_px": 90.0, "stop_kind": "initial"}
    assert gb.next_stop(p2, 130, 30.0, r) == (100.0, "trail")                           # never under break-even
    s = {"side": "short", "fill_px": 100.0, "r": 10.0, "stop_px": 100.0, "stop_kind": "break-even"}
    assert gb.next_stop(s, 69, 6.0, r) == (pytest.approx(78.0), "trail")


def test_trail_moves_are_throttled():
    e, w, p = filled()
    f, R = p["fill_px"], p["r"]
    w.px(f + 3 * R + 1)
    e.step(AT("07:06"))
    s1 = gb.open_position()["stop_px"]
    w.px(f + 3 * R + 5)
    e.step(AT("07:06") + 4)                                     # better, but within 10 s
    assert gb.open_position()["stop_px"] == s1
    e.step(AT("07:06") + 12)
    assert gb.open_position()["stop_px"] > s1


def test_time_exit_at_4am_next_day():
    e, w, p = filled()
    assert pb.ist(p["time_exit_at"]).strftime("%a %d %b %H:%M") == "Thu 17 Dec 04:00"
    e.step(AT("03:59", 1))
    assert gb.open_position() is not None
    out = e.step(AT("04:00", 1))
    assert {u["exit_reason"] for u in out["exits"]} == {"time"} and gb.open_position() is None


def test_one_trade_a_day():
    e, w, p = filled()
    e.exit_all("exit_now", now=AT("07:10"))
    e.step(AT("07:30") + 5)
    w.px(4100)
    e.step(AT("07:40"))
    assert len(gb.positions()) == 1 and day()["status"] == "filled"


def test_kill_closes_both_units_and_cancels_a_plan():
    e, w, p = filled()
    e.set_switch("kill", True)
    assert gb.open_position() is None and {u["exit_reason"] for u in gb.units()} == {"kill"}


def test_kill_cancels_an_unfilled_plan():
    e, w = planned()
    assert day()["status"] == "plan"
    e.clock = lambda: AT("07:01")
    e.set_switch("kill", True)
    assert day()["status"] == "no_trade" and "kill" in day()["reason"] and day()["plan_json"]["status"] == "cancelled"


def test_state_chart_trades_and_csv():
    e, w, p = filled()
    s = gb.state(e, AT("07:06"))
    assert s["split"]["label"] == "A 500 · B 500" and s["position"]["units"][0]["unit"] == "A"
    assert {x["k"] for x in s["chart"]["lines"]} >= {"entry", "stop", "be", "t"} and s["chart"]["box"]["hi"] == 3990
    rows = {x["key"]: x for x in s["plan"]["rows"]}
    assert rows["box"]["value"] == "3,980.00 – 3,990.00" and rows["status"]["value"].startswith("filled 7:05 AM")
    w.px(p["target_px"] + 1)
    e.step(AT("07:10"))
    tv = gb.trades_view("all", 30, now=AT("08:00"))
    assert [r["unit"] for r in tv["rows"] if r["kind"] == "unit"] == ["A", "B"] and tv["rows"][0]["why"] == "target 3R"
    assert tv["totals"]["all"]["units"] == 1 and tv["totals"]["all"]["open"] == 1
    text, name = gb.csv_text("all", 30, now=AT("08:00"))
    assert text.startswith("kind,id,position_id,day,mode,unit") and name.startswith("gold_breakout_all_30d")


@pytest.mark.parametrize("values,why", [({"box_start": "06:10"}, "30-minute"), ({"sig_first": "06:00"}, "in order"),
                                        ({"time_exit": "07:00"}, "next box"), ({"r_cap": 0}, "R cap"), ({"days": [True]}, "7 switches")])
def test_rules_validation(values, why):
    with pytest.raises(ValueError, match=why):
        gb.save_rules(values)


# --- real -----------------------------------------------------------------------------------------------------------------------

def test_real_resting_stop_entry_with_bracket_and_cancel_on_flip(keys):
    d = Delta()
    e, w = planned(World(c700=(3993, 3994, 3970, 3974)), delta=d, real=True)
    o = d.by("POST", "/v2/orders")[0]
    p = day()["plan_json"]
    assert p["mode"] == "real" and o["stop_order_type"] == "stop_loss_order" and o["side"] == "buy" and o["size"] == 1000
    assert float(o["stop_price"]) == p["entry"] and o["bracket_stop_loss_price"] == "3986" and "reduce_only" not in o
    e.step(AT("07:30") + 5)
    assert d.by("DELETE", "/v2/orders")[0]["id"] == p["order_id"] and day()["plan_json"]["side"] == "short"


def test_real_fill_edits_the_capped_stop_places_a_tp_and_throttles_edits(keys):
    d = Delta()
    d.open_list = [{"id": 900, "stop_order_type": "stop_loss_order"}]
    e, w = planned(World(c630=(3975, 3995, 3970, 3993)), delta=d, real=True)
    p0 = day()["plan_json"]
    assert p0["bracket_sl"] == pytest.approx(p0["entry"] - 15)
    d.fill(p0["order_id"], p0["entry"] + 0.5)
    w.px(p0["entry"] + 0.6)
    e.step(AT("07:05"))
    p = gb.open_position()
    assert p["mode"] == "real" and p["sl_mode"] == "bracket_entry" and p["r"] == 15 and p["stop_px"] == pytest.approx(p0["entry"] + 0.5 - 15)
    put = d.by("PUT", "/v2/orders/bracket")[0]
    assert float(put["bracket_stop_loss_price"]) == pytest.approx(p["stop_px"]) and p["delta_sl"] == pytest.approx(p["stop_px"])
    tp = [b for b in d.by("POST", "/v2/orders") if b.get("reduce_only") and b["order_type"] == "limit_order"][0]
    assert tp["size"] == 500 and tp["side"] == "sell" and float(tp["limit_price"]) == pytest.approx(p["target_px"])
    n = len(d.by("PUT", "/v2/orders/bracket"))
    w.px(p["fill_px"] + 15.5)                                          # +1R → break-even, edited at once
    e.step(AT("07:06"))
    assert len(d.by("PUT", "/v2/orders/bracket")) == n + 1 and "Delta ✓" in gb.open_position()["stop_log"][-1][1]


def test_real_a_tp_fill_shrinks_the_stop_to_b(keys):
    d = Delta()
    d.open_list = [{"id": 900, "stop_order_type": "stop_loss_order"}]
    e, w = planned(delta=d, real=True)
    p0 = day()["plan_json"]
    d.fill(p0["order_id"], p0["entry"])
    w.px(p0["entry"])
    e.step(AT("07:05"))
    p = gb.open_position()
    tp_id = p["tp_order_ids"][0]
    d.fill(tp_id, p["target_px"])
    w.px(p["target_px"] - 2)
    out = e.step(AT("07:20"))
    assert [(u["unit"], u["exit_reason"]) for u in out["exits"]] == [("A", "target_delta")]
    shrink = [b for b in d.by("PUT", "/v2/orders") if b.get("id") == 900]
    assert shrink and shrink[0]["size"] == 500


def test_real_delta_stop_fill_closes_both(keys):
    d = Delta()
    d.open_list = [{"id": 900, "stop_order_type": "stop_loss_order"}]
    e, w = planned(delta=d, real=True)
    p0 = day()["plan_json"]
    d.fill(p0["order_id"], p0["entry"])
    e.step(AT("07:05"))
    d.orders[900] = {"id": 900, "state": "closed", "size": 1000, "unfilled_size": 0, "average_fill_price": "3986", "paid_commission": "1"}
    out = e.step(AT("07:10"))
    assert {u["exit_reason"] for u in out["exits"]} == {"stop_delta"} and gb.open_position() is None


def test_real_cancel_before_exit_now(keys):
    d = Delta(fail=("bracket_entry", "attach"))
    e, w = planned(delta=d, real=True)
    p0 = day()["plan_json"]
    assert p0["bracket"] is False
    d.fill(p0["order_id"], p0["entry"])
    e.step(AT("07:05"))
    p = gb.open_position()
    assert p["sl_mode"] == "standalone" and p["sl_order_ids"] and p["tp_order_ids"]
    n = len(d.calls)
    e.exit_all("exit_now", now=AT("07:10"))
    after = [(m, pth) for m, pth, _ in d.calls[n:]]
    assert after[:2] == [("DELETE", "/v2/orders"), ("DELETE", "/v2/orders")] and after[-1] == ("POST", "/v2/orders")
    assert {u["exit_reason"] for u in gb.units()} == {"exit_now"}


def test_real_all_fallbacks_fail_app_watches_and_closes_at_the_stop(keys):
    sent = []
    d = Delta(fail=("bracket_entry", "attach", "stop"))
    e, w = planned(delta=d, sent=sent, real=True)
    p0 = day()["plan_json"]
    d.fill(p0["order_id"], p0["entry"])
    e.step(AT("07:05"))
    p = gb.open_position()
    assert p["sl_mode"] == "app_watch" and any("app watching" in s for s in sent)
    w.px(p["stop_px"] - 1)
    out = e.step(AT("07:10"))
    assert {u["exit_reason"] for u in out["exits"]} == {"stop"} and d.by("POST", "/v2/orders")[-1]["side"] == "sell"


def test_real_entry_rejected_runs_on_paper(keys):
    sent = []
    d = Delta(fail=("bracket_entry", "entry"))
    e, w = planned(delta=d, sent=sent, real=True)
    assert day()["plan_json"]["mode"] == "paper" and gb.state(e, AT("07:01"))["real_error"]["reason"] == "entry_rejected"


def test_paper_never_calls_delta():
    d = Delta()
    e, w, p = filled(delta=d)
    w.px(p["target_px"] + 1)
    e.step(AT("07:10"))
    e.exit_all("exit_now", now=AT("07:20"))
    assert p["mode"] == "paper" and d.calls == [] and gb.open_position() is None


# --- the routes ---------------------------------------------------------------------------------------------------------------------

@pytest.fixture
def api(monkeypatch, fake_kite, make_client):
    monkeypatch.setenv("BP_NO_SCHEDULER", "1")
    monkeypatch.setenv("BP_NO_CRYPTO", "1")
    monkeypatch.delenv("KITE_ACCESS_TOKEN", raising=False)
    monkeypatch.delenv("DELTA_API_KEY", raising=False)
    monkeypatch.delenv("DELTA_API_SECRET", raising=False)
    monkeypatch.setenv("KITE_API_KEY", "key123")
    monkeypatch.setenv("KITE_API_SECRET", "sec")
    from fastapi.testclient import TestClient

    from backend import main
    client = make_client(fake_kite, history_years=1)
    client.config.access_token = ""
    monkeypatch.setattr(main, "KiteClient", lambda kc, ic: client)
    with TestClient(main.app) as tc:
        yield tc


def test_routes(api):
    s = api.get("/api/crypto/goldbrk/state").json()
    assert s["switches"] == {"enabled": False, "paper": True, "real": False, "telegram": True, "kill": False}
    assert s["rules"]["size"] == 1000 and s["split"]["label"] == "A 500 · B 500" and s["position"] is None
    assert s["rules"]["days"] == [False, True, True, False, True, True, True]
    assert api.put("/api/crypto/goldbrk/rules", json={"values": {"r_cap": -1}}).status_code == 422
    assert api.put("/api/crypto/goldbrk/rules", json={"values": {"size": 999}}).json()["split"]["label"] == "A 499 · B 500"
    assert api.put("/api/crypto/goldbrk/rules", json={"reset": True}).json()["rules"]["size"] == 1000
    assert api.put("/api/crypto/goldbrk/switch", json={"name": "real", "on": True, "confirm": True}).status_code == 422
    assert api.post("/api/crypto/goldbrk/exit", json={"confirm": True}).status_code == 422
    assert api.put("/api/crypto/goldbrk/sl", json={"leg": 9, "price": 100}).status_code == 422
    assert api.post("/api/crypto/goldbrk/kill").json()["switches"]["kill"] is True
    assert api.get("/api/crypto/goldbrk/trades?mode=x").status_code == 422
    assert api.get("/api/crypto/goldbrk/export.csv").text.startswith("kind,id,position_id")
    assert "event: crypto_goldbrk" in api.get("/api/stream?topics=crypto_goldbrk&once=1").text


def test_real_bracket_stop_that_never_fires_is_backed_up_by_the_app(keys):
    """18 Dec: the bracket stop was accepted, then never fired with the price far below it. The app closes its own size."""
    sent = []
    d = Delta()
    d.open_list = [{"id": 900, "stop_order_type": "stop_loss_order", "side": "sell"}]
    e, w = planned(delta=d, sent=sent, real=True)
    p0 = day()["plan_json"]
    d.fill(p0["order_id"], p0["entry"])
    e.step(AT("07:05"))
    p = gb.open_position()
    w.px(p["stop_px"] - 17)
    assert not e.step(AT("07:10"))["exits"] and not e.step(AT("07:10") + 5)["exits"]   # Delta's stop gets 10 s
    n = len(d.calls)
    out = e.step(AT("07:10") + 11)
    assert {u["exit_reason"] for u in out["exits"]} == {"stop"} and gb.open_position() is None
    assert sum(b["size"] for m, pth, b in d.calls[n:] if m == "POST" and b.get("side") == "sell") == 1000   # only the app's size
    assert any("Delta's stop did not fire" in s for s in sent)


def test_real_missing_stop_is_replaced(keys):
    sent = []
    d = Delta()                                                       # bracket accepted, but nothing listed as resting
    e, w = planned(delta=d, sent=sent, real=True)
    p0 = day()["plan_json"]
    d.fill(p0["order_id"], p0["entry"])
    e.step(AT("07:05"))
    e.step(AT("07:06"))
    p = gb.open_position()
    assert p["sl_mode"] == "standalone"
    assert [b for b in d.by("POST", "/v2/orders") if b.get("stop_order_type") == "stop_loss_order" and b["side"] == "sell"]
    assert any("SL was missing on Delta" in s for s in sent)
