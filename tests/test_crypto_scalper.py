"""₿ The 1-minute trend-pullback scalper (backend/crypto/scalper.py, scalp_broker.py, scalp_view.py): the indicators against
hand-computed values, each entry rule S1–S4 / L1–L4 (trigger A before B), the SL / target clamp, phase 1 and phase 2,
the gate, the session roll and the switch, the accounting (fees, the loss flag, both prices), the routes' payload, the
Telegram lines, the Delta broker refusing, and the sweep strategy's Telegram switch (crypto.sweep_alerts)."""

import json

import pytest

from backend.config import AppConfig, CryptoConfig
from backend.crypto import feed
from backend.crypto import scalp_broker as brk
from backend.crypto import scalp_view as sv
from backend.crypto import scalper as sc
from backend.crypto import signals as sg
from backend.database.models import get_db
from tests.crypto_world import FakeDelta, TOUCH, T_DAY, cfg, hammer_world, telegram

T0 = 1_795_000_000 // 60 * 60
P = dict(sc.DEFAULTS)


def k(t, o, h, l, c, v=10.0) -> dict:
    return {"t": int(t), "o": float(o), "h": float(h), "l": float(l), "c": float(c), "v": float(v)}


def down(n: int = 59, start: float = 61000.0, t0: int = T0) -> list[dict]:
    """Down 30 / up 20 alternating: EMA9 < EMA21, under the VWAP, RSI7 ≈ 44; the 59th candle is a short trigger A."""
    cs, c = [], start
    for i in range(n):
        o = c
        c = o - 30 if i % 2 == 0 else o + 20
        cs.append(k(t0 + i * 60, o, max(o, c) + 5, min(o, c) - 5, c))
    return cs


def scfg(**kw) -> AppConfig:
    c = cfg(scalper=True)
    for a, v in kw.items():
        setattr(c.crypto, a, v)
    return c


# --- §1 indicators ------------------------------------------------------------------------------------------------------------

def test_ema_on_a_linear_series_lags_by_half_the_length():
    xs = [100.0 + i for i in range(40)]
    e9, e21 = sc.ema_series(xs, 9), sc.ema_series(xs, 21)
    assert e9[7] is None and e9[8] == 104.0                    # the SMA seed of the first 9 (100 … 108)
    assert e9[-1] == pytest.approx(139 - 4) and e21[-1] == pytest.approx(139 - 10)


def test_rsi7_wilder_hand_computed():
    # changes +1 −1 +2 −1 +2 −1 +2 → avg gain 7/7 = 1, avg loss 3/7; then −1 → gain 6/7, loss (3/7·6 + 1)/7 = 25/49
    closes = [10, 11, 10, 12, 11, 13, 12, 14, 13]
    assert sc.rsi_wilder(closes, 7) == pytest.approx(100 - 100 / (1 + (6 / 7) / (25 / 49)))     # 62.687
    assert sc.rsi_wilder([1.0 + i for i in range(10)], 7) == 100.0
    assert sc.rsi_wilder([5.0] * 10, 7) == 50.0
    assert sc.rsi_wilder([1, 2, 3], 7) is None


def test_atr14_wilder_hand_computed():
    cs = [k(T0 + i * 60, 100, 105, 95, 100) for i in range(14)]           # TR 10 each → ATR 10
    assert sc.atr_wilder(cs) == pytest.approx(10.0)
    cs.append(k(T0 + 14 * 60, 100, 124, 100, 110))                        # TR 24 → (10·13 + 24) / 14 = 11
    assert sc.atr_wilder(cs) == pytest.approx(11.0)


def test_vwap_rolling_120_typical_price_by_volume():
    a, b = k(T0, 100, 110, 90, 100, 1), k(T0 + 60, 200, 210, 190, 200, 3)   # typical 100 × 1, 200 × 3 → 175
    assert sc.vwap_rolling([a, b]) == pytest.approx(175.0)
    far = [k(T0 - 60, 9000, 9000, 9000, 9000, 1000)] + [k(T0 + i * 60, 100, 100, 100, 100, 1) for i in range(120)]
    assert sc.vwap_rolling(far) == pytest.approx(100.0)                      # the 121st-oldest candle is out of the window


def test_indicators_hi5_lo5_swings_and_the_latest_closed_candle():
    cs = [k(T0 + i * 60, 100, 101 + i, 99 - i, 100) for i in range(30)]
    ind = sc.indicators(cs)
    assert ind["hi5"] == 101 + 28 and ind["lo5"] == 99 - 28               # the 5 candles BEFORE the latest (24 … 28)
    assert ind["swing_hi3"] == 101 + 29 and ind["swing_lo3"] == 99 - 29   # the last 3 (27 … 29)
    assert ind["candle"] == {"t": T0 + 29 * 60, "o": 100.0, "h": 130.0, "l": 70.0, "c": 100.0}
    assert sc.indicators(cs[:21]) is None                                   # too few for EMA21


# --- §3 entry · §4 risk · §7 filters -----------------------------------------------------------------------------------------

def _ind(side="short", **kw) -> dict:
    if side == "short":
        base = {"ema9": 60000.0, "ema21": 60050.0, "vwap": 60100.0, "rsi7": 40.0, "atr14": 60.0, "hi5": 60100.0, "lo5": 59950.0,
                "swing_hi3": 60020.0, "swing_lo3": 59900.0, "candle": {"t": T0, "o": 59995.0, "h": 59995.0, "l": 59960.0, "c": 59970.0}}
    else:
        base = {"ema9": 60000.0, "ema21": 59950.0, "vwap": 59900.0, "rsi7": 60.0, "atr14": 60.0, "hi5": 60050.0, "lo5": 59900.0,
                "swing_hi3": 60100.0, "swing_lo3": 59980.0, "candle": {"t": T0, "o": 60005.0, "h": 60040.0, "l": 60005.0, "c": 60030.0}}
    for a, v in kw.items():
        if a in ("o", "h", "l", "c"):
            base["candle"] = {**base["candle"], a: v}
        else:
            base[a] = v
    base["t"] = T0
    return base


def test_short_rules_s1_to_s4_trigger_a_before_b():
    assert sc.entry(_ind()) == {"side": "short", "trigger": "A"}          # H 59,995 ≥ EMA9 − 9 · C < EMA9 · C < O
    assert sc.entry(_ind(ema21=59990.0)) is None                           # S1 EMA9 < EMA21
    assert sc.entry(_ind(vwap=59960.0)) is None                            # S2 C < VWAP
    assert sc.entry(_ind(rsi7=24.9)) is None and sc.entry(_ind(rsi7=55.1)) is None      # S3 25 … 55
    assert sc.entry(_ind(rsi7=25.0)) and sc.entry(_ind(rsi7=55.0))
    assert sc.entry(_ind(h=59990.0)) is None                               # A: H below EMA9 − 0.15·ATR (59,991), B: C 59,970 ≥ LO5
    assert sc.entry(_ind(o=59960.0)) is None                               # A: a green candle; not B either
    assert sc.entry(_ind(h=59990.0, lo5=59980.0)) == {"side": "short", "trigger": "B"}   # B: C < LO5
    assert sc.entry(_ind(lo5=59980.0)) == {"side": "short", "trigger": "A"}  # both pass: A first
    assert sc.entry(_ind(c=60001.0, o=60010.0, h=60010.0, lo5=60050.0)) == {"side": "short", "trigger": "B"}   # A fails (C > EMA9), B passes


def test_long_rules_l1_to_l4_trigger_a_before_b():
    assert sc.entry(_ind("long")) == {"side": "long", "trigger": "A"}
    assert sc.entry(_ind("long", ema21=60010.0)) is None                   # L1
    assert sc.entry(_ind("long", vwap=60040.0)) is None                    # L2
    assert sc.entry(_ind("long", rsi7=44.9)) is None and sc.entry(_ind("long", rsi7=75.1)) is None
    assert sc.entry(_ind("long", l=60010.0)) is None                       # A: L above EMA9 + 9; C 60,030 ≤ HI5 60,050
    assert sc.entry(_ind("long", l=60010.0, hi5=60020.0)) == {"side": "long", "trigger": "B"}
    assert sc.entry(_ind("long", hi5=60020.0)) == {"side": "long", "trigger": "A"}


def test_risk_distance_and_the_clamp():
    r = sc.risk(60000.0, _ind(swing_hi3=60040.0, atr14=80.0), "short", P)     # min(60,045 − 60,000, 80) = 45
    assert (r["dist"], r["sl"], r["target"]) == (45.0, 60045.0, 59932.5)
    r = sc.risk(60000.0, _ind(swing_hi3=59990.0, atr14=80.0), "short", P)     # −5 → the 30 floor
    assert (r["dist"], r["sl"], r["target"], r["raw"]) == (30.0, 60030.0, 59955.0, -5.0)
    r = sc.risk(60000.0, _ind(swing_hi3=60400.0, atr14=400.0), "short", P)    # 405 vs ATR 400 → 400 → the 150 cap
    assert (r["dist"], r["sl"], r["target"]) == (150.0, 60150.0, 59775.0)
    r = sc.risk(60000.0, _ind("long", swing_lo3=59950.0, atr14=70.0), "long", P)   # min(60,000 − 59,945, 70) = 55
    assert (r["dist"], r["sl"], r["target"]) == (55.0, 59945.0, 60082.5)
    r = sc.risk(60000.0, _ind("long", swing_lo3=59950.0, atr14=40.0), "long", P)   # ATR the smaller
    assert r["dist"] == 40.0


def test_optional_filters_off_by_default():
    rk = {"dist": 40.0}
    assert sc.filter_why("short", _ind(new_low_30=True), rk, P) is None
    assert "target 60 pts < 90" == sc.filter_why("short", _ind(), rk, {**P, "filter_min_target": 90})
    assert sc.filter_why("short", _ind(), {"dist": 60.0}, {**P, "filter_min_target": 90}) is None
    assert "30-min low" in sc.filter_why("short", _ind(new_low_30=True), rk, {**P, "filter_extension": True})
    assert sc.filter_why("long", _ind(new_low_30=True), rk, {**P, "filter_extension": True}) is None


def test_lots_split():
    assert [sc.lots(q) for q in (1, 2, 3, 4, 5)] == [(1, 0), (1, 1), (2, 1), (2, 2), (3, 2)]


# --- §5 phase 1 / phase 2 ------------------------------------------------------------------------------------------------------

def mk(side="short", entry=60000.0, dist=50.0, qty=2, at=T0 + 10) -> dict:
    s = sc.SGN[side]
    qa, qb = sc.lots(qty)
    return {"id": 17, "session_id": 1, "symbol": "BTCUSD", "mode": "paper", "side": side, "t_signal": T0 - 60, "entry_seen": entry,
            "entry_level": entry, "entry_at": at, "qty_total": qty, "qty_a": qa, "qty_b": qb, "dist": dist, "sl": entry - s * dist,
            "target": entry + s * 1.5 * dist, "phase": "phase1", "runner_best": entry, "events_json": []}


IND = {"atr14": 40.0, "ema9": 59990.0, "candle": {"t": T0, "o": 0, "h": 0, "l": 0, "c": 59980.0}}


def test_phase1_breakeven_at_0_8r_then_stopped_at_entry():
    s = mk()
    assert sc.phase1_step(s, 59961.0, IND, T0 + 20, P) == [] and s["sl"] == 60050.0     # +39 < 0.8 R (40)
    ev = sc.phase1_step(s, 59960.0, IND, T0 + 21, P)
    assert [e["kind"] for e in ev] == ["be"] and s["sl"] == 60000.0 and s["be_moved_at"] == T0 + 21
    ev = sc.phase1_step(s, 60003.0, IND, T0 + 30, P)
    assert [(e["lot"], e["reason"], e["level"], e["seen"]) for e in ev if e["kind"] == "exit"] == [("A", "breakeven", 60000.0, 60003.0),
                                                                                                    ("B", "breakeven", 60000.0, 60003.0)]
    assert s["phase"] == "closed" and s["pts_total"] == 0 and s["is_loss"] == 0


def test_phase1_stop_closes_both_at_the_level_with_the_seen_price():
    s = mk()
    sc.phase1_step(s, 60061.0, IND, T0 + 40, P)
    assert (s["a_exit_level"], s["a_exit_seen"], s["a_reason"], s["a_pts"]) == (60050.0, 60061.0, "stop", -50.0)
    assert (s["b_exit_level"], s["b_exit_seen"], s["b_reason"], s["b_pts"]) == (60050.0, 60061.0, "stop", -50.0)
    assert s["pts_total"] == -100 and s["is_loss"] == 1 and s["r"] == -1.0
    assert sc.pts_seen(s) == -122.0                                                      # 2 × (60,000 − 60,061)


def test_phase1_target_with_trail_on_lot_b_runs():
    s = mk()
    ev = sc.phase1_step(s, 59920.0, IND, T0 + 50, P)
    assert [e["kind"] for e in ev] == ["exit", "runner"]
    assert (s["a_exit_level"], s["a_exit_seen"], s["a_reason"], s["a_pts"]) == (59925.0, 59920.0, "target", 75.0)
    assert s["phase"] == "phase2" and s.get("b_exit_at") is None
    assert s["runner_floor"] == 59975.0                                                  # entry − 0.5 R
    assert s["runner_sl"] == 59960.0                                                     # the tighter of floor 59,975 / trail 59,920 + 40


def test_phase1_target_with_trail_off_both_close():
    s = mk()
    sc.phase1_step(s, 59924.0, IND, T0 + 50, {**P, "trail": False})
    assert (s["a_reason"], s["b_reason"], s["a_exit_level"], s["b_exit_level"]) == ("target", "target", 59925.0, 59925.0)
    assert s["phase"] == "closed" and s["pts_total"] == 150 and s["pts_fixed_only"] == 150 and s["runner_edge"] == 0


def test_phase1_time_stop_after_6_minutes():
    s = mk()
    assert sc.phase1_step(s, 59990.0, IND, T0 + 10 + 359, P) == []
    sc.phase1_step(s, 59990.0, IND, T0 + 10 + 360, P)
    assert (s["a_reason"], s["b_reason"], s["a_exit_level"], s["a_exit_seen"]) == ("time", "time", 59990.0, 59990.0)
    assert sv.row_view({**s, "id": 17}, P)["a_reason_word"] == "time stop 6m"


def _runner(atr=40.0, ltp=59920.0):
    s = mk()
    sc.phase1_step(s, ltp, {**IND, "atr14": atr}, T0 + 125, P)                  # Lot A hit inside the candle opening at T0 + 120
    return s


def test_phase2_floor_vs_trail_the_tighter():
    assert _runner(atr=40.0)["runner_sl"] == 59960.0                           # trail 59,960 < floor 59,975
    assert _runner(atr=100.0)["runner_sl"] == 59975.0                          # trail 60,020 > floor: the floor


def test_phase2_trail_only_tightens_then_trail_stop():
    s = _runner()
    sc.phase2_step(s, 59900.0, IND, T0 + 130, P)
    assert s["runner_best"] == 59900.0 and s["runner_sl"] == 59940.0
    sc.phase2_step(s, 59930.0, IND, T0 + 131, P)                               # a bounce: best stays, SL stays
    assert s["runner_sl"] == 59940.0
    sc.phase2_step(s, 59930.0, {**IND, "atr14": 80.0}, T0 + 132, P)            # a wider ATR never loosens it
    assert s["runner_sl"] == 59940.0
    sc.phase2_step(s, 59946.0, IND, T0 + 133, P)
    assert (s["b_reason"], s["b_exit_level"], s["b_exit_seen"], s["b_pts"]) == ("trail", 59940.0, 59946.0, 60.0)
    assert s["phase"] == "closed" and s["pts_total"] == 135 and s["pts_fixed_only"] == 150 and s["runner_edge"] == -15


def test_phase2_ema9_break_only_on_a_new_candle():
    s = _runner()
    same = {**IND, "ema9": 59900.0, "candle": {"t": T0 + 120, "o": 0, "h": 0, "l": 0, "c": 59910.0}}   # the candle Lot A hit in
    assert sc.phase2_step(s, 59925.0, same, T0 + 181, P) == [] and s["phase"] == "phase2"
    new_ok = {**same, "candle": {**same["candle"], "t": T0 + 180, "c": 59890.0}}                       # new, but under EMA9
    sc.phase2_step(s, 59925.0, new_ok, T0 + 241, P)
    assert s["phase"] == "phase2"
    new_bad = {**same, "candle": {**same["candle"], "t": T0 + 240, "c": 59910.0}}                      # new, closed above EMA9
    sc.phase2_step(s, 59926.0, new_bad, T0 + 301, P)
    assert (s["b_reason"], s["b_exit_level"], s["b_pts"]) == ("ema9", 59926.0, 74.0)


def test_phase2_runner_max_20_minutes_from_entry():
    s = _runner()
    sc.phase2_step(s, 59930.0, IND, T0 + 10 + 1199, P)
    assert s["phase"] == "phase2"
    sc.phase2_step(s, 59930.0, IND, T0 + 10 + 1200, P)
    assert s["b_reason"] == "runner_max" and sc.reason_word("runner_max", P) == "runner max 20m"


def test_long_mirror_target_and_runner():
    s = mk("long")
    sc.phase1_step(s, 60080.0, IND, T0 + 50, P)
    assert s["a_pts"] == 75.0 and s["runner_floor"] == 60025.0 and s["runner_sl"] == 60040.0     # max(floor, 60,080 − 40)


# --- §6 accounting ---------------------------------------------------------------------------------------------------------------

def test_accounting_fees_and_the_loss_flag():
    s = mk(entry=60000.0)
    s.update({"a_pts": 20.0, "b_pts": -30.0})
    a = sc.accounting(s, P)
    assert a["pts_total"] == -10 and a["is_loss"] == 1 and a["pts_fixed_only"] == 40 and a["runner_edge"] == -50
    assert a["fees"] == 120.0                       # 2 contracts × 60,000 × 0.05 % × 2 sides = 120 points ($0.12)
    assert a["net"] == -130.0 and a["r"] == -0.1
    assert sc.fees_pts(60000.0, 1, 0.05) == pytest.approx(60.0)
    s.update({"a_pts": 20.0, "b_pts": -20.0})
    assert sc.accounting(s, P)["is_loss"] == 0      # A + B = 0 is not a loss


# --- §2 gate ----------------------------------------------------------------------------------------------------------------------

def test_gate():
    now = T0 + 600
    base = {"ends": now + 1800, "signals": 0, "losses": 0, "open": False, "last_closed_at": None}
    assert sc.gate(base, now, P) is None
    assert sc.gate(None, now, P) == "no session"
    assert sc.gate({**base, "open": True}, now, P) == "a position is open"
    assert sc.gate({**base, "last_closed_at": now - 20}, now, P) == "cooldown 40s"
    assert sc.gate({**base, "last_closed_at": now - 60}, now, P) is None
    assert sc.gate({**base, "signals": 10}, now, P) == "10 signals taken (max)"
    assert sc.gate({**base, "losses": 4}, now, P) == "4 losing signals (max)"
    assert sc.gate({**base, "ends": now + 240}, now, P) == "last 4 min of the session"
    assert sc.gate({**base, "ends": now + 241}, now, P) is None


# --- the engine: sessions, the switch, entries, both prices, Telegram ---------------------------------------------------------------

def _engine(c):
    return sc.Engine(lambda: c)


def _run_entry(c, eng, cs=None, ltp=60690.0):
    cs = cs or down()
    now = cs[-1]["t"] + 63
    eng.step(now - 2, ltp=ltp)                                              # a tick before: kept for the record
    out = eng.step(now, ltp=ltp, candles=cs)
    return out, now


def test_engine_entry_session_and_ticks(monkeypatch):
    tg = telegram(monkeypatch)
    c = scfg()
    eng = _engine(c)
    out, now = _run_entry(c, eng)
    sig = out["entry"]
    assert sig and sig["side"] == "short" and sig["gate_json"]["trigger"] == "A" and out["why"] is None
    assert (sig["entry_seen"], sig["entry_level"], sig["qty_a"], sig["qty_b"], sig["mode"]) == (60690.0, 60690.0, 1, 1, "paper")
    gj = sig["gate_json"]
    assert set(gj) >= {"ema9", "ema21", "vwap", "rsi7", "atr14", "hi5", "lo5", "swing_hi3", "swing_lo3", "trigger", "o", "h", "l", "c"}
    s = sc.active_session("BTCUSD")
    assert s and s["ends"] - s["started"] == 3600 and sc.totals(s["id"])["signals"] == 1
    with get_db() as conn:
        assert conn.execute("SELECT COUNT(*) FROM crypto_scalp_ticks").fetchone()[0] == 2      # the tick before + the entry tick
    line = tg.sent[-1][1]
    assert line == (f"₿ scalp #{sig['id']} · SHORT · entry 60,690 · SL {sc.px(sig['sl'])} · target {sc.px(sig['target'])} · "
                    f"1R {sc.px(sig['dist'])} · 2 lots (A 1 · B 1)")
    # once per closed candle: the same candles again → no second decision
    assert eng.step(now + 1, ltp=60690.0, candles=down())["entry"] is None


def test_engine_one_position_and_the_stop_with_telegram(monkeypatch):
    tg = telegram(monkeypatch)
    c = scfg()
    eng = _engine(c)
    out, now = _run_entry(c, eng)
    sig = out["entry"]
    eng.step(now + 5, ltp=sig["sl"] + 4)
    done = sc.load_signal(sig["id"])
    assert done["phase"] == "closed" and done["a_exit_level"] == sig["sl"] and done["a_exit_seen"] == sig["sl"] + 4
    assert done["is_loss"] == 1 and done["fees"] == pytest.approx(round(2 * 60690 * 0.0005 * 2, 2))
    msgs = [h for _, h in tg.sent]
    assert any(f"Lot A stop {sc.px(sig['sl'])} (seen {sc.px(sig['sl'] + 4)}) · −{sc.px(sig['dist'])} pts" in m for m in msgs)
    s = sc.load_session(sig["session_id"])
    assert s["losses"] == 1 and s["points_level"] == done["pts_total"] and s["points_seen"] == sc.pts_seen(done)


def test_engine_gate_cooldown_and_max_losses(monkeypatch):
    telegram(monkeypatch)
    c = scfg(scalp_max_losses=1)
    eng = _engine(c)
    out, now = _run_entry(c, eng)
    eng.step(now + 5, ltp=out["entry"]["sl"] + 1)                            # a loss
    cs2 = down(t0=T0 + 60)                                                   # the next minute's candles: a new closed candle
    r = eng.step(cs2[-1]["t"] + 70, ltp=60690.0, candles=cs2)
    assert r["entry"] is None and r["why"] == "1 losing signals (max)"


def test_engine_last_minutes_and_off_switch(monkeypatch):
    telegram(monkeypatch)
    c = scfg()
    eng = _engine(c)
    cs = down()
    now = cs[-1]["t"] + 63
    sc.start_session("BTCUSD", now - 3600 + 200, sc.params(c.crypto))       # 200 s left < 4 min
    r = eng.step(now, ltp=60690.0, candles=cs)
    assert r["entry"] is None and r["why"] == "last 4 min of the session"
    c.crypto.scalper = False
    r = _engine(c).step(now + 60, ltp=60690.0, candles=down(t0=T0 + 60))
    assert r["entry"] is None and r["session_ended"] is not None             # off with nothing open: the session ends
    assert sc.active_session("BTCUSD") is None and sc.load_session(r["session_ended"])["reason_end"] == "switched off"


def test_session_roll_back_to_back_and_session_end_closes(monkeypatch):
    tg = telegram(monkeypatch)
    c = scfg(scalp_time_stop_min=120)                                        # no time stop before the session end
    eng = _engine(c)
    out, now = _run_entry(c, eng)
    s1 = sc.active_session("BTCUSD")
    r = eng.step(s1["ends"] + 1, ltp=60680.0)
    assert r["session_ended"] == s1["id"] and r["session_started"]
    done = sc.load_signal(out["entry"]["id"])
    assert (done["a_reason"], done["b_reason"], done["a_exit_level"]) == ("session_end", "session_end", 60680.0)
    old, new = sc.load_session(s1["id"]), sc.active_session("BTCUSD")
    assert old["ended"] == s1["ends"] and old["reason_end"] == "time"
    assert new["started"] == s1["ends"] and new["ends"] == s1["ends"] + 3600     # back to back
    assert sc.totals(new["id"])["signals"] == 0                                # the counters reset
    assert any("₿ scalp session 1 ended" in h and "1 signal · 0 losses" in h for _, h in tg.sent)


def test_switch_off_manages_the_open_signal_then_ends(monkeypatch):
    telegram(monkeypatch)
    c = scfg()
    eng = _engine(c)
    out, now = _run_entry(c, eng)
    c.crypto.scalper = False
    r = eng.step(now + 3, ltp=60689.0)
    assert r["session_ended"] is None and sc.open_signal("BTCUSD")           # still managed
    r = eng.step(now + 4, ltp=out["entry"]["sl"])
    assert sc.open_signal("BTCUSD") is None and r["session_ended"] is not None
    assert sc.load_session(r["session_ended"])["reason_end"] == "switched off"
    c.crypto.scalper = True                                                  # switching on: a session starts now
    r = eng.step(now + 10, ltp=60689.0)
    assert sc.load_session(r["session_started"])["started"] == now + 10


def test_owner_flat_closes_at_the_seen_price(monkeypatch):
    telegram(monkeypatch)
    c = scfg()
    eng = _engine(c)
    out, now = _run_entry(c, eng)
    r = eng.flat(now + 3, seen=60650.0)
    assert r["ok"]
    done = sc.load_signal(out["entry"]["id"])
    assert (done["a_reason"], done["a_exit_level"], done["a_exit_seen"], done["pts_total"]) == ("owner", 60650.0, 60650.0, 80.0)
    assert eng.flat(now + 4, seen=60650.0) == {"ok": False, "why": "no open signal"}


def test_scalp_telegram_off(monkeypatch):
    tg = telegram(monkeypatch)
    c = scfg(scalp_telegram=False)
    _run_entry(c, _engine(c))
    assert tg.sent == []


# --- the Telegram level (crypto.scalp_alerts: all | signal | session) -----------------------------------------------------------

def _walk(c, monkeypatch):
    """Switched on → entry SHORT → breakeven → Lot A target → (trail on) Lot B trail stop → switched off → session end.
    Returns (the messages sent, the closed row)."""
    tg = telegram(monkeypatch)
    eng = _engine(c)
    out, now = _run_entry(c, eng)
    sig = out["entry"]
    e, d = sig["entry_level"], sig["dist"]
    eng.step(now + 5, ltp=e - 0.8 * d - 1)                                   # +0.8 R: SL to breakeven
    eng.step(now + 10, ltp=sig["target"] - 1)                                # Lot A target (trail on: Lot B runs)
    if c.crypto.scalp_trail:
        eng.step(now + 15, ltp=e)                                            # back up through the runner SL: trail stop
    row = sc.load_signal(sig["id"])
    assert row["phase"] == "closed"
    c.crypto.scalper = False
    r = eng.step(now + 20, ltp=e)
    assert r["session_ended"]
    return [h for _, h in tg.sent], row


def test_alerts_all_every_event_trail_on(monkeypatch):
    msgs, row = _walk(scfg(), monkeypatch)
    i = row["id"]
    assert [m.split(" · ")[0] for m in msgs] == ["₿ scalp switched on", f"₿ scalp #{i}", f"₿ scalp #{i}", f"₿ scalp #{i}", f"₿ scalp #{i}",
                                                 "₿ scalp switched off", "₿ scalp session 1 ended"]
    assert "SHORT · entry 60,690" in msgs[1] and "SL to breakeven 60,690" in msgs[2]
    assert f"Lot A target {sc.px(row['target'])}" in msgs[3] and "Lot B trail stop" in msgs[4]
    assert "ends now" in msgs[5] and "\n" not in msgs[6]                     # no per-signal lines at "all"


def test_alerts_signal_one_message_per_signal_trail_on(monkeypatch):
    msgs, row = _walk(scfg(scalp_alerts="signal"), monkeypatch)
    assert len(msgs) == 4 and msgs[0].startswith("₿ scalp switched on") and msgs[2].startswith("₿ scalp switched off")
    lines = msgs[1].split("\n")
    sl0 = row["entry_level"] + row["dist"]                                   # the first SL, not the breakeven one
    assert lines == [f"₿ scalp #{row['id']} · SHORT · entry 60,690 · SL {sc.px(sl0)} · target {sc.px(row['target'])} · 2 lots (A 1 · B 1)",
                     f"Lot A target {sc.px(row['target'])} (seen {sc.px(row['a_exit_seen'])}) · {sc.fpts(row['a_pts'])} pts",
                     f"Lot B trail stop {sc.px(row['b_exit_level'])} (seen 60,690) · {sc.fpts(row['b_pts'])} pts",
                     f"result {sc.fpts(row['pts_total'])} pts · fees {sc.px(row['fees'])} · net {sc.fpts(row['net'])} pts · "
                     f"{row['r']:+.2f} R · fixed-only {sc.fpts(row['pts_fixed_only'])} · runner edge {sc.fpts(row['runner_edge'])}"]
    assert msgs[3].startswith("₿ scalp session 1 ended") and "\n" not in msgs[3]


def test_alerts_signal_trail_off_no_lot_b(monkeypatch):
    msgs, row = _walk(scfg(scalp_alerts="signal", scalp_trail=False), monkeypatch)
    lines = msgs[1].split("\n")
    assert len(msgs) == 4 and len(lines) == 4 and lines[1].startswith("Lot A target")
    assert lines[2] == f"no Lot B · trail off, both lots {sc.fpts(row['b_pts'])} pts" and row["runner_edge"] == 0
    assert lines[3].endswith("runner edge +0")


def test_alerts_all_trail_off(monkeypatch):
    msgs, row = _walk(scfg(scalp_trail=False), monkeypatch)
    assert len(msgs) == 6                                                    # on, entry, breakeven, both lots in one, off, session
    assert "Lot A target" in msgs[3] and "Lot B target" in msgs[3]


def test_alerts_session_only_the_summary_with_a_line_per_signal(monkeypatch):
    for trail in (True, False):
        with get_db() as conn:
            conn.execute("DELETE FROM crypto_scalp_signals")
            conn.execute("DELETE FROM crypto_scalp_sessions")
            conn.execute("DELETE FROM sent_alerts")
        msgs, row = _walk(scfg(scalp_alerts="session", scalp_trail=trail), monkeypatch)
        assert len(msgs) == 3 and msgs[0].startswith("₿ scalp switched on") and msgs[1].startswith("₿ scalp switched off")
        head, line = msgs[2].split("\n")
        assert head.startswith("₿ scalp session 1 ended") and "1 signal · 0 losses" in head
        b = "B trail stop" if trail else "B target"
        assert line == f"#{row['id']} {sc._hm(row['entry_at'])} · SHORT · A target · {b} · net {sc.fpts(row['net'])} pts"


def test_alerts_always_sent_at_level_session(monkeypatch):
    tg = telegram(monkeypatch)
    c = scfg(scalp_alerts="session", scalp_max_losses=1)
    eng = _engine(c)
    out, now = _run_entry(c, eng)
    eng.step(now + 5, ltp=out["entry"]["sl"] + 1)                            # a loss: the max (1) reached
    eng.step(now + 6, ltp=out["entry"]["sl"] + 1)
    msgs = [h for _, h in tg.sent]
    assert msgs[0].startswith("₿ scalp switched on · session 1 starts · ")
    assert msgs[1:] == ["₿ scalp · 1 losing signals · no new entries until the next session"]     # once; no entry / exit lines
    svc = sc.ScalperService(_State(c), clock=lambda: now)
    svc.active_since, svc.candles_at, svc.ticker_at = now, now + 5, now + 50
    svc.feed_alerts(now + 90)
    assert len(tg.sent) == 2                                                 # 90 s: not yet
    svc.feed_alerts(now + 96)
    svc.feed_alerts(now + 120)
    assert [h for _, h in tg.sent][2:] == ["₿ scalp · feed error · candles stale 91 s"]               # once per outage
    svc.feed_alerts(now + 141)
    assert tg.sent[-1][1] == "₿ scalp · feed error · ticker stale 91 s"
    svc.candles_at = now + 200                                               # back, then a new outage
    svc.feed_alerts(now + 291)
    assert tg.sent[-1][1] == "₿ scalp · feed error · candles stale 91 s" and len(tg.sent) == 5
    c.crypto.scalper = False
    eng.step(now + 300, ltp=60690.0)
    assert tg.sent[-2][1].startswith("₿ scalp switched off · session 1 (") and tg.sent[-2][1].endswith(") ends now")
    assert tg.sent[-1][1].startswith("₿ scalp session 1 ended") and "\n#" in tg.sent[-1][1]
    c.crypto.scalp_telegram = False                                          # the master switch: nothing at any level
    n = len(tg.sent)
    c.crypto.scalper = True
    eng.step(now + 400, ltp=60690.0)
    svc.feed_alerts(now + 900)
    assert len(tg.sent) == n


def test_delta_broker_refuses_every_call():
    d = brk.Delta()
    for call in (lambda: d.open("short", 1, 60000), lambda: d.exit_at_level("short", 1, 60000, 60001),
                 lambda: d.exit_market("short", 1, 60000), lambda: d.move_stop("short", 1, 60000)):
        with pytest.raises(RuntimeError, match="real orders not enabled yet"):
            call()
    assert brk.for_mode("paper").mode == "paper" and brk.for_mode("real").mode == "real"


# --- the service: candles and the ticker through the fake Delta ---------------------------------------------------------------------

class _State:
    def __init__(self, config):
        self.config = config


def test_service_fetches_200_then_3_and_reads_the_ticker(monkeypatch):
    telegram(monkeypatch)
    c = scfg()
    cs = down()
    fake = FakeDelta({"1m": cs}, ticker={"close": "60690", "mark_price": "60692"})
    now = cs[-1]["t"] + 63
    svc = sc.ScalperService(_State(c), client=feed.DeltaClient(get=fake, sleep=lambda s: None), clock=lambda: now)
    out = svc.tick(now)
    assert fake.calls[0]["resolution"] == "1m" and fake.calls[0]["end"] - fake.calls[0]["start"] == 200 * 60
    assert len(fake.ticker_calls) == 1 and fake.ticker_calls[0].endswith("/v2/tickers/BTCUSD")
    assert out["entry"] and out["entry"]["entry_seen"] == 60690.0
    svc.tick(now + 6)
    assert fake.calls[-1]["end"] - fake.calls[-1]["start"] == 3 * 60
    assert feed.bounds("BTCUSD", "1m")[2] == len(cs)
    assert sc.parse_ltp({"result": {"mark_price": "1"}}) == 1.0
    with pytest.raises(ValueError):
        sc.parse_ltp({"error": "x"})


def test_service_skips_a_candle_fetched_before_its_close(monkeypatch):
    telegram(monkeypatch)
    c = scfg()
    cs = down()
    fake = FakeDelta({"1m": cs}, ticker={"close": "60690"})
    now = cs[-1]["t"] + 61                                                   # 1 s after the close: inside the grace
    svc = sc.ScalperService(_State(c), client=feed.DeltaClient(get=fake, sleep=lambda s: None), clock=lambda: now)
    assert svc.tick(now)["entry"] is None


# --- config, routes, view ------------------------------------------------------------------------------------------------------------

def test_config_defaults_and_validation():
    d = CryptoConfig()
    assert (d.scalper, d.scalp_trail, d.scalp_qty, d.scalp_session_min, d.scalp_max_signals, d.scalp_max_losses, d.scalp_cooldown_s,
            d.scalp_no_entry_last_min, d.scalp_rr, d.scalp_be_r, d.scalp_time_stop_min, d.scalp_floor_r, d.scalp_trail_atr,
            d.scalp_runner_max_min, d.scalp_sl_min, d.scalp_sl_max, d.scalp_fee_pct, d.scalp_filter_min_target,
            d.scalp_filter_extension, d.scalp_telegram, d.scalp_alerts, d.sweep_alerts) == \
        (False, True, 2, 60, 10, 4, 60, 4, 1.5, 0.8, 6, 0.5, 1.0, 20, 30.0, 150.0, 0.05, 0.0, False, True, "all", False)
    a = AppConfig()
    for bad in ({"scalp_qty": 0}, {"scalp_qty": 2001}, {"scalp_sl_min": 200}, {"scalp_rr": 0}, {"scalp_no_entry_last_min": 60},
                {"scalp_alerts": "loud"}, {"scalp_alerts": ""}):
        with pytest.raises(ValueError):
            a.update_section("crypto", bad)
    assert a.crypto.scalp_qty == 2
    a.update_section("crypto", {"scalp_qty": "3", "scalper": "true"})
    assert a.crypto.scalp_qty == 3 and a.crypto.scalper is True
    for lv in ("signal", "session", "all"):
        a.update_section("crypto", {"scalp_alerts": lv})
        assert a.crypto.scalp_alerts == lv


def test_sweep_alerts_switch_quiets_the_old_strategy(monkeypatch):
    tg = telegram(monkeypatch)
    c = cfg(vol_len=20, sweep_alerts=False, **TOUCH)
    hammer_world()
    sg.process(c, T_DAY, now_ts=T_DAY + 303)
    rs = sg.rows("state = 'sent'")
    assert rs and tg.sent == [] and rs[0]["why"] == "Telegram off (crypto.sweep_alerts)"


@pytest.fixture
def api(monkeypatch, fake_kite, make_client):
    monkeypatch.setenv("BP_NO_SCHEDULER", "1")
    monkeypatch.setenv("BP_NO_CRYPTO", "1")
    monkeypatch.delenv("KITE_ACCESS_TOKEN", raising=False)
    monkeypatch.setenv("KITE_API_KEY", "key123")
    monkeypatch.setenv("KITE_API_SECRET", "sec")
    from fastapi.testclient import TestClient

    from backend import main
    client = make_client(fake_kite, history_years=1)
    client.config.access_token = ""
    monkeypatch.setattr(main, "KiteClient", lambda kc, ic: client)
    with TestClient(main.app) as tc:
        yield tc


def seed_world(c):
    """A closed session with a stop and a closed runner, then a live session with an open phase-2 signal (the payload
    fixture the frontend checks against)."""
    cs = down()
    feed.upsert("BTCUSD", "1m", cs)
    eng = sc.Engine(lambda: c)
    out, now = _run_entry(c, eng, cs)
    eng.step(now + 5, ltp=out["entry"]["sl"] + 4)                          # #1 stopped
    s1 = sc.active_session("BTCUSD")
    eng.step(s1["ends"] + 1, ltp=60600.0)                                    # session 2 starts back to back
    cs2 = down(n=59, start=61000.0 - 60, t0=int(s1["ends"]) // 60 * 60 - 58 * 60 + 60)
    feed.upsert("BTCUSD", "1m", cs2)
    eng.last_decided_t = 0
    out2, now2 = _run_entry(c, eng, cs2, ltp=60630.0)
    sig = out2["entry"]
    eng.step(now2 + 30, ltp=sig["target"] - 2)                               # Lot A target, Lot B runs
    eng.step(now2 + 40, ltp=sig["target"] - 20)
    return now2 + 41


def test_routes_payload_keys(api, monkeypatch):
    from backend.api import routes
    telegram(monkeypatch)
    c = routes.S().config
    c.crypto.scalper = True
    now = seed_world(c)
    monkeypatch.setattr(sv, "_now", lambda: now)
    body = api.get("/api/crypto/scalp").json()
    assert set(body) >= {"on", "trail", "qty", "mode", "session", "live", "signals", "sessions_past", "params", "health"}
    assert body["mode"] == "paper" and body["on"] is True
    assert set(body["session"]) >= {"id", "started_label", "ends_label", "minutes_left", "signals", "max_signals", "losses", "max_losses",
                                    "cooldown_left_s", "points_level", "points_seen", "fees", "net", "number"}
    assert body["session"]["number"] >= 1 and body["session"]["signals"] == 1
    live = body["live"]
    assert live["phase"] == "phase2" and live["side_label"] == f"SHORT · #{live['id']}" and live["a_reason_word"] == "target"
    assert live["runner_sl"] is not None and live["state"] == "open" and body["signals"][0]["id"] == live["id"]
    assert len(body["sessions_past"]) == 1 and body["sessions_past"][0]["losses"] == 1
    assert set(body["health"]) >= {"candles_age_s", "ticker_age_s", "state"}
    assert set(body["params"]) == set(sv.PARAM_KEYS)
    ch = api.get("/api/crypto/scalp/candles?n=60").json()
    assert len(ch["candles"]) == 60 and ch["ema9"] and ch["ema21"] and ch["vwap"]
    kinds = {m["kind"] for m in ch["marks"]}
    assert {"entry", "sl", "target", "exit", "trail"} <= kinds
    assert api.get("/api/crypto/scalp/sessions?days=7").json()["sessions"]
    bad = api.put("/api/crypto/scalp/settings", json={"symbol": "ETHUSD"})
    assert bad.status_code == 422
    assert api.put("/api/crypto/scalp/settings", json={"scalp_qty": 0}).status_code == 422
    r = api.put("/api/crypto/scalp/settings", json={"scalp_qty": 4, "scalp_trail": False})
    assert r.status_code == 200 and r.json()["qty"] == 4 and r.json()["trail"] is False
    assert r.json()["params"]["scalp_alerts"] == "all"
    assert api.put("/api/crypto/scalp/settings", json={"scalp_alerts": "loud"}).status_code == 422
    r = api.put("/api/crypto/scalp/settings", json={"scalp_alerts": "signal"})
    assert r.status_code == 200 and r.json()["params"]["scalp_alerts"] == "signal" and routes.S().config.crypto.scalp_alerts == "signal"
    f = api.post("/api/crypto/scalp/flat").json()
    assert f["ok"] and f["scalp"]["live"] is None
    done = sc.load_signal(live["id"])
    assert done["b_reason"] == "owner"
    assert api.post("/api/crypto/scalp/flat").json()["ok"] is False
    assert "crypto_scalp" in routes._stream_topics()


def test_print_payload_for_the_frontend_fixture(api, monkeypatch, capsys):
    """Prints the seeded GET /api/crypto/scalp (pytest -s) — the frontend's tests/fixtures/scalp_payload.json shape."""
    from backend.api import routes
    telegram(monkeypatch)
    c = routes.S().config
    c.crypto.scalper = True
    now = seed_world(c)
    monkeypatch.setattr(sv, "_now", lambda: now)
    body = api.get("/api/crypto/scalp").json()
    print(json.dumps(body, indent=1, ensure_ascii=False))
    assert body["live"]


# --- the CSV download ---------------------------------------------------------------------------------------------------------

def test_export_csv_one_row_per_signal_with_every_field():
    import csv
    import io
    from backend.crypto import scalp_export as sx
    from backend.crypto import scalper as sc
    with get_db() as conn:
        conn.execute("INSERT INTO crypto_scalp_sessions (id, symbol, started, ends, mode, signals, losses) VALUES (7, 'BTCUSD', ?, ?, 'paper', 1, 1)",
                     (T0, T0 + 3600))
        conn.execute("INSERT INTO crypto_scalp_signals (id, session_id, symbol, mode, side, t_signal, entry_seen, entry_level, entry_at, qty_total, qty_a, qty_b, "
                     "dist, sl, target, phase, gate_json, a_exit_at, a_exit_seen, a_exit_level, a_reason, a_pts, b_exit_at, b_exit_seen, b_exit_level, b_reason, "
                     "b_pts, pts_total, fees, net, r, is_loss, closed_at, events_json) VALUES (3, 7, 'BTCUSD', 'paper', 'short', ?, 60001, 60000, ?, 2, 1, 1, 70, "
                     "60070, 59895, 'closed', ?, ?, 60072, 60070, 'stop', -70, ?, 60072, 60070, 'stop', -70, -140, 120, -260, -1.0, 1, ?, ?)",
                     (T0 + 60, T0 + 61, json.dumps({"trigger": "A", "ema9": 60010.5, "rsi7": 38}), T0 + 200, T0 + 200, T0 + 200,
                      json.dumps([{"t": T0 + 61, "text": "entry SHORT 60,000"}, {"t": T0 + 200, "text": "Lot A stop 60,070"}])))
    text, name = sx.csv_text(session_id=7)
    rows = list(csv.DictReader(io.StringIO(text)))
    assert name == "btc_scalp_session_7.csv" and len(rows) == 1
    r = rows[0]
    assert (r["side"], r["entry_level"], r["entry_slip"], r["sl_initial"], r["a_reason"], r["net"], r["gate_trigger"], r["gate_rsi7"]) == \
        ("short", "60000.0", "-1.0", "60070.0", "stop", "-260.0", "A", "38")
    assert "entry SHORT 60,000" in r["timeline"] and r["entry_time"].startswith("20")
    text2, name2 = sx.csv_text(days=3650, now=T0 + 1000)
    assert len(list(csv.DictReader(io.StringIO(text2)))) == 1 and name2.startswith("btc_scalp_3650d_")
    assert sc.load_signal(3)["net"] == -260                                    # read only: nothing changed


def test_export_route_is_a_csv_download():
    from fastapi.testclient import TestClient
    from backend.main import app
    r = TestClient(app).get("/api/crypto/scalp/export.csv?days=1")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv") and "attachment" in r.headers["content-disposition"]
    assert r.text.splitlines()[0].startswith("id,session_id,session_started")
