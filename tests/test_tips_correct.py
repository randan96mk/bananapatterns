"""🔁 27 Nov (hint #38): "BUY NIFTY 26000 PE ABOVE 27" (a typo, the premium was ~276), 20 s later "ABOVE 272" as a bare
line. A bare level line is the channel's correction; a level that cannot be right waits for it; and the opt-in match of
the channel's size after the fill (tips.kite_match_size, off by default)."""

import re
from datetime import date
from pathlib import Path

import pytest

from backend.alerts import messages as msg
from backend.tips import book as bk
from backend.tips import card2
from backend.tips import filter as flt
from backend.tips import kite_orders as ko
from backend.tips import plan as pl
from backend.tips import reader as rd
from backend.tips import track as tr
from tests.test_tips_kite_auto import auto_setup, post, tick
from tests.test_tips_sizing import S83300, xworld
from tests.tips_world import DAY, at, cfg, opt, world

ROOT = Path(__file__).resolve().parent.parent
CH = "index options buying with aakanksha"
KEY = "NFO:NIFTY26NOV26000PE"
KEY_CE = "NFO:NIFTY26NOV26000CE"
P1 = "BUY NIFTY 26000 PE ABOVE 27"


def nworld(**prices):
    w = world(**prices)
    w.dumps["NFO"] = w.dumps["NFO"] + [opt("NIFTY", 26000, t, date(2026, 11, 24), lot=75) for t in ("CE", "PE")]
    return w


def ing(c, w, pid, hhmm, text, sec=0):
    tr.refresh_instruments(w, "NFO", {"NIFTY", "BANKNIFTY"}, DAY)
    return rd.ingest(c, CH, pid, at(hhmm, sec=sec), text, False, source="live", push=False, model=False, client=w)


@pytest.fixture
def fresh(monkeypatch):
    monkeypatch.setattr(rd, "PUSH_MAX_AGE_S", 10 ** 9)
    monkeypatch.setattr(bk, "push", lambda config, key, html: True)


@pytest.fixture
def pushed(monkeypatch):
    out = []
    monkeypatch.setattr(bk, "push", lambda config, key, html: out.append(html) or True)
    monkeypatch.setattr(rd, "PUSH_MAX_AGE_S", 10 ** 9)            # the fixed test clock counts as fresh
    return out


# --- the 27 Nov replay ----------------------------------------------------------------------------------------------------

def test_the_27_nov_posts_replayed(fresh):
    c, w = cfg(), nworld(**{KEY: 276.0})
    r1 = ing(c, w, 1, "10:28", P1)
    assert r1["kind"] == "hint"
    hid = r1["hint_id"]
    h = bk.load(hid)
    assert h["entry"]["suspect"] == "level 27 looks truncated (premium 276)"
    assert h["plan"]["ok"] is False and h["plan"]["why"] == "level looks truncated · waiting for a correction"
    assert pl.stop_src(h["stop"]) is None                                    # no provisional stop from the wrong level
    assert pl.entry_hit(h["plan"], h["run"], 276.0) is False
    assert card2.state_of(h)["word"] == "WAITING FOR A CORRECTION"
    assert "⚠ level 27 looks truncated · waiting for the channel&#x27;s correction" in msg.tips_hint(h)
    assert any("looks truncated" in e["text"] for e in h["events"])

    r2 = ing(c, w, 2, "10:28", "ABOVE 272", sec=20)
    assert (r2["kind"], r2["hint_id"]) == ("follow_up", hid)
    assert r2["line"] == "entry 27 → 272 (the channel's correction)" and r2["quiet"] is False
    h = bk.load(hid)
    assert (h["entry"]["mode"], h["entry"]["lo"], h["entry"]["hi"], h["entry"]["corrected_from"]) == ("above", 272, 272, 27)
    assert "suspect" not in h["entry"] and h["entry"]["level_kind"] == "premium"
    assert h["plan"]["ok"] is True and not h["plan"].get("suspect")
    assert h["stop"]["src"] == "provisional" and h["stop"]["value"] == 204           # 272 − 25 %
    assert any("entry 27 → 272 (the channel's correction)" in e["text"] for e in h["events"])
    assert pl.entry_hit(h["plan"], h["run"], 276.0) is True

    ing(c, w, 3, "10:29", "SL 250")                                           # the channel's SL replaces the provisional one
    h = bk.load(hid)
    assert h["stop"]["value"] == 250 and pl.stop_src(h["stop"]) == "channel"
    ing(c, w, 4, "10:29", "TGT 285/295/315", sec=30)
    h = bk.load(hid)
    assert h["targets"] == [285, 295, 315] and h["plan"]["ok"] and h["plan"]["entry"]["lo"] == 272

    res = tr.poll(c, w, at("10:30"))                                         # 276 is past 272: the entry is reached
    assert any("entry reached" in ln for ln in res["lines"])
    r5 = ing(c, w, 5, "10:41", "TGT 1 DONE ✅✅")
    assert (r5["kind"], r5["hint_id"]) == ("follow_up", hid)


def test_the_entry_reached_key_carries_the_level(fresh, monkeypatch):
    keys = []
    monkeypatch.setattr(bk, "push", lambda config, key, html: keys.append(key) or True)
    c, w = cfg(), nworld(**{KEY: 280.0})
    c.tips.kite_level_check = False                                          # the old way: 27 is reached at once
    hid = ing(c, w, 1, "10:28", P1)["hint_id"]
    tr.poll(c, w, at("10:29"))
    assert f"tips|reach|{hid}|27" in keys
    ing(c, w, 2, "10:29", "ABOVE 272", sec=20)
    h = bk.load(hid)
    assert h["run"]["state"] == "waiting" and h["entry"]["lo"] == 272       # the wrong level's reach is undone
    tr.poll(c, w, at("10:30"))
    assert f"tips|reach|{hid}|272" in keys                                   # the new level pushes its own line


def test_the_poll_marks_a_level_far_from_the_first_premium(fresh):
    c, w = cfg(), nworld(**{KEY: 276.0})
    hid = ing(c, w, 1, "10:28", "BUY NIFTY 26000 PE ABOVE 27\nSL 20\nTGT 35/45")["hint_id"]   # a stop to check against: no quote at the post
    assert not bk.load(hid)["entry"].get("suspect")
    tr.poll(c, w, at("10:29"))
    h = bk.load(hid)
    assert h["entry"]["suspect"] == "level 27 looks truncated (premium 276)" and h["plan"]["ok"] is False
    assert h["run"]["state"] == "waiting" and h["status"] != "active"


def test_a_later_sl_post_keeps_the_wait(fresh):
    c, w = cfg(), nworld(**{KEY: 276.0})
    hid = ing(c, w, 1, "10:28", P1)["hint_id"]
    ing(c, w, 2, "10:29", "SL 250")
    h = bk.load(hid)
    assert h["stop"]["value"] == 250 and h["plan"]["ok"] is False and h["plan"]["suspect"]


# --- what is (not) a correction -----------------------------------------------------------------------------------------

def test_a_bare_level_line_11_minutes_later_is_not_a_correction(fresh):
    c, w = cfg(), nworld(**{KEY: 276.0})
    hid = ing(c, w, 1, "10:28", P1)["hint_id"]
    r = ing(c, w, 2, "10:39", "ABOVE 272")
    h = bk.load(hid)
    assert h["entry"]["lo"] == 27 and h["entry"].get("corrected_from") is None
    assert "correction" not in str(r.get("line") or "")


def test_a_bare_level_line_while_another_hint_is_paused_goes_to_the_open_one(fresh):
    c, w = cfg(), nworld()
    a = ing(c, w, 1, "10:00", "BUY NIFTY 26000 CE ABOVE 140")["hint_id"]
    b = ing(c, w, 2, "10:02", "BUY NIFTY 26000 PE ABOVE 150")["hint_id"]
    ing(c, w, 3, "10:03", "not active avoid")
    assert bk.load(b)["status"] == "paused"
    r = ing(c, w, 4, "10:04", "above 145")
    assert (r["kind"], r["hint_id"]) == ("follow_up", a)
    assert bk.load(a)["entry"]["lo"] == 145 and bk.load(b)["entry"]["lo"] == 150


def test_level_post_by_code():
    h = {"id": 7, "posted_at": at("10:28").isoformat(), "status": "new", "entry": {"mode": "above", "lo": 27}}
    for t in ("ABOVE 272", "above 272", "abv 272", "272 above", "near 520/30", "below 410"):
        assert flt.level_post(t, [h], at("10:29")) == 7, t
    for t in ("SL 250", "above 272 sl 250", "26000 pe above 272", "nifty above 25300", "272", "buy it above 272 when it comes now ok"):
        assert flt.level_post(t, [h], at("10:29")) is None, t
    assert flt.level_post("ABOVE 272", [h], at("10:39")) is None


def test_a_correction_after_the_fill_is_logged_only(fresh):
    c, w = cfg(), nworld()
    hid = ing(c, w, 1, "10:28", "BUY NIFTY 26000 PE ABOVE 270\nSL 250\nTGT 285/295")["hint_id"]
    h = bk.load(hid)
    k = ko.kstate(h)
    k.update(state="entered", qty=75, qty_open=75, lots=1, entry_px=270)
    ko.save_kite(h)
    r = ing(c, w, 2, "10:29", "ABOVE 272")
    assert (r["kind"], r["hint_id"]) == ("follow_up", hid)
    assert r["line"] == "level 272 noted (already filled)"
    assert bk.load(hid)["entry"]["lo"] == 270


def test_an_armed_entry_is_re_armed_on_the_correction(pushed):
    c, _, s = auto_setup(kite_level_check=False)
    w = xworld(**{S83300: 700.0})
    hid = post(c, w, s, 1, "12:50", "Buy SENSEX 83300 PE above 715\nSl 615\nTgt 800/850")["hint_id"]
    k = bk.load(hid)["kite"]
    assert k["state"] == "armed" and k["arm"]["trigger"] == 715
    r = post(c, w, s, 2, "12:51", "ABOVE 720")
    assert r["line"] == "entry 715 → 720 (the channel's correction)"
    k = bk.load(hid)["kite"]
    assert any("the channel's correction (level changed)" in x["text"] for x in k["log"])
    assert k["state"] == "armed" and k["arm"]["trigger"] == 720
    live = [x for x in ko.rows_for(hid) if x["leg"] == "entry"]
    assert [x["status"] for x in live] == ["cancelled", "placed"] and live[-1]["trigger"] == 720


# --- level_suspect --------------------------------------------------------------------------------------------------------

def test_level_suspect():
    e = {"mode": "above", "lo": 27, "hi": 27}
    assert pl.level_suspect(e, 276) == "level 27 looks truncated (premium 276)"
    assert pl.level_suspect({"mode": "above", "lo": 272, "hi": 272}, 276) is None
    assert pl.level_suspect({"mode": "at", "lo": 1200, "hi": 1200}, 276) == "level 1,200 looks too high (premium 276)"
    assert pl.level_suspect(e, None, {"stop": 250}) == "level 27 looks truncated (SL 250)"
    assert pl.level_suspect(e, None, {"stop": {"kind": "premium", "value": 250}}) == "level 27 looks truncated (SL 250)"
    assert pl.level_suspect(e, None, {"targets": [285, 295]}) == "level 27 looks truncated (target 285)"
    assert pl.level_suspect(e, None, {"stop": 20, "targets": [35]}) is None
    off = cfg().tips
    off.kite_level_check = False
    assert pl.level_suspect(e, 276, cfg=off) is None and pl.level_suspect(e, None, {"stop": 250}, cfg=off) is None
    assert pl.level_suspect({"mode": "above", "lo": 82400, "level_kind": "spot"}, 276) is None
    assert pl.level_suspect({"mode": "market", "lo": None}, 276) is None


def test_the_check_off_takes_the_level_as_posted(fresh):
    c, w = cfg(), nworld(**{KEY: 276.0})
    c.tips.kite_level_check = False
    h = bk.load(ing(c, w, 1, "10:28", P1)["hint_id"])
    assert not h["entry"].get("suspect") and h["plan"]["ok"] is True


def test_the_settings_ship_at_their_defaults():
    t = cfg().tips
    assert (t.kite_level_check, t.kite_match_size, t.kite_match_size_min, t.kite_match_size_band) == (True, False, 2, 1.0)
    for k, v in (("kite_match_size_min", 0), ("kite_match_size_min", 11), ("kite_match_size_band", 0.1), ("kite_match_size_band", 3.5)):
        c = cfg()
        with pytest.raises(ValueError):
            c.update_section("tips", {k: v})
    c = cfg()
    c.update_section("tips", {"kite_match_size_min": "5", "kite_match_size_band": "1.5", "kite_match_size": "true", "kite_level_check": "false"})
    assert (c.tips.kite_match_size_min, c.tips.kite_match_size_band, c.tips.kite_match_size, c.tips.kite_level_check) == (5, 1.5, True, False)
    src = (ROOT / "frontend/src/components/SettingsPanel.jsx").read_text()
    for k in ("kite_level_check", "kite_match_size", "kite_match_size_min", "kite_match_size_band"):
        assert f"  {k}: '" in src, k


# --- match the channel's size after the fill (opt-in) ---------------------------------------------------------------------

SX = "Buy SENSEX 83300 PE above 715++\n\nSl 615\n\nTgt 800/850/900"


def entered(**kw):
    c, _, s = auto_setup(**kw)
    w = xworld(**{S83300: 700.0})
    hid = post(c, w, s, 1, "12:50", SX)["hint_id"]
    tick(c, w, {S83300: 716.0}, "12:55")                  # the SL-M entry at 715 fills
    k = bk.load(hid)["kite"]
    assert (k["state"], k["entry_px"], k["qty_open"], k["lots"]) == ("entered", 715, 20, 1)
    return c, w, s, hid


def adds(hid):
    return [x for x in ko.rows_for(hid) if x["leg"] == "add"]


def test_match_off_logs_only_as_today(pushed):
    c, w, s, hid = entered()
    r = post(c, w, s, 2, "12:56", "2 lots")
    assert r["line"].endswith("size 2 lots logged (already filled)") and not adds(hid)


def test_match_on_buys_the_missing_lot_and_averages(pushed):
    c, w, s, hid = entered(kite_match_size=True)
    tick(c, w, {S83300: 718.0}, "12:56")
    r = post(c, w, s, 2, "12:56", "2 lots")
    assert r["line"].endswith("size matched: +1 lot at 718 (channel 2 lots)")
    assert any("size matched: +1 lot at 718 (channel 2 lots)" in p for p in pushed)       # the follow-up line carries it
    a = adds(hid)
    assert len(a) == 1 and (a[0]["order_type"], a[0]["qty"], a[0]["side"]) == ("MARKET", 20, "BUY")
    tick(c, w, {S83300: 718.0}, "12:57")                  # the sync takes the fill: the average and the stop's qty
    k = bk.load(hid)["kite"]
    assert (k["entry_px"], k["qty_open"], k["lots"], k["legs"]["stop"]["qty"], k["legs"]["stop"]["trigger"]) == (716.5, 40, 2, 40, 615)
    assert adds(hid)[0]["status"] == "complete" and adds(hid)[0]["filled_px"] == 718
    assert any("size matched" in e["text"] for e in bk.load(hid)["events"])
    assert not any(x["text"].startswith("Kite: the channel's size") for x in k["log"])       # not logged a second time


def test_match_refused_out_of_the_band(pushed):
    c, w, s, hid = entered(kite_match_size=True)
    tick(c, w, {S83300: 732.0}, "12:56")
    r = post(c, w, s, 2, "12:56", "2 lots")
    assert r["line"].endswith("size not matched: price 2.4 % from the fill (band 1 %)") and not adds(hid)


def test_match_refused_after_the_minutes(pushed):
    c, w, s, hid = entered(kite_match_size=True)
    tick(c, w, {S83300: 716.0}, "12:58")
    r = post(c, w, s, 2, "12:58", "2 lots")
    assert r["line"].endswith("size not matched: 3 min after the fill (limit 2)") and not adds(hid)


def test_match_refused_over_the_lots_cap(pushed):
    c, w, s, hid = entered(kite_match_size=True, kite_max_lots=1)
    tick(c, w, {S83300: 716.0}, "12:56")
    r = post(c, w, s, 2, "12:56", "2 lots")
    assert "size not matched: over kite_max_lots (1 + 1 > 1)" in r["line"] and not adds(hid)


def test_match_in_the_dry_run_goes_to_the_simulator(pushed):
    c, w, s, hid = entered(kite_match_size=True)
    tick(c, w, {S83300: 716.0}, "12:56")
    post(c, w, s, 2, "12:56", "2 lots")
    a = adds(hid)
    assert len(a) == 1 and a[0]["by"] == "dry" and str(a[0]["order_id"]).startswith("DRY-")
    assert bk.load(hid)["kite"]["dry"] is True


# --- no model anywhere in these paths ---------------------------------------------------------------------------------------

def test_no_model_call_in_the_new_code():
    import inspect
    from backend.tips import decode as dc
    for fn in (flt.level_post, dc.level_of, pl.level_suspect, pl.suspect_line, rd.correct_level, rd.check_level, rd.ingest_ltp,
               rd.match_wanted, rd._match_after, ko.match_size, tr._suspect_now):
        src = inspect.getsource(fn)
        assert not re.search(r"\brd\.|\bai4\.|client\.generate|model_classify|model_fill", src), fn.__name__
