"""🧭 The NIFTY range breakout's gap range (backend/options/gaprange.py + rangebrk._gap): NIFTY opening at least
gap_min_pts past the saved range moves the range to the gap's side (nearest levels, the first 5 minutes, the open ±
the fallback, the width kept in bounds); small gaps and opens inside keep it; the owner's edits are never moved;
↩ Keep saved range; Ask me first; no gap-day entry before gap_entry_from; the Telegram text and buttons."""

import pytest

from backend.alerts import messages as msg
from backend.config import AlertsConfig, OptionsConfig, check_options_times
from backend.options import gaprange as gr
from backend.options import rangebrk as rb
from tests.options_world import DAY, World, at, cfg_for, minutes, path, seed_prev_day

D = DAY.isoformat()                 # the seeded previous day: high 25,080 · low 24,900 · close 25,000
SAVED = {"high": 25080.0, "low": 24900.0}
# the pivots off it: R1 25,086.67 · S1 24,906.67 · R2 25,173.33 · S2 24,813.33


@pytest.fixture
def prev():
    seed_prev_day()


def cfg(**kw):
    c = cfg_for(**{"watch_from": "09:20", **kw})
    c.alerts = AlertsConfig(chat_id="42")
    return c


def run(c, w, start, end):
    for t in minutes(start, end):
        w.now = t
        rb.tick(c, w, at(t))
    return rb.day_row(D)


def lv(*pairs):
    return [{"px": float(p), "name": n, "kind": "days"} for p, n in pairs]


C = OptionsConfig()
LV = lv((25372, "swing high"), (25340, "R1"), (25218, "Thu high"), (25205, "Thu close"), (25130, "Thu low"), (24990, "S1"), (24955, "swing low"))
S2 = {"high": 25218.0, "low": 25130.0}


# --- the decision (pure) ---------------------------------------------------------------------------------------------------------

def test_gap_up_takes_the_nearest_levels_each_side():
    r = gr.decide(C, S2, 25300, LV)
    assert r["move"] and r["dir"] == "up" and (r["low"], r["high"]) == (25218, 25340)
    assert r["src"]["high"].startswith("R1") and r["src"]["low"].startswith("Thu high")


def test_gap_down_is_the_mirror():
    r = gr.decide(C, S2, 25050, LV)
    assert r["move"] and r["dir"] == "down" and (r["low"], r["high"]) == (24990, 25130)


def test_a_far_side_beyond_the_max_distance_uses_the_first_5_minutes():
    r = gr.decide(C, S2, 25400, lv((25440, "R2"), (25218, "Thu high")), {"high": 25428, "low": 25372})
    assert (r["low"], r["high"]) == (25372, 25440) and r["src"]["low"].startswith("9:15–9:20 low")


def test_no_level_either_side_uses_the_first_5_minutes_and_too_close_the_fallback():
    r = gr.decide(C, S2, 25400, lv((25560, "swing high"), (25218, "Thu high")), {"high": 25425, "low": 25380})
    assert (r["low"], r["high"]) == (25380, 25425)
    r = gr.decide(C, S2, 25400, [], {"high": 25405, "low": 25395})
    assert (r["low"], r["high"]) == (25360, 25440) and "too close" in r["src"]["high"]


def test_before_the_first_5_minutes_a_missing_side_is_the_open_plus_the_fallback():
    r = gr.decide(C, S2, 25400, lv((25440, "R2")), None)
    assert r["pending_first5"] and (r["low"], r["high"]) == (25360, 25440)


def test_too_wide_is_trimmed_from_the_far_side():
    r = gr.decide(C, S2, 25313, lv((25410, "swing high"), (25218, "Thu high")))
    assert (r["low"], r["high"]) == (25260, 25410) and r["src"]["low"].startswith("trimmed")


def test_small_gap_and_open_inside_keep_the_saved_range():
    assert not gr.decide(C, S2, 25233, LV)["move"]
    assert not gr.decide(C, S2, 25180, LV)["move"]
    assert not gr.decide(C, S2, 25110, LV)["move"]          # 20 under the low: under 30


def test_an_edited_side_never_moves():
    r = gr.decide(C, {"high": 25250.0, "low": 25130.0}, 25300, LV, fixed=("high",))
    assert r["high"] == 25250 and r["src"]["high"] == "yours (edited)"
    assert r["low"] == 25205 and "next out" in r["src"]["low"]          # 25,218 would leave 32 pts (< 40 min width)


def test_first5_mode_ignores_the_levels():
    c = cfg_for(gap_mode="first5").options
    r = gr.decide(c, S2, 25300, LV, {"high": 25330, "low": 25280})
    assert (r["low"], r["high"]) == (25280, 25330)


def test_levels_from_the_daily_candles_and_pivots():
    daily = [{"date": "2026-11-16", "open": 24950, "high": 25080, "low": 24900, "close": 25000}]
    on = {"days": True, "swings": True, "close": True, "pivots": True, "round": False}
    got = {x["name"]: x["px"] for x in gr.levels(daily, {}, on, 25100)}
    assert got["Mon high"] == 25080 and got["Mon close"] == 25000 and got["R2"] == 25173.33 and "round 25,100" not in got
    on["pivots"] = False
    assert "R2" not in {x["name"] for x in gr.levels(daily, {}, on, 25100)}


def test_the_gap_settings_are_checked():
    check_options_times(OptionsConfig())
    with pytest.raises(ValueError):
        check_options_times(OptionsConfig(gap_final_at="09:30", gap_entry_from="09:25"))
    with pytest.raises(ValueError):
        check_options_times(OptionsConfig(gap_width_min=200))
    with pytest.raises(ValueError):
        check_options_times(OptionsConfig(gap_mode="maybe"))


# --- the day (rangebrk) ------------------------------------------------------------------------------------------------------------

GAP_UP = {"09:00": 25200, "09:15": 25200, "09:20": 25260}   # opens 120 over the high · first 5 min flat → top open + 40


def test_gap_up_day_proposes_at_the_pre_open_finalises_at_9_20_and_enters_from_9_25(prev):
    c = cfg()
    w = World(path(GAP_UP))
    d = run(c, w, "09:05", "09:08")
    g = d["gap"]
    assert g["pre"]["move"] and d["range"]["source"] == "gap" and d["range"]["low"] == 25173.33    # R2 · 27 below the open
    assert any(a["key"] == "gap_pre" for a in d["alerts"])
    d = run(c, w, "09:09", "09:20")
    assert d["gap"]["final"]["move"] and (d["range"]["low"], d["range"]["high"]) == (25173.33, 25240.0)
    assert "too close" in d["gap"]["final"]["src"]["high"]
    d = run(c, w, "09:21", "09:26")
    assert rb.trades("day = ?", (D,)) == []                                           # 9:21 / 9:24 closes above: before 9:25
    assert any("gap day: entries from" in x["text"] for x in d["log"])
    run(c, w, "09:27", "09:27")
    (t,) = rb.trades("day = ?", (D,))
    assert t["side"] == "CE" and t["signal_e"] == "09:27" and t["range"] == {"high": 25240.0, "low": 25173.33}


def test_keep_saved_range_undoes_the_move(prev):
    c = cfg()
    w = World(path(GAP_UP))
    run(c, w, "09:05", "09:20")
    d = rb.keep_saved(c, "web", at("09:20"))
    assert (d["range"]["high"], d["range"]["low"]) == (25080.0, 24900.0) and d["gap"]["keep"]["by"] == "web"
    run(c, w, "09:21", "09:21")
    (t,) = rb.trades("day = ?", (D,))
    assert t["signal_e"] == "09:21" and t["range"] == SAVED                           # the normal day again: no 9:25 wait


def test_a_side_you_edited_before_the_open_is_never_moved(prev):
    c = cfg()
    w = World(path(GAP_UP))
    rb.set_range(c, high=25120, source="web", now=at("09:01"), spot=25200)      # still a gap: the open is 80 over it
    d = run(c, w, "09:05", "09:20")
    assert d["range"]["high"] == 25120.0 and d["range"]["fixed"] == ["high"]
    assert d["range"]["low"] == 25080.0 and "min width" in d["gap"]["final"]["src"]["low"]   # R2 would cross your high


def test_both_sides_edited_means_no_gap_step(prev):
    c = cfg()
    w = World(path(GAP_UP))
    rb.set_range(c, high=25300, low=25150, source="telegram", now=at("09:01"), spot=25200)
    d = run(c, w, "09:05", "09:20")
    assert (d["range"]["high"], d["range"]["low"]) == (25300.0, 25150.0) and not d["gap"].get("moved")


def test_ask_me_first_no_answer_keeps_the_saved_range(prev):
    c = cfg(gap_ask=True)
    w = World(path(GAP_UP))
    d = run(c, w, "09:05", "09:24")
    assert d["gap"]["moved"] and rb.trades("day = ?", (D,)) == []
    d = run(c, w, "09:25", "09:25")
    assert d["gap"]["keep"]["by"] == "no answer" and d["range"]["high"] == 25080.0
    run(c, w, "09:26", "09:27")
    assert rb.trades("day = ?", (D,))[0]["range"] == SAVED


def test_ask_me_first_with_use_it_trades_the_moved_range(prev):
    c = cfg(gap_ask=True)
    w = World(path(GAP_UP))
    run(c, w, "09:05", "09:22")
    rb.gap_ok(c, "telegram", at("09:22"))
    run(c, w, "09:23", "09:27")
    (t,) = rb.trades("day = ?", (D,))
    assert t["signal_e"] == "09:27" and t["range"] == {"high": 25240.0, "low": 25173.33}


def test_small_gap_keeps_the_range_and_off_does_nothing(prev):
    c = cfg()
    w = World(path({"09:00": 25100, "09:15": 25100}))                                 # 20 over the high
    d = run(c, w, "09:05", "09:20")
    assert not d["gap"]["final"]["move"] and (d["range"]["high"], d["range"]["low"]) == (25080.0, 24900.0)
    assert not any(a["kind"] == "gap" for a in d["alerts"])


def test_gap_mode_off(prev):
    c = cfg(gap_mode="off")
    w = World(path(GAP_UP))
    d = run(c, w, "09:05", "09:20")
    assert "gap" not in d and d["range"]["high"] == 25080.0


def test_the_gap_telegram_text_buttons_and_the_card(prev):
    c = cfg()
    w = World(path(GAP_UP))
    d = run(c, w, "09:05", "09:20")
    a = next(x for x in d["alerts"] if x["key"] == "gap_final")
    html = msg.nrange_alert(a, c)
    assert "gap range final" in html and "Gap up <b>+120</b>" in html and "CE above 25,240" in html
    data = [b[2] for row in rb.gap_buttons(a["data"]) for b in row if len(b) > 2]
    assert data == ["nr:hi", "nr:lo", "nr:saved"]
    st = rb.state(c, at("09:20"))
    assert st["range"]["gap"]["move"] and st["range"]["gap"]["saved"]["high"] == 25080.0
    assert rb.chart_data(c, D, at("09:20"))["saved"] == SAVED
