# ruff: noqa: F811  (the shared `pushed` fixture is imported, then named by each test)
"""💡 3 Dec: a range add post ("ADD MORE NEAR 620-625 , AFTER ACTIVATION\n3 LOTS") links to the call and is stored on
it · targets posted out of order ("TGT 695/640/690" on a buy) are sorted in the trade's direction, the posted order kept."""

from backend.tips import book as bk
from backend.tips import decode as dc
from backend.tips import filter as flt
from backend.tips import plan as pl
from backend.tips import reader as rd
from tests.test_tips_kite_auto import CH, post, pushed, t19  # noqa: F401
from tests.test_tips_seven import world7
from tests.tips_world import cfg

ADD = "ADD MORE NEAR 620-625 , AFTER ACTIVATION\n3 LOTS"
RANGE = {"lots": 3, "level": 625, "level_lo": 620, "level_hi": 625, "cond": "after activation"}


def chatter_model(monkeypatch):
    """The model on, calling everything chatter (the 3 Dec replay): only code links a post."""
    monkeypatch.setattr(flt, "model_allowed", lambda config: True)
    monkeypatch.setattr(flt, "model_classify", lambda config, text, hints: {"kind": "chatter", "hint_id": None, "model": "fake", "ms": 1})


def mpost(c, w, pid, hhmm, text):
    return rd.ingest(c, CH, pid, t19(hhmm), text, False, source="live", push=True, model=True, client=w)


def _adds(hid):
    return [{k: v for k, v in a.items() if k != "at"} for a in (bk.load(hid).get("adds") or [])]


# --- 1. a range add post ------------------------------------------------------------------------------------------------------

def test_add_of_reads_the_four_range_spellings_and_the_two_line_form():
    for t in ("add more near 620-625", "add more near 620–625", "add more near 620/625", "add more near 620 to 625"):
        assert pl.add_of(t) == {"lots": None, "level": 625, "level_lo": 620, "level_hi": 625, "cond": None}, t
        assert pl.add_of(t, "SELL")["level"] == 620, t
    assert pl.add_of(ADD) == RANGE
    assert pl.add_of("add 2 lots near 660 if comes after activation") == {"lots": 2, "level": 660, "cond": "after activation"}
    assert pl.add_of("ADD MORE NEAR 125") == {"lots": None, "level": 125, "cond": None}


def test_3_dec_bare_range_add_links_to_the_call_and_is_stored(pushed, monkeypatch):
    chatter_model(monkeypatch)
    c, w = cfg(), world7()
    hid = post(c, w, w, 1, "09:56", "BUY SENSEX 84700 CE ABOVE 652++")["hint_id"]
    post(c, w, w, 2, "09:56", "3 LOTS")
    post(c, w, w, 3, "09:56", "SL 570")
    r = mpost(c, w, 4, "09:57", ADD)
    assert r["kind"] == "follow_up" and r["hint_id"] == hid
    assert r["line"].startswith("channel adds 3 lots near 620–625 (after activation)")
    assert _adds(hid) == [RANGE]


def test_a_bare_add_11_min_later_does_not_link(pushed, monkeypatch):
    chatter_model(monkeypatch)
    c, w = cfg(), world7()
    hid = post(c, w, w, 1, "09:56", "BUY SENSEX 84700 CE ABOVE 652++")["hint_id"]
    assert flt.add_post(ADD, [bk.load(hid)], t19("10:07")) is None
    r = mpost(c, w, 2, "10:07", ADD)
    assert r["kind"] == "chatter" and r["hint_id"] is None and not bk.load(hid).get("adds")


def test_a_call_with_an_add_does_not_take_a_second_bare_add(pushed, monkeypatch):
    chatter_model(monkeypatch)
    c, w = cfg(), world7()
    hid = post(c, w, w, 1, "09:56", "BUY SENSEX 84700 CE ABOVE 652++")["hint_id"]
    assert mpost(c, w, 2, "09:57", ADD)["hint_id"] == hid
    assert flt.add_post("ADD MORE NEAR 600-605\n2 LOTS", [bk.load(hid)], t19("09:58")) is None
    r = mpost(c, w, 3, "09:58", "ADD MORE NEAR 600-605\n2 LOTS")
    assert r["hint_id"] is None and _adds(hid) == [RANGE]


# --- 2. targets out of order --------------------------------------------------------------------------------------------------

NOTE = "targets re-ordered (posted 695/640/690)"


def test_3_dec_targets_out_of_order_on_a_buy_are_sorted_with_the_note(pushed):
    c, w = cfg(), world7()
    hid = post(c, w, w, 1, "09:56", "BUY SENSEX 84700 CE ABOVE 652++")["hint_id"]
    post(c, w, w, 2, "09:56", "SL 570")
    r = post(c, w, w, 3, "09:57", "TGT 695/640/690")
    assert r["hint_id"] == hid and NOTE in r["line"]
    h = bk.load(hid)
    assert h["targets"] == [690, 695] and h["targets_posted"] == [695, 640, 690]      # 640 under the entry 652: dropped (rule 6)
    assert any(NOTE in e["text"] for e in h["events"])


def test_targets_in_the_call_itself_are_sorted_with_the_note(pushed):
    c, w = cfg(), world7()
    hid = post(c, w, w, 1, "09:56", "BUY SENSEX 84700 CE ABOVE 652\nSL 570\nTGT 695/640/690")["hint_id"]
    h = bk.load(hid)
    assert h["targets"] == [690, 695] and h["targets_posted"] == [695, 640, 690]      # 640 under the entry 652: dropped (rule 6)
    assert any(NOTE in e["text"] for e in h["events"])


def test_sell_targets_descend_and_an_in_order_list_has_no_note():
    d = dc.decode("sell sensex 84700 ce at 120 sl 150 tgt 100/80/60", "2026-11-19")
    assert d["targets"] == [100, 80, 60] and "targets_posted" not in d
    d = dc.decode("sell sensex 84700 ce at 120 sl 150 tgt 60/80/100", "2026-11-19")
    assert d["targets"] == [100, 80, 60] and d["targets_posted"] == [60, 80, 100]
    assert dc.reorder_note(d["targets_posted"]) == "targets re-ordered (posted 60/80/100)"
    d = dc.decode("buy sensex 84700 ce above 652 sl 570 tgt 695/720/760", "2026-11-19")
    assert d["targets"] == [695, 720, 760] and "targets_posted" not in d


def test_an_in_order_targets_post_has_no_note(pushed):
    c, w = cfg(), world7()
    hid = post(c, w, w, 1, "09:56", "BUY SENSEX 84700 CE ABOVE 652++")["hint_id"]
    r = post(c, w, w, 2, "09:57", "TGT 695/720/760")
    assert r["hint_id"] == hid and "re-ordered" not in r["line"]
    h = bk.load(hid)
    assert h["targets"] == [695, 720, 760] and not h.get("targets_posted")
