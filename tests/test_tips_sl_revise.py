# ruff: noqa: F811  (the shared `pushed` fixture is imported, then named by each test)
"""🛑 The channel's "sl N" in ANY follow-up revises the stop, even one the channel set itself, alongside the post's own
action (1 Dec 12:21–12:24: "near 540 active.. you can add sl 480" placed the add and dropped the SL)."""

from backend.tips import book as bk
from backend.tips import kite_orders as ko
from backend.tips import reader as rd
from backend.tips import track as tr
from tests.test_tips_kite_auto import CH, D19, auto_setup, post, pushed, sworld, t19, tick  # noqa: F401
from tests.tips_world import EXP, opt

S84800 = "BFO:SENSEX26NOV84800PE"
CALL = "buy sensex 84800 pe above 575 SL 500 3 lots"
ADD = "add more 3 lots near 540 after activation"
TGT = "tgt 640/677/700"


def dworld(**prices):
    w = sworld(**prices)
    w.dumps["BFO"] = w.dumps["BFO"] + [opt("SENSEX", 84800, t, EXP, seg="BFO-OPT", lot=20) for t in ("CE", "PE")]
    return w


def reply(c, w, client, pid, hhmm, text, to):
    for ex, names in (("NFO", {"BANKNIFTY", "NIFTY"}), ("BFO", {"SENSEX"})):
        tr.refresh_instruments(w, ex, names, D19)
    return rd.ingest(c, CH, pid, t19(hhmm), text, False, source="live", push=True, model=False, client=client, reply_to=to)


def entered(**kw):
    c, _, s = auto_setup(kite_max_lots=6, kite_risk_per_trade=20000.0, **kw)
    w = dworld(**{S84800: 560.0})
    hid = post(c, w, s, 1, "12:21", CALL)["hint_id"]
    post(c, w, s, 2, "12:21", ADD)
    post(c, w, s, 3, "12:21", TGT)
    tick(c, w, {S84800: 596.0}, "12:22")
    k = bk.load(hid)["kite"]
    assert k["state"] == "entered" and k["qty_open"] == 60 and k["legs"]["stop"]["trigger"] == 500
    return c, w, s, hid


def test_1_dec_the_add_activation_and_its_sl_both_apply(pushed):
    c, w, s, hid = entered(kite_follow_adds=True)
    assert [x for x in ko.rows_for(hid) if x["leg"] == "add"]                 # the add rests at 540 from the fill
    n0 = len(pushed)
    r = reply(c, w, s, 4, "12:23", "near 540 active.. you can add sl 480", 2)
    assert r["kind"] == "follow_up" and r["hint_id"] == hid and r["act"]["action"] == "active"
    h = bk.load(hid)
    assert h["stop"]["value"] == 480 and h["stop"]["src"] == "channel" and h["plan"]["stop"]["value"] == 480
    assert h["kite"]["legs"]["stop"]["trigger"] == 480 and h["kite"]["stop_px"] == 480
    assert any("channel SL 500 → 480 (with the add's activation)" in e["text"] for e in h["events"])
    new = pushed[n0:]
    assert len(new) == 1 and "SL 500 → 480" in new[0] and "near 540 active" in new[0]
    tick(c, w, {S84800: 539.0}, "12:23", 30)
    k = bk.load(hid)["kite"]
    assert k["qty_open"] == 120 and k["entry_px"] == round((k["entry_px0"] + 540) / 2, 2)
    assert (k["legs"]["stop"]["trigger"], k["legs"]["stop"]["qty"]) == (480, 120)
    stop = next(x for x in ko.rows_for(hid) if x["leg"] == "stop")
    assert (stop["trigger"], stop["qty"]) == (480, 120)


def test_a_bare_sl_revises_the_channels_own_stop_before_and_after_the_fill(pushed):
    c, _, s = auto_setup(kite_max_lots=6, kite_risk_per_trade=20000.0)
    w = dworld(**{S84800: 560.0})
    hid = post(c, w, s, 1, "12:21", CALL)["hint_id"]
    post(c, w, s, 2, "12:21", TGT)
    assert bk.load(hid)["kite"]["state"] in ko.ARMED
    r = reply(c, w, s, 3, "12:21", "sl 490", 1)                               # before the fill: the plan + the armed entry
    h = bk.load(hid)
    assert r["hint_id"] == hid and h["stop"]["value"] == 490 and h["plan"]["stop"]["value"] == 490 and h["kite"]["stop_px"] == 490
    tick(c, w, {S84800: 596.0}, "12:22")
    assert bk.load(hid)["kite"]["legs"]["stop"]["trigger"] == 490              # the stop placed on the fill uses it
    reply(c, w, s, 4, "12:23", "sl 480", 1)                                    # after the fill: the Kite SL modified
    h = bk.load(hid)
    assert h["stop"]["value"] == 480 and h["kite"]["legs"]["stop"]["trigger"] == 480
    assert any("channel SL 490 → 480" in e["text"] for e in h["events"])


def test_the_same_sl_a_result_post_and_a_spot_stop_revise_nothing(pushed, monkeypatch):
    c, w, s, hid = entered()
    calls = []
    real = ko._move_stop
    monkeypatch.setattr(ko, "_move_stop", lambda *a, **kw: calls.append(a) or real(*a, **kw))
    reply(c, w, s, 4, "12:23", "sl 500", 1)                                    # again: unchanged, no Kite call
    reply(c, w, s, 5, "12:23", "sl 84500 spot", 1)                             # a spot stop: never a premium revision
    h = bk.load(hid)
    assert h["stop"]["value"] == 500 and h["kite"]["legs"]["stop"]["trigger"] == 500 and not calls
    h = {**h, "stop": {"kind": "premium", "value": 500, "src": "channel"}}
    assert rd.channel_stop_of(h, "sl hit at 480", t19("12:24"), {"action": "sl_hit"}) is None
    assert rd.channel_stop_of(h, "sl 500", t19("12:24"), {"action": "price"}) is None
    assert rd.channel_stop_of(h, "sl 480", t19("12:24"), {"action": "price"}) == 480
    assert rd.channel_stop_of({**h, "status": "closed"}, "sl 480", t19("12:24"), {"action": "price"}) is None
