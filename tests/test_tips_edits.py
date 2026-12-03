# ruff: noqa: F811  (the shared `pushed` fixture is imported, then named by each test)
"""✏ Edits never lose the plan (3 Dec 12:54–12:57, #64 "Buy SENSEX 82500 ce above 572"): a call-post edit keeps the
channel's SL / targets / size from the later posts unless the edited text states them; an edited follow-up is re-read
(plan pieces only, never a result twice); a typo target ("Tgt 635/690/73") is dropped alone."""

from backend.tips import book as bk
from backend.tips import kite_orders as ko
from backend.tips import reader as rd
from backend.tips import track as tr
from tests.test_tips_kite_auto import CH, EXP, auto_setup, pushed, t19  # noqa: F401  (pushed: the fixture)
from tests.tips_world import cfg, opt, world

S82500 = "BFO:SENSEX26NOV82500CE"
CALL = "Buy SENSEX 82500 ce above 572"


def w82500(**prices):
    w = world()
    w.dumps["BFO"] = [opt("SENSEX", s, t, EXP, seg="BFO-OPT", lot=20) for s in (82400, 82500) for t in ("CE", "PE")]
    w.prices.update({"BSE:SENSEX": 82236.0, **prices})
    return w


def post(c, w, client, pid, hhmm, text, sec=0):
    tr.refresh_instruments(w, "BFO", {"SENSEX"}, t19(hhmm).date())
    return rd.ingest(c, CH, pid, t19(hhmm, sec), text, False, source="live", push=True, model=False, client=client)


def test_the_3_dec_sequence_keeps_the_plan_and_auto_arms_and_fills(pushed):
    c, _, s = auto_setup()
    w = w82500(**{S82500: 540.0})
    hid = post(c, w, s, 1, "12:53", CALL)["hint_id"]
    assert bk.load(hid)["stop"]["src"] == "provisional"
    post(c, w, s, 2, "12:54", "Sl 500")
    assert bk.load(hid)["stop"]["value"] == 500
    r3 = post(c, w, s, 3, "12:54", "Tgt 635/690/73", 20)
    assert r3["hint_id"] == hid and "targets 635/690 · 73 ignored (looks like a typo)" in r3["line"]
    assert bk.load(hid)["targets"] == [635, 690] and bk.load(hid)["plan"]["ok"]
    rd.edited(c, CH, 3, "Tgt 635/690/730", t19("12:54", 40), client=s)          # the follow-up edit is re-read
    h = bk.load(hid)
    assert h["targets"] == [635, 690, 730]
    assert any('the channel edited a follow-up (was: "Tgt 635/690/73")' in e["text"] for e in h["events"])
    rd.edited(c, CH, 1, CALL + "\n2 lots", t19("12:55"), client=s)              # the call-post edit adds "2 lots"
    h = bk.load(hid)
    assert h["stop"]["value"] == 500 and h["stop"].get("src", "channel") == "channel"
    assert h["targets"] == [635, 690, 730] and h["size_hint"] == {"lots": 2} and h["plan"]["ok"]
    assert any(e["text"] == "post edited · kept the channel's SL 500 and targets 635/690/730 from the later posts" for e in h["events"])
    assert h["kite"]["state"] == "armed" and h["kite"]["by"] == "auto"
    w.prices[S82500] = 572.8
    tr.poll(c, w, t19("12:57"))
    ko.sync(c, s, t19("12:57", 1))
    h = bk.load(hid)
    assert h["run"]["entry_px"] == 572.8


def test_a_call_edit_with_its_own_sl_wins(pushed):
    c = cfg()
    w = w82500(**{S82500: 540.0})
    hid = post(c, w, w, 1, "12:53", CALL)["hint_id"]
    post(c, w, w, 2, "12:54", "Sl 500")
    rd.edited(c, CH, 1, CALL + "\nSL 480", t19("12:55"), client=w)
    assert bk.load(hid)["stop"]["value"] == 480


def test_an_edited_sl_hit_does_not_exit_again(pushed):
    c = cfg()
    w = w82500(**{S82500: 540.0})
    hid = post(c, w, w, 1, "12:53", CALL + "\nSL 500\nTgt 635/690/730")["hint_id"]
    post(c, w, w, 2, "13:10", "sl hit")
    n = len(bk.load(hid)["events"])
    st = bk.load(hid)["status"]
    rd.edited(c, CH, 2, "sl hit ❌", t19("13:11"), client=w)
    h = bk.load(hid)
    assert h["status"] == st and len(h["events"]) == n + 1 and "sl_hit not acted on again" in h["events"][-1]["text"]


def test_a_chatter_post_edited_into_targets_completes_the_plan(pushed):
    c = cfg()
    w = w82500(**{S82500: 540.0})
    hid = post(c, w, w, 1, "12:53", CALL + "\nSL 500")["hint_id"]
    r = post(c, w, w, 2, "12:54", "good luck all")
    assert r["kind"] == "chatter" and not bk.load(hid)["targets"]
    out = rd.edited(c, CH, 2, "Tgt 600/650", t19("12:55"), client=w)
    h = bk.load(hid)
    assert out["hint_id"] == hid and h["targets"] == [600, 650] and h["plan"]["ok"]


def test_a_typo_target_in_the_call_text_is_dropped_alone():
    from backend.tips import decode as dc
    from backend.tips import filter as flt
    d = dc.decode(CALL + "\nSL 500\nTgt 635/690/73", t19("12:53"))
    assert d["targets"] == [635, 690] and d["targets_typo"] == [73]
    assert dc.decode(CALL + "\nTgt 5/8", t19("12:53"))["targets"] == [5, 8]       # none plausible: as before
    h = {"side": "BUY", "entry": {"mode": "above", "lo": 572, "hi": 572}}
    assert flt.bare_targets("635/690/73", h) == [635, 690, 73]
