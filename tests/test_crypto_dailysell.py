"""₿ Daily seller (backend/crypto/dailysell.py): the trend side (BTC vs EMA 200 · 1h), equal → no trade, the strike pick
(|delta| nearest 0.40, never above), today's expiry, stop 2×, target ≤ $1 on the premium, the time exit, Tuesday off, one a
day, the loss cap, the real bracket / fallbacks, fees, totals / CSV, the routes. Mocked HTTP only: no network anywhere."""

import pytest

from backend.crypto import dailysell as ds
from backend.crypto import feed
from backend.crypto import pebuy as pb
from backend.crypto import pebuy_delta as dx
from tests.test_crypto_strangle import Delta

T0 = pb.at_ist("2026-12-16", "16:00")            # Wed 16 Dec 2026 4:00 PM IST
DAY = "2026-12-16"
EXP = "161226"                                   # today's 5:30 PM expiry
LATER = "171226"


def opt(sym, pid, bid, ask, delta, mark=None):
    return {"symbol": sym, "product_id": pid, "strike_price": sym.split("-")[2], "mark_price": str(mark if mark is not None else (bid + ask) / 2),
            "spot_price": "44300", "greeks": {"delta": str(delta)}, "quotes": {"best_bid": str(bid), "best_ask": str(ask)}}


def chain():
    return [opt(f"P-BTC-44500-{EXP}", 1, 150, 154, -0.52), opt(f"P-BTC-44000-{EXP}", 2, 95, 97, -0.38), opt(f"P-BTC-43500-{EXP}", 3, 60, 62, -0.26),
            opt(f"P-BTC-44200-{EXP}", 4, 120, 123, -0.41),                                   # just over 0.40: never picked
            opt(f"C-BTC-44500-{EXP}", 10, 80, 83, 0.39), opt(f"C-BTC-44800-{EXP}", 11, 50, 52, 0.30), opt(f"C-BTC-44400-{EXP}", 12, 110, 112, 0.45),
            opt(f"P-BTC-44000-{LATER}", 20, 400, 410, -0.40)]                                # tomorrow's: never picked


PUT, CALL = f"P-BTC-44000-{EXP}", f"C-BTC-44500-{EXP}"


def hours(n, last, step=0.0):
    """n closed 1h candles ending before T0 (closes ramp to `last`)."""
    start = int(T0) - 3600 * (n + 1)
    return {"result": [{"time": start + 3600 * i, "open": last, "high": last + 10, "low": last - 10, "close": last - step * (n - 1 - i), "volume": 1}
                       for i in range(n + 1)]}


class World:
    def __init__(self, btc=44300, ema_close=43900):
        self.chain = chain()
        self.btc = btc
        self.ema_close = ema_close
        self.q = {o["symbol"]: o for o in self.chain}

    def __call__(self, url, params):
        if url.endswith("/history/candles"):
            if str(params.get("symbol", "")).startswith("MARK:"):       # a paper leg's mark candles: none unless a test sets them
                return {"result": getattr(self, "mark_rows", [])}
            return hours(260, self.ema_close)
        if url.endswith("/v2/tickers"):
            return {"success": True, "result": self.chain}
        if url.endswith("/tickers/BTCUSD"):
            return {"result": {"mark_price": str(self.btc)}}
        if "/products/" in url:
            return {"result": {"tick_size": "0.1"}}
        if "/tickers/" in url:
            return {"result": self.q[url.rsplit("/", 1)[1]]}
        raise AssertionError(url)

    def set(self, sym, mark, ask=None, bid=None):
        self.q[sym] = {**self.q[sym], "mark_price": str(mark), "quotes": {"best_bid": None if bid is None else str(bid),
                                                                          "best_ask": None if ask is None else str(ask)}}


def engine(world=None, delta=None, sent=None):
    w = world or World()
    e = ds.DailySell(None, client=feed.DeltaClient(get=w, sleep=lambda s: None),
                     private=(lambda: dx.Client("k3y", "s3cret", http=delta, clock=lambda: T0)) if delta is not None else None,
                     notify=(lambda key, text: sent.append(text) or True) if sent is not None else None)
    return e, w


def on(**sw):
    s = {**ds.SWITCHES, "enabled": True, **sw}
    s.pop("paper", None)
    ds._save("switches", s)


@pytest.fixture
def keys(monkeypatch):
    monkeypatch.setenv("DELTA_API_KEY", "k3y")
    monkeypatch.setenv("DELTA_API_SECRET", "s3cret")


def sold(world=None, delta=None, sent=None, **sw):
    e, w = engine(world, delta, sent)
    on(**sw)
    out = e.step(T0 + 5)
    return e, w, out["entry"]


# --- the side · the pick · the day ----------------------------------------------------------------------------------------------------

def test_trend_side():
    assert ds.trend(44300, 43900) == ("up", "put") and ds.trend(43000, 43900) == ("down", "call") and ds.trend(1, 1) == ("flat", None)
    assert ds.trend(None, 1) == (None, None)


def test_strike_pick_nearest_040_never_above_on_todays_expiry():
    p = ds.pick(chain(), T0, "put", 0.40)
    assert p["symbol"] == PUT and p["delta"] == -0.38                    # −0.41 is beyond, tomorrow's −0.40 is a later expiry
    c = ds.pick(chain(), T0, "call", 0.40)
    assert c["symbol"] == CALL and c["delta"] == 0.39
    assert ds.pick(chain(), T0, "call", 0.25) is None
    assert pb.ist(p["expiry_at"]).strftime("%d %b %H:%M") == "16 Dec 17:30"


def test_uptrend_sells_the_put_at_the_bid_stop_2x_target_1_dollar():
    sent = []
    e, w, t = sold(sent=sent)
    assert t["mode"] == "paper" and t["side"] == "put" and t["trend"] == "up" and t["symbol"] == PUT and t["entry_px"] == 95
    assert t["stop_px"] == 190 and t["target_px"] == 1.0 and t["size"] == 200 and t["delta_in"] == -0.38
    assert t["fees_usd"] == pytest.approx(pb.fee(95, 200, 44300), abs=1e-3)
    assert pb.ist(t["time_exit_at"]).strftime("%H:%M") == "17:28"
    assert any("PAPER · sold 44,000 P" in s for s in sent)


def test_downtrend_sells_the_call():
    e, w, t = sold(world=World(btc=43000, ema_close=43900))
    assert t["side"] == "call" and t["trend"] == "down" and t["symbol"] == CALL and t["entry_px"] == 80


def test_btc_equal_to_the_ema_is_no_trade_with_the_reason():
    e, w = engine(World(btc=43900, ema_close=43900))
    on()
    out = e.step(T0 + 5)
    assert out["entry"] is None and out["decided"] == "no_trade" and not ds.legs()
    d = ds.day_rows()[0]
    assert d["decision"] == "no_trade" and "= EMA 200" in d["reason"]


def test_tuesday_off_row():
    e, _ = engine()
    on()
    tue = T0 - 86400
    assert pb.ist(tue).strftime("%a") == "Tue"
    out = e.step(tue + 5)
    assert out["entry"] is None and ds.day_rows()[0]["reason"] == "Tuesday · day off"
    assert ds.trades_view("all", 30, now=tue + 60)["rows"][0]["kind"] == "off"


def test_one_a_day_and_no_reentry_after_an_exit():
    e, w, t = sold()
    w.set(PUT, 200, ask=201)
    x = e.step(T0 + 30)
    assert x["exits"][0]["exit_reason"] == "stop"
    assert e.step(T0 + 65)["entry"] is None and e.step(T0 + 125)["entry"] is None and len(ds.legs()) == 1


def test_window_and_enabled():
    e, _ = engine()
    on(enabled=False)
    assert e.step(T0 + 5)["entry"] is None
    on()
    assert e.step(T0 - 60)["entry"] is None and e.step(T0 + 5 * 60 + 5)["entry"] is None and not ds.legs()


# --- exits -------------------------------------------------------------------------------------------------------------------------

def test_stop_at_2x_buys_back_at_the_ask():
    e, w, t = sold()
    w.set(PUT, 189, ask=191)
    assert e.step(T0 + 10)["exits"] == []
    w.set(PUT, 190, ask=192)
    x = e.step(T0 + 15)["exits"][0]
    assert x["exit_reason"] == "stop" and x["exit_px"] == 192
    assert x["pnl_usd"] == pytest.approx((95 - 192) * 200 * 0.001 - x["fees_usd"], abs=1e-3)


def test_target_is_the_premium_at_or_below_1_dollar_not_times_size():
    e, w, t = sold()
    w.set(PUT, 1.1, ask=1.2)
    assert e.step(T0 + 10)["exits"] == []
    w.set(PUT, 1.0, ask=None)
    x = e.step(T0 + 15)["exits"][0]
    assert x["exit_reason"] == "target" and x["exit_px"] == 1.0                # the mark when there is no ask


def test_time_exit_at_1728():
    e, w, t = sold()
    assert e.step(pb.at_ist(DAY, "17:27"))["exits"] == []
    assert e.step(pb.at_ist(DAY, "17:28"))["exits"][0]["exit_reason"] == "time"


def test_loss_cap_closes_the_leg():
    ds.save_rules({"loss_cap_usd": 10})
    e, w, t = sold()
    w.set(PUT, 140, ask=141)                                   # (95 − 140) × 0.2 = −9 − fees ≈ −10.x
    out = e.step(T0 + 10)
    assert out["capped"] and ds.legs()[0]["exit_reason"] == "loss_cap"


def test_kill_and_exit_now():
    e, w, t = sold()
    r = e.exit_leg(t["id"])
    assert r["closed"] and ds.legs()[0]["exit_reason"] == "exit_now"
    e.set_switch("kill", True)
    assert e.step(T0 + 300)["entry"] is None


# --- views · totals · CSV · rules --------------------------------------------------------------------------------------------------

def test_state_rows_and_leg_card():
    e, w, t = sold()
    s = ds.state(e, T0 + 60)
    rows = {x["key"]: x for x in s["check"]["rows"]}
    assert rows["trend"]["value"].startswith("44,300 > ") and rows["trend"]["value"].endswith("uptrend") and rows["side"]["value"] == "PUT"
    assert rows["pick"]["value"].startswith("sold 44,000 P") and rows["trades"]["value"] == "1 of 1" and rows["loss"]["value"].endswith("off")
    leg = s["legs"][0]
    assert leg["label"] == "PUT 44,000" and leg["stop_px"] == 190 and leg["target_px"] == 1.0 and leg["time_exit_label"] == "5:28 PM"
    assert s["expiry_label"] == "today 5:30 PM"


def test_totals_and_csv():
    e, w, t = sold()
    w.set(PUT, 0.9, ask=1.0)
    e.step(T0 + 10)
    tv = ds.trades_view("all", 30, now=T0 + 60)
    assert tv["totals"]["all"]["trades"] == 1 and tv["totals"]["all"]["targets"] == 1 and tv["totals"]["real"]["trades"] == 0
    assert tv["rows"][0]["kind"] == "leg" and tv["rows"][0]["why"] == "target"
    text, name = ds.csv_text("all", 30, now=T0 + 60)
    assert text.startswith("kind,id,day,mode,side,trend") and "P-BTC-44000" in text and name.startswith("btc_daily_seller_all_30d")


@pytest.mark.parametrize("values,why", [({"win_end": "17:31"}, "before 17:30"), ({"target_delta": 1.2}, "between 0 and 1"),
                                        ({"stop_mult": 1.0}, "1.1"), ({"time_exit": "17:45"}, "time exit"), ({"days": [True] * 6}, "7 switches")])
def test_rules_validation(values, why):
    with pytest.raises(ValueError, match=why):
        ds.save_rules(values)


# --- real ---------------------------------------------------------------------------------------------------------------------------

def test_real_bracket_stop_2x_and_target_1_on_delta(keys):
    d = Delta()
    e, w, t = sold(delta=d, real=True)
    assert t["mode"] == "real" and t["sl_mode"] == "bracket_entry"
    o = d.by("POST", "/v2/orders")[0]
    assert o["side"] == "sell" and o["bracket_stop_loss_price"] == "190" and o["bracket_take_profit_price"] == "1"
    assert o["bracket_stop_trigger_method"] == "mark_price"


def test_real_fallbacks_to_app_watch_and_the_app_closes_at_the_stop(keys):
    sent = []
    d = Delta(fail=("bracket_entry", "attach", "stop"))
    e, w, t = sold(delta=d, sent=sent, real=True)
    assert t["sl_mode"] == "app_watch" and any("app watching" in s for s in sent)
    w.set(PUT, 191, ask=192)
    x = e.step(T0 + 10)["exits"][0]
    assert x["exit_reason"] == "stop" and d.by("POST", "/v2/orders")[-1]["side"] == "buy"


def test_real_cancel_before_exit_now_and_delta_stop_fill(keys):
    d = Delta(fail=("bracket_entry", "attach"))
    e, w, t = sold(delta=d, real=True)
    assert t["sl_mode"] == "standalone"
    sl_id = t["sl_order_ids"][0]
    d.orders[sl_id] = {"id": sl_id, "state": "closed", "size": 200, "unfilled_size": 0, "average_fill_price": "190.5", "paid_commission": "1"}
    x = e.step(T0 + 10)["exits"][0]
    assert x["exit_reason"] == "stop_delta" and x["exit_px"] == 190.5


def test_real_exit_now_cancels_resting_orders_first(keys):
    d = Delta(fail=("bracket_entry", "attach"))
    e, w, t = sold(delta=d, real=True)
    n = len(d.calls)
    e.exit_leg(t["id"])
    after = [(m, p) for m, p, _ in d.calls[n:]]
    assert after[0] == ("DELETE", "/v2/orders") and ("POST", "/v2/orders") in after[2:]


def test_paper_never_calls_delta():
    d = Delta()
    e, w, t = sold(delta=d)
    w.set(PUT, 200, ask=201)
    e.step(T0 + 10)
    assert t["mode"] == "paper" and d.calls == []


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
    s = api.get("/api/crypto/dailysell/state").json()
    assert s["switches"] == {"enabled": False, "paper": True, "real": False, "telegram": True, "kill": False}
    assert s["rules"]["target_delta"] == 0.4 and s["rules"]["days"][1] is False and s["legs"] == []
    assert api.put("/api/crypto/dailysell/rules", json={"values": {"stop_mult": 0.5}}).status_code == 422
    assert api.put("/api/crypto/dailysell/rules", json={"values": {"size": 300}}).json()["rules"]["size"] == 300
    assert api.put("/api/crypto/dailysell/rules", json={"reset": True}).json()["rules"]["size"] == 200
    assert api.put("/api/crypto/dailysell/switch", json={"name": "real", "on": True, "confirm": True}).status_code == 422
    assert api.post("/api/crypto/dailysell/exit", json={"leg": 9, "confirm": True}).status_code == 422
    assert api.put("/api/crypto/dailysell/sl", json={"leg": 9, "price": 100}).status_code == 422
    assert api.post("/api/crypto/dailysell/kill").json()["switches"]["kill"] is True
    assert api.get("/api/crypto/dailysell/trades?mode=x").status_code == 422
    assert api.get("/api/crypto/dailysell/export.csv").text.startswith("kind,id,day")
    assert "event: crypto_dailysell" in api.get("/api/stream?topics=crypto_dailysell&once=1").text
