# ruff: noqa: F811  (the shared `pushed` fixture is imported, then named by each test)
"""💡 Six execution rules from the 1–3 Dec review: the chase cap is a setting (tips.kite_chase_pct, 3 %) and the
channel's activation at market obeys it · a numeric trailing stop ("All keep tsl at 569") goes through the stop path and
never loosens the stop · "buy now" is an activation · the booking style (tips.kite_follow_style) picks a branch of a
split post · the channel's lots cut to the cap are said · a target on the wrong side of the entry is dropped."""

from backend.tips import book as bk
from backend.tips import decode as dc
from backend.tips import filter as flt
from backend.tips import kite_orders as ko
from backend.tips import plan as pl
from tests.test_tips_kite_auto import D19, auto_setup, post, pushed, tick  # noqa: F401
from tests.test_tips_sl_revise import dworld
from tests.test_tips_trigger_retry import kite_says, refuse_sl
from tests.tips_world import EXP, opt

S84800 = "BFO:SENSEX26NOV84800PE"
S84000 = "BFO:SENSEX26NOV84000PE"
CALL = "buy sensex 84800 pe above 575\nSL 500\n\n3 lots"
DEF65 = ("DEFENSIVE TRADERS: book part qty and keep TSL at cost for rest qty\nAGGRESSIVE TRADERS: book part qty and for rest "
         "qty keep TSL at NPNL")
FULL1101 = ("527 to 585*+\n\nDEFENSIVE TRADER: BOOK FULL PROFIT NOW\n \nAGGRESSIVE TRADER: BOOK PART & FOR REST QTY KEEP TSL AT "
            "NPNL (NO PROFIT NO LOSS)")


def rworld(**prices):
    w = dworld(**prices)
    w.dumps["BFO"] = w.dumps["BFO"] + [opt("SENSEX", 84000, t, EXP, seg="BFO-OPT", lot=20) for t in ("CE", "PE")]
    return w


def entries(hid):
    return [r for r in ko.rows_for(hid) if r["leg"] == "entry"]


# --- 1. the chase cap is a setting ---------------------------------------------------------------------------------------

def test_1_dec_1221_call_at_596_is_refused_at_3_pct_and_goes_at_market_at_5(pushed, monkeypatch):
    refuse_sl(monkeypatch, kite_says("596"))                               # Kite: the premium already trades at 596
    c, _, s = auto_setup(kite_max_lots=6, kite_risk_per_trade=20000.0)
    assert c.tips.kite_chase_pct == 3.0
    w = rworld(**{S84800: 596.0})
    hid = post(c, w, s, 1, "12:21", CALL)["hint_id"]
    k = bk.load(hid)["kite"]
    assert k["state"] == "none" and [e["order_type"] for e in entries(hid)] == ["SL"]          # the refused SL row only
    assert "already 3.7 % past the level 575 (now 596) · not chased" in k["auto"]["why"]
    c.tips.kite_chase_pct = 5.0
    hid2 = post(c, w, s, 2, "12:21", CALL.replace("84800 pe", "84000 pe"))["hint_id"]
    assert [e["order_type"] for e in entries(hid2)] == ["SL", "MARKET"]


def test_chase_cap_from_config_and_the_activation_at_market_obeys_it():
    c, _, _ = auto_setup()
    assert ko.chase_max(c) == 0.03 and ko.chase_max(None) == ko.CHASE_MAX
    h = {"side": "BUY", "entry": {"mode": "above", "lo": 575, "level_kind": "premium"}}
    assert ko.entry_plan(h, 596.0, chase=0.03)["refuse"] == "already 3.7 % past the level 575 (now 596) · not chased"
    assert ko.entry_plan(h, 596.0, chase=0.05)["order_type"] == "MARKET"
    z = {"side": "BUY", "entry": {"mode": "zone", "lo": 520, "hi": 530, "level_kind": "premium"}, "run": {"allowed": True}}
    assert ko.entry_plan(z, 560.0, chase=0.03)["refuse"] == "already 5.7 % past the level 530 (now 560) · not chased"
    assert "refuse" not in ko.entry_plan(z, 540.0, chase=0.03) and ko.entry_plan(z, 540.0, chase=0.03)["order_type"] == "MARKET"
    assert "refuse" not in ko.entry_plan(z, 500.0, chase=0.03)                     # under the level: never a chase


# --- 2. a numeric trailing stop -----------------------------------------------------------------------------------------------

def test_numeric_tsl_shapes():
    for t in ("tsl at 569", "keep tsl at 569", "All keep tsl at 569", "tsl 569", "trail sl to 569", "tsl now 569"):
        assert pl.followup_action(t) == {"action": "stop", "value": 569, "trail": True}, t
        assert flt.strong_kind(t.lower()) == "book", t
    assert pl.followup_action("tsl at cost") == {"action": "trail", "cost": True}


def filled():
    c, _, s = auto_setup(kite_max_lots=6, kite_risk_per_trade=20000.0)
    w = rworld(**{S84800: 560.0})
    hid = post(c, w, s, 1, "12:21", CALL)["hint_id"]
    post(c, w, s, 2, "12:21", "tgt 640/677/700")
    tick(c, w, {S84800: 580.0}, "12:22")
    k = bk.load(hid)["kite"]
    assert k["state"] == "entered" and k["legs"]["stop"]["trigger"] == 500
    return c, w, s, hid


def test_all_keep_tsl_on_a_filled_call_modifies_the_kite_sl(pushed):
    c, w, s, hid = filled()
    tick(c, w, {S84800: 610.0}, "12:30")
    r = post(c, w, s, 3, "12:31", "All keep tsl at 569")
    assert r["hint_id"] == hid and r["act"] == {"action": "stop", "value": 569, "trail": True}
    tick(c, w, {S84800: 610.0}, "12:31", 30)
    k = bk.load(hid)["kite"]
    assert k["legs"]["stop"]["trigger"] == 569 and k["state"] == "entered"


def test_all_keep_tsl_on_a_waiting_call_moves_the_plan_stop(pushed):
    c, _, s = auto_setup(kite_max_lots=6, kite_risk_per_trade=20000.0)
    w = rworld(**{S84800: 540.0})
    hid = post(c, w, s, 1, "12:21", CALL)["hint_id"]
    assert bk.load(hid)["kite"]["state"] in ko.ARMED
    r = post(c, w, s, 2, "12:25", "All keep tsl at 569")
    assert r["hint_id"] == hid
    h = bk.load(hid)
    assert h["stop"]["value"] == 569 and h["plan"]["stop"]["value"] == 569


def test_a_tsl_under_the_stop_is_kept(pushed):
    c, w, s, hid = filled()
    tick(c, w, {S84800: 620.0}, "12:30")
    post(c, w, s, 3, "12:31", "tsl at 585")
    tick(c, w, {S84800: 620.0}, "12:31", 30)
    assert bk.load(hid)["kite"]["legs"]["stop"]["trigger"] == 585
    r = post(c, w, s, 4, "12:35", "All keep tsl at 569")
    assert r["hint_id"] == hid and r["line"] == "tsl 569 under the stop 585 · kept"
    tick(c, w, {S84800: 620.0}, "12:35", 30)
    assert bk.load(hid)["kite"]["legs"]["stop"]["trigger"] == 585


# --- 3. "buy now" is an activation ------------------------------------------------------------------------------------------------

def test_buy_now_family_is_an_explicit_activation(pushed):
    for t in ("buy now", "BUY KIYA\n\nIF NOT , BUY NOW", "enter now", "take it now", "go long now"):
        a = pl.followup_action(t)
        assert a["action"] == "active" and not a.get("from_cmp"), t
        assert flt.strong_kind(t.lower()) == "active", t
    for t in ("buy kiya?", "buy now?"):
        assert pl.followup_action(t)["action"] != "active", t
    c, _, s = auto_setup(kite_max_lots=6, kite_risk_per_trade=20000.0)
    w = rworld(**{S84800: 560.0})
    hid = post(c, w, s, 1, "12:21", CALL)["hint_id"]
    r = post(c, w, s, 2, "12:23", "BUY KIYA\n\nIF NOT , BUY NOW")
    assert r["kind"] == "follow_up" and r["hint_id"] == hid and r["act"]["action"] == "active" and not r["act"].get("from_cmp")


# --- 4. the booking style -----------------------------------------------------------------------------------------------------------

def test_65_split_post_under_each_style():
    for st in pl.STYLES:
        a, followed = pl.styled_action(DEF65, st)
        assert a == {"action": "partial", "cost": True, "rest_stop": None} and followed == st
    assert pl.styled_action(FULL1101, "defensive") == ({"action": "exit"}, "defensive")
    assert pl.styled_action(FULL1101, "part_trail") == ({"action": "exit"}, "part_trail")
    assert pl.styled_action(FULL1101, "aggressive") == ({"action": "partial", "cost": True, "rest_stop": None}, "aggressive")
    assert pl.styled_action("book part and trail the rest", "part_trail")[0] == {"action": "partial", "cost": True, "rest_stop": None}
    assert pl.styled_action("book part and trail the rest", "defensive")[0]["cost"] is False
    for st in pl.STYLES:                                                   # a plain "book full" / "exit" exits whatever the style
        assert pl.styled_action("book full", st) == ({"action": "exit"}, None)
        assert pl.styled_action("exit", st)[0] == {"action": "exit"}


def test_the_card_log_says_which_branch_was_followed(pushed):
    c, w, s, hid = filled()
    c.tips.kite_follow_style = "aggressive"
    tick(c, w, {S84800: 640.0}, "12:40")
    r = post(c, w, s, 3, "12:41", FULL1101)
    assert r["hint_id"] == hid and r["act"]["action"] == "partial" and r["style"] == "aggressive"
    assert any(e["text"] == "followed the aggressive branch" for e in bk.load(hid)["events"])


def test_follow_style_is_validated():
    import pytest

    from backend.config import check_tips
    c, _, _ = auto_setup()
    c.tips.kite_follow_style = "yolo"
    with pytest.raises(ValueError, match="kite_follow_style"):
        check_tips(c.tips)
    c.tips.kite_follow_style, c.tips.kite_chase_pct = "defensive", 25
    with pytest.raises(ValueError, match="kite_chase_pct"):
        check_tips(c.tips)


# --- 5. the cap said ------------------------------------------------------------------------------------------------------------------

def test_six_lots_with_cap_two_says_the_cap(pushed):
    c, _, s = auto_setup(kite_max_lots=2, kite_risk_per_trade=20000.0)
    w = rworld(**{S84000: 560.0})
    r = post(c, w, s, 1, "12:21", "BUY SENSEX 84000 PE ABOVE 585++ 6LOTS\nSL 520")
    hid = r["hint_id"]
    k = bk.load(hid)["kite"]
    cap = "channel 6 lots · taken 2 (cap kite_max_lots 2)"
    assert k["state"] in ko.ARMED and k["lots"] == 2
    assert any(cap in x["text"] for x in k["log"])
    assert any(cap in p for p in pushed)                                    # the hint push / the armed line
    from backend.tips import kite_auto as ka
    assert ka.armed_bits(c, bk.load(hid)).endswith(" · " + cap)


# --- 6. a target on the wrong side of the entry -----------------------------------------------------------------------------------------

def test_a_target_under_the_entry_after_sorting_is_dropped(pushed):
    d = dc.decode("BUY SENSEX 84000 PE ABOVE 652\nSL 600\nTGT 695/640/690", D19)
    assert d["targets"] == [690, 695] and d["targets_side_note"] == "T1 640 under the entry 652 · dropped"
    assert pl.wrong_side_targets([600, 640], "BUY", 652) == ([], "T1 600, T2 640 under the entry 652 · dropped")
    assert pl.wrong_side_targets([600, 680], "SELL", 652) == ([600], "T2 680 over the entry 652 · dropped")
    c, _, s = auto_setup(kite_max_lots=6, kite_risk_per_trade=20000.0)
    w = rworld(**{S84000: 630.0})
    hid = post(c, w, s, 1, "12:21", "BUY SENSEX 84000 PE ABOVE 652\nSL 600")["hint_id"]
    r = post(c, w, s, 2, "12:22", "TGT 695/640/690")
    assert r["hint_id"] == hid and "T1 640 under the entry 652 · dropped" in r["line"]
    assert bk.load(hid)["targets"] == [690, 695]


def test_no_target_left_means_no_targets(pushed):
    c, _, s = auto_setup(kite_max_lots=6, kite_risk_per_trade=20000.0)
    w = rworld(**{S84000: 630.0})
    hid = post(c, w, s, 1, "12:21", "BUY SENSEX 84000 PE ABOVE 652\nSL 600")["hint_id"]
    r = post(c, w, s, 2, "12:22", "TGT 600/640")
    assert r["hint_id"] == hid and r["line"].startswith("T1 600, T2 640 under the entry 652 · dropped")
    assert not bk.load(hid).get("targets")


# --- 4 Dec: the model filled the strike in as the target; the channel's TGT post must win -----------------------------------

def test_model_filled_targets_face_the_plausibility_check_and_the_channels_tgt_post_replaces_them(pushed):  # noqa: F811
    from datetime import datetime
    from backend.config import IST
    from backend.tips import decode as dc
    from backend.tips import reader as rd
    now = datetime(2026, 11, 19, 9, 25, tzinfo=IST)
    fill = lambda text, missing: {"side": "BUY", "entry": {"mode": "at", "lo": 818}, "targets": [83500, 83500]}
    d = dc.decode("SENSEX 83500 CE\nCMP IS 818", now, fill)
    assert d["entry"]["lo"] == 818 and d.get("targets") in (None, []) and d["decoded"].get("targets_dropped") == [83500, 83500]
    # a hint that still carries the model's strike-targets (as the live card did): the channel's post replaces them
    c, w, s = auto_setup()
    hid = post(c, w, s, 1, "09:25", "BUY SENSEX 82300 CE AT 818\nTGT 83500/83500")["hint_id"]   # the call text carries the bad list
    h = bk.load(hid)
    h["targets"], h["decoded"] = [83500, 83500], {**(h.get("decoded") or {}), "targets": "ai"}
    bk.save(h)
    r = post(c, w, s, 2, "09:26", "ADD 2 MORE LOTS NEAR 780 IF COMES\n\nsL 700\n\nTGT 870/900/950")
    h = bk.load(hid)
    assert h["targets"] == [870, 900, 950] and "targets revised" in (r.get("line") or "")
    assert rd.targets_replaceable({"targets": [83500], "entry": {"lo": 818}, "posted_at": now.isoformat(), "run": {"state": "waiting"}}, now)
    assert not rd.targets_replaceable({"targets": [870], "entry": {"lo": 818}, "posted_at": "2026-11-19T08:00:00+05:30", "run": {"state": "waiting"}, "decoded": {}}, now)
