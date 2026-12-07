# ruff: noqa: F811  (the shared `pushed` fixture is imported, then named by each test)
"""💡 7 Dec: the channel's Buffer Rule became card #76 ("BUY SENSEX above 50 · SL 600" on the index) and took 11 later
follow-ups · "BUY SENSEX 83900 CE ABB 700++" read as a market entry · "ABOVE 700 / 2 LOTS" corrected neither the level nor
the size · "ADD MORE NEAR 675/650\\n2-2 LOTS AFTER ACTIVE" made ONE add instead of two."""

from backend.tips import book as bk
from backend.tips import decode as dc
from backend.tips import filter as flt
from backend.tips import kite_orders as ko
from backend.tips import plan as pl
from tests.test_tips_kite_auto import D19, auto_setup, post, pushed, tick  # noqa: F401
from tests.test_tips_seven import reply, world7
from tests.tips_world import EXP, cfg, opt

S83900 = "BFO:SENSEX26NOV83900CE"
BUFFER = ("📌 BUFFER RULE 📌\n\nFor all our SENSEX and NIFTY calls:\n"
          "• We buy above levels — add Rs 50 buffer to the entry\n"
          "• SL: keep the same buffer, e.g. SL 600 means exit below 550\n"
          "• Targets: book a little before the level\n\n"
          "Example: buy above 550 means enter only once it trades 600\nFollow the rules, trade safe 🙏")
CALL = "BUY SENSEX 83900 CE ABB 700++"


def world(**prices):
    w = world7(**prices)
    w.dumps["BFO"] = w.dumps["BFO"] + [opt("SENSEX", 83900, t, EXP, seg="BFO-OPT", lot=20) for t in ("CE", "PE")]
    return w


def texts(hid):
    return [str(e.get("text") or "") for e in bk.load(hid).get("events") or []]


# --- 1 + 2. the Buffer Rule is chatter; the real call takes the follow-ups ------------------------------------------------------

def test_the_buffer_rule_is_never_a_call_and_the_real_call_takes_the_follow_ups(pushed):
    d = dc.decode(BUFFER, D19)
    assert d["symbol"] == "SENSEX" and d["strike"] is None              # what made card #76: SENSEX + "buy above" + "SL 600"
    assert dc.rules_post(BUFFER) and not dc.names_a_call(d, BUFFER) and not dc.looks_like_hint(d, BUFFER)
    assert flt.code_kind(BUFFER, False) == "chatter"
    c, w = cfg(), world(**{S83900: 690.0})
    r = post(c, w, w, 1, "08:34", BUFFER)
    assert (r["kind"], r["hint_id"]) == ("chatter", None) and bk.rows("1 = 1") == []
    call = post(c, w, w, 2, "09:20", CALL)
    assert call["kind"] == "hint"
    hid = call["hint_id"]
    e = bk.load(hid)["entry"]
    assert (e["mode"], e["lo"], e["hi"], e["level_kind"]) == ("above", 700, 700, "premium")
    later = [post(c, w, w, pid, hhmm, t) for pid, hhmm, t in
             ((3, "09:21", "SL 620"), (4, "09:22", "tgt 760/800/850"), (5, "09:30", "active"), (6, "09:40", "tgt 1 done"))]
    assert [(x["kind"], x["hint_id"]) for x in later] == [("follow_up", hid)] * 4
    again = post(c, w, w, 7, "09:45", BUFFER)                          # the rule posted again: chatter, never a follow-up
    assert (again["kind"], again["hint_id"]) == ("chatter", None)
    assert [h["id"] for h in bk.rows("1 = 1")] == [hid]


def test_an_index_level_call_without_a_strike_still_decodes():
    for t in ("BUY SENSEX ABOVE 84000\nSL 83800\nTGT 84300", "buy nifty above 25300 spot sl 25200 tgt 25500"):
        d = dc.decode(t, D19)
        assert d["strike"] is None and d["entry"]["mode"] == "above" and d["entry"]["level_kind"] == "spot", t
        assert dc.index_level_call(d) and dc.looks_like_hint(d, t), t
    d = dc.decode("BUY SENSEX above 50\nSL 600", D19)                   # a premium-sized level on the index: no call
    assert not dc.names_a_call(d, "BUY SENSEX above 50\nSL 600") and not dc.looks_like_hint(d, "BUY SENSEX above 50\nSL 600")
    d = dc.decode("Buy CRUDE 5300 PE NEAR 267\nSL 250\nTGT 275", D19)   # a strike + PE: a call as before
    assert dc.looks_like_hint(d, "Buy CRUDE 5300 PE NEAR 267\nSL 250\nTGT 275")


# --- 3. "abb" / "abv" / "ab" read as above -----------------------------------------------------------------------------------

def test_abb_abv_and_ab_before_a_number_read_as_above():
    for t in (CALL, "BUY SENSEX 83900 CE abv 700", "BUY SENSEX 83900 CE ab 700", "BUY SENSEX 83900 CE ABOVE 700++"):
        e = dc.decode(t, D19)["entry"]
        assert (e["mode"], e["lo"], e["hi"]) == ("above", 700, 700), t
    for t in ("abv 700", "ab 700", "ABB 700++"):
        assert dc.level_of(t) == {"word": t.split()[0].lower(), "mode": "above", "lo": 700, "hi": 700}, t


# --- 4. "ABOVE 700 / 2 LOTS": the level and the size ---------------------------------------------------------------------------

def test_a_level_and_lots_reply_corrects_both_and_logs_both(pushed):
    assert dc.level_of("ABOVE 700 / 2 LOTS") == {"word": "above", "mode": "above", "lo": 700, "hi": 700, "lots": 2}
    assert dc.level_of("above 700\n2 lots")["lots"] == 2 and "lots" not in dc.level_of("ABOVE 700")
    c, w = cfg(), world(**{S83900: 640.0})
    hid = post(c, w, w, 1, "09:20", "BUY SENSEX 83900 CE ABOVE 650\nSL 560")["hint_id"]
    r = reply(c, w, w, 2, "09:21", "ABOVE 700 / 2 LOTS", 1)
    assert (r["kind"], r["hint_id"]) == ("follow_up", hid)
    assert r["act"] == {"action": "level", "mode": "above", "lo": 700, "hi": 700, "lots": 2}
    h = bk.load(hid)
    assert (h["entry"]["mode"], h["entry"]["lo"], h["entry"]["corrected_from"]) == ("above", 700, 650)
    assert h["size_hint"] == {"lots": 2}
    assert r["line"] == "entry 650 → 700 (the channel's correction) · size → 2 lots"
    ev = texts(hid)
    assert any("entry 650 → 700" in t for t in ev) and any("size from the channel: 2 lots" in t for t in ev)
    # not as a reply: the same post within 10 min of the call links by code (level_post)
    hid2 = post(c, w, w, 3, "09:30", "BUY SENSEX 83900 PE ABOVE 650\nSL 560")["hint_id"]
    r = post(c, w, w, 4, "09:31", "ABOVE 700 / 2 LOTS")
    assert r["hint_id"] == hid2 and bk.load(hid2)["entry"]["lo"] == 700 and bk.load(hid2)["size_hint"] == {"lots": 2}


# --- 5. "ADD MORE NEAR 675/650  2-2 LOTS": two adds -------------------------------------------------------------------------------

ADD2 = "ADD MORE NEAR 675/650\n2-2 LOTS AFTER ACTIVE"


def test_adds_of_splits_only_the_n_n_form_with_two_levels():
    assert pl.adds_of(ADD2) == [{"lots": 2, "level": 675, "cond": None, "split": True}, {"lots": 2, "level": 650, "cond": None, "split": True}]
    assert [a["level"] for a in pl.adds_of(ADD2, "SELL")] == [650, 675]
    assert pl.adds_of("add 2 lots near 675/650") == [{"lots": 2, "level": 675, "level_lo": 650, "level_hi": 675, "cond": None}]
    assert pl.adds_of("ADD MORE NEAR 675") == [{"lots": None, "level": 675, "cond": None}]
    assert len(pl.adds_of("we will add more near 635-600 after breakout activation \n3-3 lots")) == 1   # a dash zone stays one add
    act = pl.followup_action(ADD2)
    assert (act["action"], act["lots"], act["level"], [a["level"] for a in act["adds"]]) == ("add", 2, 675, [675, 650])
    d = dc.decode("BUY SENSEX 83900 CE ABOVE 700\nSL 600\nADD MORE NEAR 675/650\n2-2 LOTS", D19)
    assert [(a["lots"], a["level"]) for a in d["adds"]] == [(2, 675), (2, 650)]


def test_two_adds_on_a_filled_call_arm_in_turn_inside_the_cap(pushed):
    c, _, s = auto_setup(kite_max_lots=6, kite_risk_per_trade=20000.0, kite_follow_adds=True)
    w = world(**{S83900: 690.0})
    hid = post(c, w, s, 1, "12:20", "BUY SENSEX 83900 CE ABOVE 700\nSL 600\nTGT 800/850\n2 lots")["hint_id"]
    tick(c, w, {S83900: 705.0}, "12:21")
    assert bk.load(hid)["kite"]["state"] == "entered"
    r = reply(c, w, s, 2, "12:25", ADD2, 1)
    assert (r["kind"], r["hint_id"]) == ("follow_up", hid) and [a["level"] for a in r["act"]["adds"]] == [675, 650]
    k = bk.load(hid)["kite"]
    assert (k["add_offer"]["level"], k["add_offer"]["lots"]) == (675, 2) and [(x["level"], x["lots"]) for x in k["add_next"]] == [(650, 2)]
    adds = [x for x in ko.rows_for(hid) if x["leg"] == "add"]
    assert [(x["order_type"], x["price"], x["qty"]) for x in adds] == [("LIMIT", 675, 40)]
    r = tick(c, w, {S83900: 674.0}, "12:30")                          # the first add fills: the second (650) is armed
    adds = [x for x in ko.rows_for(hid) if x["leg"] == "add"]
    assert [(x["price"], x["qty"]) for x in adds] == [(675, 40), (650, 40)]
    assert any("add filled 675 ×40" in ln and "next: add armed BUY LIMIT 650 ×40" in ln for ln in r["lines"])
    tick(c, w, {S83900: 649.0}, "12:35")
    k = bk.load(hid)["kite"]
    assert (k["qty_open"], k["lots"], k["legs"]["stop"]["qty"]) == (120, 6, 120)                    # 2 + 2 + 2 lots = the cap 6
    assert [x["level"] for x in k["adds_done"]] == [675] and k["add"]["state"] == "filled" and k["add"]["level"] == 650
    post(c, w, s, 3, "12:36", "we will add 2 more near 620")                  # a third, unrelated add: one per post's levels
    assert len([x for x in ko.rows_for(hid) if x["leg"] == "add"]) == 2
