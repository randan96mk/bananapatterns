"""₿ PE buyer (backend/crypto/pebuy*.py): the EMA rules on candle fixtures (last CLOSED candle only), the day switches,
the window, the strike pick by delta, the next expiry at 18:00, every exit, one trade a day, the capital refusal, paper fills
+ fees, the real path with mocked HTTP (signature headers, order body, fill read back), IP-not-whitelisted → paper + a red
line, the rules validation, the trades filter by mode with the totals, the CSV mode column. No network anywhere."""

import json
from pathlib import Path

import pytest

from backend.crypto import feed
from backend.crypto import pebuy as pb
from backend.crypto import pebuy_delta as dx

FX = json.loads((Path(__file__).parent / "fixtures" / "pebuy_candles.json").read_text())
PUTS = json.loads((Path(__file__).parent / "fixtures" / "pebuy_puts.json").read_text())
T0 = FX["now"]                          # Thu 10 Dec 2026 6:00 PM IST
DAY = "2026-12-10"
SYM = "P-BTC-92000-111226"


class World:
    """Delta's public endpoints over the fixtures: the BTCUSD ticker, the 5m / 1h candles, the put tickers, one option's ticker."""

    def __init__(self, fast="5m_down", slow="1h_down", btc=FX["btc"]):
        self.series = {"5m": FX[fast], "1h": FX[slow]}
        self.btc = btc
        self.opt = {"mark_price": "1235", "spot_price": "91240", "greeks": {"delta": "-0.69"}, "quotes": {"best_bid": "1230", "best_ask": "1240"}}
        self.puts = json.loads(json.dumps(PUTS))

    def __call__(self, url, params):
        if url.endswith("/v2/tickers") and params.get("contract_types") == "put_options":
            return self.puts
        if url.endswith("/tickers/BTCUSD"):
            return {"result": {"mark_price": str(self.btc), "close": "1"}}
        if "/tickers/" in url:
            return {"result": {"symbol": url.rsplit("/", 1)[1], **self.opt}}
        rs = [b for b in self.series[params["resolution"]] if params["start"] <= b["t"] <= params["end"]]
        return {"result": [{"time": b["t"], "open": b["o"], "high": b["h"], "low": b["l"], "close": b["c"], "volume": b["v"]} for b in reversed(rs)]}

    def set_opt(self, mark, bid=None, delta="-0.7", spot="91000"):
        self.opt = {"mark_price": str(mark), "spot_price": spot, "greeks": {"delta": delta},
                    "quotes": {"best_bid": None if bid is None else str(bid), "best_ask": None}}


class Private:
    """A mocked HTTP for pebuy_delta.Client: records (method, url, headers, body); replies from `script`."""

    def __init__(self, script=None):
        self.calls = []
        self.script = list(script or [])

    def __call__(self, method, url, headers, data):
        self.calls.append((method, url, headers, json.loads(data) if data else None))
        if self.script:
            return self.script.pop(0)
        b = json.loads(data) if data else {}
        return 200, {"success": True, "result": {"id": len(self.calls), "size": b.get("size"), "unfilled_size": 0,
                                                 "average_fill_price": "1245" if b.get("side") == "buy" else "1800", "paid_commission": "0.9"}}


def engine(world=None, private=None, sent=None):
    w = world or World()
    e = pb.PeBuy(None, client=feed.DeltaClient(get=w, sleep=lambda s: None),
                 private=(lambda: dx.Client("k3y", "s3cret", http=private, clock=lambda: T0)) if private else None,
                 notify=(lambda key, text: sent.append(text) or True) if sent is not None else None)
    return e, w


def on(**sw):
    s = {**pb.SWITCHES, "enabled": True, **sw}
    s.pop("paper", None)
    pb._save("switches", s)


# --- the rules -------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("fast,slow,ok_fast,ok_slow", [("5m_down", "1h_down", True, True), ("5m_up", "1h_down", False, True),
                                                       ("5m_down", "1h_up", True, False), ("5m_up", "1h_up", False, False)])
def test_ema_rules_from_candle_fixtures(fast, slow, ok_fast, ok_slow):
    e, _ = engine(World(fast, slow))
    mk = e.market(T0, pb.rules())
    rows = {x["key"]: x for x in pb.checks(T0, mk, pb.rules(), pb.switches(), 0, 0)}
    assert rows["ema_fast"]["ok"] is ok_fast and rows["ema_slow"]["ok"] is ok_slow
    if not ok_slow and ok_fast:
        assert pb.first_fail(list(rows.values())).startswith("BTC above the 1h EMA (91,240 ≥ ")


def test_ema_uses_the_last_closed_candle_only():
    cs = FX["5m_up"]
    e_closed, t = pb.ema_closed(cs, "5m", 21, T0)
    assert t == cs[-2]["t"]                                           # the forming candle (close 99,999) is not counted
    assert e_closed < FX["btc"] < pb.ema_closed(cs, "5m", 21, T0 + 300)[0]   # counted (once closed) it would flip the rule


def test_day_switches_mon_and_sat_off():
    r = pb.rules()
    assert r["days"] == [False, True, True, True, True, False, True]
    mk = {"btc": 1.0, "ema_fast": 2.0, "ema_slow": 2.0}
    mon, sat = T0 + 4 * 86400, T0 + 2 * 86400                          # Mon 14 Dec, Sat 12 Dec
    assert pb.first_fail(pb.checks(mon, mk, r, pb.switches(), 0, 0)) == "Mon is switched off"
    assert pb.first_fail(pb.checks(sat, mk, r, pb.switches(), 0, 0)) == "Sat is switched off"
    assert pb.first_fail(pb.checks(T0, mk, r, pb.switches(), 0, 0)) is None


def test_window():
    r = pb.rules()
    assert pb.window_state(T0 - 60, r) == "before"
    assert pb.window_state(T0, r) == "open" and pb.window_state(T0 + 3 * 60 + 59, r) == "open"
    assert pb.window_state(T0 + 4 * 60, r) == "last" and pb.window_state(T0 + 5 * 60, r) == "after"
    assert pb.trading_day(T0 - 31 * 60) == "2026-12-09" and pb.trading_day(T0) == DAY      # 5:29 PM is still yesterday's day
    e, _ = engine()
    on(enabled=False)
    assert e.step(T0) == {"exits": [], "entry": None, "decided": None}                      # switched off: nothing
    on()
    assert e.step(T0 - 60)["entry"] is None and not pb.trades()                               # before the window


def test_strike_pick_by_delta_and_next_expiry_at_1800():
    p = pb.pick_put(PUTS["result"], T0, -0.70)
    assert p["symbol"] == SYM and p["strike"] == 92000 and p["ask"] == 1240                  # −0.69 (the −0.71 has no quotes)
    assert pb.ist(p["expiry_at"]).strftime("%d %b %H:%M") == "11 Dec 17:30"                   # 10 Dec 5:30 PM already expired
    assert pb.pick_put(PUTS["result"], T0, -0.86)["strike"] == 93500
    assert pb.pick_put(PUTS["result"], T0 - 3600, -0.95)["symbol"] == "P-BTC-92000-101226"   # 5:00 PM: today's expiry is next


# --- entry · paper fills · fees · one a day · capital --------------------------------------------------------------------------

def test_paper_entry_at_the_ask_with_fees_then_one_trade_a_day():
    sent = []
    e, w = engine(sent=sent)
    on()
    out = e.step(T0 + 30)
    t = out["entry"]
    assert out["decided"] == "trade" and t["mode"] == "paper" and t["symbol"] == SYM and t["size"] == 1000
    assert t["entry_px"] == 1240 and t["delta_in"] == -0.69 and t["btc_in"] == 91240
    assert t["target_px"] == 1860 and t["stop_px"] == 620 and t["max_loss_px"] == 240
    assert pb.ist(t["time_exit_at"]).strftime("%d %b %H:%M") == "11 Dec 17:25"
    exp_fee = min(91240 * 1 * 0.0003, 1240 * 0.10) * 1.18                                     # 0.03 % of the notional (cap 10 % premium) + GST
    assert t["fees_usd"] == pytest.approx(exp_fee, abs=1e-3)
    assert pb.days("day = ?", (DAY,))[0]["decision"] == "trade"
    assert "PAPER · bought 92,000 P" in sent[0]
    assert e.step(T0 + 90) == {"exits": [], "entry": None, "decided": None}                   # decided: no second trade
    assert len(pb.trades()) == 1


def test_capital_refusal():
    e, _ = engine()
    pb.save_rules({"capital_usd": 1000})
    on()
    out = e.step(T0)
    assert out["decided"] == "no_trade" and not pb.trades()
    assert pb.days()[0]["reason"] == "no trade · premium $1,240 > capital $1,000"


def test_no_trade_row_with_the_first_failing_rule_at_the_last_minute():
    sent = []
    e, _ = engine(World("5m_down", "1h_up"), sent=sent)
    on()
    for m in range(4):
        assert e.step(T0 + m * 60)["decided"] is None                                         # fails, but the window is still open
    assert e.step(T0 + 4 * 60)["decided"] == "no_trade"
    d = pb.days()[0]
    assert d["decision"] == "no_trade" and d["reason"].startswith("no trade today · BTC above the 1h EMA (91,240 ≥ ")
    assert any("no trade today" in s for s in sent)


# --- exits ------------------------------------------------------------------------------------------------------------------------------

def opened(world=None, private=None, sent=None, **sw):
    e, w = engine(world, private, sent)
    on(**sw)
    t = e.step(T0)["entry"]
    return e, w, t


@pytest.mark.parametrize("mark,bid,reason", [(1860, 1850, "target"), (620, 610, "stop"), (700, None, None)])
def test_target_and_stop_on_the_mark(mark, bid, reason):
    e, w, t = opened()
    w.set_opt(mark, bid)
    out = e.step(T0 + 600)
    if reason is None:
        assert out["exits"] == [] and pb.trades()[0]["state"] == "open"
        return
    x = pb.trades()[0]
    assert x["state"] == "closed" and x["exit_reason"] == reason and x["exit_px"] == bid                     # paper: out at the bid
    fees = t["fees_usd"] + pb.fee(bid, 1000, 91000)
    assert x["pnl_usd"] == pytest.approx((bid - 1240) * 1.0 - fees, abs=1e-3)
    assert x["pnl_inr"] == pytest.approx(x["pnl_usd"] * pb.usd_inr(), abs=0.01)


def test_max_loss_dollars_comes_first_when_tighter_than_the_stop():
    pb.save_rules({"max_loss_usd": 300})
    e, w, t = opened()
    assert t["max_loss_px"] == 940
    w.set_opt(930, None)                                                                     # no bid: out at the mark
    e.step(T0 + 600)
    x = pb.trades()[0]
    assert x["exit_reason"] == "max_loss" and x["exit_px"] == 930


def test_time_exit_at_1725_the_next_day():
    e, w, t = opened()
    w.set_opt(1300, 1290)
    exit_t = t["time_exit_at"]
    e.step(exit_t - 5)
    assert pb.trades()[0]["state"] == "open"
    e.step(exit_t)
    assert pb.trades()[0]["exit_reason"] == "time" and pb.ist(exit_t).strftime("%a %d %b %H:%M") == "Fri 11 Dec 17:25"


def test_kill_switch_closes_and_blocks_new_entries():
    e, w, t = opened()
    w.set_opt(1300, 1290)
    e.set_switch("kill", True)
    assert pb.trades()[0]["exit_reason"] == "kill"
    rows = pb.checks(T0 + 86400, {"btc": 1, "ema_fast": 2, "ema_slow": 2}, pb.rules(), pb.switches(), 0, 0)
    assert pb.first_fail(rows) == "kill switch on"


def test_exit_now():
    e, w, t = opened()
    w.set_opt(1500, 1490)
    assert e.exit_all("exit_now")[0]["closed"]
    assert pb.trades()[0]["exit_reason"] == "exit_now" and pb.trades()[0]["exit_px"] == 1490


# --- real -------------------------------------------------------------------------------------------------------------------------------

def test_real_path_signature_order_body_and_fill(monkeypatch):
    monkeypatch.setenv("DELTA_API_KEY", "k3y")
    monkeypatch.setenv("DELTA_API_SECRET", "s3cret")
    http = Private()
    e, w, t = opened(private=http, real=True)
    assert t["mode"] == "real" and t["entry_px"] == 1245 and t["fees_usd"] == pytest.approx(0.9)
    m, url, h, body = http.calls[0]
    assert m == "POST" and url == "https://api.india.delta.exchange/v2/orders"
    assert body == {"product_id": 202, "size": 1000, "side": "buy", "order_type": "limit_order", "limit_price": "1240", "time_in_force": "ioc",
                    "bracket_stop_loss_price": "620", "bracket_take_profit_price": "1860", "bracket_stop_trigger_method": "mark_price"}
    assert h["api-key"] == "k3y" and h["timestamp"] == str(int(T0)) and h["User-Agent"] == dx.USER_AGENT
    assert h["signature"] == dx.sign("s3cret", "POST", str(int(T0)), "/v2/orders", "", json.dumps(body, separators=(",", ":")))
    assert "s3cret" not in json.dumps(pb.state(e))                                            # the secret never reaches a reply
    assert pb.state(e)["keys"] == {"api_key": "set", "api_secret": "set", "ready": True}
    w.set_opt(1900, 1850)
    e.step(T0 + 300)
    assert pb.trades()[0]["state"] == "open"                                                   # the target rests on Delta now
    e.exit_all("exit_now", T0 + 310)
    x = pb.trades()[0]
    assert x["exit_px"] == 1800 and x["exit_reason"] == "exit_now" and http.calls[-1][3]["side"] == "sell"


def test_real_ioc_remainder_goes_at_market_and_fill_is_read_back():
    http = Private([(200, {"success": True, "result": {"id": 7, "size": 1000, "unfilled_size": 400, "average_fill_price": None}}),
                    (200, {"success": True, "result": {"id": 7, "size": 1000, "unfilled_size": 400, "average_fill_price": "1240", "paid_commission": "0.5"}}),
                    (200, {"success": True, "result": {"id": 8, "size": 400, "unfilled_size": 0, "average_fill_price": "1250", "paid_commission": "0.3"}})])
    f = dx.Client("k", "s", http=http, clock=lambda: T0).fill(202, 1000, "buy", 1240)
    assert [c[0] for c in http.calls] == ["POST", "GET", "POST"] and http.calls[1][1].endswith("/v2/orders/7")
    assert http.calls[2][3] == {"product_id": 202, "size": 400, "side": "buy", "order_type": "market_order"}
    assert f["px"] == pytest.approx((600 * 1240 + 400 * 1250) / 1000) and f["fees"] == pytest.approx(0.8) and f["order_ids"] == [7, 8]


def test_ip_not_whitelisted_falls_back_to_paper_with_a_red_line(monkeypatch):
    monkeypatch.setenv("DELTA_API_KEY", "k3y")
    monkeypatch.setenv("DELTA_API_SECRET", "s3cret")
    sent = []
    http = Private([(401, {"success": False, "error": {"code": "ip_not_whitelisted_for_api_key"}})])
    e, w, t = opened(private=http, sent=sent, real=True)
    assert t["mode"] == "paper" and t["entry_px"] == 1240 and len(http.calls) == 1                     # never retried
    st = pb.state(e)
    assert st["real_error"]["reason"] == "ip_not_whitelisted_for_api_key"
    assert "Delta real: ip_not_whitelisted_for_api_key · paper used" in sent


def test_real_switch_needs_keys_and_confirm(monkeypatch):
    e, _ = engine()
    monkeypatch.delenv("DELTA_API_KEY", raising=False)
    monkeypatch.delenv("DELTA_API_SECRET", raising=False)
    with pytest.raises(ValueError, match="needs DELTA_API_KEY"):
        e.set_switch("real", True, confirm=True)
    monkeypatch.setenv("DELTA_API_KEY", "a")
    monkeypatch.setenv("DELTA_API_SECRET", "b")
    with pytest.raises(ValueError, match="confirm"):
        e.set_switch("real", True)
    s = e.set_switch("real", True, confirm=True)
    assert s["real"] and not s["paper"]
    assert e.set_switch("paper", True)["real"] is False


# --- rules · trades · CSV · routes ----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("values,why", [({"win_start": "18:10", "win_end": "18:00"}, "start before"), ({"win_start": "9:00"}, "HH:MM"),
                                        ({"target_delta": 0.5}, "between −1 and 0"), ({"stop_pct": 100}, "stop %"),
                                        ({"time_exit": "17:45"}, "before 17:30"), ({"ema_fast_tf": "7m"}, "ema_fast_tf"),
                                        ({"size": 0}, "size"), ({"days": [True] * 6}, "7 switches"), ({"nope": 1}, "not a PE buyer rule"),
                                        ({"win_start": "12:00"}, "17:30"), ({"usd_inr": 30}, "USD → ₹")])
def test_rules_validation(values, why):
    with pytest.raises(ValueError, match=why):
        pb.save_rules(values)
    assert pb.save_rules({"size": "500", "target_pct": "40"})["size"] == 500
    assert pb.save_rules({}, reset=True) == pb.RULES


def seed_book():
    """A closed paper win, a closed real loss, an open paper put and a no-trade day."""
    rows = [("2026-12-03", "paper", 1410, 1500, "target", T0 - 7 * 86400), ("2026-12-05", "real", 1320, 905, "time", T0 - 5 * 86400),
            ("2026-12-09", "paper", 1180, None, None, T0 - 86400)]
    for d, mode, ein, eout, why, at in rows:
        t = {"day": d, "mode": mode, "symbol": SYM, "size": 1000, "contract_value": 0.001, "entry_at": at, "entry_px": ein, "target_px": ein * 1.5,
             "stop_px": ein / 2, "max_loss_usd": 1000, "max_loss_px": ein - 1000, "time_exit_at": at + 86000, "fees_usd": 1.0, "usd_inr": 85.0,
             "state": "open" if eout is None else "closed"}
        cols = list(t)
        with pb.get_db() as conn:
            tid = conn.execute(f"INSERT INTO crypto_pe_trades ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})", tuple(t.values())).lastrowid
        if eout is not None:
            pnl = (eout - ein) - 1.0
            pb._update(tid, exit_at=at + 3600, exit_px=eout, exit_reason=why, pnl_usd=pnl, pnl_inr=pnl * 85)
    pb.decide("2026-12-04", T0 - 6 * 86400, "paper", "no_trade", "no trade today · BTC above the 1h EMA (91,640 ≥ 91,200)", [])


def test_trades_filter_by_mode_and_totals_by_mode():
    seed_book()
    v = pb.trades_view("all", 30, now=T0)
    assert [r["kind"] for r in v["rows"]] == ["trade", "trade", "no_trade", "trade"]
    assert v["rows"][2]["reason"].startswith("no trade today")
    assert {r["mode"] for r in pb.trades_view("paper", 30, now=T0)["rows"] if r["kind"] == "trade"} == {"paper"}
    assert [r["mode"] for r in pb.trades_view("real", 30, now=T0)["rows"]] == ["real"]
    T = v["totals"]
    assert T["all"] == {"trades": 2, "open": 1, "won": 1, "lost": 1, "win_pct": 50.0, "net_usd": 89.0 - 416.0, "net_inr": round((89 - 416) * 85),
                        "fees_usd": 2.0, "avg_usd": (89.0 - 416.0) / 2, "best_usd": 89.0, "worst_usd": -416.0, "no_trade_days": 1,
                        "open_unreal_usd": 0, "open_fees_usd": 1.0}                    # the open put's fee waits for its close
    assert T["paper"]["trades"] == 1 and T["paper"]["won"] == 1 and T["paper"]["net_usd"] == 89.0 and T["paper"]["no_trade_days"] == 1
    assert T["real"]["trades"] == 1 and T["real"]["lost"] == 1 and T["real"]["worst_usd"] == -416.0 and T["real"]["no_trade_days"] == 0
    assert pb.trades_view("all", 6, now=T0)["totals"]["all"]["trades"] == 1                      # the period follows ?days


def test_csv_has_the_mode():
    seed_book()
    text, name = pb.csv_text("all", 30, now=T0)
    lines = text.strip().splitlines()
    assert lines[0].split(",")[:4] == ["kind", "id", "day", "mode"]
    assert sum(",real," in x for x in lines) == 1 and sum(",paper," in x for x in lines) == 3 and name.startswith("btc_pe_buyer_all_30d")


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
    s = api.get("/api/crypto/pebuy/state").json()
    assert s["switches"] == {"enabled": False, "paper": True, "real": False, "telegram": True, "kill": False}
    assert s["keys"]["api_key"] == "not set" and s["mode"] == "paper" and s["rules"]["size"] == 1000
    assert [r["key"] for r in s["check"]["rows"]] == ["ema_fast", "ema_slow", "position", "day", "trades", "kill", "window"]
    assert api.put("/api/crypto/pebuy/rules", json={"values": {"stop_pct": 120}}).status_code == 422
    assert api.put("/api/crypto/pebuy/rules", json={"values": {"stop_pct": 40}}).json()["rules"]["stop_pct"] == 40
    assert api.put("/api/crypto/pebuy/switch", json={"name": "real", "on": True, "confirm": True}).status_code == 422   # no keys
    assert api.put("/api/crypto/pebuy/switch", json={"name": "telegram", "on": False}).json()["switches"]["telegram"] is False
    assert api.post("/api/crypto/pebuy/exit", json={}).status_code == 422
    assert api.post("/api/crypto/pebuy/exit", json={"confirm": True}).json()["exits"] == []
    assert api.post("/api/crypto/pebuy/kill").json()["switches"]["kill"] is True
    seed_book()
    tr = api.get("/api/crypto/pebuy/trades?mode=real&days=3650").json()
    assert tr["mode"] == "real" and set(tr["totals"]) == {"all", "paper", "real"}
    assert api.get("/api/crypto/pebuy/trades?mode=x").status_code == 422
    csv_ = api.get("/api/crypto/pebuy/export.csv?mode=all&days=3650")
    assert csv_.status_code == 200 and csv_.text.startswith("kind,id,day,mode")
