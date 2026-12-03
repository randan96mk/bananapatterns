# ruff: noqa: F811  (the shared `pushed` fixture is imported, then named by each test)
"""⏳ 30 Nov (hint #43): "Cmp near 550  Wait for level to cross" is a wait, never an activation; the channel's "active"
respects an above / below level (the record run and the resting Kite order); the opt-in exit on "not active" right after
an activation fill (tips.kite_exit_on_not_active, off by default)."""

import pytest

from backend.database.models import get_db, set_setting
from backend.tips import book as bk
from backend.tips import filter as flt
from backend.tips import kite_book as kb
from backend.tips import kite_orders as ko
from backend.tips import plan as pl
from backend.tips import track as tr
from tests.test_tips_kite_auto import EXP, WAITZONE, auto_setup, post, pushed, sworld, t19, tick  # noqa: F401
from tests.tips_world import cfg, opt

S84200 = "BFO:SENSEX26NOV84200CE"
CALL = "BUY SENSEX 84200 CE above 578\nSL 500\nTGT 620/660/700\n2 lots"
WAIT30 = "Cmp near 550  Wait for level to cross"


def aworld(**prices):
    w = sworld(**prices)
    w.dumps["BFO"] = w.dumps["BFO"] + [opt("SENSEX", 84200, t, EXP, seg="BFO-OPT", lot=20) for t in ("CE", "PE")]
    return w


@pytest.fixture(autouse=True)
def no_model(monkeypatch):
    """No model call anywhere in these paths: the classifier raises if it is ever asked."""
    def boom(*a, **k):
        raise AssertionError("a model call")
    monkeypatch.setattr(flt, "model_classify", boom)


def armed(c=None, **kw):
    """9:57 AM: the call above 578 with the premium at 550 → auto arms 2 lots, an SL trigger 578 resting (the simulator)."""
    if c is None:
        c, _, s = auto_setup(**kw)
    else:
        s = ko.sim()
    w = aworld(**{S84200: 550.0})
    tr.refresh_instruments(w, "BFO", {"SENSEX"}, t19("09:00").date())
    tr.poll(c, w, t19("09:56", 30))
    hid = post(c, w, s, 1, "09:57", CALL)["hint_id"]
    tr.poll(c, w, t19("09:57", 30))
    k = bk.load(hid)["kite"]
    assert k["state"] == "armed" and k["arm"]["kind"] == "slm" and k["arm"]["trigger"] == 578 and k["qty"] == 40
    return c, w, s, hid


def entry_rows(hid):
    return [r for r in ko.rows_for(hid) if r["leg"] == "entry"]


def activation_fill(**kw):
    """The price runs past 578 to 585 (quote only), the channel says "Active now" before the trigger fills: the resting
    order is cancelled and the entry goes at MARKET (an activation fill at 10:00)."""
    c, w, s, hid = armed(**kw)
    w.prices[S84200] = 585.0
    tr.poll(c, w, t19("09:59", 30))
    post(c, w, s, 2, "09:59", "Active now")
    rows = entry_rows(hid)
    assert [r["status"] for r in rows][0] == "cancelled" and rows[-1]["order_type"] == "MARKET"
    assert bk.load(hid)["kite"]["entry_by_activation"] is True
    tick(c, w, {S84200: 585.0}, "10:00")
    k = bk.load(hid)["kite"]
    assert k["state"] == "entered" and k["entry_by_activation"] is True and k["entry_at"].startswith("2026-11-19T10:00")
    return c, w, s, hid


# --- 1 · followup_action / strong_kind --------------------------------------------------------------------------------------

@pytest.mark.parametrize("text, act, kind", [
    ("cmp 550", {"action": "active", "value": 550.0, "from_cmp": True}, "active"),
    ("Cmp near 550 wait for level to cross", {"action": "wait", "value": 550.0}, "wait"),
    (WAIT30, {"action": "wait", "value": 550.0}, "wait"),
    ("active, wait for 2 lots", {"action": "active", "value": None}, "active"),
    ("Cmp 550 if sustains", {"action": "wait", "value": 550.0}, "wait"),
    ("Cmp 550 not yet", {"action": "wait", "value": 550.0}, "wait"),
    ("wait", {"action": "wait"}, "wait"),
])
def test_cmp_with_a_wait_phrase_is_a_wait(text, act, kind):
    assert pl.followup_action(text) == act
    assert flt.strong_kind(text) == kind


def test_the_wait_line_keeps_the_cmp_figure():
    h = {"run": None, "plan": {}, "events": []}
    assert bk.channel_action(cfg(), h, {"action": "wait", "value": 550.0}, WAIT30, t19("09:58")) == "the channel says wait · cmp 550 · no action"
    assert bk.channel_action(cfg(), h, {"action": "wait"}, "wait", t19("09:58")) == "the channel says wait · no action"


def test_entry_hit_allowed_respects_an_above_level():
    run = {"allowed": True}
    above = {"entry": {"mode": "above", "lo": 578, "hi": 578}, "side": "BUY"}
    assert pl.entry_hit(above, run, 539.35) is False and pl.entry_hit(above, run, 580.0) is True
    below = {"entry": {"mode": "below", "lo": 300, "hi": 300}, "side": "BUY"}
    assert pl.entry_hit(below, run, 320.0) is False and pl.entry_hit(below, run, 299.0) is True
    zone = {"entry": {"mode": "zone", "lo": 360, "hi": 370, "when_comes": True, "needs_activation": True}, "side": "BUY"}
    assert pl.entry_hit(zone, run, 400.0) is True and pl.entry_hit(zone, {"allowed": False}, 365.0) is False


# --- the 30 Nov replay ----------------------------------------------------------------------------------------------------

def test_30_nov_replay_wait_never_buys_at_market(pushed):
    c, w, s, hid = armed()
    out = post(c, w, s, 2, "09:58", WAIT30)
    assert out["kind"] == "follow_up" and out["hint_id"] == hid
    assert out["act"] == {"action": "wait", "value": 550.0} and out["line"] == "the channel says wait · cmp 550 · no action"
    h = bk.load(hid)
    assert not h["run"].get("allowed") and h["kite"]["state"] == "armed"
    rows = entry_rows(hid)
    assert len(rows) == 1 and rows[0]["status"] == "placed" and rows[0]["trigger"] == 578
    assert not any(r["order_type"] == "MARKET" for r in ko.rows_for(hid))
    tick(c, w, {S84200: 539.35}, "09:59")
    h = bk.load(hid)
    assert h["run"]["state"] == "waiting" and h["kite"]["state"] == "armed"             # no "entry reached" at 539.35
    assert not any("entry reached" in str(e.get("text")) for e in h["events"])
    tick(c, w, {S84200: 580.0}, "10:02")
    h = bk.load(hid)
    assert h["run"]["state"] != "waiting" and h["run"]["entry_px"] == 580.0               # the record: reached at the level
    assert h["kite"]["state"] == "entered" and h["kite"]["entry_px"] == 578 and not h["kite"]["entry_by_activation"]
    assert len(entry_rows(hid)) == 1                                                      # the trigger filled, as today


def test_explicit_active_under_the_level_waits_at_the_trigger(pushed):
    c, w, s, hid = armed()
    out = post(c, w, s, 2, "09:58", "Active now")
    assert out["act"]["action"] == "active"
    assert out["line"] == "channel active · level 578 not crossed · waiting at the trigger"
    h = bk.load(hid)
    assert h["kite"]["state"] == "armed" and h["run"]["allowed"] is True
    rows = entry_rows(hid)
    assert len(rows) == 1 and rows[0]["status"] == "placed" and rows[0]["order_type"] != "MARKET"
    line = "channel active · level 578 not crossed (now 550) · waiting at the trigger"
    assert any(x["text"] == f"Kite DRY: {line}" for x in h["kite"]["log"]) and any(e["text"] == line for e in h["events"])
    tick(c, w, {S84200: 560.0}, "10:00")
    assert bk.load(hid)["run"]["state"] == "waiting"                                      # allowed never bypasses 578
    tick(c, w, {S84200: 579.0}, "10:01")
    assert bk.load(hid)["kite"]["state"] == "entered" and bk.load(hid)["kite"]["entry_px"] == 578


def test_explicit_active_past_the_level_cancels_and_goes_at_market(pushed):
    c, w, s, hid = activation_fill()
    assert bk.load(hid)["kite"]["entry_px"] == 585.0


def test_active_on_a_zone_with_wait_words_fills_at_once(pushed):
    c = cfg()
    c.tips.kite_mode = "dry"
    w = sworld(**{"BFO:SENSEX26NOV82300CE": 365.0})
    hid = post(c, w, w, 1, "11:00", WAITZONE)["hint_id"]
    tr.poll(c, w, t19("11:00", 30))
    assert ko.place_all(c, ko.sim(), hid, 1, now=t19("11:01"))["kite"]["state"] == "armed_wait"
    post(c, w, w, 2, "11:10", "active, wait for 2 lots")
    rows = ko.rows_for(hid)
    assert rows[0]["order_type"] == "MARKET" and bk.load(hid)["kite"]["entry_by_activation"] is True


# --- 3 · the opt-in exit on "not active" ------------------------------------------------------------------------------------

def test_not_active_after_an_activation_fill_off_by_default(pushed):
    assert cfg().tips.kite_exit_on_not_active is False and cfg().tips.kite_exit_on_not_active_min == 10
    c, w, s, hid = activation_fill()
    n = len(ko.rows_for(hid))
    post(c, w, s, 3, "10:03", "Not active, avoid")
    k = bk.load(hid)["kite"]
    assert k["state"] == "entered" and len(ko.rows_for(hid)) == n
    assert not any("not exited" in x["text"] or "exited at market" in x["text"] for x in k["log"])


def test_not_active_within_the_limit_exits_once_at_market(pushed):
    c, w, s, hid = activation_fill(kite_exit_on_not_active=True)
    w.prices[S84200] = 579.0
    tr.poll(c, w, t19("10:04"))
    post(c, w, s, 3, "10:04", "Not active, avoid")
    k = bk.load(hid)["kite"]
    ex = [r for r in ko.rows_for(hid) if r["leg"] == "exit"]
    assert len(ex) == 1 and ex[0]["order_type"] == "MARKET" and ex[0]["qty"] == 40
    line = "exited at market on 'not active' (activation fill 4 min ago) · −₹240"
    assert any(x["text"] == f"Kite DRY: {line}" for x in k["log"])
    assert any(p.endswith(f"#{hid} {line}") for p in pushed)
    tick(c, w, {S84200: 579.0}, "10:05")
    k = bk.load(hid)["kite"]
    assert k["state"] == "closed" and k["qty_open"] == 0 and k["reason"] == "the channel's not active (activation fill)"
    assert hid in kb.by_hint("dry")                                                       # the ledger row
    post(c, w, s, 4, "10:06", "Not active, avoid")                                        # once: nothing more
    assert len([r for r in ko.rows_for(hid) if r["leg"] == "exit"]) == 1


def test_not_active_after_a_level_fill_is_not_exited(pushed):
    c, w, s, hid = armed(kite_exit_on_not_active=True)
    tick(c, w, {S84200: 580.0}, "10:00")
    assert bk.load(hid)["kite"]["state"] == "entered"
    post(c, w, s, 2, "10:03", "Not active, avoid")
    k = bk.load(hid)["kite"]
    assert k["state"] == "entered" and not [r for r in ko.rows_for(hid) if r["leg"] == "exit"]
    assert any(x["text"].endswith("not exited: the fill came from the level, not an activation") for x in k["log"])


def test_not_active_too_late_is_not_exited(pushed):
    c, w, s, hid = activation_fill(kite_exit_on_not_active=True)
    post(c, w, s, 3, "10:12", "Not active, avoid")
    k = bk.load(hid)["kite"]
    assert k["state"] == "entered" and not [r for r in ko.rows_for(hid) if r["leg"] == "exit"]
    assert any(x["text"].endswith("not exited: 12 min after the fill (limit 10)") for x in k["log"])


def test_not_active_with_the_kill_switch_is_refused(pushed):
    c, w, s, hid = activation_fill(kite_exit_on_not_active=True)
    with get_db() as conn:
        set_setting(conn, ko.KILL_KEY, "1")
    post(c, w, s, 3, "10:04", "Not active, avoid")
    k = bk.load(hid)["kite"]
    assert k["state"] == "entered" and not [r for r in ko.rows_for(hid) if r["leg"] == "exit"]
    assert any(x["text"].endswith("not exited: kill switch ON") for x in k["log"])


def test_not_active_in_dry_mode_exits_through_the_simulator(pushed):
    c = cfg()
    c.tips.kite_mode = "dry"
    c.tips.kite_entry_until = "15:00"
    c.tips.kite_exit_on_not_active = True
    w = aworld(**{S84200: 550.0})
    s = ko.sim()
    hid = post(c, w, w, 1, "09:57", CALL)["hint_id"]
    tr.poll(c, w, t19("09:57", 30))
    ko.place_all(c, s, hid, 2, now=t19("09:58"))
    assert bk.load(hid)["kite"]["arm"]["kind"] == "slm"
    w.prices[S84200] = 585.0
    tr.poll(c, w, t19("09:59", 30))
    post(c, w, w, 2, "09:59", "Active now")
    tick(c, w, {S84200: 585.0}, "10:00")
    assert bk.load(hid)["kite"]["state"] == "entered" and bk.load(hid)["kite"]["entry_by_activation"]
    post(c, w, w, 3, "10:02", "Not active, avoid")
    ex = [r for r in ko.rows_for(hid) if r["leg"] == "exit"]
    assert len(ex) == 1 and ko.is_dry_row(ex[0])
    tick(c, w, {S84200: 584.0}, "10:03")
    assert bk.load(hid)["kite"]["state"] == "closed"


def test_the_minutes_validator():
    from backend.config import check_tips
    c = cfg()
    c.tips.kite_exit_on_not_active_min = 31
    with pytest.raises(ValueError):
        check_tips(c.tips)
