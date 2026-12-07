"""🧩 The options book (directional option BUYING) on a fake Kite world (NIFTY weekly contracts, Black-Scholes quotes off
a spot path, OI per strike, 1-minute index / futures candles): a full paper day (range -> bias -> chain score -> buy the
ATM CE -> to cost -> target), a bearish bias buys the ATM PE, each exit path (premium stop, to cost + trail, target,
time stop, VWAP, time exit, hard exit without quotes, kill switch), the hedge on vs off (legs and value), an entry after
11:00, a no-trade day, the daily loss limit, the flipped re-entry, the chain / size / event / gap / hold guards, the
switches, deposits, an old saved config with the removed spread keys, nothing held overnight."""

import json
from dataclasses import replace
from datetime import date, datetime, timedelta

import pytest

from backend.config import IST, AppConfig
from backend.database.models import get_db, upsert_candles
from backend.options import bias as bs
from backend.options import book, greeks
from backend.options import instruments as oi

DAY = date(2026, 11, 17)                      # a Tuesday; 2026-11-24 is a holiday, so the dump's expiry is the 25th
EXPIRY, NEXT = date(2026, 11, 25), date(2026, 12, 2)
PREV = {"date": "2026-11-16", "open": 24950.0, "high": 25080.0, "low": 24900.0, "close": 25000.0, "volume": 0}
FUT_TOKEN, LOT = 53000000, 75
BASIS = 40.0                                  # the fake future trades this much over the index


def minutes(start="09:15", end="15:40"):
    s, e = bs.hm(start), bs.hm(end)
    m = s.hour * 60 + s.minute
    while m <= e.hour * 60 + e.minute:
        yield f"{m // 60:02d}:{m % 60:02d}"
        m += 1


def at(hhmm: str, day: date = DAY) -> datetime:
    return datetime.combine(day, bs.hm(hhmm), tzinfo=IST).replace(second=5)


def path(points: dict):
    """A spot path from {'HH:MM': level, ...}: the level holds from its minute until the next point; before the first
    point the range alternates 25000 / 25100."""
    keys = sorted(points)

    def spot(t):
        lvl = None
        for k in keys:
            if t >= k:
                lvl = points[k]
        if lvl is None:
            return 25000.0 if int(t[3:5]) % 2 else 25100.0
        return float(lvl)
    return spot


def oi_default(strike, kind, t):
    """Puts: a wall at 24800, more OI than calls (PCR > 1.1), building after 9:30 near the money; calls: a wall at
    25300, flat."""
    if kind == "PE":
        base = 300000 if strike == 24800 else 100000
        return base + (20000 if t >= "09:31" and 24600 <= strike <= 25700 else 0)
    return 350000 if strike == 25300 else 80000


class World:
    """The fake Kite: instruments(), quote() (Black-Scholes off the spot path at the current minute), historical_minute()."""

    def __init__(self, spot, oi_fn=oi_default, iv=0.12, vix=14.0, expiry=EXPIRY, nxt=NEXT, day=DAY, has_token=True, basis=BASIS):
        self.spot, self.oi_fn, self.iv, self.vix, self.expiry, self.nxt, self.day = spot, oi_fn, iv, vix, expiry, nxt, day
        self.basis = basis
        self.has_token = has_token
        self.now = "09:15"
        self.calls = {"quote": 0, "minute": 0, "instruments": 0}
        self.by_symbol = {}
        for e in (expiry, nxt):
            for k in range(23000, 27050, 50):
                for kind in ("CE", "PE"):
                    sym = f"NIFTY{e:%y%b%d}{k}{kind}".upper()
                    self.by_symbol[sym] = {"expiry": e, "strike": float(k), "type": kind}

    def instruments(self, exchange):
        self.calls["instruments"] += 1
        rows = [{"instrument_token": 1000 + i, "tradingsymbol": s, "name": "NIFTY", "expiry": v["expiry"], "strike": v["strike"],
                 "instrument_type": v["type"], "segment": "NFO-OPT", "lot_size": LOT} for i, (s, v) in enumerate(sorted(self.by_symbol.items()))]
        rows.append({"instrument_token": FUT_TOKEN, "tradingsymbol": "NIFTY26NOVFUT", "name": "NIFTY", "expiry": self.expiry, "strike": 0,
                     "instrument_type": "FUT", "segment": "NFO-FUT", "lot_size": LOT})
        rows.append({"instrument_token": FUT_TOKEN + 1, "tradingsymbol": "NIFTY26DECFUT", "name": "NIFTY", "expiry": self.nxt, "strike": 0,
                     "instrument_type": "FUT", "segment": "NFO-FUT", "lot_size": LOT})
        rows.append({"instrument_token": 7, "tradingsymbol": "BANKNIFTY26NOV55000CE", "name": "BANKNIFTY", "expiry": self.expiry, "strike": 55000,
                     "instrument_type": "CE", "segment": "NFO-OPT", "lot_size": 30})
        rows.append({"instrument_token": 8, "tradingsymbol": "NIFTY25OCT25000CE", "name": "NIFTY", "expiry": self.day - timedelta(days=30), "strike": 25000,
                     "instrument_type": "CE", "segment": "NFO-OPT", "lot_size": LOT})
        return rows

    def T(self, t):
        return greeks.time_to_expiry(oi.sessions_to_expiry(self.expiry, self.day), bs.hm(t))

    def premium(self, strike, kind, t=None):
        t = t or self.now
        return round(greeks.price(self.spot(t), strike, self.T(t), self.iv, kind), 2)

    def quote(self, keys):
        self.calls["quote"] += 1
        out = {}
        for k in keys:
            if k == "NSE:NIFTY 50":
                out[k] = {"last_price": self.spot(self.now)}
            elif k == "NSE:INDIA VIX":
                out[k] = {"last_price": self.vix}
            else:
                v = self.by_symbol.get(k.split(":", 1)[1])
                if not v or v["expiry"] != self.expiry:
                    continue
                px = self.premium(v["strike"], v["type"])
                out[k] = {"last_price": max(0.05, px - 0.25), "oi": self.oi_fn(v["strike"], v["type"], self.now),
                          "depth": {"buy": [{"price": max(0.05, px - 0.5)}], "sell": [{"price": px + 0.5}]}}
        return out

    def historical_minute(self, token, start, end):
        """Complete 1-minute bars from 9:15 to the minute before now (index: the spot; future: spot + BASIS, volume)."""
        self.calls["minute"] += 1
        rows = []
        for t in minutes("09:15", "15:29"):
            if t >= self.now:
                break
            px = self.spot(t) + (self.basis if token == FUT_TOKEN else 0.0)
            rows.append({"date": datetime.combine(self.day, bs.hm(t), tzinfo=IST), "open": px, "high": px, "low": px, "close": px,
                         "volume": 1000 if token == FUT_TOKEN else 0})
        return rows


def cfg_for(**opts) -> AppConfig:
    """The saved defaults with overrides."""
    c = AppConfig()
    c.options = replace(c.options, **opts)
    return c


cfg_new = cfg_for


def seed_prev_day():
    with get_db() as conn:
        upsert_candles(conn, oi.INDEX_TOKEN, [PREV])


def run_day(cfg, w, start="09:15", end="15:40", until=None, day=DAY):
    """Tick every minute; `until(st)` stops the day early. Returns the state."""
    st = None
    for t in minutes(start, end):
        w.now = t
        book.tick(cfg, w, at(t, day))
        st = book._state()
        if until and until(st):
            break
    return st


def tl(st):
    return [x["text"] for x in st["day"]["timeline"]]


@pytest.fixture
def prev():
    seed_prev_day()


BULL = {"09:30": 25050, "09:45": 25150, "09:55": 25250, "10:05": 25400, "10:30": 25450}
FLAT = {"09:30": 25050, "09:45": 25150}                       # a bias at 9:50, then nothing moves
closed = lambda s: s["day"]["closed"]


# --- a full paper day: range -> bias -> chain -> buy the ATM CE -> to cost -> target ------------------------------------

def test_full_paper_day_target(prev):
    cfg = cfg_for()
    w = World(path(BULL))
    st = run_day(cfg, w)
    d = st["day"]
    assert d["range"] == {"high": 25100.0, "low": 25000.0, "bars": 15} and d["prev"]["high"] == 25080.0 and d["gap_pct"] == 0.0
    assert d["expiry"] == EXPIRY.isoformat() and d["sessions"] == 5 and d["lot_size"] == LOT
    assert d["bias"] == "BULLISH" and d["bias_at"] == "9:50 AM" and d["checked"][0] == "09:45" and len(d["checks"]) == 20
    assert d["score"] == 3 and "→ 3/3" in d["chain_line"]
    assert [s["name"] for s in d["steps"]] == ["Opening range", "VWAP (futures)", "Previous day", "Option chain"] and all(s["ok"] for s in d["steps"])
    trades = book.trades()
    assert len(trades) == 1 and d["trades"] == 1 and st["open"] is None
    t = trades[0]
    assert t["bias"] == "BULLISH" and t["strategy"] == "buy" and t["bought"]["type"] == "CE" and t["bought"]["strike"] == 25150.0 and t["hedge"] is None   # ATM, plain buy
    assert t["lots"] == 2 and t["qty"] == 150 and t["bought"]["entry"] == pytest.approx(w.premium(25150, "CE", "09:50") + 1, abs=0.01) and t["entry"] == t["bought"]["entry"]
    assert t["why"] == "target" and t["exit"] >= t["entry"] * 1.5 and t["net"] > 0 and t["be_active"] is True and t["in"] == "9:50 AM" and t["out"] == "10:05 AM"
    assert t["net"] == pytest.approx((t["exit"] - t["entry"]) * 150 - t["charges"], abs=0.01) and t["charges"] > 40
    assert any("stop to cost, trailing 20 pts" in x for x in tl(st)) and any(x.startswith("target · sold 25,150 CE") for x in tl(st))
    assert any(x.startswith("bought 25,150 CE @ ") and "stop " in x and "target " in x for x in tl(st))
    assert d["status"] == "done" and d["why"] == "target" and "summary" in d["done"] and "close_snap" in d["done"]
    row = book.days()[0]
    assert row["bias"] == "BULLISH" and row["strikes"] == "25,150 CE" and row["result"] == "target" and row["pnl"] == t["net"] and row["lots"] == 2
    assert st["cash"] == pytest.approx(300000 + t["net"], abs=0.01)
    assert [a["kind"] for a in st["alerts"]] == ["entry", "exit", "summary"] and all(a["tag"] == "paper" for a in st["alerts"])


def test_bearish_bias_buys_the_atm_pe(prev):
    st = run_day(cfg_for(), World(path({"09:30": 25050, "09:45": 24950, "09:55": 24800})), until=lambda s: s["open"])
    o = st["open"]
    assert o["bias"] == "BEARISH" and o["bought"]["type"] == "PE" and o["bought"]["strike"] == 24800.0 and o["bought"]["side"] == "BUY" and o["hedge"] is None


# --- each exit path ---------------------------------------------------------------------------------------------------

def test_premium_stop(prev):
    st = run_day(cfg_for(), World(path({"09:30": 25050, "09:45": 25150, "09:51": 24900})), until=closed)
    t = book.trades()[0]
    assert t["why"] == "premium stop" and t["label"] == "premium stop" and t["out"] == "9:51 AM" and t["exit"] <= t["entry"] * 0.75 and t["net"] < 0
    assert st["day"]["realised"] == t["net"] and st["open"] is None and t["be_active"] is False


def test_to_cost_then_trail_stop(prev):
    """+25% arms the stop at cost, then it trails 20 pts under the high; the premium falls back -> a trail stop above cost."""
    st = run_day(cfg_for(), World(path({"09:30": 25050, "09:45": 25150, "09:55": 25250, "10:05": 25170})), until=closed)
    t = book.trades()[0]
    assert t["be_active"] and t["why"] == "trail stop" and t["label"] == "trail stop" and t["out"] == "10:05 AM" and t["be_t"] == "9:55 AM"
    assert t["high"] >= t["entry"] * 1.25 and t["exit"] >= t["entry"] - 1 and t["exit"] < t["high"] - 20
    assert any("stop to cost, trailing 20 pts" in x for x in tl(st))


def test_price_exit_rules_are_pure():
    o = {"entry": 100.0, "high": 100.0, "be_active": False, "gained": False, "trail_pts": 20.0, "time_stop_min": 30, "stop_premium": 75.0,
         "be_at": 125.0, "target_value": 150.0, "time_stop_at": 110.0}
    assert book.price_exit(dict(o), 76.0, 5) is None and book.price_exit(dict(o), 75.0, 5) == "premium stop"
    assert book.price_exit(dict(o), 150.0, 5) == "target" and book.price_exit(dict(o), 105.0, 30) == "time stop"
    x = dict(o)
    assert book.price_exit(x, 112.0, 10) is None and x["gained"] and book.price_exit(x, 100.5, 31) is None      # +10% seen: no time stop
    x = dict(o)
    assert book.price_exit(x, 125.0, 10) is None and x["be_active"] and x["stop_premium"] == 105.0            # at +25%: max(cost, 125 - 20)
    assert book.price_exit(x, 140.0, 12) is None and x["stop_premium"] == 120.0 and x["high"] == 140.0        # trails the high
    assert book.price_exit(x, 130.0, 13) is None and x["stop_premium"] == 120.0                                # never moves down
    assert book.price_exit(x, 119.0, 14) == "trail stop"
    x = dict(o)
    assert book.price_exit(x, 126.0, 10) is None and x["stop_premium"] == 106.0
    x = {**o, "be_active": True, "high": 110.0, "stop_premium": 100.0}
    assert book.price_exit(x, 100.0, 40) == "trail stop"                                                       # at cost


def test_time_stop(prev):
    """Not +10% within 30 minutes -> out (a flat day; the futures VWAP stays under the index so no VWAP exit)."""
    st = run_day(cfg_for(reentry_same_bias=False), World(path(FLAT), basis=0.0), until=closed)
    t = book.trades()[0]
    assert t["why"] == "time stop" and t["in"] == "9:50 AM" and t["out"] == "10:20 AM" and t["label"] == "time stop" and st["open"] is None


def test_vwap_stop(prev):
    st = run_day(cfg_for(), World(path({"09:30": 25050, "09:45": 25150, "09:51": 25080})), until=closed)
    t = book.trades()[0]
    assert t["why"] == "vwap stop" and t["label"] == "VWAP stop" and t["out"] == "9:55 AM"
    assert t["exit"] > t["entry"] * 0.75 and st["day"]["vwap"] > 25080


def test_vwap_exit_switch_gates_the_vwap_branch(prev):
    cfg = cfg_for(vwap_exit=False, time_stop_min=0)
    w = World(path({"09:30": 25050, "09:45": 25150, "09:51": 25080}))
    st = run_day(cfg, w, end="10:30")
    o = st["open"]
    assert o is not None and o["vwap_checked"] == [] and o["vwap_exit"] is False and o["exits"].endswith("VWAP off") and book.trades() == []
    sw = book.set_switches(cfg, vwap_exit=True)                    # switched back on: the next 5-minute close is tested
    assert sw["vwap_exit"] is True and cfg.options.vwap_exit is True
    run_day(cfg, w, start="10:31", until=closed)
    assert book.trades()[0]["why"] == "vwap stop" and book.trades()[0]["out"] == "10:35 AM"


def test_time_exit_flat_day(prev):
    cfg = cfg_for(time_stop_min=0)                                 # the time stop off: held to 3:10 PM
    st = run_day(cfg, World(path(FLAT), basis=0.0))
    t = book.trades()[0]
    assert t["why"] == "time exit" and t["out"] == "3:10 PM" and st["open"] is None and "time_exit" in st["day"]["done"]
    assert book.days()[0]["result"] == "time exit" and st["day"]["status"] == "done"


def test_hard_exit_without_quotes_nothing_held_overnight(prev):
    cfg = cfg_for(time_stop_min=0)
    w = World(path(FLAT), basis=0.0)
    run_day(cfg, w, end="15:05")
    w.has_token = False                                            # the login died before the time exit
    st = run_day(cfg, w, start="15:06", end="15:40")
    t = book.trades()[0]
    assert t["why"] == "hard exit" and t["est"] is True and t["out"] == "3:20 PM" and st["open"] is None
    assert any("retrying" in x for x in tl(st)) and any("last known mid" in x for x in tl(st)) and "summary" in st["day"]["done"]
    nxt = DAY + timedelta(days=1)
    w.has_token, w.day = True, nxt
    w.now = "09:15"
    book.tick(cfg, w, at("09:15", nxt))
    st = book._state()
    assert st["day"]["date"] == nxt.isoformat() and st["open"] is None and st["day"]["trades"] == 0 and st["last_day"]["day"] == DAY.isoformat()


def test_kill_switch_closes_at_once(prev):
    cfg = cfg_for()
    w = World(path(FLAT))
    st = run_day(cfg, w, until=lambda s: s["open"])
    assert st["open"]
    res = book.set_killed(True, cfg, w, at("10:00"))
    assert res["killed"] and res["closed"]["why"] == "kill" and book._state()["open"] is None and book.killed()
    w.now = "10:05"
    book.tick(cfg, w, at("10:05"))
    assert book._state()["day"]["trades"] == 1
    book.set_killed(False, cfg)
    assert not book.killed() and book.summary(cfg)["guards"]["kill"] is False


# --- the hedge switch -------------------------------------------------------------------------------------------------

def test_hedge_off_is_a_plain_buy_and_on_sells_200_pts_further_out(prev):
    assert AppConfig().options.hedge is False and AppConfig().options.hedge_points == 200
    w = World(path(BULL))
    o = run_day(cfg_for(), w, until=lambda s: s["open"])["open"]
    assert o["hedge"] is None and o["entry"] == o["bought"]["entry"] and o["debit_rs"] == pytest.approx(o["entry"] * 150, abs=0.01)
    v = book.summary(cfg_for(), at("09:50"))["open"]
    assert len(v["legs"]) == 1 and v["legs"][0]["side"] == "BUY" and v["footer"].startswith("premium paid ₹") and not v["hedged"]
    book.reset()
    with get_db() as conn:
        conn.execute("DELETE FROM options_trades")
    cfg = cfg_for(hedge=True)
    w = World(path(BULL))
    st = run_day(cfg, w, until=lambda s: s["open"])
    o = st["open"]
    assert o["bought"]["strike"] == 25150.0 and o["hedge"]["strike"] == 25350.0 and o["hedge"]["type"] == "CE" and o["hedge"]["side"] == "SELL"
    assert o["hedge"]["entry"] == pytest.approx(w.premium(25350, "CE", "09:50") - 1, abs=0.01)
    assert o["entry"] == pytest.approx(o["bought"]["entry"] - o["hedge"]["entry"], abs=0.01) and o["worst_case"] == pytest.approx(o["entry"] * 150, abs=0.01)
    assert o["stop_premium"] == pytest.approx(o["entry"] * 0.75, abs=0.01) and o["target_value"] == pytest.approx(o["entry"] * 1.5, abs=0.01)
    assert any("sold hedge 25,350 CE @ " in x and "net " in x for x in tl(st))
    v = book.summary(cfg, at("09:50"))
    assert [x["side"] for x in v["open"]["legs"]] == ["BUY", "SELL"] and v["open"]["footer"].startswith("net debit ₹") and v["margin"]["hedged"]
    st = run_day(cfg, w, start="09:51")                            # the value is the pair's: bought - sold
    t = book.trades()[0]
    assert t["hedge"]["exit"] is not None and t["exit"] == pytest.approx(t["bought"]["exit"] - t["hedge"]["exit"], abs=0.01)
    assert t["net"] == pytest.approx((t["exit"] - t["entry"]) * 150 - t["charges"], abs=0.01) and t["why"] == "target"


# --- entries ----------------------------------------------------------------------------------------------------------

def test_entry_after_11_is_allowed(prev):
    st = run_day(cfg_for(), World(path({"09:30": 25050, "13:25": 25300})), end="13:40")
    o = st["open"]
    assert o is not None and o["opened_t"] == "1:30 PM" and o["bought"]["strike"] == 25300.0 and st["day"]["trades"] == 1
    assert book.summary(cfg_for(), at("13:40"))["guards"]["window"] == {"start": "9:45 AM", "end": "3:10 PM", "open": True}


def test_no_trade_day(prev):
    st = run_day(cfg_for(), World(path({"09:30": 25050})))
    d = st["day"]
    assert d["bias"] is None and d["status"] == "no_trade" and d["why"] == "no break by 3:10 PM" and book.trades() == []
    assert any(x.startswith("no trade today") for x in tl(st)) and [a["kind"] for a in st["alerts"]] == ["no_trade", "summary"]
    assert d["checked"][0] == "09:45" and d["checked"][-1] == "15:05" and len(d["checked"]) == 65
    assert book.days()[0]["result"] == "no break by 3:10 PM"


def test_daily_loss_limit_blocks_the_reentry(prev):
    cfg = cfg_for(daily_loss_pct=0.5)                              # Rs 1,500: the first stop uses it up
    st = run_day(cfg, World(path({"09:30": 25050, "09:45": 25150, "09:51": 24900, "10:00": 24850})), end="11:05")
    d = st["day"]
    assert d["trades"] == 1 and book.trades()[0]["why"] == "premium stop" and any("BEARISH · no entry · daily loss limit" in x for x in tl(st))
    g = book.summary(cfg, at("11:05"))["guards"]["daily_loss"]
    assert g["hit"] and g["limit"] == 1500.0 and g["used"] >= 1500


def test_reentry_on_a_flipped_bias_buys_the_pe(prev):
    cfg = cfg_for(daily_loss_pct=10.0)
    st = run_day(cfg, World(path({"09:30": 25050, "09:45": 25150, "09:51": 24900, "10:00": 24850})), until=lambda s: s["day"]["trades"] == 2)
    ts = sorted(book.trades(), key=lambda t: t["n"])
    o = st["open"]
    assert ts[0]["bought"]["type"] == "CE" and o["bias"] == "BEARISH" and o["bought"]["type"] == "PE" and o["kind"] == "flip" and o["n"] == 2
    assert any(x.startswith("re-entry · flipped bias · bought ") for x in tl(st))


def test_same_bias_needs_the_switch(prev):
    st = run_day(cfg_for(reentry_same_bias=False), World(path({"09:30": 25050, "09:45": 25150, "09:51": 24900, "10:00": 25200})), end="10:30")
    assert st["day"]["trades"] == 1 and any("re-entry only on a flipped bias" in x for x in tl(st))


def test_chain_disagrees_no_trade(prev):
    def oi_bear(strike, kind, t):
        if kind == "PE":
            return 120000 if strike == 25100 else 50000
        return (400000 if strike == 25300 else 200000) + (20000 if t >= "09:31" else 0)
    st = run_day(cfg_for(), World(path(FLAT), oi_fn=oi_bear), end="10:00")
    d = st["day"]
    assert d["bias"] == "BULLISH" and d["score"] == 0 and d["trades"] == 0 and book.trades() == []
    assert any("chain disagrees" in x for x in tl(st)) and [a["kind"] for a in st["alerts"]] == ["chain_disagrees"]


def test_score_one_halves_to_zero_lots_and_vix_halves(prev):
    def oi_pcr_only(strike, kind, t):
        return (200000 if strike == 25100 else 130000) if kind == "PE" else (200000 if strike == 25300 else 100000)
    st = run_day(cfg_for(), World(path(FLAT), oi_fn=oi_pcr_only, vix=24.0), end="10:00")
    d = st["day"]
    assert d["score"] == 1 and d["trades"] == 0 and "VIX 24.0 > 20 · half size" in d["size_note"] and "chain score 1 · half size" in d["size_note"]
    assert any(a["kind"] == "vix_half" for a in st["alerts"]) and any(a["kind"] == "no_trade_size" for a in st["alerts"])


def test_event_day_gap_and_hold_block_entries(prev):
    cfg = cfg_for(event_days=f"{DAY.isoformat()}, 2026-12-05")
    st = run_day(cfg, World(path(FLAT)), end="10:00")
    assert st["day"]["trades"] == 0 and any("no entry · event day" in x for x in tl(st)) and [a["kind"] for a in st["alerts"]] == ["event_day"]
    book.reset()
    with get_db() as conn:
        upsert_candles(conn, oi.INDEX_TOKEN, [{**PREV, "close": 24950.0}])
    st = run_day(cfg_for(max_gap_pct=0.15), World(path(FLAT)), end="10:00")
    assert st["day"]["trades"] == 0 and any("gap +0.20% > 0.15%" in x for x in tl(st))
    book.reset()
    cfg = cfg_for()
    book.hold_today(cfg, at("09:16"))
    st = run_day(cfg, World(path(FLAT)), end="10:00")
    assert st["day"]["hold"] and st["day"]["trades"] == 0 and any("no entry · hold today" in x for x in tl(st))


def test_switches_and_real_refused(prev):
    cfg = cfg_for()
    with pytest.raises(ValueError, match="not wired"):
        book.set_switches(cfg, real=True)
    sw = book.set_switches(cfg, enabled=False)
    assert sw == {"paper": True, "real": False, "enabled": False, "vwap_exit": True, "reentry_same_bias": True, "hedge": False,
                  "killed": False, "real_allowed": False, "real_note": "no webhook yet · stays off"}
    st = run_day(cfg, World(path(FLAT)), end="10:00")
    assert st["day"]["trades"] == 0 and any("switched off" in x for x in tl(st))
    assert book.set_switches(cfg, enabled=True, paper=False)["paper"] is False and cfg.options.real is False
    assert book.set_switches(cfg, hedge=True)["hedge"] is True and cfg.options.hedge is True


def test_no_login_records_no_data_once(prev):
    st = run_day(cfg_for(), World(path(FLAT), has_token=False))
    d = st["day"]
    assert d["no_data"] and d["status"] == "no_data" and d["why"] == "no data · Kite login missing" and d["trades"] == 0
    assert [a["kind"] for a in st["alerts"]] == ["no_data", "summary"] and sum(x.startswith("no data") for x in tl(st)) == 1


def test_close_now_capital_and_summary_shape(prev):
    cfg = cfg_for()
    with pytest.raises(ValueError):
        book.close_now(cfg, None, at("09:16"))
    w = World(path(FLAT))
    st = run_day(cfg, w, until=lambda s: s["open"])
    s = book.summary(cfg, at("09:50"))
    assert {"started", "capital", "cash", "equity", "net", "return", "mtm_today", "switches", "settings", "today", "guards", "margin", "cards",
            "open", "bias", "chain", "rules", "days", "trades", "alerts", "deposits", "curve", "contracts"} <= set(s)
    o = s["open"]
    assert o["bias"] == "BULLISH" and o["legs"][0]["leg"] == "bought" and "time exit 3:10 PM" in o["footer"] and o["lots"] == 2
    assert s["margin"]["est"] == o["debit_rs"] and s["margin"]["worst_case"] == o["worst_case"] == pytest.approx(o["entry"] * 150, abs=0.01)
    assert s["margin"]["sessions_to_expiry"] == 5 and s["margin"]["lot_size"] == LOT and not s["margin"]["planned"]
    assert s["today"]["status"] == "open" and s["today"]["schedule"][1]["t"] == "9:45 AM–3:10 PM" and s["guards"]["window"]["open"]
    assert len(s["rules"]) == 9 and "BUY the ATM CE" in s["rules"][0] and s["rules"][1].startswith("Bias 9:45 AM–3:10 PM")
    assert s["rules"][5] == ("Exits: premium −25% · to cost at +25%, then trail 20 pts · target +50% · time stop 30 min / +10% · "
                             "2 5-minute closes back through VWAP in a row, or one 10 pts through · 3:10 PM time exit · 3:20 PM hard exit")
    assert not any(x in " ".join(s["rules"]) for x in ("11:00", "1:00 PM", "afternoon", "credit", "spread"))
    r = book.set_capital(cfg, 350000)
    assert r["delta"] == 50000.0 and book._state()["cash"] == pytest.approx(st["cash"] + 50000, abs=0.01)
    res = book.close_now(cfg, w, at("09:52"))
    assert res["trade"]["why"] == "closed by you" and book._state()["open"] is None
    s2 = book.summary(cfg, at("09:53"))
    assert s2["open"] is None and s2["today"]["status"] == "closed" and s2["realised_today"] == res["trade"]["net"]
    assert s2["equity"] == pytest.approx(350000 + res["trade"]["net"], abs=0.01) and s2["trades"][0]["label"] == "closed by you"
    assert s2["today"]["hint"].startswith("re-entry possible until 3:10 PM")
    assert s2["margin"]["planned"] and s2["margin"]["premium"] > 0 and s2["margin"]["est"] == pytest.approx(s2["margin"]["premium"] * LOT * 2, abs=0.5)


def test_steps_and_due_are_pure():
    cfg = cfg_for()
    st = book._new(cfg, DAY.isoformat())
    st["day"] = book._new_day(st, DAY.isoformat())
    assert book.steps(at("09:16"), cfg, st) == ["contracts"]
    st["day"]["done"] = ["contracts", "range"]
    assert book.steps(at("09:44"), cfg, st) == [] and book.steps(at("09:45"), cfg, st) == ["bias"] and book.steps(at("13:02"), cfg, st) == ["bias"]
    assert book.steps(at("15:06"), cfg, st) == ["bias"] and book.steps(at("15:10"), cfg, st) == ["no_trade"]     # no entry at the time exit
    st["day"]["status"] = "open"
    st["open"] = {"n": 1}
    st["day"]["checked"] = ["12:00"]
    assert book.steps(at("12:00"), cfg, st) == ["mtm"] and book.steps(at("15:10"), cfg, st) == ["mtm", "time_exit"]
    assert book.steps(at("15:21"), cfg, st) == ["mtm", "time_exit", "hard_exit"] and book.steps(at("15:21"), cfg, st, is_killed=True)[:1] == ["kill_exit"]
    assert book.steps(at("15:35"), cfg, st) == ["mtm", "time_exit", "hard_exit", "close_snap"]
    st["open"] = None
    assert book.steps(at("15:36"), cfg, st) == ["close_snap", "summary"]
    assert book.due(at("09:15"), cfg, set(), True, None) == []
    book.start(cfg)
    assert book.due(at("09:15"), cfg, set(), True, None) == ["options_tick"] and book.due(at("09:15"), cfg, set(), False, None) == []
    assert book.due(at("15:41"), cfg, set(), True, None) == []
    cfg.options.paper = False
    assert book.due(at("10:00"), cfg, set(), True, None) == []
    st = book._state()
    st["open"] = {"n": 1}
    book._save(st)
    assert book.due(at("10:00"), cfg, set(), True, None) == ["options_tick"]


def test_lots_and_charges():
    c = cfg_for().options
    assert book.lots_for(c, 300000, 14.0, 3, False) == (2, [])
    assert book.lots_for(c, 300000, 24.0, 3, False)[0] == 1 and book.lots_for(c, 150000, 14.0, 1, False)[0] == 0
    assert book.lots_for(c, 300000, 14.0, 2, True) == (1, ["PCR crowded · half size"])
    sell, buy = book.charges(100 * 75, sell=True), book.charges(100 * 75, sell=False)
    assert sell == pytest.approx(20 + 7.5 + 3.7125 + 0.0075 + 0.18 * 23.7125, abs=0.01) and buy == pytest.approx(20 + 3.7125 + 0.0075 + 0.18 * 23.7125 + 0.225, abs=0.01)


def test_nothing_deleted_old_spread_rows_stay_readable(prev):
    """A credit-spread row of the old book stays in options_trades and reads in the views next to the buys."""
    old = {"day": "2026-11-10", "n": 1, "bias": "BULLISH", "lots": 1, "qty": 75, "sold": {"strike": 24800.0, "type": "PE", "entry": 40.0, "exit": 20.0},
           "hedge": {"strike": 24550.0, "type": "PE", "entry": 10.0, "exit": 5.0}, "credit": 30.0, "cost": 15.0, "net": 1000.0, "why": "target", "label": "target",
           "in": "9:50 AM", "out": "11:00 AM", "expiry": "2026-11-11"}
    with get_db() as conn:
        conn.execute("INSERT INTO options_trades (day, payload) VALUES (?, ?)", (old["day"], json.dumps(old)))
        conn.execute("INSERT INTO options_days (day, payload) VALUES (?, ?)", (old["day"], json.dumps({"day": old["day"], "trades": 1, "pnl": 1000.0,
                                                                                                         "strikes": "24,800 PE / 24,550 PE", "credit": 30.0, "result": "target"})))
    run_day(cfg_for(), World(path(BULL)))
    s = book.summary(cfg_for(), at("16:00"))
    assert [t["day"] for t in s["trades"]] == [DAY.isoformat(), "2026-11-10"] and s["trades"][1]["credit"] == 30.0
    assert [d["day"] for d in s["days"]] == [DAY.isoformat(), "2026-11-10"] and book.strikes_of(old) == "24,800 PE / 24,550 PE"
    with get_db() as conn:
        assert conn.execute("SELECT COUNT(*) FROM options_trades").fetchone()[0] == 2


def test_old_saved_config_with_removed_keys_still_loads():
    from backend.config import load_config
    from backend.database.models import set_setting
    old = {"capital": 400000.0, "hedge_points": 250, "max_delta": 0.3, "min_premium": 20.0, "otm_pct": 1.0, "stop_pct": 100.0, "stop_pct_expiry": 70.0,
           "be_after_pct": 40.0, "target_pct": 60.0, "window_end": "11:00", "reentry_late": True, "reentry_until": "13:00", "afternoon_sell": True,
           "afternoon_time": "13:30", "afternoon_max_range_pct": 0.6, "margin_per_lot": 52000.0, "vwap_exit": False, "max_trades_day": 3}
    with get_db() as conn:
        set_setting(conn, "config.options", json.dumps(old))
    c = load_config().options
    assert c.capital == 400000.0 and c.vwap_exit is False and c.max_trades_day == 3                  # kept
    assert (c.stop_pct, c.be_after_pct, c.target_pct, c.hedge_points, c.hedge) == (25.0, 25.0, 50.0, 200, False)    # the spread-era exits reset once
    assert not hasattr(c, "afternoon_sell") and not hasattr(c, "window_end") and not hasattr(c, "stop_pct_expiry")
    c.stop_pct = 30.0
    from backend.config import AppConfig as A
    cfg = A()
    cfg.options = c
    from backend.config import save_config
    save_config(cfg)
    assert load_config().options.stop_pct == 30.0                                                     # once only: a later change sticks
