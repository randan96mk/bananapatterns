# ruff: noqa: F811  (the shared `pushed` fixture is imported, then named by each test)
"""3 Dec (#65, 1:53–1:57 PM): a repeated "book part" never books again · one lot left is held by default · a bare
"cmp N" never un-pauses an avoided call and links to the call being traded."""

import pytest

from backend.tips import book as bk
from backend.tips import kite_orders as ko
from backend.tips import plan as pl
from backend.tips import reader as rd
from tests.test_tips_kite_auto import CALL1, CH, auto_setup, post, pushed, t19, tick  # noqa: F401

S82200 = "BFO:SENSEX26NOV82200CE"
P82300 = "BFO:SENSEX26NOV82300PE"
CALL65 = "Buy SENSEX 82300 Pe 620/600 2 lots"          # #65 was 84000 PE: the fixture's strike, the channel's texts
PLAN65 = "Sl 500 / Tgt 690/740/790"
DEF65 = ("DEFENSIVE TRADERS: book part qty and keep TSL at cost for rest qty\nAGGRESSIVE TRADERS: book part qty and for rest "
         "qty keep TSL at NPNL")


def sells(s, n_before):
    return [o for o in s.orders()[n_before:] if o["transaction_type"] == "SELL" and o["order_type"] == "MARKET"]


@pytest.mark.parametrize("one_lot", ["hold", "channel"])
def test_65_a_repeated_book_part_never_books_again(pushed, one_lot):
    c, w, s = auto_setup(kite_auto_max_open=5, kite_max_lots=2, kite_auto_book_part=one_lot)
    w.prices.update({P82300: 615.0})
    hid = post(c, w, s, 1, "13:50", CALL65)["hint_id"]
    post(c, w, s, 2, "13:51", PLAN65)
    tick(c, w, {P82300: 615.0}, "13:52")
    k = bk.load(hid)["kite"]
    assert k["state"] == "entered" and k["qty"] == 40 and k["qty_open"] == 40
    tick(c, w, {P82300: 659.0}, "13:55")
    r = post(c, w, s, 3, "13:56", DEF65)
    assert r["hint_id"] == hid and r["act"]["action"] == "partial" and r["act"]["cost"]
    tick(c, w, {P82300: 659.0}, "13:56", 30)
    k = bk.load(hid)["kite"]
    assert k["qty_open"] == 20 and k["part_booked_at"] and k["stop_px"] == k["entry_px"]          # 20 of 40 sold, stop to cost
    n = len(s.orders())
    r = post(c, w, s, 4, "13:57", "666\n" + DEF65)                                                  # the channel's repost
    assert r["hint_id"] == hid
    tick(c, w, {P82300: 663.0}, "13:57", 30)
    k = bk.load(hid)["kite"]
    assert sells(s, n) == [] and k["state"] == "entered" and k["qty_open"] == 20                      # no order, one lot open
    assert any("part already booked · rest trails at cost (stop " in p for p in pushed)
    assert any("part already booked" in str(x) for x in k["log"])
    post(c, w, s, 5, "13:58", "book full")                                                           # a full exit still exits
    tick(c, w, {P82300: 665.0}, "13:58", 30)
    k = bk.load(hid)["kite"]
    assert k["state"] == "closed" and k["qty_open"] == 0 and len(sells(s, n)) == 1


def test_one_lot_left_is_held_by_default_and_booked_with_channel(pushed):
    c, w, s = auto_setup()
    assert c.tips.kite_auto_book_part == "hold"
    hid = post(c, w, s, 1, "12:50", CALL1)["hint_id"]
    tick(c, w, {S82200: 538.0}, "12:51")
    tick(c, w, {S82200: 590.0}, "13:00")
    n = len(s.orders())
    post(c, w, s, 2, "13:01", "book part qty and keep TSL at cost")
    tick(c, w, {S82200: 590.0}, "13:01", 30)
    k = bk.load(hid)["kite"]
    assert k["state"] == "entered" and k["legs"]["stop"]["trigger"] == 540 and sells(s, n) == []   # held, stop to cost
    c.tips.kite_auto_book_part = "channel"                                                          # today's rule, by the setting
    post(c, w, s, 3, "13:02", "book part qty")
    tick(c, w, {S82200: 591.0}, "13:03")
    assert bk.load(hid)["kite"]["state"] == "closed"


def test_a_bare_cmp_links_to_the_traded_call_and_never_unpauses(pushed):
    c, w, s = auto_setup(kite_auto_max_open=5)
    w.prices.update({S82200: 538.0, P82300: 650.0})
    hb = post(c, w, s, 1, "10:20", CALL1)["hint_id"]                                               # #B: filled
    tick(c, w, {S82200: 538.0, P82300: 650.0}, "10:21")
    assert bk.load(hb)["kite"]["state"] == "entered"
    ra = post(c, w, s, 2, "10:30", "BUY SENSEX 82300 PE ABOVE 690\nSL 600\nTGT 750/800")         # #A: avoided
    ha = ra["hint_id"]
    assert post(c, w, s, 3, "10:32", "AVOID THIS")["hint_id"] == ha
    a = bk.load(ha)
    assert a["run"]["paused"] and a["kite"]["state"] == "none"
    r = post(c, w, s, 4, "13:57", "Cmp 663")
    assert r["hint_id"] == hb and r["act"] == {"action": "active", "value": 663.0, "from_cmp": True}
    a = bk.load(ha)
    assert a["run"]["paused"] and not a["run"].get("allowed")
    n = len(pushed)
    tick(c, w, {P82300: 700.0}, "13:58")                                                           # above #A's level
    a = bk.load(ha)
    assert a["run"]["paused"] and a["kite"]["state"] == "none"
    assert [x["status"] for x in ko.rows_for(ha)] == ["cancelled"]                                # only the entry the avoid cancelled
    assert not [p for p in pushed[n:] if f"take {ha}" in p or ("entry reached" in p and f"#{ha}" in p)]
    # the only open call paused: a bare cmp is a note on it, never an activation
    h = {"run": {"state": "waiting", "paused": True, "allowed": False}, "plan": {}, "events": []}
    assert bk.channel_action(c, h, pl.followup_action("cmp 663"), "cmp 663", t19("13:59")) == "noted (paused · the channel said avoid)"
    assert h["run"]["paused"]
    # an explicit "active" as a reply to #A's post un-pauses it as today
    rd.ingest(c, CH, 5, t19("14:00"), "active", False, source="live", push=True, model=False, client=s, reply_to=2)
    a = bk.load(ha)
    assert not a["run"]["paused"] and a["run"]["allowed"]
