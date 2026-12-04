# ruff: noqa: F811  (the shared `pushed` fixture is imported, then named by each test)
"""✎ The card's editable fields (backend/tips/edit.py): before the fill every plan value is the owner's to change (src
"owner", the post's value kept, the plan rebuilt, an armed Kite entry cancelled + re-armed by auto after the confirm);
after the fill the entry / contract / expiry / size are locked; a stale rev is refused; the channel's SL still replaces
an owner stop; the channel's bare-level correction never overrides an owner entry (kept, "tap to apply")."""

from datetime import date

import pytest

from backend.tips import book as bk
from backend.tips import edit as te
from backend.tips import kite_orders as ko
from backend.tips import reader as rd
from backend.tips import track as tr
from backend.tips.book import TipsError
from tests.test_tips_kite_auto import CALL3, CH, D19, EXP, S82400, SPOT, auto_setup, pushed, t19  # noqa: F401
from tests.tips_world import FakeClient, cfg, opt, world

EXP2 = date(2026, 12, 3)


def ew(**prices) -> FakeClient:
    w = world()
    w.dumps["BFO"] = [opt("SENSEX", s, t, e, seg="BFO-OPT", lot=20) for s in (82300, 82400) for t in ("CE", "PE") for e in (EXP, EXP2)]
    w.prices.update({SPOT: 82236.0, S82400: 300.0, **prices})
    return w


def post(c, w, client, pid, hhmm, text):
    tr.refresh_instruments(w, "BFO", {"SENSEX"}, D19)
    return rd.ingest(c, CH, pid, t19(hhmm), text, False, source="live", push=True, model=False, client=client)


def entry_rows(hid):
    return [r for r in ko.rows_for(hid) if r["leg"] == "entry"]


def owner_lines(h):
    return [e["text"] for e in h["events"] if e["src"] == "owner"]


# --- each field before the fill -------------------------------------------------------------------------------------------

def test_entry_edit_before_the_fill(pushed):
    c = cfg()
    w = ew()
    hid = post(c, w, w, 1, "13:52", CALL3)["hint_id"]
    h0 = bk.load(hid)
    rev = te.edit_rev(h0)
    h = te.edit(c, hid, "entry", {"mode": "above", "lo": 290}, rev=rev, now=t19("13:53"))
    e = h["entry"]
    assert (e["mode"], e["lo"], e["hi"], e["owner"], e["corrected_from"], e["level_kind"]) == ("above", 290.0, 290.0, True, 306, "premium")
    assert h["decoded"]["entry"] == "owner" and h["decoded"]["posted"]["entry"] == {"mode": "above", "lo": 306, "hi": 306}
    assert h["plan"]["entry"]["lo"] == 290 and h["run"]["state"] == "waiting"
    assert "owner: entry 306 → 290" in owner_lines(h)
    h = te.edit(c, hid, "entry", {"mode": "zone", "lo": 280, "hi": 285}, now=t19("13:54"))
    assert h["entry"]["mode"] == "zone" and "owner: entry above 290 → zone 280–285" in owner_lines(h)
    assert h["decoded"]["posted"]["entry"]["lo"] == 306                      # the post's value kept once


def test_entry_edit_with_an_armed_kite_entry_needs_the_confirm_then_cancels_and_re_arms(pushed):
    c, _, s = auto_setup()
    w = ew()
    hid = post(c, w, s, 1, "13:52", CALL3)["hint_id"]
    assert bk.load(hid)["kite"]["state"] == "armed" and entry_rows(hid)[0]["trigger"] == 306
    with pytest.raises(TipsError) as ex:
        te.edit(c, hid, "entry", {"mode": "above", "lo": 310}, now=t19("13:53"), client=s)
    assert ex.value.code == 409 and str(ex.value) == te.RESTING
    h = te.edit(c, hid, "entry", {"mode": "above", "lo": 310}, confirm=True, now=t19("13:53"), client=s)
    rows = entry_rows(hid)
    assert [(r["trigger"], r["status"]) for r in rows] == [(306, "cancelled"), (310, "placed")]
    assert h["kite"]["state"] == "armed" and h["entry"]["owner"]
    assert any("your edit (level changed)" in x["text"] for x in h["kite"]["log"])


def test_stop_edit_is_the_owner_stop_and_the_channels_sl_still_replaces_it(pushed):
    c = cfg()
    w = ew()
    hid = post(c, w, w, 1, "13:52", CALL3)["hint_id"]
    h = te.edit(c, hid, "stop", 260, rev=te.edit_rev(bk.load(hid)), now=t19("13:53"))
    assert (h["stop"]["value"], h["stop"]["src"]) == (260, "owner") and h["plan"]["stop"]["value"] == 260
    assert any(t.startswith("you set the stop to 260") for t in owner_lines(h))
    line = bk.channel_stop(c, hid, 255, "SL 255", t19("13:55"), kite=False, notify=False)
    h = bk.load(hid)
    assert line and (h["stop"]["value"], h["stop"]["src"]) == (255, "channel")


def test_targets_edit_sorted_in_the_trades_direction(pushed):
    c = cfg()
    w = ew()
    hid = post(c, w, w, 1, "13:52", CALL3)["hint_id"]
    h = te.edit(c, hid, "targets", "450, 360/400", now=t19("13:53"))
    assert h["targets"] == [360, 400, 450] and h["plan"]["targets"] == [360, 400, 450]
    assert h["decoded"]["targets"] == "owner" and h["decoded"]["posted"]["targets"] == [380, 420]
    assert "owner: targets 380/420 → 360/400/450" in owner_lines(h) and h["run"]["state"] == "waiting"


def test_lots_edit_re_plans_an_armed_entry(pushed):
    c, _, s = auto_setup()
    w = ew()
    hid = post(c, w, s, 1, "13:52", CALL3)["hint_id"]
    assert bk.load(hid)["kite"]["lots"] == 1
    h = te.edit(c, hid, "lots", 2, confirm=True, now=t19("13:53"), client=s)
    assert h["size_hint"] == {"lots": 2, "owner": True} and h["decoded"]["lots"] == "owner"
    assert (h["kite"]["lots"], h["kite"]["qty"]) == (2, 40) and entry_rows(hid)[0]["qty"] == 40
    assert "owner: size not stated → 2 lots" in owner_lines(h)
    assert any("size re-planned 1 → 2 lots" in x["text"] for x in h["kite"]["log"])


def test_expiry_edit_listed_only(pushed):
    c = cfg()
    w = ew()
    hid = post(c, w, w, 1, "13:52", CALL3)["hint_id"]
    assert bk.load(hid)["expiry"] == EXP.isoformat()
    assert te.view(bk.load(hid))["expiries"] == [EXP.isoformat(), EXP2.isoformat()]
    with pytest.raises(TipsError) as ex:
        te.edit(c, hid, "expiry", "2026-11-27", now=t19("13:53"))
    assert ex.value.code == 400 and "not a listed expiry" in str(ex.value)
    h = te.edit(c, hid, "expiry", EXP2.isoformat(), now=t19("13:53"))
    assert h["expiry"] == EXP2.isoformat() and h["tradingsymbol"] == "SENSEX26DEC82400PE" and h["plan"]["expiry"] == EXP2.isoformat()
    assert h["decoded"]["expiry"] == "owner" and any(t.startswith("owner: expiry 2026-11-20 → 2026-12-03") for t in owner_lines(h))


def test_strike_and_type_edit_with_an_armed_entry_cancel_and_re_arm_the_new_contract(pushed):
    c, _, s = auto_setup()
    w = ew()
    hid = post(c, w, s, 1, "13:52", CALL3)["hint_id"]
    with pytest.raises(TipsError) as ex:
        te.edit(c, hid, "strike", 82300, now=t19("13:53"), client=s)
    assert ex.value.code == 409 and str(ex.value) == te.RESTING
    h = te.edit(c, hid, "strike", 82300, confirm=True, now=t19("13:53"), client=s)
    rows = entry_rows(hid)
    assert [(r["tradingsymbol"], r["status"]) for r in rows] == [("SENSEX26NOV82400PE", "cancelled"), ("SENSEX26NOV82300PE", "placed")]
    assert h["strike"] == 82300 and h["decoded"]["strike"] == "owner" and h["kite"]["state"] == "armed"
    assert any("owner: strike 82,400 → 82,300 · contract SENSEX26NOV82300PE (was SENSEX26NOV82400PE) · the resting order cancelled" == t
               for t in owner_lines(h))
    h = te.edit(c, hid, "opt_type", "CE", confirm=True, now=t19("13:54"), client=s)
    assert h["opt_type"] == "CE" and h["tradingsymbol"] == "SENSEX26NOV82300CE"


# --- locked after the fill, stale rev, validation ---------------------------------------------------------------------------

def test_after_the_fill_the_order_fields_are_locked_stop_and_targets_stay(pushed):
    c = cfg()
    w = ew()
    hid = post(c, w, w, 1, "13:52", CALL3)["hint_id"]
    h = bk.load(hid)
    k = ko.kstate(h)
    k.update(state="entered", lots=1, qty=20, qty_open=20, entry_px=307.0)
    ko.save_kite(h)
    for field, value in (("entry", {"mode": "at", "lo": 300}), ("lots", 2), ("strike", 82300), ("opt_type", "CE"), ("expiry", EXP2.isoformat())):
        with pytest.raises(TipsError) as ex:
            te.edit(c, hid, field, value, now=t19("13:55"))
        assert ex.value.code == 409 and str(ex.value) == te.LOCKED
    assert te.view(bk.load(hid))["locked"] == list(te.PRE_FILL)
    h = te.edit(c, hid, "targets", [400, 440], now=t19("13:56"))
    assert h["targets"] == [400, 440]
    w.prices[S82400] = 320.0
    tr.poll(c, w, t19("13:56", 30))
    h = te.edit(c, hid, "stop", 280, now=t19("13:57"))
    assert (h["stop"]["value"], h["stop"]["src"]) == (280, "owner")


def test_a_stale_rev_is_refused(pushed):
    c = cfg()
    w = ew()
    hid = post(c, w, w, 1, "13:52", CALL3)["hint_id"]
    rev = te.edit_rev(bk.load(hid))
    te.edit(c, hid, "targets", [400], rev=rev, now=t19("13:53"))
    with pytest.raises(TipsError) as ex:
        te.edit(c, hid, "stop", 260, rev=rev, now=t19("13:54"))
    assert ex.value.code == 409 and "changed since you opened it" in str(ex.value)


@pytest.mark.parametrize("field,value,words", [
    ("stop", -5, "more than 0"), ("stop", "x", "must be a number"), ("targets", [1, 2, 3, 4, 5, 6, 7], "1 to 6"),
    ("targets", [], "1 to 6"), ("lots", 21, "1 to 20"), ("lots", 1.5, "whole number"), ("lots", 0, "1 to 20"),
    ("opt_type", "XX", "CE or PE"), ("expiry", "27 Nov", "YYYY-MM-DD"), ("strike", 0, "more than 0"),
    ("entry", {"mode": "near", "lo": 300}, "entry mode"), ("entry", {"mode": "zone", "lo": 300, "hi": 290}, "zone's top"),
    ("entry", {"mode": "above"}, "must be a number"), ("size", 2, "field must be"),
])
def test_validation(pushed, field, value, words):
    c = cfg()
    w = ew()
    hid = post(c, w, w, 1, "13:52", CALL3)["hint_id"]
    with pytest.raises(TipsError) as ex:
        te.edit(c, hid, field, value, now=t19("13:53"))
    assert ex.value.code == 400 and words in str(ex.value)


# --- the channel's level correction after an owner entry edit ---------------------------------------------------------------

def test_the_channels_correction_does_not_override_an_owner_entry(pushed):
    """reader.correct_level is agent A's file this PR: the guard is edit.correct_level_guarded (the reader calls it in
    a follow-up); it keeps the owner's entry and stores the channel's level for the card's Apply."""
    c = cfg()
    w = ew()
    hid = post(c, w, w, 1, "13:52", CALL3)["hint_id"]
    te.edit(c, hid, "entry", {"mode": "above", "lo": 290}, now=t19("13:53"))
    h = bk.load(hid)
    line = te.correct_level_guarded(c, h, "ABOVE 320", t19("13:54"))
    assert line == "the channel corrected to 320 · your entry 290 kept · tap to apply"
    assert (h["entry"]["lo"], h["entry"]["owner"]) == (290, True) and h["entry"]["channel_level"]["lo"] == 320
    bk.save(h)
    assert te.view(bk.load(hid))["channel_level"]["lo"] == 320
    h = te.edit(c, hid, "channel_level", None, now=t19("13:55"))            # the card's Apply
    assert h["entry"]["lo"] == 320 and not h["entry"].get("owner") and not h["entry"].get("channel_level")
    assert "owner: applied the channel's correction · entry 290 → 320" in owner_lines(h)
    h2 = bk.load(hid)                                                        # not owner any more: the reader's own path
    assert te.correct_level_guarded(c, h2, "ABOVE 330", t19("13:56")).startswith("entry 320 → 330")


def test_a_never_edited_card_behaves_as_today(pushed):
    c = cfg()
    w = ew()
    hid = post(c, w, w, 1, "13:52", CALL3)["hint_id"]
    h = bk.load(hid)
    assert not te.owner_entry(h)
    assert te.correct_level_guarded(c, h, "ABOVE 320", t19("13:54")) == rd.correct_level(c, bk.load(hid), "ABOVE 320", t19("13:54"))


# --- the route --------------------------------------------------------------------------------------------------------------

@pytest.fixture
def api(fake_kite, make_client, monkeypatch):
    monkeypatch.setenv("BP_NO_STATIC", "1")
    monkeypatch.setenv("BP_NO_SCHEDULER", "1")
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("KITE_ACCESS_TOKEN", raising=False)
    monkeypatch.setenv("TIPS_TG_SESSION", "")
    from fastapi.testclient import TestClient
    from backend import main
    client = make_client(fake_kite, history_years=1)
    client.config.access_token = ""
    monkeypatch.setattr(main, "KiteClient", lambda kc, ic: client)
    with TestClient(main.app) as tc:
        yield tc


def test_the_edit_route(api, pushed):
    w = ew()
    hid = post(cfg(), w, w, 1, "13:52", CALL3)["hint_id"]
    ev = api.get(f"/api/tips/hints/{hid}/edit").json()
    assert set(ev) == {"rev", "locked", "resting", "expiries", "channel_level"} and ev["locked"] == [] and not ev["resting"]
    r = api.put(f"/api/tips/hints/{hid}/edit", json={"field": "targets", "value": [400, 450], "rev": ev["rev"]})
    assert r.status_code == 200 and r.json()["ok"] and r.json()["hint"]["targets"] == [400, 450] and r.json()["rev"] != ev["rev"]
    r = api.put(f"/api/tips/hints/{hid}/edit", json={"field": "stop", "value": 260, "rev": ev["rev"]})
    assert r.status_code == 409 and "changed since you opened it" in r.json()["why"]
    r = api.put(f"/api/tips/hints/{hid}/edit", json={"field": "lots", "value": 50})
    assert r.status_code == 400
    assert api.put("/api/tips/hints/999/edit", json={"field": "lots", "value": 2}).status_code == 404
