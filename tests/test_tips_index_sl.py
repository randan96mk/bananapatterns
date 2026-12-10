# ruff: noqa: F811  (the shared `pushed` fixture is imported, then named by each test)
"""🛑 10 Dec: the channel's index-level ("cash level") SL, switchable with a premium SL: "sl keep at 84400 cash level"
(not a reply) on a filled SENSEX 84000 CE → the app watches the index and exits on any trade through the level; the SL on
Kite moves to a disaster backstop under the premium expected at the level. The latest SL always wins, whatever its kind."""

from backend.tips import book as bk
from backend.tips import kite_orders as ko
from backend.tips import plan as pl
from backend.tips import track as tr
from tests.test_tips_kite_auto import SPOT, auto_setup, post, pushed, sworld, t19, tick  # noqa: F401
from tests.test_tips_sl_revise import reply
from tests.tips_world import EXP, opt

S84000, P84000 = "BFO:SENSEX26NOV84000CE", "BFO:SENSEX26NOV84000PE"
CALL = "buy sensex 84000 ce above 820 / SL 720 / Tgt 900/950/1000"
IDX = "sl keep at 84400 cash level"


def iworld(**prices):
    w = sworld(**{SPOT: 84600.0, **prices})
    w.dumps["BFO"] = w.dumps["BFO"] + [opt("SENSEX", 84000, t, EXP, seg="BFO-OPT", lot=20) for t in ("CE", "PE")]
    return w


def stop_row(hid):
    return next(x for x in ko.rows_for(hid) if x["leg"] == "stop")


def filled(call=CALL, sym=S84000, ltp=800.0, fill=822.0, spot=84620.0):
    """The 10 Dec sequence up to the fill: the call, 3 lots, "active", "add 3 lots at 730", the entry fills."""
    c, _, s = auto_setup(kite_max_lots=6, kite_risk_per_trade=50000.0)
    w = iworld(**{sym: ltp})
    hid = post(c, w, s, 1, "10:00", call)["hint_id"]
    post(c, w, s, 2, "10:01", "3 lots")
    post(c, w, s, 3, "10:02", "active")
    post(c, w, s, 4, "10:03", "add 3 lots at 730")
    tick(c, w, {sym: fill, SPOT: spot}, "10:04")
    k = bk.load(hid)["kite"]
    assert k["state"] == "entered" and k["qty_open"] == 60
    return c, w, s, hid


def test_parse_index_vs_premium():
    h = {"symbol": "SENSEX", "side": "BUY", "opt_type": "CE"}
    assert pl.index_stop(h, IDX) == 84400 and pl.index_stop(h, "sl 84450 cash") == 84450
    assert pl.index_stop(h, "sl 84400") == 84400                      # index-sized for SENSEX: an index stop without the word
    assert pl.index_stop(h, "sl 720") is None and pl.index_stop(h, "cmp 84400") is None and pl.index_stop(h, "sl 1200") is None
    assert pl.followup_action(IDX) == {"action": "stop", "value": 84400, "spot": True, "index": True}
    assert pl.idx_dir(h) == "below" and pl.idx_dir({**h, "opt_type": "PE"}) == "above"


def test_10_dec_index_stop_backstop_and_exit(pushed):
    c, w, s, hid = filled()
    assert stop_row(hid)["trigger"] == 720
    w.prices.update({S84000: 830.0, SPOT: 84640.0})
    tr.poll(c, w, t19("10:09"))
    r = post(c, w, s, 5, "10:10", IDX)                                    # NOT a reply: linked by code
    assert r["kind"] == "follow_up" and r["hint_id"] == hid
    h = bk.load(hid)
    ix = h["stop"]["index"]
    assert (ix["value"], ix["index"], ix["dir"]) == (84400, "SENSEX", "below") and h["stop"]["value"] == 720
    k = h["kite"]
    bs, est, _ = ko.idx_backstop(h, 830.0, 84640.0, 84400, t19("10:10"))
    assert k["idx"]["backstop"] == bs and bs < est and bs == ko._tick(est * 0.85)
    assert stop_row(hid)["trigger"] == bs and k["legs"]["stop"]["trigger"] == bs
    assert any(f"SL → SENSEX 84,400 (index) · was 720 · backstop {pl.fmt(bs)} on Kite" in e["text"] for e in h["events"])
    assert any("SL → SENSEX 84,400 (index) · was 720" in p for p in pushed)
    tile = tr.stop_tile(h)
    assert tile["value_text"] == "SENSEX 84,400 (index)" and tile["was_text"] == "720" and f"backstop {pl.fmt(bs)} on Kite" in tile["sub"]
    assert h["run"]["spot_stop"] == {"kind": "spot", "value": 84400, "dir": "below", "tf": 0} and h["run"]["stop"] is None
    tick(c, w, {S84000: 790.0, SPOT: 84401.0}, "10:15")
    assert bk.load(hid)["kite"]["state"] == "entered"                     # above the level: nothing
    tick(c, w, {S84000: 760.0, SPOT: 84399.0}, "10:20")                    # one trade through 84,400: out
    k = bk.load(hid)["kite"]
    assert k["state"] == "closed" and "index stop SENSEX 84,400 (index) hit" in k["reason"]
    assert k["legs"]["stop"]["status"] == "cancelled" and k["legs"]["exit"]["status"] == "complete"
    assert any("index stop SENSEX 84,400 (index) hit · SENSEX 84,399 · exit SELL 60 MARKET" in p for p in pushed)
    assert bk.load(hid)["run"]["state"] == "closed"                        # the record stopped on the same tick


def test_switch_premium_index_premium(pushed):
    c, w, s, hid = filled()
    w.prices.update({S84000: 830.0, SPOT: 84640.0})
    tr.poll(c, w, t19("10:09"))
    post(c, w, s, 5, "10:10", IDX)
    bs1 = bk.load(hid)["kite"]["idx"]["backstop"]
    post(c, w, s, 6, "10:12", "sl 750")                                   # premium again, before the trigger
    h = bk.load(hid)
    assert "index" not in h["stop"] and h["stop"]["value"] == 750 and not h["kite"].get("idx")
    assert stop_row(hid)["trigger"] == 750
    assert any("SL → 750 · was SENSEX 84,400 (index)" in e["text"] for e in h["events"])
    tick(c, w, {S84000: 800.0, SPOT: 84390.0}, "10:13")                    # the index watch is off: no exit
    assert bk.load(hid)["kite"]["state"] == "entered"
    w.prices.update({S84000: 835.0, SPOT: 84650.0})
    tr.poll(c, w, t19("10:14"))
    post(c, w, s, 7, "10:15", "sl 84450 cash")                            # index again: a new backstop from 750
    h = bk.load(hid)
    bs2 = h["kite"]["idx"]["backstop"]
    assert h["stop"]["index"]["value"] == 84450 and stop_row(hid)["trigger"] == bs2 and bs2 != bs1
    assert any("SL → SENSEX 84,450 (index) · was 750" in e["text"] for e in h["events"])
    post(c, w, s, 8, "10:16", "sl 84300 cash")                            # a lower index level: the backstop only goes further
    assert bk.load(hid)["kite"]["idx"]["backstop"] <= bs2
    post(c, w, s, 9, "10:17", "tsl at cost")                              # premium at cost
    h = bk.load(hid)
    cost = h["kite"]["entry_px"]
    assert "index" not in h["stop"] and h["stop"]["value"] == cost and not h["kite"].get("idx")
    assert stop_row(hid)["trigger"] == cost
    assert any(f"SL → {pl.fmt(cost)} · was SENSEX 84,300 (index)" in e["text"] for e in h["events"])
    tick(c, w, {S84000: 830.0, SPOT: 84200.0}, "10:18")
    assert bk.load(hid)["kite"]["state"] == "entered"


def test_sl_720_stays_premium_and_owner_edit_ends_the_index_stop(pushed):
    c, w, s, hid = filled()
    post(c, w, s, 5, "10:10", "revise sl 760")
    assert stop_row(hid)["trigger"] == 760 and "index" not in bk.load(hid)["stop"]
    post(c, w, s, 6, "10:11", IDX)
    assert bk.load(hid)["kite"]["idx"]["value"] == 84400
    post(c, w, s, 7, "10:12", "sl 720")                                   # the same figure as the call's: a premium stop
    h = bk.load(hid)
    assert "index" not in h["stop"] and h["stop"]["value"] == 720 and stop_row(hid)["trigger"] == 720 and not h["kite"].get("idx")
    post(c, w, s, 8, "10:13", IDX)
    bk.set_stop(c, hid, 745, now=t19("10:14"), client=s)                  # your card edit: a premium stop
    h = bk.load(hid)
    assert "index" not in h["stop"] and stop_row(hid)["trigger"] == 745 and not h["kite"].get("idx")


def test_pe_mirror(pushed):
    c, w, s, hid = filled(call=CALL.replace(" ce ", " pe "), sym=P84000, spot=84380.0)
    w.prices.update({P84000: 830.0, SPOT: 84380.0})
    tr.poll(c, w, t19("10:09"))
    reply(c, w, s, 5, "10:10", "sl keep at 84600 cash level", 1)
    h = bk.load(hid)
    assert h["stop"]["index"]["dir"] == "above" and h["kite"]["idx"]["backstop"] < 830
    tick(c, w, {P84000: 820.0, SPOT: 84599.0}, "10:15")
    assert bk.load(hid)["kite"]["state"] == "entered"
    tick(c, w, {P84000: 780.0, SPOT: 84600.0}, "10:16")                    # at the level: out
    assert bk.load(hid)["kite"]["state"] == "closed"


def test_waiting_call_gets_the_index_stop_at_the_fill(pushed):
    c, _, s = auto_setup(kite_max_lots=6, kite_risk_per_trade=50000.0)
    w = iworld(**{S84000: 800.0})
    hid = post(c, w, s, 1, "10:00", CALL)["hint_id"]
    assert bk.load(hid)["kite"]["state"] in ko.ARMED
    post(c, w, s, 2, "10:01", IDX)
    h = bk.load(hid)
    assert h["stop"]["index"]["value"] == 84400 and h["kite"]["idx"]["value"] == 84400
    tick(c, w, {S84000: 822.0, SPOT: 84620.0}, "10:04")
    h = bk.load(hid)
    k = h["kite"]
    bs, _, _ = ko.idx_backstop(h, 820.0, 84620.0, 84400, t19("10:04"))
    assert k["state"] == "entered" and k["idx"]["backstop"] == stop_row(hid)["trigger"] < 820
    assert "backstop" in k["log"][-1]["text"] or any("backstop" in x["text"] for x in k["log"])
    tick(c, w, {S84000: 770.0, SPOT: 84390.0}, "10:06")
    assert bk.load(hid)["kite"]["state"] == "closed"


def test_backstop_never_past_half_the_entry():
    from datetime import datetime
    from backend.tips import kite_orders as ko
    h = {"side": "BUY", "kite": {"entry_px": 800.0}}
    bs, est, _ = ko.idx_backstop(h, 780.0, 86000.0, 84000.0, datetime(2026, 12, 10, 10, 0))
    assert est < 400 and bs == 400.0                     # far level: est near nothing, the floor holds at 50 % of 800
    bs2, est2, _ = ko.idx_backstop(h, 780.0, 84100.0, 84000.0, datetime(2026, 12, 10, 10, 0))
    assert bs2 < est2 and bs2 > 400                       # near level: 15 % under the estimate, the floor unused
