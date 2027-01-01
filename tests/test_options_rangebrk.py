"""🧩 The NIFTY range breakout (backend/options/rangebrk.py): the range (auto at 3:20 PM for the next trading day,
edited on the website or in Telegram: high only, low only or both; the sanity check; locked at the first entry; the
history), the entries on CLOSED 3-minute candles (close above -> CE, close below -> PE, a wick alone never), the exits
(target, NIFTY stop, premium stop, time), the second entry (only after a stop and a close back inside), the entry cap,
the last-entry time, skip today, the Telegram buttons and typed edits, and the old options book gone."""

import importlib.util
from datetime import date

import pytest

from backend.alerts.commands import BotCommands
from backend.alerts.dispatch import Notifier
from backend.config import AlertsConfig
from backend.options import rangebrk as rb
from tests.options_world import DAY, LOT, World, at, cfg_for, minutes, path, seed_prev_day
from tests.test_alerts import FakeTG

D = DAY.isoformat()                  # Tue 17 Nov 2026; the range from the seeded Mon 16 Nov candle: 24,900 – 25,080
NEXT_DAY = "2026-11-18"
HI, LO = 25080.0, 24900.0


@pytest.fixture
def prev():
    seed_prev_day()


def cfg(**kw):
    c = cfg_for(**kw)
    c.alerts = AlertsConfig(chat_id="42")
    return c


def run(c, w, start="09:15", end="15:40", day=DAY):
    """Tick every minute from `start` to `end` (the scheduler ticks at least once a minute)."""
    for t in minutes(start, end):
        w.now = t
        rb.tick(c, w, at(t, day))
    return rb.day_row(day.isoformat())


def trades():
    return rb.trades("day = ?", (D,))


# --- the range -------------------------------------------------------------------------------------------------------------------

def test_range_defaults_to_the_previous_session_and_auto_saves_at_3_20_for_the_next_day(prev):
    c = cfg()
    d = rb.ensure_day(D, at("09:00"))
    assert (d["range"]["high"], d["range"]["low"], d["range"]["source"]) == (HI, LO, "auto")
    w = World(path({"09:15": 25000, "11:00": 25040}))
    w.wicks = {"10:01": (25070.0, 24930.0)}                                 # the day's high / low: wicks count
    d = run(c, w, "15:15", "15:19")
    assert d["auto_saved"] is None and rb.day_row(NEXT_DAY) is None
    w.now = "15:20"
    out = rb.tick(c, w, at("15:20"))
    assert "auto_range" in out["ran"]
    n = rb.day_row(NEXT_DAY)
    assert (n["range"]["high"], n["range"]["low"], n["range"]["source"]) == (25070.0, 24930.0, "auto")
    assert n["auto"]["from"] == D and n["history"][-1]["source"] == "auto"
    assert rb.day_row(D)["auto_saved"]["for"] == NEXT_DAY
    assert any(a["kind"] == "auto_range" for a in rb.day_row(D)["alerts"])
    w.now = "15:21"
    assert "auto_range" not in rb.tick(c, w, at("15:21"))["ran"]           # once a day
    # after 3:20 PM an edit is for the next trading day
    assert rb.range_day(c, at("15:25")) == date(2026, 11, 18) and rb.range_day(c, at("15:19")) == DAY
    rb.set_range(c, high=25100, source="web", now=at("15:25"), spot=25000)
    assert rb.day_row(NEXT_DAY)["range"]["high"] == 25100 and rb.day_row(D)["range"]["high"] == HI


def test_auto_range_keeps_an_edit_already_made_for_the_next_day(prev):
    c = cfg()
    rb.set_range(c, high=25120, low=24950, source="telegram", now=at("15:21"), spot=25000)     # an evening edit for tomorrow
    w = World(path({}))                                                     # 25,000 / 25,100 all day (no entry after 2:30 PM)
    run(c, w, "15:19", "15:22")
    n = rb.day_row(NEXT_DAY)
    assert (n["range"]["high"], n["range"]["low"], n["range"]["source"]) == (25120, 24950, "telegram")
    assert n["auto"]["high"] == 25100.0                                     # the auto range is kept beside it (Reset to auto)
    rb.reset_range(c, at("15:30"))
    assert rb.day_row(NEXT_DAY)["range"]["source"] == "auto" and rb.day_row(NEXT_DAY)["range"]["high"] == 25100.0


def test_web_edits_high_only_low_only_both_with_the_history(prev):
    c = cfg()
    d = rb.set_range(c, high=25120, source="web", now=at("09:01"), spot=25000)
    assert (d["range"]["high"], d["range"]["low"], d["range"]["source"]) == (25120, LO, "web")
    d = rb.set_range(c, low=24950, source="web", now=at("09:02"), spot=25000)
    assert (d["range"]["high"], d["range"]["low"]) == (25120, 24950)
    d = rb.set_range(c, high=25200, low=24980, source="telegram", now=at("09:03"), spot=25000)
    assert (d["range"]["high"], d["range"]["low"], d["range"]["source"]) == (25200, 24980, "telegram")
    h = d["history"]
    assert [x["source"] for x in h] == ["auto", "web", "web", "telegram"]
    assert h[1]["old"] == {"high": HI, "low": LO} and h[1]["new"] == {"high": 25120, "low": LO}
    assert h[2]["old"] == {"high": 25120, "low": LO} and h[2]["new"] == {"high": 25120, "low": 24950}
    assert [a["kind"] for a in d["alerts"]] == ["web_range", "web_range"]  # a website save sends a Telegram line; Telegram does not echo
    v = rb.range_view(c, d)
    assert v["width"] == 220 and v["set_by"].startswith("you · Telegram") and len(v["history"]) == 4


def test_sanity_refusals(prev):
    c = cfg()
    with pytest.raises(rb.RangeError, match="the high must be above the low"):
        rb.set_range(c, low=25100, source="web", now=at("09:01"), spot=25000)
    with pytest.raises(rb.RangeError, match="more than 3 % from NIFTY"):
        rb.set_range(c, high=26000, source="web", now=at("09:01"), spot=25000)
    with pytest.raises(rb.RangeError, match="send a high, a low or both"):
        rb.set_range(c, source="web", now=at("09:01"), spot=25000)
    d = rb.day_row(D)
    assert (d["range"]["high"], d["range"]["low"]) == (HI, LO) and len(d["history"]) == 1     # nothing saved


def test_the_range_locks_at_the_first_entry(prev):
    c = cfg()
    w = World(path({"09:15": 25000, "09:40": 25100}))
    run(c, w, "09:15", "09:43")
    d = rb.day_row(D)
    assert d["locked"] is True and len(trades()) == 1
    with pytest.raises(rb.RangeError, match="locked at the first entry"):
        rb.set_range(c, high=25200, source="web", now=at("09:44"), spot=25100)
    with pytest.raises(rb.RangeError, match="locked"):
        rb.reset_range(c, at("09:44"))
    assert rb.day_row(D)["range"]["high"] == HI


# --- the entries ---------------------------------------------------------------------------------------------------------------------

def test_a_close_above_buys_the_ce_at_the_ask_by_delta(prev):
    c = cfg()
    w = World(path({"09:15": 25000, "09:40": 25100}))
    run(c, w, "09:15", "09:41")
    assert trades() == []                                                    # the 9:39 candle is not closed yet
    run(c, w, "09:42", "09:42")
    (t,) = trades()
    assert (t["side"], t["n"], t["mode"], t["state"], t["signal_e"]) == ("CE", 1, "paper", "open", "09:42")
    assert t["nifty_in"] == 25100 and t["target_lvl"] == 25170 and t["stop_lvl"] == 25065 and t["prem_stop"] == round(t["entry_px"] - 40, 2)
    assert t["qty"] == LOT and t["strike"] < 25100 and abs(t["delta"] - 0.7) < 0.08
    assert t["entry_px"] == round(w.premium(t["strike"], "CE", "09:42") + 0.5, 2)                     # the ask
    assert t["range"] == {"high": HI, "low": LO}


def test_a_close_below_buys_the_pe(prev):
    c = cfg()
    w = World(path({"09:15": 25000, "09:40": 24850}))
    run(c, w, "09:15", "09:42")
    (t,) = trades()
    assert t["side"] == "PE" and t["strike"] > 24850 and t["target_lvl"] == 24780 and t["stop_lvl"] == 24885


def test_a_wick_alone_never_enters(prev):
    c = cfg()
    w = World(path({"09:15": 25000}))
    w.wicks = {"09:31": (25150.0, 24990.0), "10:02": (25010.0, 24800.0)}    # through the range intraminute, closes inside
    d = run(c, w, "09:15", "10:30")
    assert trades() == [] and d["last_close"]["where"] == "inside" and d["day_hi"] == 25150.0


def test_the_first_candle_counts_from_the_watch_time(prev):
    c = cfg()
    w = World(path({"09:15": 25100}))                                       # outside from the open: 9:24 AM's candle is before 9:25
    run(c, w, "09:15", "09:26")
    assert trades() == []
    run(c, w, "09:27", "09:27")
    assert len(trades()) == 1 and trades()[0]["signal_e"] == "09:27"


def test_last_entry_time(prev):
    c = cfg()
    w = World(path({"09:15": 25000, "14:31": 25150}))                       # first close outside after 2:30 PM
    d = run(c, w, "14:20", "14:40")
    assert trades() == [] and d["done"] and d["no_trade"] == "no close outside 24,900–25,080 by 2:30 PM"
    assert any(a["kind"] == "no_trade" for a in d["alerts"])


def test_a_close_at_the_last_entry_time_still_enters(prev):
    c = cfg()
    w = World(path({"09:15": 25000, "14:27": 25150}))                       # the 2:27 candle closes at 2:30 PM
    run(c, w, "14:20", "14:31")
    assert len(trades()) == 1 and trades()[0]["signal_e"] == "14:30"


def test_skip_today(prev):
    c = cfg()
    rb.skip_today(c, True, "telegram", at("09:16"))
    w = World(path({"09:15": 25000, "09:40": 25100}))
    d = run(c, w, "09:15", "14:35")
    assert trades() == [] and d["no_trade"] == "skipped today (Telegram)"
    assert not any(a["kind"] == "no_trade" for a in d["alerts"])           # no no-trade alert for a day the owner skipped
    rb.skip_today(c, False, "web", at("14:36"))
    assert rb.day_row(D)["skip"] is None


# --- the exits -----------------------------------------------------------------------------------------------------------------------

def _one_exit(points, end, **kw):
    c = cfg(**kw)
    w = World(path(points))
    run(c, w, "09:15", end)
    ts = trades()
    assert len(ts) >= 1
    return ts[0], rb.day_row(D)


def test_target_exit(prev):
    t, d = _one_exit({"09:15": 25000, "09:40": 25100, "10:00": 25175}, "10:05")
    assert (t["state"], t["why"], t["exit_t"]) == ("closed", "target", "10:00 AM") and t["net"] > 0
    assert t["net"] == round(t["gross"] - t["charges"], 2) and d["done"]                                     # a target ends the day


def test_nifty_stop_exit(prev):
    t, _ = _one_exit({"09:15": 25000, "09:40": 25100, "10:00": 25060}, "10:05")
    assert (t["why"], t["exit_t"], t["nifty_out"]) == ("stop", "10:00 AM", 25060) and t["net"] < 0


def test_premium_stop_exit(prev):
    t, _ = _one_exit({"09:15": 25000, "09:40": 25100, "10:00": 25000}, "10:05", stop_pts=300.0)
    assert t["why"] == "prem_stop" and t["exit_px"] <= t["prem_stop"]


def test_time_exit(prev):
    t, d = _one_exit({"09:15": 25000, "09:40": 25100}, "15:15")
    assert (t["why"], t["exit_t"]) == ("time", "3:10 PM") and d["done"]["why"] == "time exit"


def test_kill_switch_and_exit_now(prev):
    c = cfg()
    w = World(path({"09:15": 25000, "09:40": 25100}))
    run(c, w, "09:15", "09:43")
    t = rb.exit_now(c, w, at("09:44"))
    assert t["why"] == "exit_now" and rb.open_trade() is None
    with pytest.raises(ValueError, match="no open position"):
        rb.exit_now(c, w, at("09:45"))


# --- the second entry ------------------------------------------------------------------------------------------------------------

def test_second_entry_after_a_stop_and_a_close_back_inside(prev):
    c = cfg()
    w = World(path({"09:15": 25000, "09:40": 25100, "10:00": 25060, "10:10": 25000, "10:30": 24850}))
    run(c, w, "09:15", "10:40")
    t1, t2 = trades()
    assert t1["why"] == "stop" and (t2["n"], t2["side"], t2["signal_e"]) == (2, "PE", "10:33")
    d = rb.day_row(D)
    assert d["entries"] == 2 and d["back_inside"]["e"] == "10:03" and d["back_inside"]["c"] == 25060


def test_no_second_entry_without_a_close_back_inside(prev):
    c = cfg()
    w = World(path({"09:15": 25000, "09:40": 25150, "10:00": 25110, "10:30": 25200}))      # stopped at 25,115: still above the range
    d = run(c, w, "09:15", "11:00")
    (t,) = trades()
    assert t["why"] == "stop" and d["entries"] == 1 and d["back_inside"] is None


def test_no_second_entry_after_a_target(prev):
    c = cfg()
    w = World(path({"09:15": 25000, "09:40": 25100, "10:00": 25175, "10:10": 25000, "10:30": 24850}))
    run(c, w, "09:15", "10:40")
    (t,) = trades()
    assert t["why"] == "target"


def test_two_entries_at_most(prev):
    c = cfg()
    w = World(path({"09:15": 25000, "09:40": 25100, "10:00": 25060, "10:10": 25000, "10:30": 24850, "10:45": 24890,
                    "11:00": 25000, "11:20": 25150}))
    d = run(c, w, "09:15", "11:40")
    assert [t["why"] for t in trades()] == ["stop", "stop"] and d["entries"] == 2 and d["done"]["why"] == "2 entries"


# --- Telegram -------------------------------------------------------------------------------------------------------------------------

def test_typed_shortcuts_parse():
    assert rb.parse_typed(["high", "25760"]) == {"high": 25760.0}
    assert rb.parse_typed(["low", "25,650"]) == {"low": 25650.0}
    assert rb.parse_typed(["range", "25760", "25650"]) == {"low": 25650.0, "high": 25760.0}
    assert rb.parse_typed(["/range", "25650", "25760"]) == {"low": 25650.0, "high": 25760.0}
    for bad in (["high"], ["high", "x"], ["range", "25650"], ["low", "1", "2"], ["hello", "1"], []):
        assert rb.parse_typed(bad) is None


def _bot(c, now):
    from types import SimpleNamespace
    fake = FakeTG()
    return BotCommands(SimpleNamespace(config=c, client=None), clock=lambda: now), Notifier(c.alerts, fake), fake


def test_morning_alert_with_separate_edit_high_and_edit_low(prev):
    c = cfg()
    w = World(path({"09:15": 25000}))
    run(c, w, "09:14", "09:15")
    d = rb.day_row(D)
    assert [a["kind"] for a in d["alerts"]] == ["range"] and d["pre_open"] == 25000
    fake = FakeTG()
    assert rb.send_pending(c, Notifier(c.alerts, fake), at("09:15")) == 1
    html = fake.sent[0][1]
    assert "24,900" in html and "25,080" in html
    data = [b[2] for row in fake.buttons for b in row if len(b) > 2]
    assert data == ["nr:keep", "nr:hi", "nr:lo", "nr:skip"]
    assert rb.send_pending(c, Notifier(c.alerts, fake), at("09:16")) == 0 and len(fake.sent) == 1             # once


def test_edit_high_button_then_number_then_confirm(prev):
    c = cfg()
    rb.ensure_day(D, at("09:15"))
    bot, n, fake = _bot(c, at("09:16"))
    assert bot.nrange_button("hi", n) == "Send the new high"
    assert bot.nrange_number(25120.0, n) is True
    assert "high 25,080 → 25,120 · low unchanged" in fake.sent[-1][1]
    assert [b[2] for b in fake.buttons[0]] == ["nr:ok", "nr:no"]
    assert rb.day_row(D)["range"]["high"] == HI                            # nothing saved before Confirm
    assert bot.nrange_button("ok", n) == "Saved"
    r = rb.day_row(D)["range"]
    assert (r["high"], r["low"], r["source"]) == (25120.0, LO, "telegram") and "low unchanged" in fake.sent[-1][1]
    assert bot.nrange_number(25130.0, n) is False                          # nothing waiting: a plain number is not answered


def test_edit_low_button_cancel_and_typed_edits(prev):
    c = cfg()
    rb.ensure_day(D, at("09:15"))
    bot, n, fake = _bot(c, at("09:16"))
    bot.nrange_button("lo", n)
    bot.nrange_number(24950.0, n)
    assert "low 24,900 → 24,950 · high unchanged" in fake.sent[-1][1]
    assert bot.nrange_button("no", n) == "Cancelled" and rb.day_row(D)["range"]["low"] == LO
    out = bot.nrange_typed(["low", "24950"])
    assert out.startswith("✅ Saved") and "high unchanged" in out and rb.day_row(D)["range"]["low"] == 24950
    out = bot.nrange_typed(["range", "24960", "25110"])
    r = rb.day_row(D)["range"]
    assert (r["low"], r["high"]) == (24960, 25110) and "high 25,080 → 25,110" in out
    assert bot.nrange_typed(["high", "24000"]).startswith("⚠️ Not saved: the high must be above the low")
    assert bot.nrange_button("skip", n) == "Skipped today" and rb.day_row(D)["skip"]["by"] == "telegram"


# --- the old book, the API -----------------------------------------------------------------------------------------------------------

def test_the_old_options_book_is_gone_and_does_not_trade(prev):
    for mod in ("backend.options.book", "backend.options.asif"):
        assert importlib.util.find_spec(mod) is None
    from backend.alerts import jobs
    import inspect
    src = inspect.getsource(jobs)
    assert "options.book" not in src and "rangebrk" in src
    from backend.database.models import get_db
    with get_db() as conn:
        names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name LIKE 'options%'")}
    assert names == {"options_contracts", "options_chain_snap"}
    c = cfg(enabled=False)
    assert rb.due(at("10:00"), c, set(), True, None) == []                   # switched off, nothing open: no tick
    assert rb.due(at("10:00"), cfg(), set(), True, None) == ["options_tick"]


def test_switches_and_real_needs_its_confirm(prev):
    c = cfg()
    with pytest.raises(ValueError, match="type REAL"):
        rb.set_switch(c, "real", True)
    assert rb.switches(c)["paper"] is True and rb.switches(c)["real"] is False
    w = World(path({"09:15": 25000, "09:40": 25100}))
    run(c, w, "09:15", "09:43")
    rb.set_switch(c, "kill", True, w, at("09:44"))
    assert rb.open_trade() is None and trades()[0]["why"] == "kill"


def test_api_state_trades_and_csv(prev):
    c = cfg()
    w = World(path({"09:15": 25000, "09:40": 25100, "10:00": 25175}))
    run(c, w, "09:15", "10:05")
    s = rb.state(c, at("10:06"))
    assert s["status"] == "done" and s["entries"] == 1 and s["range"]["locked"] is True and s["position"] is None
    assert s["chart"]["range"] == {"high": HI, "low": LO} and s["chart"]["candles"]
    v = rb.trades_view("all", 30, at("10:06"))
    assert v["rows"][0]["why"] == "target" and v["totals"]["paper"]["trades"] == 1 and v["totals"]["real"]["trades"] == 0
    text, name = rb.csv_text("all", 30, at("10:06"))
    assert name.endswith(".csv") and text.splitlines()[0].startswith("kind,id,day")


def test_old_saved_options_settings_are_kept_aside_once():
    """A DB from before the change: the old book's settings move to config.options_old_book (kept, unread) and the new
    rules start from their defaults; a later save is not touched again."""
    import json

    from backend.config import load_config
    from backend.database.models import get_db, get_setting, set_setting
    old = {"window_start": "09:30", "capital": 300000.0, "max_lots": 4, "enabled": True, "kill": False}
    with get_db() as conn:
        set_setting(conn, "config.options", json.dumps(old))
        conn.execute("DELETE FROM app_settings WHERE key = 'migrated.options_nrange'")
    c = load_config()
    assert (c.options.delta, c.options.stop_pts, c.options.range_at, c.options.real) == (0.7, 35.0, "15:20", False)
    with get_db() as conn:
        assert json.loads(get_setting(conn, "config.options_old_book")) == old
    assert rb.save_rules(c, {"stop_pts": 40.0})["stop_pts"] == 40.0
    assert load_config().options.stop_pts == 40.0                          # once: the new save stays
    with pytest.raises(ValueError):
        rb.save_rules(c, {"last_entry": "15:30"})                          # after the time exit: refused, nothing changes
    assert load_config().options.last_entry == "14:30" and rb.save_rules(c, reset=True)["stop_pts"] == 35.0


def test_a_late_server_skips_the_morning_alert(prev):
    c = cfg()
    w = World(path({"09:15": 25000}))
    run(c, w, "10:05", "10:06")
    d = rb.day_row(D)
    assert "range_alert" in d["sent_kinds"] and not any(a["kind"] == "range" for a in d["alerts"])


def test_chart_shows_the_next_days_range_outside_market_hours(prev):
    """After 3:30 PM, and before 9:15 AM next morning, the chart is the last session plus the next day's range (the
    auto one saved at 3:20 PM); during market hours there is none."""
    c = cfg()
    w = World(path({"09:15": 25000, "10:30": 25040, "13:00": 24960, "15:30": 25010}))
    run(c, w, "09:15", "15:25")
    assert rb.chart_data(c, None, at("11:00"))["next"] is None
    ch = rb.chart_data(c, None, at("15:45"))
    nx = ch["next"]
    assert ch["day"] == D and nx["day"] == NEXT_DAY and nx["source"] == "auto" and nx["from_day"] is True
    assert nx["high"] == max(k["h"] for k in ch["candles"]) and nx["low"] == min(k["l"] for k in ch["candles"])
    early = rb.chart_data(c, None, at("08:30", date(2026, 11, 18)))
    assert early["day"] == D and early["next"]["day"] == NEXT_DAY and early["live"] is False


# --- 📡 exits on every streamed tick (1 Jan: a wick through the target between two ~30 s quotes was missed) ------------------

def _opened(c, w):
    run(c, w, "09:15", "09:45")
    t = rb.open_trade()
    assert t and t["side"] == "CE"
    return t


def test_a_streamed_tick_through_the_target_exits_at_once(prev):
    from types import SimpleNamespace
    c = cfg()
    w = World(path({"09:15": 25000, "09:40": 25100}))
    t = _opened(c, w)
    rb._tcache.clear()
    assert rb.stream_keys() == ["NSE:NIFTY 50", f"NFO:{t['tradingsymbol']}"]
    st = SimpleNamespace(config=c, client=w)
    assert rb.on_ticks(st, {"NSE:NIFTY 50": t["target_lvl"] - 5}, 100.0, at("09:46")) is None       # not there yet
    w.now = "09:46"
    assert rb.on_ticks(st, {"NSE:NIFTY 50": t["target_lvl"] + 1}, 100.5, at("09:46")) == "target"
    x = rb.trade_by_id(t["id"])
    assert (x["state"], x["why"]) == ("closed", "target") and rb.open_trade() is None and rb.stream_keys() == []


def test_a_touch_between_two_passes_still_exits_on_the_next_pass(prev):
    c = cfg()
    w = World(path({"09:15": 25000, "09:40": 25100}))
    t = _opened(c, w)
    rb._keep(t["id"], t["target_lvl"] + 3, None)               # the stream saw the wick; the pass's own quote is back below
    w.now = "09:47"
    rb.tick(c, w, at("09:47"))
    x = rb.trade_by_id(t["id"])
    assert (x["state"], x["why"]) == ("closed", "target")


def test_a_streamed_dip_through_the_nifty_stop_exits(prev):
    from types import SimpleNamespace
    c = cfg()
    w = World(path({"09:15": 25000, "09:40": 25100}))
    t = _opened(c, w)
    rb._tcache.clear()
    w.now = "09:46"
    assert rb.on_ticks(SimpleNamespace(config=c, client=w), {"NSE:NIFTY 50": t["stop_lvl"] - 1}, 200.0, at("09:46")) == "stop"
    assert rb.trade_by_id(t["id"])["why"] == "stop"


def test_the_real_stop_check_moves_to_every_minute_once():
    """A saved Real stop check of the old default (5 min) becomes 1 min, once; a value chosen later stays."""
    import json
    from dataclasses import asdict

    from backend.config import RealConfig, load_config
    from backend.database.models import get_db, set_setting
    with get_db() as conn:
        set_setting(conn, "config.real", json.dumps({**asdict(RealConfig()), "stop_check_min": 5}))
        conn.execute("DELETE FROM app_settings WHERE key = 'migrated.real_stop_1m'")
    assert load_config().real.stop_check_min == 1
    with get_db() as conn:
        set_setting(conn, "config.real", json.dumps({**asdict(RealConfig()), "stop_check_min": 5}))
    assert load_config().real.stop_check_min == 5                          # once: a later choice of 5 is kept
