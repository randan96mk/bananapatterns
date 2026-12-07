"""🧩 Report as if · exit rules: closed option buys replayed on seeded chain snapshots under the saved rule, −25/+50 only,
−30/+60 + VWAP and −20/+40 only. A tighter stop exits on a dip the others survive; the time stop; to cost + trail; the
target; a real VWAP exit kept only by a rule with VWAP on (at its real time and fills); the hedge's pair value; the
time exit; the charges; days without snapshots and old credit-spread rows skipped; the API shape and the days param."""

import json
from datetime import date, datetime, timedelta

import pytest

from backend.config import IST, AppConfig
from backend.database.models import get_db
from backend.options import asif, chain
from backend.options.book import charges

DAY = "2026-11-10"
EXPIRY = "2026-11-17"
TODAY = date(2026, 11, 17)
QTY = 75


def hm_range(start: str, end: str, step: int = 5):
    s = int(start[:2]) * 60 + int(start[3:])
    e = int(end[:2]) * 60 + int(end[3:])
    while s <= e:
        yield f"{s // 60:02d}:{s % 60:02d}"
        s += step


def seed_snaps(day: str, bought_fn, hedge_fn=None, start="09:55", end="15:10", kind="live", no_bid_at=None):
    """One snapshot every 5 minutes: the bought 25,100 CE (and the 25,300 CE hedge) with bid / ask = mid ∓ 0.5, one strike
    nobody holds and the other type (never read)."""
    for t in hm_range(start, end):
        ts = f"{day}T{t}:05+05:30"
        legs = [(25100.0, bought_fn), (25200.0, lambda _t: 99.0)] + ([(25300.0, hedge_fn)] if hedge_fn else [])
        rows = []
        for k, f in legs:
            m = f(t)
            if t == no_bid_at and k == 25100.0:
                rows.append({"strike": k, "type": "CE", "ltp": m, "bid": None, "ask": m + 0.5})       # no bid: the last price is the mid
            else:
                rows.append({"strike": k, "type": "CE", "ltp": m - 0.25, "bid": m - 0.5, "ask": m + 0.5})
        rows.append({"strike": 25100.0, "type": "PE", "ltp": 500.0, "bid": 499.0, "ask": 501.0})
        chain.snapshot(day, kind, EXPIRY, rows, 25100.0, ts)


def add_trade(day=DAY, why="premium stop", net=-2000.0, opened="09:50:05", closed="10:00:05", bought_exit=74.0, hedge=None, **kw):
    entry = 100.0 - (hedge["entry"] if hedge else 0.0)
    t = {"day": day, "n": 1, "bias": "BULLISH", "strategy": "buy", "expiry": EXPIRY, "sessions": 3, "lots": 1, "lot_size": QTY, "qty": QTY,
         "bought": {"strike": 25100.0, "type": "CE", "entry": 100.0, "exit": bought_exit}, "hedge": hedge, "entry": entry,
         "net": net, "why": why, "label": why, "opened_at": f"{day}T{opened}+05:30", "closed_at": f"{day}T{closed}+05:30", "in": "9:50 AM", **kw}
    with get_db() as conn:
        conn.execute("INSERT INTO options_trades (day, payload) VALUES (?, ?)", (day, json.dumps(t)))
    return t


def cfg(stop_pct=25.0, target_pct=50.0, vwap=True) -> AppConfig:
    c = AppConfig()
    c.options.stop_pct, c.options.target_pct, c.options.vwap_exit = stop_pct, target_pct, vwap
    return c


def net_of(b_mid, h_mid=None, b_in=100.0, h_in=None):
    """The book's arithmetic: sell the bought leg at mid − 1, buy the hedge back at mid + 1, four (two) orders' charges."""
    bp = round(max(0.05, b_mid - 1), 2)
    hp = round(h_mid + 1, 2) if h_mid is not None else None
    ch = charges(b_in * QTY, False) + charges(bp * QTY, True) + ((charges(h_in * QTY, True) + charges(hp * QTY, False)) if hp is not None else 0.0)
    entry = b_in - (h_in or 0.0)
    return round((round(bp - (hp or 0.0), 2) - entry) * QTY - ch, 2)


def dip(t):
    """100 at entry; 78 at 10:00 (under the −20% stop of 80, over the −25% one of 75); 112 at 10:05 (+12%: no time stop);
    then 105 to the close (never +25%, never a target)."""
    return {"09:55": 104.0, "10:00": 78.0, "10:05": 112.0}.get(t, 105.0)


def test_rules_and_a_tight_stop_out_on_a_dip_the_others_survive():
    seed_snaps(DAY, dip)
    add_trade()
    r = asif.report(cfg(), 60, today=TODAY)
    by = {x["key"]: x for x in r["rules"]}
    assert [x["key"] for x in r["rules"]] == ["asis", "s25", "s30_vwap", "s20"] and by["asis"]["actual"]
    assert [x["label"] for x in r["rules"]] == ["as is · −25 % / +50 % + VWAP", "−25 % / +50 % only", "−30 % / +60 % + VWAP", "−20 % / +40 % only"]
    assert (by["s30_vwap"]["stop_pct"], by["s30_vwap"]["target_pct"], by["s30_vwap"]["vwap"]) == (30.0, 60.0, True) and by["s20"]["vwap"] is False
    pt = r["per_trade"][0]
    assert pt["by_rule"]["s20"] == {"why": "premium", "net": net_of(78.0), "exit_t": "10:00 AM"}
    for k in ("asis", "s25", "s30_vwap"):
        assert pt["by_rule"][k] == {"why": "time", "net": net_of(105.0), "exit_t": "3:10 PM"}
    assert pt["actual"] == {"why": "premium", "label": "premium stop", "net": -2000.0} and pt["strikes"] == "25,100 CE"
    assert by["s20"]["exits"] == {"premium": 1, "trail": 0, "target": 0, "time_stop": 0, "vwap": 0, "time": 0} and by["s25"]["exits"]["time"] == 1
    assert by["s25"]["net"] > by["s20"]["net"] and by["s25"]["won"] == 1 and by["s20"]["won"] == 0 and by["s25"]["avg"] == by["s25"]["net"] == by["s25"]["worst"]


def test_time_stop_and_the_books_charges():
    seed_snaps(DAY, lambda t: 100.0)
    add_trade(why="time stop", closed="10:20:05")
    res = asif.report(cfg(), 60, today=TODAY)["per_trade"][0]["by_rule"]["s25"]
    ch = charges(100 * QTY, False) + charges(99 * QTY, True)          # flat: sold at 99, two orders' charges
    assert res == {"why": "time_stop", "net": round(-1 * QTY - ch, 2), "exit_t": "10:20 AM"} and ch > 40


def test_to_cost_then_trail_and_the_target():
    seed_snaps(DAY, lambda t: {"09:55": 130.0, "10:00": 140.0, "10:05": 118.0}.get(t, 118.0))
    add_trade(why="trail stop", closed="10:05:05")
    pt = asif.report(cfg(), 60, today=TODAY)["per_trade"][0]
    assert pt["by_rule"]["s25"] == {"why": "trail", "net": net_of(118.0), "exit_t": "10:05 AM"}         # stop at 140 − 20 = 120
    assert pt["by_rule"]["s20"] == {"why": "target", "net": net_of(140.0), "exit_t": "10:00 AM"}        # +40% = 140


def test_vwap_exit_kept_only_when_the_rule_has_vwap_on():
    seed_snaps(DAY, lambda t: 112.0 if t < "11:00" else 155.0)
    add_trade(why="vwap stop", closed="10:32:05", bought_exit=114.0, net=1000.0)
    pt = asif.report(cfg(), 60, today=TODAY)["per_trade"][0]
    real = net_of(115.0)                                              # the real fill 114 is mid − 1 of 115
    assert pt["by_rule"]["asis"] == {"why": "vwap", "net": real, "exit_t": "10:32 AM"} and pt["by_rule"]["s30_vwap"]["why"] == "vwap"
    assert pt["by_rule"]["s25"] == {"why": "target", "net": net_of(155.0), "exit_t": "11:00 AM"} and pt["by_rule"]["s20"]["why"] == "target"
    off = asif.report(cfg(vwap=False), 60, today=TODAY)
    assert off["rules"][0]["label"] == "as is · −25 % / +50 % only" and off["per_trade"][0]["by_rule"]["asis"]["why"] == "target"


def test_the_hedge_replays_on_the_pairs_value_and_ltp_fallback():
    seed_snaps(DAY, lambda t: 150.0 if t >= "10:00" else 104.0, lambda t: 55.0 if t >= "10:00" else 42.0, no_bid_at="10:00")
    add_trade(hedge={"strike": 25300.0, "type": "CE", "entry": 40.0, "exit": 56.0}, why="target", closed="10:00:05")
    pt = asif.report(cfg(), 60, today=TODAY)["per_trade"][0]
    assert pt["strikes"] == "25,100 CE / 25,300 CE hedge"
    assert pt["by_rule"]["s25"] == {"why": "target", "net": net_of(150.0, 55.0, h_in=40.0), "exit_t": "10:00 AM"}    # 95 ≥ 60 × 1.5
    assert pt["by_rule"]["s30_vwap"]["why"] == "time"                 # 96 = 60 × 1.6 not reached


def test_snapshots_after_open_only_and_the_other_kinds():
    seed_snaps(DAY, lambda t: 40.0, start="09:30", end="09:45", kind="bias")                            # before the entry: never read
    seed_snaps(DAY, lambda t: 112.0, start="09:55", end="11:00", kind="bias")
    seed_snaps(DAY, lambda t: 108.0, start="15:30", end="15:30", kind="close")
    add_trade()
    r = asif.report(cfg(), 60, today=TODAY)
    pt = r["per_trade"][0]
    assert pt["by_rule"]["s25"] == {"why": "time", "net": net_of(108.0), "exit_t": "3:30 PM"}
    assert pt["thin"] is True and r["thin"] == 1 and r["snapshots_ok"] == 0 and "thin" in r["note"]


def test_skipped_days_old_spread_rows_and_the_days_window():
    seed_snaps(DAY, dip)
    add_trade()
    add_trade(day="2026-11-11")                                        # no snapshots that day
    with get_db() as conn:
        conn.execute("INSERT INTO options_trades (day, payload) VALUES (?, ?)", ("2026-11-12", json.dumps({"day": "2026-11-12", "why": "target", "net": 100.0, "bias": "BEARISH"})))
        conn.execute("INSERT INTO options_trades (day, payload) VALUES (?, ?)", ("2026-11-13", json.dumps({
            "day": "2026-11-13", "why": "target", "net": 900.0, "bias": "BULLISH", "qty": 75, "expiry": EXPIRY, "credit": 30.0,
            "sold": {"strike": 24800.0, "type": "PE", "entry": 40.0, "exit": 20.0}, "hedge": {"strike": 24550.0, "type": "PE", "entry": 10.0, "exit": 5.0}})))
    add_trade(day="2026-08-01")                                        # older than 60 days
    r = asif.report(cfg(), 60, today=TODAY)
    assert r["trades"] == 4 and r["skipped"] == 3 and r["replayed"] == 1 and r["from"] == "2026-09-18" and r["to"] == "2026-11-17"
    assert all(x["trades"] == 1 for x in r["rules"]) and "3 trades skipped" in r["note"] and r["note"].startswith(asif.NOTE)
    by_day = {x["day"]: x for x in r["per_trade"]}
    assert by_day["2026-11-11"]["skipped"] == "no snapshots that day" and by_day["2026-11-12"]["skipped"] == "no legs recorded"
    assert by_day["2026-11-13"]["skipped"] == "credit spread (the old book)" and by_day["2026-11-13"]["strikes"] == "24,800 PE / 24,550 PE"
    assert asif.report(cfg(), 120, today=TODAY)["trades"] == 5


def test_empty_report():
    r = asif.report(cfg(), 60, today=TODAY)
    assert r["trades"] == 0 and r["per_trade"] == [] and all(x["trades"] == 0 and x["avg"] is None and x["worst"] is None and x["net"] == 0 for x in r["rules"])


@pytest.fixture
def api(fake_kite, make_client, monkeypatch):
    monkeypatch.setenv("BP_NO_STATIC", "1")
    monkeypatch.setenv("BP_NO_SCHEDULER", "1")
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("KITE_ACCESS_TOKEN", raising=False)
    monkeypatch.setenv("KITE_API_KEY", "key123")
    monkeypatch.setenv("KITE_API_SECRET", "sec")
    from fastapi.testclient import TestClient
    from backend import main
    client = make_client(fake_kite, history_years=1)
    client.config.access_token = ""
    monkeypatch.setattr(main, "KiteClient", lambda kc, ic: client)
    with TestClient(main.app) as tc:
        yield tc


def test_api_shape_and_days_param(api):
    today = datetime.now(IST).date()
    recent, old = (today - timedelta(days=5)).isoformat(), (today - timedelta(days=75)).isoformat()
    seed_snaps(recent, dip)
    add_trade(day=recent)
    add_trade(day=old)
    r = api.get("/api/options/asif").json()
    assert set(r) >= {"from", "to", "trades", "snapshots_ok", "rules", "per_trade", "note"} and r["trades"] == 1 and r["days"] == 60
    assert set(r["rules"][0]) >= {"key", "label", "stop_pct", "target_pct", "vwap", "trades", "won", "net", "avg", "worst", "exits"}
    assert set(r["rules"][0]["exits"]) == {"premium", "trail", "target", "time_stop", "vwap", "time"}
    assert r["rules"][0]["stop_pct"] == 25.0 and r["rules"][0]["label"] == "as is · −25 % / +50 % + VWAP"           # the defaults
    pt = r["per_trade"][0]
    assert set(pt["by_rule"]) == {"asis", "s25", "s30_vwap", "s20"} and set(pt["by_rule"]["s25"]) == {"why", "net", "exit_t"}
    r90 = api.get("/api/options/asif?days=90").json()
    assert r90["trades"] == 2 and r90["skipped"] == 1 and r90["days"] == 90
    assert api.get("/api/options/asif?days=0").status_code == 422
    assert api.put("/api/options/settings", json={"vwap_exit": False}).json()["vwap_exit"] is False
    assert api.get("/api/options/asif").json()["rules"][0]["label"] == "as is · −25 % / +50 % only"
