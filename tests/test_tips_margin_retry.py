# ruff: noqa: F811  (the shared `pushed` fixture is imported, then named by each test)
"""💰 tips.kite_margin_reduce: an entry / add of 2+ lots Kite rejects for insufficient funds goes ONCE more with the lots
that fit (floor(available × 0.97 ÷ margin per lot)); a 1-lot order, any other reason, nothing that fits, a second margin
rejection, the switch off and a skipped card stay rejected; the paper book keeps the channel's size."""

import pytest

from backend.tips import book as bk
from backend.tips import kite_orders as ko
from backend.tips.book import TipsError
from tests.test_tips_kite import Broker, pushed, setup  # noqa: F401
from tests.tips_world import BN12, KEY12, at, world

MSG = "Insufficient funds. Margin required: 79309.00. Margin available: 73953.30. Check orderbook for open orders."
TINY = "Insufficient funds. Margin required: 79309.00. Margin available: 20000.00. Check orderbook for open orders."
BN_ADD = BN12 + "\nAdd 2 lots near 240"


def test_parse_variants():
    assert ko.margin_short(MSG) == (79309.0, 73953.3)
    assert ko.margin_short("insufficient FUNDS. margin required: Rs. 1,79,309.50. margin available: ₹ 73,953.30.") == (179309.5, 73953.3)
    assert ko.margin_short("Insufficient funds. Margin required: ₹79,309 Margin available: Rs 73953") == (79309.0, 73953.0)
    assert ko.margin_short("Markets are closed right now") is None
    assert ko.margin_short(None) is None
    assert ko.margin_lots(3, 79309.0, 73953.3) == 2
    assert ko.margin_lots(3, 79309.0, 20000.0) == 0
    assert ko.margin_lots(4, 100000.0, -50.0) == 0


def _entry3(**kw):
    c, b, hid = setup(kite_max_lots=4, **kw)
    ko.place_all(c, b, hid, 3, now=at("10:00"))
    return c, b, hid, b.last(transaction_type="BUY")


def test_three_lots_rejected_for_margin_retried_with_two_at_the_same_price(pushed):
    c, b, hid, e = _entry3()
    paper = {x: bk.load(hid).get(x) for x in ("lots", "position", "size_hint", "status")}
    assert (e["order_type"], e["price"], e["quantity"]) == ("LIMIT", 270, 45)
    b.reject(e["order_id"], MSG)
    r = ko.sync(c, b, at("10:00", sec=10))
    assert r["lines"] == [f"⚠️ Kite · #{hid} entry REJECTED · {MSG}",
                          f"⚡ Kite · #{hid} entry reduced 3 → 2 lots · margin ₹73,953 fits 2 · LIMIT 270"]
    e2 = b.placed[-1]
    assert len(b.placed) == 2 and (e2["order_type"], e2["price"], e2["quantity"], e2["transaction_type"]) == ("LIMIT", 270, 30, "BUY")
    k = bk.load(hid)["kite"]
    assert k["state"] == "armed" and (k["lots"], k["qty"]) == (2, 30) and k["auto_rest"]
    assert k["margin_retry"]["entry"]["from"] == 3 and k["margin_retry"]["entry"]["to"] == 2
    log = [x["text"] for x in k["log"]]
    i = next(j for j, t in enumerate(log) if "entry REJECTED" in t)
    assert "entry reduced 3 → 2 lots · margin ₹73,953 fits 2" in log[i + 1]
    assert any("entry reduced 3 → 2 lots · margin ₹73,953 fits 2" in p for p in pushed)
    # the fill: the stop on the filled quantity
    b.fill(e2["order_id"], 262.0)
    ko.sync(c, b, at("10:01"))
    sl = b.last(order_type="SL")
    assert sl["quantity"] == 30
    # the paper record keeps the channel's size
    assert {x: bk.load(hid).get(x) for x in ("lots", "position", "size_hint", "status")} == paper


def test_nothing_fits_stays_rejected(pushed):
    c, b, hid, e = _entry3()
    b.reject(e["order_id"], TINY)
    r = ko.sync(c, b, at("10:00", sec=10))
    assert r["lines"] == [f"⚠️ Kite · #{hid} entry REJECTED · {TINY}"] and len(b.placed) == 1
    assert bk.load(hid)["kite"]["state"] == "none"


def test_one_lot_is_never_retried(pushed):
    c, b, hid = setup(kite_max_lots=4)
    ko.place_entry(c, b, hid, 1, now=at("10:00"))
    b.reject(b.last(transaction_type="BUY")["order_id"], MSG)
    r = ko.sync(c, b, at("10:00", sec=10))
    assert len(r["lines"]) == 1 and len(b.placed) == 1


def test_second_margin_rejection_is_final(pushed):
    c, b, hid, e = _entry3()
    b.reject(e["order_id"], MSG)
    ko.sync(c, b, at("10:00", sec=10))
    e2 = b.placed[-1]
    b.reject(e2["order_id"], MSG.replace("73953.30", "40000.00"))
    r = ko.sync(c, b, at("10:00", sec=20))
    assert len(r["lines"]) == 1 and "REJECTED" in r["lines"][0] and len(b.placed) == 2
    assert bk.load(hid)["kite"]["state"] == "none"


def test_other_rejection_not_retried(pushed):
    c, b, hid, e = _entry3()
    b.reject(e["order_id"], "Insufficient margin")
    r = ko.sync(c, b, at("10:00", sec=10))
    assert r["lines"] == [f"⚠️ Kite · #{hid} entry REJECTED · Insufficient margin"] and len(b.placed) == 1


def test_switch_off_no_retry(pushed):
    c, b, hid, e = _entry3(kite_margin_reduce=False)
    b.reject(e["order_id"], MSG)
    r = ko.sync(c, b, at("10:00", sec=10))
    assert len(r["lines"]) == 1 and len(b.placed) == 1
    assert "margin_retry" not in bk.load(hid)["kite"] or not bk.load(hid)["kite"]["margin_retry"]


def test_skipped_card_not_retried(pushed):
    c, b, hid, e = _entry3()
    h = bk.load(hid)
    h["status"] = "skipped"
    bk.save(h)
    b.reject(e["order_id"], MSG)
    r = ko.sync(c, b, at("10:00", sec=10))
    assert len(r["lines"]) == 1 and len(b.placed) == 1
    assert any("not reduced: the hint is skipped" in x["text"] for x in bk.load(hid)["kite"]["log"])


def test_kill_switch_blocks_the_retry(pushed):
    c, b, hid, e = _entry3()
    b.reject(e["order_id"], MSG)
    ko.set_kill(c, b, True, at("10:00", sec=5))
    ko.sync(c, b, at("10:00", sec=10))
    assert not [p for p in b.placed[1:] if p["transaction_type"] == "BUY"]


class MarginOnce(Broker):
    """Refuses the first order at placement for margin (some accounts get the refusal at once, not in the book)."""

    def __init__(self, base, msg=MSG):
        super().__init__(base)
        self.once = msg

    def place_order(self, **kw):
        if self.once and kw.get("transaction_type") == "BUY":
            m, self.once = self.once, None
            raise RuntimeError(m)
        return super().place_order(**kw)


def test_refused_at_placement_retried_with_fewer_lots(pushed):
    c, b0, hid = setup(kite_max_lots=4)
    b = MarginOnce(world(**{KEY12: 262.0}))
    h = ko.place_entry(c, b, hid, 3, now=at("10:00"))
    assert len(b.placed) == 1 and b.placed[0]["quantity"] == 30 and b.placed[0]["price"] == 270
    k = h["kite"]
    assert (k["lots"], k["qty"], k["state"]) == (2, 30, "armed")
    assert [x["status"] for x in ko.rows_for(hid)] == ["failed", "placed"]
    assert any("entry REJECTED" in p for p in pushed) and any("entry reduced 3 → 2 lots · margin ₹73,953 fits 2" in p for p in pushed)
    assert any("entry placed BUY 30" in p for p in pushed)


def test_refused_at_placement_switch_off_raises(pushed):
    c, _, hid = setup(kite_max_lots=4, kite_margin_reduce=False)
    b = MarginOnce(world(**{KEY12: 262.0}))
    with pytest.raises(TipsError, match="Insufficient funds"):
        ko.place_entry(c, b, hid, 3, now=at("10:00"))
    assert not b.placed


def _entered_with_add(pushed):
    c, b, hid = setup(text=BN_ADD, kite_max_lots=4, kite_follow_adds=True)
    ko.place_all(c, b, hid, 1, now=at("10:00"))
    b.fill(b.last(transaction_type="BUY")["order_id"], 262.0)
    ko.sync(c, b, at("10:00", sec=10))
    assert ko.add_offer(bk.load(hid)), bk.load(hid).get("adds")
    ko.place_add(c, b, hid, now=at("10:05"))
    return c, b, hid


def test_add_leg_retried_in_the_book(pushed):
    c, b, hid = _entered_with_add(pushed)
    a = b.last(transaction_type="BUY")
    assert (a["order_type"], a["price"], a["quantity"]) == ("LIMIT", 240, 30)
    b.reject(a["order_id"], "Insufficient funds. Margin required: 8,000.00. Margin available: 5,000.00.")
    r = ko.sync(c, b, at("10:05", sec=10))
    assert r["lines"][0] == f"⚠️ Kite · #{hid} add REJECTED · Insufficient funds. Margin required: 8,000.00. Margin available: 5,000.00."
    assert r["lines"][1] == f"⚡ Kite · #{hid} add reduced 2 → 1 lots · margin ₹5,000 fits 1 · LIMIT 240"
    a2 = b.last(transaction_type="BUY")
    assert (a2["order_type"], a2["price"], a2["quantity"]) == ("LIMIT", 240, 15)
    k = bk.load(hid)["kite"]
    assert k["add"]["state"] == "armed" and k["add"]["lots"] == 1 and k["margin_retry"]["add"]["to"] == 1
    assert "entry" not in k["margin_retry"]                    # independent of the entry's retry
    # the second margin rejection of the add is final
    b.reject(a2["order_id"], "Insufficient funds. Margin required: 4,000.00. Margin available: 1,000.00.")
    r = ko.sync(c, b, at("10:05", sec=20))
    assert len(r["lines"]) == 1 and b.last(transaction_type="BUY")["order_id"] == a2["order_id"]
