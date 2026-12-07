"""🧩 Entries of the option-buying book (paper): any time 9:45 AM–3:10 PM on the bias signal, the same-bias re-entry after
a stop (once per bias, a close back over the range and VWAP, the chain, the daily loss guard, max_trades_day 3), the
closed day's hint, the API / settings keys (the removed spread switches are gone) and the saved-config migrations."""

from dataclasses import replace

import pytest

from backend.alerts import messages as msg
from backend.config import AppConfig
from backend.database.models import get_db
from backend.options import book
from tests.test_options_book import DAY, World, at, cfg_new, path, run_day, tl

VWAP_STOP_THEN_BACK = {"09:30": 25050, "09:45": 25150, "09:51": 25080, "10:00": 25300}      # 9:55 VWAP stop, 10:05 back over


@pytest.fixture
def api(fake_kite, make_client, monkeypatch):
    """The app (as tests/test_options_api.py's fixture): no scheduler, no Telegram, no Kite login."""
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


@pytest.fixture(autouse=True)
def prev():
    from tests.test_options_book import seed_prev_day
    seed_prev_day()


def rows():
    return sorted(book.trades(), key=lambda t: t["id"])


# --- 1 · the same bias again after a stop -----------------------------------------------------------------------------

def test_defaults_and_the_entries_text():
    c = AppConfig().options
    assert (c.reentry_same_bias, c.max_trades_day, c.window_start, c.time_exit) == (True, 3, "09:45", "15:10")
    assert book.entries_text(c) == "entries: any time 9:45 AM–3:10 PM · same bias once after a stop"
    assert book.entries_text(replace(c, reentry_same_bias=False)) == "entries: any time 9:45 AM–3:10 PM · a flipped bias only after a trade"


def test_same_bias_reentry_after_a_vwap_stop():
    st = run_day(cfg_new(daily_loss_pct=5.0), World(path(VWAP_STOP_THEN_BACK)), end="10:10")
    d = st["day"]
    r = rows()
    assert r[0]["why"] == "vwap stop" and r[0]["kind"] == "first" and d["trades"] == 2 and d["kinds"] == ["first", "same"]
    assert d["biases"] == ["BULLISH", "BULLISH"] and d["same_used"] == ["BULLISH"] and st["open"]["kind"] == "same" and st["open"]["opened_t"] == "10:05 AM"
    line = next(x for x in tl(st) if x.startswith("re-entry · same bias"))
    assert "after the VWAP stop at 9:55 AM" in line and "back over the range high 25,100" in line and "VWAP" in line and "bought 25,300 CE @ " in line
    ent = [a for a in st["alerts"] if a["kind"] == "entry"]
    assert len(ent) == 2 and ent[1]["data"]["kind"] == "same" and ent[1]["data"]["max_trades"] == 3 and "re-entry · same bias" in ent[1]["text"]
    tg = msg.options_alert(ent[1])
    assert "re-entry (2 of 3) · same bias · after the VWAP stop at 9:55 AM" in tg
    chk = next(x for x in d["checks"] if x["t"] == "10:05")
    assert chk["same"] is True and chk["prev"] == 1


def test_same_bias_only_once_per_bias():
    w = World(path({**VWAP_STOP_THEN_BACK, "10:11": 25080, "10:20": 25400}))       # the re-entry stops at 10:11; 10:25 is back over again
    st = run_day(cfg_new(daily_loss_pct=20.0), w, end="10:40")
    d = st["day"]
    assert [t["kind"] for t in rows()] == ["first", "same"] and [t["why"] for t in rows()] == ["vwap stop", "premium stop"]
    assert d["trades"] == 2 and st["open"] is None and any("no entry · same-bias re-entry used" in x for x in tl(st))


def test_same_bias_needs_the_close_back_over_range_and_vwap():
    st = run_day(cfg_new(), World(path({**VWAP_STOP_THEN_BACK, "10:00": 25105})), end="10:30")     # over the range high, under the VWAP
    assert st["day"]["trades"] == 1 and st["open"] is None and not any(x.startswith("re-entry") for x in tl(st))
    c = cfg_new().options
    d = {"biases": ["BULLISH"], "closed": [{"why": "vwap stop", "hm": "09:55", "kind": "first"}], "same_used": []}
    ok = {"checks": {"range": 1, "vwap": 1, "prev": 0}}
    assert book._same_bias_candidate(d, c, ok, "10:05") == "BULLISH"
    assert book._same_bias_candidate(d, c, {"checks": {"range": 1, "vwap": -1, "prev": 1}}, "10:05") is None        # under VWAP
    assert book._same_bias_candidate(d, c, {"checks": {"range": 0, "vwap": 1, "prev": 1}}, "10:05") is None         # inside the range
    assert book._same_bias_candidate(d, c, ok, "09:55") is None                                                    # not a later close
    assert book._same_bias_candidate({**d, "closed": [{"why": "target", "hm": "09:55"}]}, c, ok, "10:05") is None   # only after a stop
    assert book._same_bias_candidate({**d, "same_used": ["BULLISH"]}, c, ok, "10:05") is None                      # once per bias
    bear = {"biases": ["BEARISH"], "closed": [{"why": "premium stop", "hm": "10:00"}], "same_used": ["BULLISH"]}
    assert book._same_bias_candidate(bear, c, {"checks": {"range": -1, "vwap": -1, "prev": 0}}, "10:10") == "BEARISH"
    assert book._same_bias_candidate(d, replace(c, reentry_same_bias=False), ok, "10:05") is None


def test_same_bias_blocked_by_the_daily_loss_guard():
    st = run_day(cfg_new(daily_loss_pct=0.5), World(path(VWAP_STOP_THEN_BACK)), end="10:20")      # Rs 1,500: the first stop uses it up
    assert st["day"]["trades"] == 1 and rows()[0]["net"] < -1500
    assert any("BULLISH · no entry · daily loss limit" in x for x in tl(st)) and any(a["kind"] == "skipped" for a in st["alerts"])


def test_same_bias_counts_toward_max_trades_day():
    st = run_day(cfg_new(max_trades_day=1, daily_loss_pct=5.0), World(path(VWAP_STOP_THEN_BACK)), end="10:20")
    assert st["day"]["trades"] == 1 and st["day"]["status"] == "done" and not any(x.startswith("re-entry") for x in tl(st))
    book.reset()
    with get_db() as conn:
        conn.execute("DELETE FROM options_trades")
    st = run_day(cfg_new(max_trades_day=2, daily_loss_pct=5.0), World(path(VWAP_STOP_THEN_BACK)), end="10:10")
    assert st["day"]["trades"] == 2 and book.summary(cfg_new(max_trades_day=2, daily_loss_pct=5.0), at("10:10"))["guards"]["trades"] == {"used": 2, "max": 2}


def test_closed_day_hint_and_done_at_the_time_exit():
    st = run_day(cfg_new(), World(path({"09:30": 25050, "09:45": 25150, "09:51": 25080})), end="11:30")
    assert st["day"]["status"] == "closed"
    h = book.summary(cfg_new(), at("11:30"))["today"]["hint"]
    assert h == "re-entry possible until 3:10 PM · bullish again on a close back over the range and VWAP · or a bearish flip"
    st = run_day(cfg_new(), World(path({"09:30": 25050, "09:45": 25150, "09:51": 25080})), start="11:31", end="15:11")
    assert st["day"]["status"] == "done" and book.summary(cfg_new(), at("15:11"))["today"]["hint"] is None
    assert book._guard_reasons(st, cfg_new(), at("15:10"), "BEARISH")[-1:] == ["entries end at 3:10 PM"]


# --- API / settings ---------------------------------------------------------------------------------------------------

def test_switches_and_settings_keys(api):
    tc = api
    r = tc.put("/api/options/settings", json={"reentry_same_bias": False, "hedge": True}).json()
    assert (r["reentry_same_bias"], r["hedge"]) == (False, True) and "reentry_late" not in r and "afternoon_sell" not in r
    d = tc.get("/api/options").json()
    assert d["entries"] == "entries: any time 9:45 AM–3:10 PM · a flipped bias only after a trade" and d["hedge_text"] == "on · sell 200 pts further out"
    assert d["guards"]["window"] == {"start": "9:45 AM", "end": "3:10 PM", "open": d["guards"]["window"]["open"]}
    out = tc.put("/api/config/options", json={"hedge_points": 300, "stop_pct": 30, "trail_pts": 15, "time_stop_min": 20}).json()
    assert (out["hedge_points"], out["stop_pct"], out["trail_pts"], out["time_stop_min"]) == (300, 30.0, 15.0, 20)
    assert tc.put("/api/config/options", json={"afternoon_sell": True}).status_code in (400, 422)        # removed keys are refused
    assert tc.put("/api/config/options", json={"time_exit": "25:00"}).status_code == 422
    d = tc.get("/api/options").json()
    assert "stop_pct_expiry" not in d["settings"] and "window_end" not in d["settings"] and "margin_per_lot" not in d["settings"]
    assert d["rules"][5].startswith("Exits: premium −30% · to cost at +25%, then trail 15 pts") and "hedge (when on): 300 points" in d["rules"][3]


def test_saved_two_trades_a_day_is_raised_to_three_once():
    from backend.config import load_config, save_config
    old = AppConfig()
    old.options.max_trades_day = 2                                     # a server that saved the old default
    save_config(old)
    assert load_config(AppConfig()).options.max_trades_day == 3
    save_config(old)                                                   # set back to 2 by hand afterwards: kept
    assert load_config(AppConfig()).options.max_trades_day == 2


def test_entry_message_names_the_reentry():
    st = run_day(cfg_new(daily_loss_pct=5.0), World(path(VWAP_STOP_THEN_BACK)), end="10:10")
    ent = [a for a in st["alerts"] if a["kind"] == "entry"]
    tg = msg.options_alert(ent[1])
    assert "re-entry (2 of 3) · same bias" in tg and "bought <b>25300 CE</b> @" in tg
    with get_db() as conn:
        assert conn.execute("SELECT COUNT(*) FROM options_trades").fetchone()[0] == 1
    assert DAY
