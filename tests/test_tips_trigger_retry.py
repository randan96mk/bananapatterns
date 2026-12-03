"""30 Nov, SENSEX 84500 CE "above 670 3 lots" (replayed on the 19 Nov world's 82300 CE): the stored tick was 669.9,
Kite's last 670.30, the SL trigger 670 was refused and auto never looked again. A fresh quote before arming (MARKET at
once), a refused stop trigger goes at market (within CHASE_MAX), and a refusal is not final (the next pass 20 s later,
the channel's "active")."""

import pytest

from backend.tips import book as bk
from backend.tips import kite_auto as ka
from backend.tips import kite_orders as ko
from backend.tips import kite_sim
from backend.tips import track as tr
from tests.test_tips_kite import Broker
from backend.tips import reader as rd
from tests.test_tips_kite_auto import S82300, auto_setup, post, sworld, t19

CALL = "BUY SENSEX 82300 CE above 670 3 lots"
SL, TGT, ACTIVE = "Sl 620", "Tgt 730/760/790/840", "Active"


@pytest.fixture
def pushed(monkeypatch):
    out = []
    monkeypatch.setattr(bk, "push", lambda config, key, html: out.append(html) or True)
    monkeypatch.setattr(rd, "PUSH_MAX_AGE_S", 10 ** 9)            # the fixed test clock counts as fresh
    return out


def kite_says(last: str) -> str:
    return (f"InputException: Trigger price for stoploss buy orders should be higher than the last traded price ({last}). "
            "Use limit order instead.")


class Kite670(Broker):
    """Real Kite as it was: quote() returns the live 670.30, an SL entry is refused with Kite's words, MARKET accepted."""

    def place_order(self, **kw):
        if kw.get("order_type") in ("SL", "SL-M") and kw.get("transaction_type") == "BUY":
            self.calls.append(("refused", kw["order_type"]))
            raise RuntimeError(kite_says("670.30"))
        return super().place_order(**kw)


def refuse_sl(monkeypatch, why, times=10 ** 6):
    """The dry simulator refuses a BUY SL entry with `why` (the first `times` attempts)."""
    real = kite_sim.SimClient.place_order
    n = {"left": times}

    def place(self, **kw):
        if kw.get("order_type") in ("SL", "SL-M") and kw.get("transaction_type") == "BUY" and n["left"] > 0:
            n["left"] -= 1
            raise RuntimeError(why)
        return real(self, **kw)
    monkeypatch.setattr(kite_sim.SimClient, "place_order", place)


def three_posts(c, w, client, tick_px=669.9, hhmm="14:14"):
    c.tips.kite_auto_needs_target = True                                   # these tests stage on "no target: not armed"
    hid = post(c, w, client, 1, "14:12", CALL)["hint_id"]
    w.prices[S82300] = tick_px
    tr.poll(c, w, t19("14:13"))                                            # the stored tick under the level
    post(c, w, client, 2, "14:13", SL)
    assert bk.load(hid)["kite"]["state"] == "none"                          # no target yet: not placeable
    return hid


# --- 1. a fresh quote before arming ------------------------------------------------------------------------------------------

def test_replay_the_live_quote_sends_market_at_once(pushed):
    c, _, _ = auto_setup(kite_max_lots=4, kite_risk_per_trade=10 ** 6)
    b = Kite670(sworld())
    hid = three_posts(c, b, b)
    assert bk.last_ltp(bk.load(hid)) == 669.9
    b.prices[S82300] = 670.30                                               # Kite's last at 2:14
    post(c, b, b, 3, "14:14", TGT)                                          # the plan completes: auto arms
    rows = ko.rows_for(hid)
    assert [(r["leg"], r["order_type"], r["status"]) for r in rows] == [("entry", "MARKET", "placed")]
    assert ("refused", "SL") not in b.calls and b.placed[0]["order_type"] == "MARKET"   # no SL attempt at all
    k = bk.load(hid)["kite"]
    assert k["state"] == "armed" and k["by"] == "auto" and k["qty"] == 60
    assert any("already past 670: now 670.3" in x["text"] for x in k["log"])
    post(c, b, b, 4, "14:15", ACTIVE)
    assert len(ko.rows_for(hid)) == 1                                       # "Active" after the send: nothing extra


# --- 2. a refused stop trigger goes at market ---------------------------------------------------------------------------------

def test_a_refused_sl_trigger_goes_at_market_and_keeps_the_failed_row(pushed, monkeypatch):
    c, w, s = auto_setup(kite_max_lots=4, kite_risk_per_trade=10 ** 6)
    refuse_sl(monkeypatch, kite_says("670.30"))
    hid = three_posts(c, w, s)
    post(c, w, s, 3, "14:13", TGT)                                          # the dry sim: the stored 669.9 → SL 670
    rows = ko.rows_for(hid)
    assert [(r["order_type"], r["status"]) for r in rows] == [("SL", "failed"), ("MARKET", "placed")]
    assert rows[0]["trigger"] == 670 and "670.30" in rows[0]["note"]          # the refusal stays, never deleted
    k = bk.load(hid)["kite"]
    texts = [x["text"] for x in k["log"]]
    assert "Kite DRY: SL trigger 670 refused (last 670.30) · sent at market instead" in texts   # dry: the log's own prefix
    assert k["state"] in ("armed", "entered") and k["legs"]["entry"]["type"] == "MARKET"
    assert not [p for p in pushed if "not armed" in p]


def test_real_kite_a_fresh_stored_tick_under_the_level_then_kites_refusal_goes_at_market(pushed):
    c, _, _ = auto_setup(kite_max_lots=4, kite_risk_per_trade=10 ** 6)
    b = Kite670(sworld())
    hid = three_posts(c, b, b)
    post(c, b, b, 3, "14:13", TGT)                                          # the stored 669.9 is fresh: no quote, SL tried
    assert ("refused", "SL") in b.calls and [p["order_type"] for p in b.placed] == ["MARKET"]
    assert [(r["order_type"], r["status"]) for r in ko.rows_for(hid)] == [("SL", "failed"), ("MARKET", "placed")]
    k = bk.load(hid)["kite"]
    assert "Kite: SL trigger 670 refused (last 670.30) · sent at market instead" in [x["text"] for x in k["log"]]
    assert k["state"] == "armed" and k["arm"]["kind"] == "market"


def test_a_refused_sl_trigger_far_past_the_level_is_not_chased(pushed, monkeypatch):
    c, w, s = auto_setup(kite_max_lots=4, kite_risk_per_trade=10 ** 6)
    refuse_sl(monkeypatch, kite_says("760"))                                # 13 % past 670: over CHASE_MAX
    hid = three_posts(c, w, s)
    post(c, w, s, 3, "14:13", TGT)
    rows = ko.rows_for(hid)
    assert [(r["order_type"], r["status"]) for r in rows] == [("SL", "failed")]          # no market order
    k = bk.load(hid)["kite"]
    assert k["state"] == "none" and "not chased" in k["auto"]["why"] and k["auto"]["refused_at"]
    assert any("SL trigger 670 refused (last 760) · already 13 % past" in x["text"] for x in k["log"])


def test_a_click_gets_the_same_market_fallback(pushed, monkeypatch):
    c, w, s = auto_setup(kite_max_lots=4, kite_risk_per_trade=10 ** 6)
    c.tips.kite_mode = "dry"
    refuse_sl(monkeypatch, kite_says("672.5"))
    hid = three_posts(c, w, s)
    post(c, w, s, 3, "14:13", TGT)
    assert ko.rows_for(hid) == []                                           # click mode: nothing until the click
    h = ko.place_entry(c, s, hid, 1, now=t19("14:14"))
    assert [(r["order_type"], r["status"]) for r in ko.rows_for(hid)] == [("SL", "failed"), ("MARKET", "placed")]
    assert any("sent at market instead" in x["text"] for x in h["kite"]["log"])


def test_only_kites_trigger_message_is_retried(pushed, monkeypatch):
    c, w, s = auto_setup(kite_max_lots=4, kite_risk_per_trade=10 ** 6)
    refuse_sl(monkeypatch, "Margin exceeds · required 40,000")
    hid = three_posts(c, w, s)
    post(c, w, s, 3, "14:13", TGT)
    assert [(r["order_type"], r["status"]) for r in ko.rows_for(hid)] == [("SL", "failed")]   # one attempt, no market


# --- 3. a refusal is not final ------------------------------------------------------------------------------------------------

def test_the_next_pass_arms_again_after_20_s_and_telegram_says_it_once(pushed, monkeypatch):
    c, w, s = auto_setup(kite_max_lots=4, kite_risk_per_trade=10 ** 6)
    refuse_sl(monkeypatch, "Margin exceeds · required 40,000", times=2)
    hid = three_posts(c, w, s)
    post(c, w, s, 3, "14:13", TGT)                                          # 14:13:00 refused (1)
    assert bk.load(hid)["kite"]["state"] == "none" and len(ko.rows_for(hid)) == 1
    ka.auto_scan(c, s, t19("14:13", 10))                                    # 10 s later: quietly waits
    assert len(ko.rows_for(hid)) == 1
    ka.auto_scan(c, s, t19("14:13", 25))                                    # 25 s: tried again, refused (2)
    assert len(ko.rows_for(hid)) == 2 and bk.load(hid)["kite"]["state"] == "none"
    ka.auto_scan(c, s, t19("14:13", 35))                                    # 10 s after that: waits
    assert len(ko.rows_for(hid)) == 2
    ka.auto_scan(c, s, t19("14:13", 50))                                    # Kite accepts now: the SL rests
    rows = ko.rows_for(hid)
    assert [(r["order_type"], r["status"]) for r in rows] == [("SL", "failed"), ("SL", "failed"), ("SL", "placed")]
    assert bk.load(hid)["kite"]["state"] == "armed"
    assert len([p for p in pushed if "not armed" in p]) == 1                # the "refused" line once
    ka.auto_scan(c, s, t19("14:14", 30))
    assert len(ko.rows_for(hid)) == 3                                       # armed: one entry per hint


def test_active_after_a_refusal_arms_in_auto_mode(pushed, monkeypatch):
    c, w, s = auto_setup(kite_max_lots=4, kite_risk_per_trade=10 ** 6)
    refuse_sl(monkeypatch, "Margin exceeds · required 40,000", times=1)
    hid = three_posts(c, w, s)
    post(c, w, s, 3, "14:13", TGT)
    assert bk.load(hid)["kite"]["state"] == "none"
    post(c, w, s, 4, "14:13", ACTIVE)                                       # within 20 s: the channel's word arms it
    k = bk.load(hid)["kite"]
    assert k["state"] == "armed" and k["by"] == "auto"
    assert [(r["order_type"], r["status"]) for r in ko.rows_for(hid)] == [("SL", "failed"), ("SL", "placed")]


def test_a_cancelled_entry_still_blocks_the_next_pass(pushed):
    c, w, s = auto_setup(kite_max_lots=4, kite_risk_per_trade=10 ** 6)
    hid = three_posts(c, w, s)
    post(c, w, s, 3, "14:13", TGT)
    assert bk.load(hid)["kite"]["state"] == "armed"
    ko.cancel(c, s, hid, "entry", now=t19("14:14"))
    ka.auto_scan(c, s, t19("14:15"))
    assert [r["status"] for r in ko.rows_for(hid)] == ["cancelled"] and bk.load(hid)["kite"]["state"] == "none"
