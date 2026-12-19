"""₿ Strangle seller (backend/crypto/strangle.py) + the exchange-side stops on Delta for REAL legs of both strategies
(backend/crypto/pebuy_delta.py). The strike pick by bid ≤ cap, the side skip, the Sunday switch, the window, one per side,
stop 3×, target 15 %, the time exit, legs independent, the night loss cap, kill, paper fills (bid in / ask out), fees,
totals / CSV, the rules validation, the routes; then the Delta stop ladder (bracket on entry → bracket after → standalone →
app watching), cancel before exit, a Delta-side fill, the SL edit (ok / rejected), the PE buyer's SL level, and paper never
calling Delta. Mocked HTTP only: no network anywhere."""

import json

import pytest

from backend.crypto import feed
from backend.crypto import pebuy as pb
from backend.crypto import pebuy_delta as dx
from backend.crypto import strangle as st
from tests.test_crypto_pebuy import T0 as PE_T0
from tests.test_crypto_pebuy import World as PeWorld
from tests.test_crypto_pebuy import on as pe_on

T0 = pb.at_ist("2026-12-10", "21:30")            # Thu 10 Dec 2026 9:30 PM IST
NIGHT = "2026-12-10"
EXP = "111226"


def opt(sym, pid, bid, ask, mark=None):
    return {"symbol": sym, "product_id": pid, "strike_price": sym.split("-")[2], "mark_price": str(mark if mark is not None else ((bid or 0) + ask) / 2),
            "spot_price": "91240", "quotes": {"best_bid": None if bid is None else str(bid), "best_ask": None if ask is None else str(ask)}}


def chain():
    return [opt("C-BTC-93500-101226", 1, 10, 12),                                   # today's expiry (5:30 PM): already gone
            opt(f"C-BTC-92500-{EXP}", 10, 84, 88), opt(f"C-BTC-93000-{EXP}", 11, 75, 78), opt(f"C-BTC-93500-{EXP}", 12, 68, 70, 69),
            opt(f"C-BTC-94000-{EXP}", 13, 40, 42),
            opt(f"P-BTC-90000-{EXP}", 20, 120, 124), opt(f"P-BTC-89500-{EXP}", 21, 90, 93), opt(f"P-BTC-89000-{EXP}", 22, 64, 66, 65),
            opt(f"P-BTC-88500-{EXP}", 23, 40, 42), opt(f"P-BTC-88000-{EXP}", 24, None, 30),
            opt("C-BTC-95000-121226", 30, 69.5, 71)]                                  # a later expiry: never picked


CALL, PUT = f"C-BTC-93500-{EXP}", f"P-BTC-89000-{EXP}"


class World:
    """Delta's public endpoints: the BTCUSD ticker, the option chain, one option's ticker, a product (tick size)."""

    def __init__(self):
        self.chain = chain()
        self.btc = 91240
        self.q = {o["symbol"]: o for o in self.chain}
        self.tick = "0.1"

    def __call__(self, url, params):
        if url.endswith("/v2/tickers") and params.get("contract_types") == "call_options,put_options":
            return {"success": True, "result": self.chain}
        if url.endswith("/tickers/BTCUSD"):
            return {"result": {"mark_price": str(self.btc)}}
        if "/products/" in url:
            return {"result": {"tick_size": self.tick}}
        if "/tickers/" in url:
            return {"result": self.q[url.rsplit("/", 1)[1]]}
        raise AssertionError(url)

    def set(self, sym, mark, ask=None, bid=None):
        self.q[sym] = {**self.q[sym], "mark_price": str(mark), "quotes": {"best_bid": None if bid is None else str(bid),
                                                                          "best_ask": None if ask is None else str(ask)}}


class Delta:
    """A mocked Delta private REST (pebuy_delta.Client's `http`): records (method, path, body); `fail` names the steps that
    reject: bracket_entry · attach · stop · tp · edit · cancel."""

    def __init__(self, fail=(), sell_px=None, buy_px=None):
        self.calls, self.fail, self.orders, self.n = [], set(fail), {}, 100
        self.sell_px, self.buy_px = sell_px, buy_px
        self.open_list, self.pos = [], {}
        self.bracket, self.hide_stops = False, False                  # resting stops are listed like Delta does (hide_stops: lost)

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
            if "stop_order_type" in b:
                k = "stop" if b["stop_order_type"] == "stop_loss_order" else "tp"
                if k in self.fail:
                    return self.err(f"{k}_rejected")
                self.n += 1
                self.orders[self.n] = {"id": self.n, "state": "open", "size": b["size"], "unfilled_size": b["size"],
                                       "sot": b["stop_order_type"], "side": b["side"]}
                return self.ok({"id": self.n})
            if "bracket_stop_loss_price" in b and "bracket_entry" in self.fail:
                return self.err("bracket_order_not_supported")
            if "bracket_stop_loss_price" in b:
                self.bracket = True
            self.n += 1
            px = (self.sell_px if b["side"] == "sell" else self.buy_px) or float(b.get("limit_price") or 1)
            return self.ok({"id": self.n, "size": b["size"], "unfilled_size": 0, "average_fill_price": str(px), "paid_commission": "0.5"})
        if method == "POST" and path == "/v2/orders/bracket":
            if "attach" in self.fail:
                return self.err("bracket_rejected")
            self.bracket = True
            return self.ok({"id": 555})
        if method == "GET" and path == "/v2/orders":
            if self.open_list or self.hide_stops:
                return self.ok(self.open_list)
            live = [{"id": o["id"], "stop_order_type": o["sot"], "side": o["side"]} for o in self.orders.values()
                    if o.get("sot") and o["state"] == "open"]
            return self.ok(live + ([{"stop_order_type": "stop_loss_order"}] if self.bracket else []))
        if method == "GET" and path.startswith("/v2/orders/"):
            return self.ok(self.orders.get(int(path.rsplit("/", 1)[1]), {"state": "open"}))
        if method == "PUT":
            return self.err("edit_rejected") if "edit" in self.fail else self.ok({"id": b.get("id")})
        if method == "DELETE":
            return self.err("cancel_failed") if "cancel" in self.fail else self.ok({})
        if method == "GET" and path == "/v2/positions":
            return self.ok(self.pos)
        raise AssertionError((method, path))

    def by(self, method, path, pid=None):
        return [b for m, p, b in self.calls if m == method and p == path and (pid is None or b.get("product_id") == pid)]


def engine(world=None, delta=None, sent=None):
    w = world or World()
    e = st.Strangle(None, client=feed.DeltaClient(get=w, sleep=lambda s: None),
                    private=(lambda: dx.Client("k3y", "s3cret", http=delta, clock=lambda: T0)) if delta is not None else None,
                    notify=(lambda key, text: sent.append(text) or True) if sent is not None else None)
    return e, w


def on(**sw):
    s = {**st.SWITCHES, "enabled": True, **sw}
    s.pop("paper", None)
    st._save("switches", s)


def opened(world=None, delta=None, sent=None, **sw):
    e, w = engine(world, delta, sent)
    on(**sw)
    out = e.step(T0 + 5)
    by = {t["side"]: t for t in out["entries"]}
    return e, w, by


def leg(side):
    return [t for t in st.legs() if t["side"] == side][0]


@pytest.fixture
def keys(monkeypatch):
    monkeypatch.setenv("DELTA_API_KEY", "k3y")
    monkeypatch.setenv("DELTA_API_SECRET", "s3cret")


# --- the pick · the window · the days · one per side ---------------------------------------------------------------------------------

def test_strike_pick_highest_bid_under_the_cap_next_expiry():
    c, near = st.pick(chain(), T0, "call", 70)
    assert c["symbol"] == CALL and c["bid"] == 68 and near["symbol"] == f"C-BTC-93000-{EXP}"      # 75 is the nearest above the cap
    p, _ = st.pick(chain(), T0, "put", 70)
    assert p["symbol"] == PUT and p["bid"] == 64                                                  # 88,000 P has no bid
    assert st.pick(chain(), T0, "call", 80)[0]["strike"] == 93000
    assert st.pick(chain(), T0, "call", 30) == (None, st.pick(chain(), T0, "call", 30)[1])
    assert st.pick(chain(), T0, "call", 30)[0] is None


def test_paper_entry_sells_both_legs_at_the_bid_with_fees_once_per_side():
    sent = []
    e, w, by = opened(sent=sent)
    c, p = by["call"], by["put"]
    assert c["mode"] == "paper" and c["symbol"] == CALL and c["entry_px"] == 68 and c["night"] == NIGHT
    assert c["stop_px"] == 204 and c["target_px"] == 10.2 and p["stop_px"] == 192 and p["target_px"] == 9.6
    assert c["fees_usd"] == pytest.approx(min(91240 * 0.0003, 68 * 0.10) * 1.18, abs=1e-3)
    assert pb.ist(c["time_exit_at"]).strftime("%a %d %b %H:%M") == "Fri 11 Dec 17:25"
    assert any("PAPER · sold 93,500 C" in s for s in sent)
    assert e.step(T0 + 65)["entries"] == [] and len(st.legs()) == 2                               # once per side per night


def test_window_and_enabled():
    e, _ = engine()
    on(enabled=False)
    assert e.step(T0 + 5)["entries"] == []
    on()
    assert e.step(T0 - 60)["entries"] == [] and e.step(T0 + 16 * 60)["entries"] == [] and not st.legs()
    r = st.rules()
    assert pb.window_state(T0 + 15 * 60, r) == "last" and pb.window_state(T0 + 16 * 60, r) == "after"


def test_sunday_evening_blocked_with_an_off_row():
    e, _ = engine()
    on()
    sun = T0 + 3 * 86400
    assert pb.ist(sun).strftime("%a") == "Sun"
    assert e.step(sun + 5)["entries"] == [] and not st.legs()
    d = st.day_rows()[0]
    assert d["side"] == "night" and d["decision"] == "off" and d["reason"] == "Sunday evening · entry day off"
    assert st.trades_view("all", 30, now=sun + 60)["rows"][0]["kind"] == "off"


def test_a_side_with_nothing_under_the_cap_is_skipped_at_the_last_minute():
    w = World()
    for o in w.chain:
        if o["symbol"].startswith("C-") and EXP in o["symbol"]:
            o["quotes"]["best_bid"] = str(float(o["quotes"]["best_bid"]) + 100)
    sent = []
    e, _ = engine(w, sent=sent)
    on()
    out = e.step(T0 + 5)
    assert [t["side"] for t in out["entries"]] == ["put"]
    for m in range(1, 15):
        assert e.step(T0 + m * 60 + 5)["skipped"] == []
    out = e.step(T0 + 15 * 60 + 5)
    assert out["skipped"] == ["no call ≤ $70 (nearest 94,000 C at $140) · put only"]
    assert st.day_rows("side = 'call'")[0]["decision"] == "skipped" and any("no call ≤ $70" in s for s in sent)
    assert e.step(T0 + 15 * 60 + 65)["skipped"] == []


# --- exits ---------------------------------------------------------------------------------------------------------------------------

def test_stop_at_3x_buys_back_at_the_ask_and_the_other_leg_stays():
    e, w, by = opened()
    w.set(CALL, 205, ask=206)
    out = e.step(T0 + 300)
    c = leg("call")
    assert c["state"] == "closed" and c["exit_reason"] == "stop" and c["exit_px"] == 206 and len(out["exits"]) == 1
    fees = by["call"]["fees_usd"] + pb.fee(206, 1000, 91240)
    assert c["pnl_usd"] == pytest.approx((68 - 206) - fees, abs=1e-3) and c["pnl_inr"] == pytest.approx(c["pnl_usd"] * st.usd_inr(), abs=0.01)
    assert leg("put")["state"] == "open"                                                         # legs are independent
    assert e.step(T0 + 360)["entries"] == []                                                     # no re-entry


def test_target_at_15_pct_and_the_mark_when_there_is_no_ask():
    e, w, _ = opened()
    w.set(PUT, 9.5, ask=None)
    e.step(T0 + 300)
    p = leg("put")
    assert p["exit_reason"] == "target" and p["exit_px"] == 9.5 and leg("call")["state"] == "open"


def test_time_exit_at_1725_the_next_day():
    e, w, by = opened()
    te = by["call"]["time_exit_at"]
    e.step(te - 5)
    assert all(t["state"] == "open" for t in st.legs())
    e.step(te)
    assert {t["exit_reason"] for t in st.legs()} == {"time"}


def test_night_loss_cap_closes_both_legs():
    st.save_rules({"loss_cap_usd": 100})
    e, w, _ = opened()
    w.set(CALL, 150, ask=152)                                                                    # under the 204 stop
    w.set(PUT, 90, ask=91)
    out = e.step(T0 + 300)
    assert {t["exit_reason"] for t in st.legs()} == {"loss_cap"} and len(out["capped"]) == 2
    assert st.trades_view("all", 30, now=T0 + 400)["totals"]["all"]["cap_hits"] == 1


def test_loss_cap_zero_is_off():
    st.save_rules({"loss_cap_usd": 0})
    e, w, _ = opened()
    w.set(CALL, 190, ask=191)
    w.set(PUT, 180, ask=181)
    e.step(T0 + 300)
    assert all(t["state"] == "open" for t in st.legs())


def test_kill_buys_back_both_and_blocks_entries():
    e, w, _ = opened()
    e.set_switch("kill", True)
    assert {t["exit_reason"] for t in st.legs()} == {"kill"}
    assert e.step(T0 + 86400 + 5)["entries"] == []
    assert any(r["key"] == "kill" and r["ok"] is False for r in st.state(e, now=T0 + 86400)["check"]["rows"])


def test_exit_now_closes_one_leg_only():
    e, w, by = opened()
    w.set(CALL, 30, ask=31)
    assert e.exit_leg(by["call"]["id"])["closed"]
    assert leg("call")["exit_reason"] == "exit_now" and leg("call")["exit_px"] == 31 and leg("put")["state"] == "open"


def test_state_view_tonight_legs_and_night_box():
    e, w, _ = opened()
    w.set(CALL, 22, ask=23)
    w.set(PUT, 121, ask=122)
    e.step(T0 + 300)
    s = st.state(e, now=T0 + 310)
    assert [r["key"] for r in s["check"]["rows"]] == ["day", "window", "call_side", "put_side", "call_pick", "put_pick", "loss"]
    assert s["check"]["rows"][2]["value"] == "open · 1 of 1"
    assert s["check"]["rows"][4]["value"] == "sold 93,500 C @ $68.00 · 9:30 PM" and s["check"]["rows"][4]["label"] == "Call"
    L = {x["side"]: x for x in s["legs"]}
    assert L["call"]["pnl_usd"] == 46.0 and L["put"]["pnl_usd"] == -57.0 and L["call"]["label"] == "CALL 93,500"
    assert L["call"]["kept_pct"] == pytest.approx((68 - 22) / 68 * 100, abs=0.1) and L["call"]["kept_target_pct"] == 85
    assert L["call"]["stop_away_usd"] == pytest.approx(68 * 3 - 22) and L["call"]["strike_side"] == "above"
    assert L["put"]["strike_side"] == "below" and L["put"]["strike_vs_btc_pct"] == pytest.approx((1 - 89000 / 91240) * 100, abs=0.1)
    assert L["call"]["sl_chip"] is None                                                          # paper: no SL-on-Delta chip
    n = s["nights"][0]
    assert n["net_usd"] == pytest.approx(-11 - L["call"]["fees_so_far"] - L["put"]["fees_so_far"], abs=0.02) and n["cap_usd"] == 300
    assert n["premium_usd"] == pytest.approx(68 + 64) and n["target_net_usd"] < (68 + 64) * 0.85
    assert s["expiry_label"] == "5:30 PM tomorrow" and s["window_label"] == "9:30–9:45 PM"


# --- totals · CSV · rules · routes ------------------------------------------------------------------------------------------------------

def seed():
    """Night 3 Dec (paper): call target, put stop · 5 Dec (real): call time · 6 Dec (paper): call skipped, put open."""
    rows = [("2026-12-03", "paper", "call", 66, 9.9, "target"), ("2026-12-03", "paper", "put", 61, 183, "stop"),
            ("2026-12-05", "real", "call", 60, 20, "time"), ("2026-12-06", "paper", "put", 69, None, None)]
    for i, (night, mode, side, sp, bp, why) in enumerate(rows):
        at = pb.at_ist(night, "21:31") + i
        t = {"night": night, "mode": mode, "side": side, "symbol": f"{side[0].upper()}-BTC-90000-x", "size": 1000, "contract_value": 0.001,
             "entry_at": at, "entry_px": sp, "stop_px": sp * 3, "target_px": sp * 0.15, "time_exit_at": at + 72000, "fees_usd": 1.0,
             "usd_inr": 85.0, "state": "open" if bp is None else "closed"}
        with st.get_db() as conn:
            tid = conn.execute(f"INSERT INTO crypto_strangle_trades ({', '.join(t)}) VALUES ({', '.join('?' * len(t))})", tuple(t.values())).lastrowid
        if bp is not None:
            pnl = (sp - bp) - 1.0
            st._update(tid, exit_at=at + 3600, exit_px=bp, exit_reason=why, pnl_usd=pnl, pnl_inr=pnl * 85)
    st.record_day("2026-12-06", "call", pb.at_ist("2026-12-06", "21:45"), "paper", "skipped", "no call ≤ $70 (nearest 92,500 C at $84) · put only")


def test_totals_by_mode_and_rows_grouped_by_night():
    seed()
    v = st.trades_view("all", 30, now=T0)
    assert [(r["night"], r["kind"], r["side"]) for r in v["rows"]] == [("2026-12-06", "skipped", "call"), ("2026-12-06", "leg", "put"),
                                                                        ("2026-12-05", "leg", "call"), ("2026-12-03", "leg", "call"),
                                                                        ("2026-12-03", "leg", "put")]
    A = v["totals"]["all"]
    assert A["nights"] == 2 and A["legs"] == 3 and A["open"] == 1 and A["won"] == 2 and A["lost"] == 1
    assert A["net_usd"] == pytest.approx(55.1 - 123 + 39) and A["fees_usd"] == 3.0 and A["open_fees_usd"] == 1.0 and A["stops"] == 1 and A["targets"] == 1 and A["time_exits"] == 1
    assert A["best_usd"] == 55.1 and A["worst_usd"] == -123.0
    R = v["totals"]["real"]
    assert R["legs"] == 1 and R["nights"] == 1 and R["net_usd"] == 39.0
    assert [r["mode"] for r in st.trades_view("real", 30, now=T0)["rows"]] == ["real"]
    assert next(r for r in v["rows"] if r.get("exit_reason") == "stop")["why"] == "stop"


def test_csv():
    seed()
    text, name = st.csv_text("all", 30, now=T0)
    lines = text.strip().splitlines()
    assert lines[0].split(",")[:5] == ["kind", "id", "night", "mode", "side"] and name.startswith("btc_strangle_all_30d")
    assert sum(x.startswith("leg,") for x in lines) == 4 and sum(x.startswith("skipped,") for x in lines) == 1
    assert sum(",real," in x for x in lines) == 1


@pytest.mark.parametrize("values,why", [({"win_start": "21:50", "win_end": "21:45"}, "start before"), ({"win_start": "9:00"}, "HH:MM"),
                                        ({"win_start": "12:00"}, "17:30"), ({"time_exit": "17:45"}, "before 17:30"),
                                        ({"premium_cap": 0}, "premium cap"), ({"stop_mult": 1.0}, "stop multiple"),
                                        ({"target_pct": 100}, "target %"), ({"size": 0}, "size"), ({"loss_cap_usd": -1}, "loss cap"),
                                        ({"max_per_side": 9}, "per side"), ({"days": [True] * 6}, "7 switches"), ({"usd_inr": 30}, "USD"),
                                        ({"nope": 1}, "not a Strangle seller rule")])
def test_rules_validation(values, why):
    with pytest.raises(ValueError, match=why):
        st.save_rules(values)
    assert st.save_rules({"size": "500", "stop_mult": "2.5"})["size"] == 500
    assert st.save_rules({}, reset=True) == st.defaults()


def test_usd_inr_seeded_from_the_pe_buyer():
    pb.save_rules({"usd_inr": 88.5})
    assert st.rules()["usd_inr"] == 88.5
    st.save_rules({"usd_inr": 90})
    assert st.rules()["usd_inr"] == 90.0 and pb.usd_inr() == 88.5


def test_rules_used_from_the_next_entry_only():
    e, w, by = opened()
    st.save_rules({"stop_mult": 2.0})
    w.set(CALL, 150, ask=151)                                                                    # over 2× but under the leg's own 3×
    e.step(T0 + 300)
    assert leg("call")["state"] == "open" and leg("call")["stop_px"] == 204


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
    s = api.get("/api/crypto/strangle/state").json()
    assert s["switches"] == {"enabled": False, "paper": True, "real": False, "telegram": True, "kill": False}
    assert s["mode"] == "paper" and s["rules"]["premium_cap"] == 70 and s["rules"]["days"] == [True] * 6 + [False]
    assert s["keys"]["api_key"] == "not set" and s["legs"] == []
    assert api.put("/api/crypto/strangle/rules", json={"values": {"stop_mult": 0.5}}).status_code == 422
    assert api.put("/api/crypto/strangle/rules", json={"values": {"stop_mult": 2.5}}).json()["rules"]["stop_mult"] == 2.5
    assert api.put("/api/crypto/strangle/rules", json={"reset": True}).json()["rules"]["stop_mult"] == 3.0
    assert api.put("/api/crypto/strangle/switch", json={"name": "real", "on": True, "confirm": True}).status_code == 422
    assert api.put("/api/crypto/strangle/switch", json={"name": "telegram", "on": False}).json()["switches"]["telegram"] is False
    assert api.post("/api/crypto/strangle/exit", json={"leg": 1}).status_code == 422
    assert api.post("/api/crypto/strangle/exit", json={"leg": 99, "confirm": True}).status_code == 422
    assert api.put("/api/crypto/strangle/sl", json={"leg": 99, "price": 100}).status_code == 422
    assert api.put("/api/crypto/pebuy/sl", json={"leg": 99, "price": 100}).status_code == 422
    assert api.post("/api/crypto/strangle/kill").json()["switches"]["kill"] is True
    seed()
    tr = api.get("/api/crypto/strangle/trades?mode=all&days=3650").json()
    assert set(tr["totals"]) == {"all", "paper", "real"} and tr["rows"]
    assert api.get("/api/crypto/strangle/trades?mode=x").status_code == 422
    c = api.get("/api/crypto/strangle/export.csv?mode=all&days=3650")
    assert c.status_code == 200 and c.text.startswith("kind,id,night,mode,side")
    body = api.get("/api/stream?topics=crypto_strangle&once=1").text
    assert "event: crypto_strangle" in body


# --- Delta stops: the strangle (REAL) ---------------------------------------------------------------------------------------------------

def test_real_bracket_on_entry_used(keys):
    d = Delta()
    e, w, by = opened(delta=d, real=True)
    c = by["call"]
    body = d.by("POST", "/v2/orders", 12)[0]
    assert body == {"product_id": 12, "size": 1000, "side": "sell", "order_type": "limit_order", "limit_price": "68", "time_in_force": "ioc",
                    "bracket_stop_loss_price": "204", "bracket_take_profit_price": "10.2", "bracket_stop_trigger_method": "mark_price"}
    assert c["mode"] == "real" and c["sl_mode"] == "bracket_entry" and c["delta_sl"] == 204 and c["stop_px"] == 204
    assert not d.by("PUT", "/v2/orders/bracket")                                                # filled at the bid: nothing to move
    assert st.state(e, now=T0 + 10)["legs"][0]["sl_chip"] == "SL on Delta (bracket)"


def test_real_bracket_moves_to_the_fill_price(keys):
    d = Delta(sell_px=66)
    e, w, by = opened(delta=d, real=True)
    assert d.by("PUT", "/v2/orders/bracket", 12) == [{"id": by["call"]["entry_order_ids"] and json.loads(leg("call")["entry_order_ids"])[0],
                                                       "product_id": 12, "bracket_stop_trigger_method": "mark_price",
                                                       "bracket_stop_loss_price": "198", "bracket_take_profit_price": "9.9"}]
    assert leg("call")["stop_px"] == 198


def test_real_fallback_1_bracket_after_the_fill(keys):
    d = Delta(fail={"bracket_entry"})
    e, w, by = opened(delta=d, real=True)
    posts = d.by("POST", "/v2/orders", 12)
    assert len(posts) == 2 and "bracket_stop_loss_price" in posts[0] and "bracket_stop_loss_price" not in posts[1]
    assert d.by("POST", "/v2/orders/bracket", 12) == [{"product_id": 12, "bracket_stop_trigger_method": "mark_price",
                                                       "stop_loss_order": {"order_type": "market_order", "stop_price": "204"},
                                                       "take_profit_order": {"order_type": "market_order", "stop_price": "10.2"}}]
    assert by["call"]["sl_mode"] == "bracket_attach" and by["call"]["bracket_id"] == "555"


def test_real_fallback_2_standalone_stop_orders(keys):
    d = Delta(fail={"bracket_entry", "attach"})
    e, w, by = opened(delta=d, real=True)
    stops = [b for b in d.by("POST", "/v2/orders", 12) if "stop_order_type" in b]
    assert stops == [{"product_id": 12, "size": 1000, "side": "buy", "order_type": "market_order", "stop_order_type": "stop_loss_order",
                      "stop_price": "204", "stop_trigger_method": "mark_price", "reduce_only": True},
                     {"product_id": 12, "size": 1000, "side": "buy", "order_type": "market_order", "stop_order_type": "take_profit_order",
                      "stop_price": "10.2", "stop_trigger_method": "mark_price", "reduce_only": True}]
    c = leg("call")
    assert c["sl_mode"] == "standalone" and len(c["sl_order_ids"]) == 1 and len(c["tp_order_ids"]) == 1
    assert st.state(e, now=T0 + 10)["legs"][0]["sl_chip"] == "SL on Delta (stop order)"


def test_real_all_fail_app_watches_alerts_and_closes_at_the_sl(keys):
    sent = []
    d = Delta(fail={"bracket_entry", "attach", "stop"})
    e, w, by = opened(delta=d, sent=sent, real=True)
    assert by["call"]["sl_mode"] == "app_watch" and any("SL not on Delta — app watching" in s for s in sent)
    s = st.state(e, now=T0 + 10)
    assert s["sl_alerts"] and s["legs"][0]["sl_alert"] == "SL not on Delta — app watching" and s["legs"][0]["sl_chip"] == "App watching"
    n = len(d.calls)
    w.set(CALL, 205, ask=206)
    e.step(T0 + 300)
    c = leg("call")
    assert c["exit_reason"] == "stop" and c["mode"] == "real"
    assert [(m, p, b.get("side")) for m, p, b in d.calls[n:]] == [("POST", "/v2/orders", "buy")]  # a real buy-back, nothing to cancel


def test_cancel_before_any_app_exit_then_close(keys):
    d = Delta(fail={"bracket_entry", "attach"})
    e, w, by = opened(delta=d, real=True)
    c = leg("call")
    n = len(d.calls)
    w.set(CALL, 30, ask=31)
    assert e.exit_leg(c["id"])["closed"]
    seq = [(m, p, b.get("id"), b.get("side")) for m, p, b in d.calls[n:] if b.get("product_id") == 12]
    assert seq == [("DELETE", "/v2/orders", c["sl_order_ids"][0], None), ("DELETE", "/v2/orders", c["tp_order_ids"][0], None),
                   ("POST", "/v2/orders", None, "buy")]
    assert leg("call")["exit_reason"] == "exit_now"


def test_cancel_failing_still_closes_and_logs(keys):
    d = Delta(fail={"bracket_entry", "attach"})
    e, w, by = opened(delta=d, real=True)
    d.fail.add("cancel")
    e.exit_leg(leg("put")["id"])
    p = leg("put")
    assert p["state"] == "closed" and any("cancel" in x[1] and "failed" in x[1] for x in p["sl_log"])


def test_bracket_legs_cancel_all_on_the_product_when_no_child_ids(keys):
    d = Delta()
    e, w, by = opened(delta=d, real=True)
    n = len(d.calls)
    e.set_switch("kill", True)
    assert d.by("DELETE", "/v2/orders/all", 12) == [{"product_id": 12, "cancel_stop_orders": True}]
    idx = [i for i, (m, p, b) in enumerate(d.calls[n:]) if b.get("product_id") == 12]
    assert d.calls[n + idx[0]][0] == "DELETE" and d.calls[n + idx[-1]][2]["side"] == "buy"


def test_delta_stop_fill_detected(keys):
    sent = []
    d = Delta(fail={"bracket_entry", "attach"})
    e, w, by = opened(delta=d, sent=sent, real=True)
    c = leg("call")
    d.orders[c["sl_order_ids"][0]].update({"state": "closed", "unfilled_size": 0, "average_fill_price": "210", "paid_commission": "0.6"})
    n = len(d.calls)
    e.step(T0 + 300)
    c = leg("call")
    assert c["state"] == "closed" and c["exit_reason"] == "stop_delta" and c["exit_px"] == 210
    assert c["fees_usd"] == pytest.approx(0.5 + 0.6) and c["pnl_usd"] == pytest.approx((68 - 210) - 1.1)
    assert ("DELETE", "/v2/orders", {"id": c["tp_order_ids"][0], "product_id": 12}) in d.calls[n:]      # the sibling target cancelled
    assert not [b for m, p, b in d.calls[n:] if m == "POST" and b.get("product_id") == 12]           # no app buy-back
    assert any("stop (Delta)" in s for s in sent) and leg("put")["state"] == "open"
    assert next(r for r in st.trades_view("all", 30, now=T0 + 400)["rows"] if r.get("side") == "call")["why"] == "stop (Delta)"


def test_delta_bracket_flat_position_detected_as_target(keys):
    d = Delta()
    e, w, by = opened(delta=d, real=True)
    w.set(CALL, 10.5, ask=11)
    e.step(T0 + 60)                                                                               # Delta holds the target: the app waits
    assert leg("call")["state"] == "open"
    d.pos = {"size": 0}
    e.step(T0 + 120)
    assert {t["exit_reason"] for t in st.legs()} == {"target_delta"}


def test_sl_edit_on_delta_ok_and_rejected(keys):
    d = Delta(fail={"bracket_entry", "attach"})
    e, w, by = opened(delta=d, real=True)
    c = leg("call")
    e.step(T0 + 30)                                                                               # the mark (69) is read
    with pytest.raises(ValueError, match="above the mark"):
        e.edit_sl(c["id"], 50)
    r = e.edit_sl(c["id"], 180)
    assert r == {"ok": True, "reason": None, "sl": 180}
    assert d.by("PUT", "/v2/orders", 12)[-1] == {"id": c["sl_order_ids"][0], "product_id": 12, "stop_price": "180", "size": 1000}
    assert leg("call")["stop_px"] == 180 and leg("call")["sl_log"][-1][1] == "SL 204 → 180 (Delta ✓)"
    d.fail.add("edit")
    r = e.edit_sl(c["id"], 170)
    assert r == {"ok": False, "reason": "edit_rejected", "sl": 180} and leg("call")["stop_px"] == 180
    assert leg("call")["sl_log"][-1][1] == "SL 180 → 170 rejected: edit_rejected"


def test_sl_edit_is_for_real_legs_only():
    e, w, by = opened()
    with pytest.raises(ValueError, match="REAL"):
        e.edit_sl(by["call"]["id"], 300)


def test_sl_edit_bracket_and_app_watch(keys):
    d = Delta()
    e, w, by = opened(delta=d, real=True)
    e.step(T0 + 30)
    assert e.edit_sl(leg("put")["id"], 150)["ok"]
    assert d.by("PUT", "/v2/orders/bracket", 22)[-1] == {"id": json.loads(leg("put")["entry_order_ids"])[0], "product_id": 22,
                                                         "bracket_stop_trigger_method": "mark_price", "bracket_stop_loss_price": "150",
                                                         "bracket_take_profit_price": "9.6"}


def test_sl_edit_app_watch_only_moves_the_app_sl(keys):
    d = Delta(fail={"bracket_entry", "attach", "stop"})
    e, w, by = opened(delta=d, real=True)
    e.step(T0 + 30)
    n = len(d.calls)
    assert e.edit_sl(leg("call")["id"], 120) == {"ok": True, "reason": None, "sl": 120}
    assert not [c for c in d.calls[n:] if c[0] == "PUT"] and leg("call")["sl_log"][-1][1] == "SL 204 → 120 (app)"
    w.set(CALL, 121, ask=122)
    e.step(T0 + 300)
    assert leg("call")["exit_reason"] == "stop"


def test_paper_never_calls_delta():
    d = Delta()
    e, w, by = opened(delta=d)
    w.set(CALL, 205, ask=206)
    e.step(T0 + 300)
    e.exit_all("exit_now")
    assert by["call"]["mode"] == "paper" and d.calls == [] and {t["state"] for t in st.legs()} == {"closed"}


def test_auth_error_on_entry_runs_on_paper_without_a_retry(keys):
    sent = []
    calls = []

    def http(method, url, headers, data):
        calls.append(url)
        return 401, {"success": False, "error": {"code": "ip_not_whitelisted_for_api_key"}}
    e = st.Strangle(None, client=feed.DeltaClient(get=World(), sleep=lambda s: None), private=lambda: dx.Client("k", "s", http=http),
                    notify=lambda k, t: sent.append(t) or True)
    on(real=True)
    out = e.step(T0 + 5)
    assert {t["mode"] for t in out["entries"]} == {"paper"} and len(calls) == 2                  # one try per leg, never retried
    assert st.state(e)["real_error"]["reason"] == "ip_not_whitelisted_for_api_key"


# --- Delta stops: the PE buyer (REAL) ------------------------------------------------------------------------------------------------

def pe_engine(delta, sent=None, world=None):
    w = world or PeWorld()
    e = pb.PeBuy(None, client=feed.DeltaClient(get=w, sleep=lambda s: None), private=lambda: dx.Client("k3y", "s3cret", http=delta, clock=lambda: PE_T0),
                 notify=(lambda key, text: sent.append(text) or True) if sent is not None else None)
    return e, w


def test_pebuy_sl_is_the_closer_of_minus_50_pct_and_the_max_loss():
    assert dx.levels_long(1240, 50, 1000, 1000, 50, 0.1) == (620, 1860)                       # −50 % ($620) is closer than $240
    assert dx.levels_long(1240, 50, 300, 1000, 50, 0.1) == (940, 1860)                        # $300 max loss on 1 BTC → $940
    assert dx.levels_long(100, 50, 1000, 1000, 50, 0.1)[0] == 50
    assert dx.levels_long(1, 99.99, 1000, 1000, 50, 0.5)[0] == 0.5                            # never under one tick
    assert dx.levels_short(68, 3, 15, 0.5) == (204, 10)


def test_pebuy_real_entry_sends_the_max_loss_sl(keys):
    pb.save_rules({"max_loss_usd": 300})
    d = Delta(buy_px=1240)
    e, w = pe_engine(d)
    pe_on(real=True)
    t = e.step(PE_T0)["entry"]
    body = d.by("POST", "/v2/orders", 202)[0]
    assert body["bracket_stop_loss_price"] == "940" and body["bracket_take_profit_price"] == "1860" and body["side"] == "buy"
    assert t["sl_mode"] == "bracket_entry" and t["delta_sl"] == 940
    v = pb.state(e)["positions"][0]
    assert v["sl_chip"] == "SL on Delta (bracket)" and v["delta_sl"] == 940 and v["sl_editable"]


def test_pebuy_fallbacks_and_app_watch_closes_at_the_sl(keys):
    sent = []
    d = Delta(fail={"bracket_entry", "attach", "stop"}, buy_px=1240, sell_px=600)
    e, w = pe_engine(d, sent)
    pe_on(real=True)
    t = e.step(PE_T0)["entry"]
    assert t["sl_mode"] == "app_watch" and any("SL not on Delta — app watching" in s for s in sent)
    assert pb.state(e)["positions"][0]["sl_alert"] == "SL not on Delta — app watching"
    w.set_opt(615, 600)
    e.step(PE_T0 + 300)
    x = pb.trades()[0]
    assert x["exit_reason"] == "stop" and x["exit_px"] == 600 and d.calls[-1][2]["side"] == "sell"


def test_pebuy_standalone_cancel_before_exit_and_delta_stop_fill(keys):
    d = Delta(fail={"bracket_entry", "attach"}, buy_px=1240)
    e, w = pe_engine(d)
    pe_on(real=True)
    t = e.step(PE_T0)["entry"]
    stops = [b for b in d.by("POST", "/v2/orders", 202) if "stop_order_type" in b]
    assert [(b["side"], b["stop_price"], b["reduce_only"]) for b in stops] == [("sell", "620", True), ("sell", "1860", True)]
    sl_id, tp_id = json.loads(t["sl_order_ids"])[0], json.loads(t["tp_order_ids"])[0]
    d.orders[sl_id].update({"state": "closed", "unfilled_size": 0, "average_fill_price": "615", "paid_commission": "0.4"})
    e.step(PE_T0 + 300)
    x = pb.trades()[0]
    assert x["exit_reason"] == "stop_delta" and x["exit_px"] == 615 and ("DELETE", "/v2/orders", {"id": tp_id, "product_id": 202}) in d.calls
    assert pb.trades_view("all", 30, now=PE_T0 + 400)["rows"][0]["why"] == "stop (Delta)"


def test_pebuy_exit_now_cancels_first_and_sl_edit(keys):
    d = Delta(fail={"bracket_entry", "attach"}, buy_px=1240, sell_px=1300)
    e, w = pe_engine(d)
    pe_on(real=True)
    t = e.step(PE_T0)["entry"]
    e.step(PE_T0 + 30)                                                                            # mark 1235
    with pytest.raises(ValueError, match="below the mark"):
        e.edit_sl(t["id"], 1300)
    assert e.edit_sl(t["id"], 800) == {"ok": True, "reason": None, "sl": 800}
    assert d.by("PUT", "/v2/orders", 202)[-1]["stop_price"] == "800"
    assert pb.trades()[0]["delta_sl"] == 800 and pb.trades()[0]["sl_log"][-1][1] == "SL 620 → 800 (Delta ✓)"
    d.fail.add("edit")
    assert e.edit_sl(t["id"], 900)["ok"] is False and pb.trades()[0]["delta_sl"] == 800
    n = len(d.calls)
    e.exit_all("exit_now", PE_T0 + 60)
    assert [c[0] for c in d.calls[n:]] == ["DELETE", "DELETE", "POST"] and pb.trades()[0]["exit_reason"] == "exit_now"


def test_pebuy_paper_never_calls_delta():
    d = Delta()
    e, w = pe_engine(d)
    pe_on()
    e.step(PE_T0)
    w.set_opt(1900, 1850)
    e.step(PE_T0 + 300)
    assert pb.trades()[0]["exit_reason"] == "target" and d.calls == []


def test_delta_stop_missing_is_replaced(keys):
    sent = []
    d = Delta()                                                       # bracket accepted, but no stop order is listed on Delta
    d.hide_stops = True
    e, w, by = opened(delta=d, sent=sent, real=True)
    e.step(T0 + 60)
    c = leg("call")
    assert c["sl_mode"] == "standalone" and c["sl_order_ids"]
    assert [b for m, p, b in d.calls if m == "POST" and b.get("stop_order_type") == "stop_loss_order" and b["side"] == "buy"]
    assert any("SL was missing on Delta" in s for s in sent)


def test_app_backup_closes_when_delta_stop_does_not_fire(keys):
    sent = []
    d = Delta()
    d.open_list = [{"id": 900, "stop_order_type": "stop_loss_order", "side": "buy"}]   # the stop "rests" but never fires
    e, w, by = opened(delta=d, sent=sent, real=True)
    c = leg("call")
    w.set(CALL, c["stop_px"] + 5, ask=c["stop_px"] + 6)
    e.step(T0 + 60)
    e.step(T0 + 65)
    assert leg("call")["state"] == "open"                             # under 10 s past the SL: Delta's stop gets its chance
    e.step(T0 + 71)
    c = leg("call")
    assert c["state"] == "closed" and c["exit_reason"] == "stop"
    assert any("app backup" in str(x) for x in c["sl_log"])
    assert any("Delta's stop did not fire" in s for s in sent)
