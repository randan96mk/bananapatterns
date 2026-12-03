# ruff: noqa: F811  (the shared `pushed` fixture is imported, then named by each test)
"""💡 Seven fixes from the 1–2 Dec replays: a result / exit on a call never filled ends it · "take whichever activates
first" pairs two calls · "add 3 more lots" · an add posted before the fill is kept on the call · "550 active" at the
add's level · an SL on the wrong side of the entry is a typo · a fill never sits without a stop."""

from backend.tips import book as bk
from backend.tips import decode as dc
from backend.tips import kite_auto as ka
from backend.tips import kite_orders as ko
from backend.tips import kite_sim
from backend.tips import plan as pl
from backend.tips import reader as rd
from backend.tips import track as tr
from tests.test_tips_kite_auto import CH, D19, auto_setup, post, pushed, t19, tick  # noqa: F401
from tests.test_tips_sl_revise import dworld
from tests.tips_world import EXP, opt

N25900 = "NFO:NIFTY26NOV25900PE"
S84800 = "BFO:SENSEX26NOV84800PE"
S84700 = "BFO:SENSEX26NOV84700CE"
CLOSED = "closed by the channel · not taken · nothing arms"


def reply(c, w, client, pid, hhmm, text, to):
    for ex, names in (("NFO", {"BANKNIFTY", "NIFTY"}), ("BFO", {"SENSEX"})):
        tr.refresh_instruments(w, ex, names, D19)
    return rd.ingest(c, CH, pid, t19(hhmm), text, False, source="live", push=True, model=False, client=client, reply_to=to)


def world7(**prices):
    w = dworld(**prices)
    w.dumps["NFO"] = w.dumps["NFO"] + [opt("NIFTY", 25900, t, EXP, lot=75) for t in ("CE", "PE")]
    w.dumps["BFO"] = w.dumps["BFO"] + [opt("SENSEX", 84700, t, EXP, seg="BFO-OPT", lot=20) for t in ("CE", "PE")]
    return w


def entries(hid):
    return [r for r in ko.rows_for(hid) if r["leg"] == "entry"]


# --- 1. a result / exit post on a call never filled ends it ---------------------------------------------------------------

def test_1_dec_nifty_pe_exit_and_closed_end_the_call_not_taken(pushed):
    c, _, s = auto_setup(kite_max_lots=6, kite_risk_per_trade=20000.0)
    w = world7(**{N25900: 60.0})
    hid = post(c, w, s, 1, "11:27", "buy nifty 25900 pe above 72\nSL 50\ntgt 88/99/110\n\n3 lots")["hint_id"]
    assert bk.load(hid)["kite"]["state"] in ko.ARMED
    reply(c, w, s, 2, "11:29", "activated", 1)
    tick(c, w, {N25900: 68.0}, "11:30")
    assert bk.load(hid)["kite"]["state"] in ko.ARMED                          # under the trigger: still resting
    r = reply(c, w, s, 3, "11:42", "not moving as expected, exit near cmp 70", 1)
    assert r["hint_id"] == hid and r["line"] == CLOSED
    h = bk.load(hid)
    assert h["status"] == "closed" and h["run"]["state"] == "closed" and h["run"]["why"] == "closed by the channel · not taken"
    assert h["kite"]["state"] == "none" and h["kite"]["reason"] == "closed by the channel · not taken"
    assert any(CLOSED in e["text"] for e in h["events"])
    assert any("unfilled entry cancelled · closed by the channel · not taken" in p for p in pushed)
    assert [e["status"] for e in entries(hid)] == ["cancelled"]
    assert reply(c, w, s, 4, "11:46", "this trade is closed", 1)["line"] == "noted (closed)"
    assert reply(c, w, s, 5, "11:47", "cmp 75", 1)["line"] == "noted (closed)"
    tick(c, w, {N25900: 75.0}, "11:50")                                       # past the old trigger: nothing arms again
    ka.auto_scan(c, s, t19("11:51"))
    h = bk.load(hid)
    assert h["status"] == "closed" and h["kite"]["state"] == "none" and len(entries(hid)) == 1


def test_1_dec_1221_sensex_pe_book_all_while_not_taken_closes_it(pushed):
    c, _, s = auto_setup(kite_max_lots=6, kite_risk_per_trade=20000.0)
    w = world7(**{S84800: 560.0})
    hid = post(c, w, s, 1, "12:21", "buy sensex 84800 pe above 575\nSL 500\n\n3 lots")["hint_id"]
    reply(c, w, s, 2, "12:21", "add more 3 lots near 540 after activation", 1)
    post(c, w, s, 3, "12:21", "tgt 640/677/700")
    tick(c, w, {S84800: 565.0}, "12:22")
    assert bk.load(hid)["kite"]["state"] in ko.ARMED
    r = post(c, w, s, 4, "12:31", "book all qty near 579")
    assert r["hint_id"] == hid and r["line"] == CLOSED
    h = bk.load(hid)
    assert h["status"] == "closed" and h["kite"]["state"] == "none"
    r = post(c, w, s, 5, "12:31", "cmp 579")                                   # the call is over: not linked to it
    assert r.get("hint_id") != hid
    tick(c, w, {S84800: 580.0}, "12:32")
    assert bk.load(hid)["kite"]["state"] == "none" and len(entries(hid)) == 1


# --- 2. take whichever activates first · "PE trade is cancelled" ------------------------------------------------------------

def either_day(**kw):
    c, _, s = auto_setup(kite_max_lots=6, kite_risk_per_trade=20000.0, kite_auto_max_open=2, **kw)
    w = world7(**{S84800: 640.0, S84700: 540.0})
    pe = post(c, w, s, 2, "09:24", "Buy Sensex 84800 PE ABOVE 655\n\n2 lots\n\nAdd 3 more lots near 600 after activation")["hint_id"]
    reply(c, w, s, 3, "09:25", "Sl 540\n\nTgt 710/750/790/850", 2)
    ce = post(c, w, s, 5, "09:26", "Buy  84700 ce above 552\n2 lots\nSl 450\n\nAdd 3 lots near 500 after activation \n\nTgt 600/660/700/740")["hint_id"]
    return c, w, s, pe, ce


def test_take_whichever_activates_first_pairs_the_two_calls_and_the_first_fill_closes_the_other(pushed):
    c, w, s, pe, ce = either_day()
    assert bk.load(pe)["kite"]["state"] in ko.ARMED and bk.load(ce)["kite"]["state"] in ko.ARMED
    r = post(c, w, s, 6, "09:27", "Take whichever activates first")
    assert r["kind"] == "follow_up" and r["hint_id"] == ce
    assert bk.load(pe)["either"] == ce and bk.load(ce)["either"] == pe
    tick(c, w, {S84700: 560.0}, "09:28")                                       # the CE fills first
    assert bk.load(ce)["kite"]["state"] == "entered"
    h = bk.load(pe)
    assert h["status"] == "closed" and h["run"]["why"] == "closed by the channel · the other call activated first"
    assert h["kite"]["state"] == "none" and h["kite"]["reason"] == "closed by the channel · the other call activated first"
    assert any("closed by the channel · the other call activated first · nothing arms" in e["text"] for e in h["events"])
    tick(c, w, {S84800: 660.0}, "09:30")                                       # the PE's level later: nothing
    assert bk.load(pe)["kite"]["state"] == "none" and len(entries(pe)) == 1


def test_ce_got_activated_so_pe_trade_is_cancelled_avoids_the_pe(pushed):
    c, w, s, pe, ce = either_day()
    post(c, w, s, 6, "09:27", "Take whichever activates first")
    r = reply(c, w, s, 14, "10:12", "Ce got activated , so PE trade is cancelled", 6)    # a reply to a non-call post
    assert r["kind"] == "follow_up" and r["hint_id"] == pe and r["act"]["action"] == "avoid"
    h = bk.load(pe)
    assert h["status"] == "paused" and h["kite"]["state"] == "none"
    assert bk.load(ce)["kite"]["state"] in ko.ARMED
    r = post(c, w, s, 15, "10:13", "ce cancelled")
    assert r["hint_id"] == ce and r["act"]["action"] == "avoid" and bk.load(ce)["kite"]["state"] == "none"
    assert pl.followup_action("PE trade cancelled")["action"] == "avoid"


# --- 3. "Add 3 more lots near 600" · "add 3 lots more near 600" -------------------------------------------------------------

def test_add_more_lots_word_orders():
    assert pl.add_of("add 3 more lots near 600 after activation") == {"lots": 3, "level": 600, "cond": "after activation"}
    assert pl.add_of("add 3 lots more near 600") == {"lots": 3, "level": 600, "cond": None}
    d = dc.decode("Buy Sensex 84800 PE ABOVE 655\n\n2 lots\n\nAdd 3 more lots near 600 after activation", D19)
    assert d["adds"] == [{"lots": 3, "level": 600, "cond": "after activation", "at": "2026-11-19"}] and d["size_hint"] == {"lots": 2}


# --- 4. an add posted before the fill is kept on the call ---------------------------------------------------------------------

def test_an_add_before_the_fill_is_kept_and_armed_at_the_fill(pushed):
    c, _, s = auto_setup(kite_max_lots=6, kite_risk_per_trade=20000.0, kite_follow_adds=True)
    w = world7(**{S84800: 560.0})
    hid = post(c, w, s, 1, "12:21", "buy sensex 84800 pe above 575\nSL 500\n\n3 lots")["hint_id"]
    r = reply(c, w, s, 2, "12:21", "add more 3 lots near 540 after activation", 1)
    assert "add-on ignored" not in r["line"] and r["line"].startswith("channel adds 3 lots near 540 (after activation)")
    assert bk.load(hid)["adds"] == [{"lots": 3, "level": 540, "cond": "after activation", "at": "2026-11-19"}]
    post(c, w, s, 3, "12:21", "tgt 640/677/700")
    tick(c, w, {S84800: 596.0}, "12:22")
    add = [x for x in ko.rows_for(hid) if x["leg"] == "add"]
    assert len(add) == 1 and (add[0]["order_type"], add[0]["price"], add[0]["qty"]) == ("LIMIT", 540, 60)


def test_2_dec_add_with_sl_and_targets_before_the_fill_is_kept(pushed):
    c, _, s = auto_setup(kite_max_lots=6, kite_risk_per_trade=20000.0, kite_follow_adds=True)
    w = world7(**{S84800: 560.0})
    hid = post(c, w, s, 1, "09:27", "buy sensex 84800 pe above 600\n\n2 lots")["hint_id"]
    r = post(c, w, s, 2, "09:28", "Add 3 lots near 550 also after activation\n\nSl 480\n\nTgt 650/700/750")
    assert r["hint_id"] == hid
    h = bk.load(hid)
    assert h["adds"] == [{"lots": 3, "level": 550, "cond": "after activation", "at": "2026-11-19"}]
    assert h["stop"]["value"] == 480 and h["targets"] == [650, 700, 750]
    tick(c, w, {S84800: 610.0}, "09:30")
    assert bk.load(hid)["kite"]["state"] == "entered"
    add = [x for x in ko.rows_for(hid) if x["leg"] == "add"]
    assert len(add) == 1 and (add[0]["price"], add[0]["qty"]) == (550, 60)


# --- 5. "550 active" at a stored add's level ------------------------------------------------------------------------------------

def test_a_figure_at_the_adds_level_is_the_adds_activation(pushed, monkeypatch):
    c, _, s = auto_setup(kite_max_lots=6, kite_risk_per_trade=20000.0)
    w = world7(**{S84800: 560.0})
    hid = post(c, w, s, 1, "09:27", "buy sensex 84800 pe above 600\n2 lots\nSL 500\ntgt 650/700/750")["hint_id"]
    reply(c, w, s, 2, "09:28", "Add 3 lots near 550 also after activation", 1)
    tick(c, w, {S84800: 610.0}, "09:30")
    assert bk.load(hid)["kite"]["state"] == "entered"
    calls = []
    real = ka._on_add
    monkeypatch.setattr(ka, "_on_add", lambda config, cl, h, act, *a, **kw: calls.append(act) or real(config, cl, h, act, *a, **kw))
    r = post(c, w, s, 3, "09:40", "550 active")
    assert r["hint_id"] == hid and r["act"]["add_level"] == 550
    assert [(x["action"], x["level"], x["lots"]) for x in calls] == [("add", 550, 3)]
    r = reply(c, w, s, 4, "09:41", "near 545 add", 1)                         # within 2 %, a reply too
    assert r["act"]["add_level"] == 550 and len(calls) == 2
    r = reply(c, w, s, 5, "09:42", "600 active", 1)                           # the entry's level: the existing "active"
    assert r["act"]["action"] == "active" and "add_level" not in r["act"] and len(calls) == 2
    r = reply(c, w, s, 6, "09:43", "580 active", 1)                           # neither: unchanged
    assert "add_level" not in r["act"] and len(calls) == 2


# --- 6. an SL on the wrong side of the entry is a typo -------------------------------------------------------------------------

def test_an_sl_above_the_entry_of_a_buy_is_a_typo_until_the_correction(pushed):
    c, _, s = auto_setup(kite_max_lots=6, kite_risk_per_trade=20000.0)
    w = world7(**{S84800: 500.0})
    note = "SL 540 looks wrong (above the entry 525) · provisional stop kept · waiting for the correction"
    hid = post(c, w, s, 1, "10:00", "buy sensex 84800 pe above 525\nSL 540\ntgt 600/650")["hint_id"]
    h = bk.load(hid)
    assert h["stop_note"] == note and h["stop"]["src"] == "provisional" and h["stop"]["value"] == 393.75
    assert any(note in e["text"] for e in h["events"]) and any(note in p for p in pushed)
    r = reply(c, w, s, 2, "10:01", "sl 540", 1)                               # the same figure later: still a typo
    assert r["line"] == note
    h = bk.load(hid)
    assert h["stop"]["src"] == "provisional" and h["stop"]["value"] == 393.75 and h["kite"].get("stop_px") in (None, 393.75)
    assert any(note in p for p in pushed[-1:])
    r = reply(c, w, s, 3, "10:02", "sl 440", 1)                               # the correction applies normally
    h = bk.load(hid)
    assert h["stop"]["value"] == 440 and h["stop"]["src"] == "channel"
    reply(c, w, s, 4, "10:03", "sl 530", 1)                                   # the channel's own stop: the typo keeps it
    h = bk.load(hid)
    assert h["stop"]["value"] == 440
    assert any("SL 530 looks wrong (above the entry 525) · stop 440 kept · waiting for the correction" in e["text"] for e in h["events"])


def test_the_sl_is_checked_against_the_fill_too():
    h = {"side": "BUY", "entry": {"mode": "zone", "lo": 530, "hi": 540}}
    assert pl.stop_typo(h, 480) is None
    assert pl.stop_typo(h, 535) is None                                       # inside a buy zone: under its top
    assert pl.stop_typo(h, 540) == "SL 540 looks wrong (above the entry 540)"
    assert pl.stop_typo(h, 525, fill=520) == "SL 525 looks wrong (above the fill 520)"
    assert pl.stop_typo(h, 525, fill=520, ltp=519) == "SL 525 looks wrong (above the fill 520)"
    assert pl.stop_typo(h, 545, fill=520, ltp=560) is None                    # after the fill, under the price: a trail
    assert pl.stop_typo({**h, "entry": {**h["entry"], "suspect": "level looks truncated"}}, 600) is None
    s = {"side": "SELL", "entry": {"mode": "at", "lo": 200}}
    assert pl.stop_typo(s, 190) == "SL 190 looks wrong (below the entry 200)" and pl.stop_typo(s, 240) is None


# --- 7. a fill never sits without a stop ------------------------------------------------------------------------------------------

def test_a_refused_stop_on_the_fill_places_the_provisional_at_once(pushed, monkeypatch):
    c, _, s = auto_setup(kite_max_lots=6, kite_risk_per_trade=20000.0)
    w = world7(**{S84800: 560.0})
    hid = post(c, w, s, 1, "12:21", "buy sensex 84800 pe above 575\nSL 500\n\n3 lots")["hint_id"]
    post(c, w, s, 2, "12:21", "tgt 640/677/700")
    real = kite_sim.SimClient.place_order
    left = [1]

    def once(self, *a, **kw):
        if kw.get("transaction_type") == "SELL" and kw.get("order_type") == "SL" and left:
            left.pop()
            raise RuntimeError("Trigger price for stoploss sell orders cannot be above the last traded price")
        return real(self, *a, **kw)
    monkeypatch.setattr(kite_sim.SimClient, "place_order", once)
    r = tick(c, w, {S84800: 596.0}, "12:22")
    k = bk.load(hid)["kite"]
    assert k["state"] == "entered"
    fpx = float(k["entry_px"])
    pv = round(round(fpx * 0.75 / 0.05) * 0.05, 2)
    want = f"stop 500 refused by Kite · provisional stop {pl.fmt(pv)} placed (−25 %) · your call to move it"
    assert any(want in ln for ln in r["lines"]) and any(want in p for p in pushed)
    assert k["legs"]["stop"]["trigger"] == pv and k["legs"]["stop"]["status"] in ko.LIVE and k["stop_px"] == pv
    h = bk.load(hid)
    assert h["stop"]["value"] == pv and h["stop"]["src"] == "provisional" and h["plan"]["stop"]["value"] == pv
    reply(c, w, s, 3, "12:23", "sl 520", 1)                                   # the channel's SL replaces the provisional
    h = bk.load(hid)
    assert h["stop"]["value"] == 520 and h["stop"]["src"] == "channel" and h["kite"]["legs"]["stop"]["trigger"] == 520


# --- 3 Dec #64: a missing target never locks the owner out; auto's need for one is a switch --------------------------------

def test_a_manual_take_never_needs_a_target_and_auto_waits_only_when_told(pushed):  # noqa: F811
    from backend.tips import kite_auto as ka
    from backend.tips import kite_orders as ko
    c, w, s = auto_setup()
    hid = post(c, w, s, 1, "12:54", "Buy SENSEX 82300 ce above 572\n\n2 lots")["hint_id"]
    post(c, w, s, 2, "12:54", "Sl 500")                                    # the channel's SL, no targets yet
    h = bk.load(hid)
    assert h["plan"]["ok"] and not h["plan"].get("targets")
    g = {x["key"]: x for x in ko.guards(c, s, h, 2, t19("12:55"), "entry")}
    assert g["plan"]["ok"] and "no target: trail and time stop only" in g["plan"]["text"]   # by hand: allowed
    assert ka.placeable(h, c) is None                                      # auto (default): entry + stop is enough
    c.tips.kite_auto_needs_target = True
    assert ka.placeable(h, c) == "no target (kite_auto_needs_target)"      # the switch: auto waits for the targets
    g2 = {x["key"]: x for x in ko.guards(c, s, h, 2, t19("12:55"), "entry")}
    assert g2["plan"]["ok"]                                                # the switch never blocks a manual take
