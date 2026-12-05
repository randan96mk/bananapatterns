"""₿ Scalper v2 (backend/crypto/scalp2*.py): one timeframe drives every candle / indicator / *_bars limit, signals only on
closed candles, the costs (maker / taker + GST, slippage, funding), the cost check (min 1R %), the limit entry, breakeven
with its offset, the partial + runner, the limits, the margin check, data gaps, gate diagnostics, validation, the mirror,
v1's engine reproduced by the compatibility settings, the routes and the CSV."""

import json
import random
from datetime import datetime, timezone

import pytest

from backend.crypto import feed
from backend.crypto import scalp2 as s2
from backend.crypto import scalp2_candles as cdl
from backend.crypto import scalp2_config as cfgm
from backend.crypto import scalp2_costs as cost
from backend.crypto import scalp2_report as rp
from backend.crypto import scalp2_view as sv
from backend.crypto import scalper as sc
from backend.database.models import get_db
from tests.crypto_world import FakeDelta, cfg, telegram

UTC = timezone.utc
DAY = int(datetime(2026, 11, 24, tzinfo=UTC).timestamp())       # 00:00 UTC
PROD = {"contract_value": 0.001, "tick_size": 0.5}


def tf_series(tf: str, n: int = 59, t0: int = DAY + 3600, scale: float = 20.0, base: float = 61000.0, mirror: bool = False) -> list[dict]:
    """v1's test pattern (down 30 / up 20, the last candle a SHORT trigger A) on the timeframe, scaled ×scale around base
    (an affine map keeps every gate); mirror=True reflects it around base (a LONG trigger A)."""
    s = cfgm.TF_SECONDS[tf]
    out, c = [], base
    for i in range(n):
        o = c
        c = o - 30 if i % 2 == 0 else o + 20
        h, lo = max(o, c) + 5, min(o, c) - 5
        f = (lambda x: base + scale * (x - base)) if not mirror else (lambda x: base - scale * (x - base))
        O, H, L, C = f(o), f(h), f(lo), f(c)
        if mirror:
            H, L = L, H
        out.append({"t": t0 + i * s, "o": O, "h": H, "l": L, "c": C, "v": 10.0})
    return out


def to_1m(cs: list[dict], tf: str) -> list[dict]:
    """Split each timeframe candle into 1m candles that aggregate back to it exactly."""
    n = cfgm.TF_SECONDS[tf] // 60
    out = []
    for b in cs:
        O, H, L, C = b["o"], b["h"], b["l"], b["c"]
        if n == 1:
            out.append(dict(b))
            continue
        v = b["v"] / n
        ms = [(O, H, O, O), (O, O, L, O)] + [(O, O, O, O)] * (n - 3) + [(O, max(O, C), min(O, C), C)]
        for j, (o, h, lo, c) in enumerate(ms):
            out.append({"t": b["t"] + j * 60, "o": o, "h": h, "l": lo, "c": c, "v": v})
    return out


def book(account="A", store=None, rate=None) -> s2.Book:
    return s2.Book(account, store or s2.MemStore(account), product=PROD, funding_rate=rate or (lambda at: None))


def P(**kw) -> dict:
    return cfgm.merged(kw, "A")


def decide(tf="5m", mirror=False, scale=20.0, **kw):
    """A Book on the scaled series: the order placed on the last candle's close. (book, p, candles, result)."""
    p = P(timeframe=tf, **kw)
    assert cfgm.validate(p) is None
    cs = tf_series(tf, mirror=mirror, scale=scale)
    b = book()
    close = cs[-1]["t"] + cfgm.TF_SECONDS[tf]
    agg = cdl.aggregate(to_1m(cs, tf), tf)
    r = b.on_candle(close + 2, agg, p)
    return b, p, cs, r


# --- 1 · one timeframe drives everything ---------------------------------------------------------------------------------------------

def test_switching_5m_to_1h_changes_the_candles_and_every_bars_limit_and_nothing_else():
    a, h = P(timeframe="5m"), P(timeframe="1h")
    assert {k for k in a if a[k] != h[k]} == {"timeframe", "max_hold_bars", "cooldown_bars"}       # limit_valid 2 = 2, VWAP day = day
    assert (a["limit_valid_bars"], a["max_hold_bars"], a["cooldown_bars"]) == (2, 36, 2)
    assert (h["limit_valid_bars"], h["max_hold_bars"], h["cooldown_bars"]) == (2, 12, 1)
    for tf, p in (("5m", a), ("1h", h)):
        s = cfgm.TF_SECONDS[tf]
        cs = tf_series(tf)
        m1 = to_1m(cs, tf)
        feed.upsert("BTCUSD", "1m", m1)
        got = cdl.closed_tf(cdl.load_tf("BTCUSD", tf, p["vwap_anchor"], cs[-1]["t"] + s), tf, cs[-1]["t"] + s)
        assert [x["t"] for x in got[-3:]] == [cs[-3]["t"], cs[-2]["t"], cs[-1]["t"]]           # UTC-aligned, s apart
        assert [(x["o"], x["h"], x["l"], x["c"]) for x in got[-5:]] == [(x["o"], x["h"], x["l"], x["c"]) for x in cs[-5:]]
        assert not any(x["gap"] for x in got if x["t"] >= cs[0]["t"])
        ind = cdl.indicators(got, p["vwap_anchor"])
        ref = sc.indicators(cs)
        for k in ("ema9", "ema21", "rsi7", "atr14", "hi5", "lo5", "swing_hi3", "swing_lo3"):
            assert ind[k] == pytest.approx(ref[k])                                                # every lookback in candles of tf
        b = book()
        r = b.on_candle(cs[-1]["t"] + s + 2, got, p)
        t = r["order"]
        assert t and t["timeframe"] == tf and t["state_json"]["expires_at"] == cs[-1]["t"] + s + 2 * s
        t["state"] = "open"
        t["entry_at"] = cs[-1]["t"] + s
        t["state_json"].update({"entry_level": t["entry_limit"], "qty_open": t["qty"], "sl_kind": "initial"})
        t["entry_fill"] = t["entry_limit"]
        assert b._bars(t, t["entry_at"] + p["max_hold_bars"] * s - 1) == p["max_hold_bars"] - 1
        assert b._bars(t, t["entry_at"] + p["max_hold_bars"] * s) == p["max_hold_bars"]
        with get_db() as conn:
            conn.execute("DELETE FROM crypto_candles")


def test_utc_alignment_and_gap_flags():
    m1 = [{"t": DAY + i * 60, "o": 1, "h": 2, "l": 0.5, "c": 1.5, "v": 1} for i in range(30) if i != 17]
    agg = cdl.aggregate(m1, "15m")
    assert [x["t"] for x in agg] == [DAY, DAY + 900] and [x["gap"] for x in agg] == [False, True]
    assert cdl.bucket(DAY + 3 * 3600 + 5 * 60, "4h") == DAY and cdl.bucket(DAY + 3 * 86400, "1d") == DAY + 3 * 86400
    assert cdl.anchor_start(DAY + 5000, "week") == DAY - 86400            # Tue 24 Nov → Mon 23 Nov 00:00 UTC
    assert datetime.fromtimestamp(cdl.anchor_start(DAY + 5000, "week"), UTC).weekday() == 0


def test_no_signal_from_an_unclosed_candle_service_cut_at_a_close(monkeypatch):
    telegram(monkeypatch)
    tf, s = "5m", 300
    cs = tf_series(tf)
    m1 = to_1m(cs, tf)
    close = cs[-1]["t"] + s
    extra = [{"t": close + j * 60, "o": cs[-1]["c"], "h": cs[-1]["c"] + 900, "l": cs[-1]["c"] - 900, "c": cs[-1]["c"] + 800, "v": 50.0}
             for j in range(3)]                                              # the forming candle: wild, not closed
    orders = []
    for data, now in ((m1, close + 3), (m1 + extra, close + 3 * 60 + 3)):
        with get_db() as conn:
            for tb in ("crypto_candles", "crypto_scalp_trades", "crypto_scalp_skips"):
                conn.execute(f"DELETE FROM {tb}")
        cfgm.set_enabled("A", True)
        fake = FakeDelta({"1m": data}, ticker={"close": str(cs[-1]["c"] - 3000)})
        svc = s2.Scalp2Service(_State(cfg()), client=feed.DeltaClient(get=fake, sleep=lambda x: None), clock=lambda: now)
        out = svc.tick(now)
        t = out["A"]["order"]
        assert t is not None, (out, svc.last_error)
        orders.append((t["signal_t"], t["side"], t["trigger"], t["entry_limit"], t["sl"], t["r_pts"], t["gate_json"]["ema9"]))
    assert orders[0] == orders[1] and orders[0][0] == cs[-1]["t"] and orders[0][1] == "short"
    early = s2.Scalp2Service(_State(cfg()), client=feed.DeltaClient(get=FakeDelta({"1m": m1}, ticker={"close": "1"}), sleep=lambda x: None),
                             clock=lambda: close + 1)
    with get_db() as conn:
        conn.execute("DELETE FROM crypto_scalp_trades")
    assert early.tick(close + 1)["A"]["order"] is None                        # 1 s after the close: inside the grace


class _State:
    def __init__(self, config):
        self.config = config


# --- 2 · costs ----------------------------------------------------------------------------------------------------------------------

def test_fees_value_times_pct_times_1_18_maker_and_taker():
    p = P()
    assert cost.fee(60000.0, True, p) == pytest.approx((12.0, 12.0 * 0.18))       # 0.02 %
    assert cost.fee(60000.0, False, p) == pytest.approx((30.0, 30.0 * 0.18))      # 0.05 %
    assert sum(cost.fee(60000.0, True, p)) == pytest.approx(60000 * 0.0002 * 1.18)
    t = {"side": "long", "contract_value": 0.001, "qty": 1000, "r_pts": 400.0, "entry_fill": 60000.0,
         "state_json": {"cfg": p, "entry_level": 60000.0, "entry_maker": True, "funding_usd": 0.0,
                        "exits": [{"qty": 1000, "level": 59600.0, "fill": 59600.0 * (1 - 0.0001), "maker": False}]}}
    a = s2.accounting(t)
    assert a["fees_maker"] == pytest.approx(12.0) and a["fees_taker"] == pytest.approx(59600 * 0.9999 * 0.0005, abs=1e-4)
    assert a["gst"] == pytest.approx((a["fees_maker"] + a["fees_taker"]) * 0.18, abs=1e-3)
    assert a["slippage_cost"] == pytest.approx(5.96, abs=1e-3) and a["r_before"] == -1.0
    assert a["cost_r"] == pytest.approx((a["fees_maker"] + a["fees_taker"] + a["gst"] + a["slippage_cost"]) / 400, abs=1e-4)
    assert a["r_after"] == pytest.approx(-1 - a["cost_r"]) and a["net_inr"] == pytest.approx(a["net_usd"] * 85, abs=0.01)


def test_expected_cost_and_min_r_pct_move_with_fees_and_order_types():
    p = P()
    e = cost.expected_cost_pct(p)
    assert e["total"] == pytest.approx(0.02 + 0.05 + 0.07 * 0.18 + 0.01) and e["min_r_pct"] == pytest.approx(e["total"] / 0.15, abs=1e-5)
    m = cost.expected_cost_pct(P(entry_order="market"))
    assert m["total"] == pytest.approx(0.05 + 0.05 + 0.1 * 0.18 + 0.02) and m["min_r_pct"] > e["min_r_pct"]
    assert cost.expected_cost_pct(P(fee_maker_pct=0.0))["min_r_pct"] < e["min_r_pct"]
    assert cost.expected_cost_pct(P(max_cost_r=0.3))["min_r_pct"] == pytest.approx(e["total"] / 0.3, abs=1e-5)
    hold = 36 * 300
    assert cost.expected_cost_pct(p, "long", DAY + 8 * 3600 - 100, hold, 0.01)["funding"] == 0.01     # spans 08:00 UTC, longs pay
    assert cost.expected_cost_pct(p, "short", DAY + 8 * 3600 - 100, hold, 0.01)["funding"] == 0.0
    assert cost.expected_cost_pct(p, "long", DAY + 3600, hold, 0.01)["funding"] == 0.0                # no funding time inside


def test_a_1r_below_min_r_pct_is_skipped_with_its_cost():
    b, p, cs, r = decide(scale=1.0)                                            # v1's 1m-sized moves: 1R ≈ 0.1 %
    assert r["order"] is None and [x["reason"] for x in r["skips"]] == ["min_r_pct"]
    sk = r["skips"][0]
    assert sk["r_pct"] < sk["min_r_pct"] and sk["min_r_pct"] == pytest.approx(cost.expected_cost_pct(p)["min_r_pct"], abs=1e-4)
    assert sk["cost_r"] == pytest.approx(cost.expected_cost_pct(p)["total"] / sk["r_pct"], abs=1e-3) and sk["side"] == "short"
    b2, _, _, r2 = decide(scale=1.0, max_cost_r=5.0)                          # a looser cost cap: the same 1R now passes
    assert r2["order"] is not None


def test_funding_charged_across_a_funding_time_longs_pay_positive():
    b, p, cs, r = decide(mirror=True)
    t = r["order"]
    assert t["side"] == "long"
    store = b.store
    b.funding_rate = lambda at: 0.01
    t0 = cs[-1]["t"] + 300 + 5
    assert t0 < DAY + 8 * 3600 < t0 + 36 * 300
    b.on_tick(t0, t["entry_limit"] - 1)                                        # fills (long: ltp ≤ limit)
    assert store.open_trade()["state"] == "open"
    b.on_tick(DAY + 8 * 3600 + 5, t["entry_limit"])
    st = store.open_trade()["state_json"]
    assert st["funding_usd"] == pytest.approx(t["entry_limit"] * t["qty"] * 0.001 * 0.0001)


# --- 3 · sizing, limits, margin -----------------------------------------------------------------------------------------------------

def test_sizing_tick_rounding_leverage_cap_and_risk_mode():
    assert cost.away(100.3, "long", 0.5, "stop") == 100.0 and cost.away(100.3, "short", 0.5, "stop") == 100.5
    assert cost.away(100.3, "long", 0.5, "target") == 100.5 and cost.away(100.3, "short", 0.5, "target") == 100.0
    p = P()
    assert s2.size(60000.0, 400.0, p, 0.001) == {"qty": 1000, "capped": False}
    assert s2.size(90000.0, 400.0, p, 0.001)["qty"] == int(3 * 2000000 / 85 / 90)        # capped at 3 × equity
    assert s2.size(60000.0, 400.0, P(sizing_mode="risk", risk_per_trade_inr=34000), 0.001)["qty"] == 1000   # ₹34,000 / 85 / 400 = 1 BTC
    ok, liq = s2.margin_ok(60000.0, 59600.0, 400.0, "long", 1000, 0.001, p)
    assert ok and liq == pytest.approx(60000 - (20000 - 300))
    assert not s2.margin_ok(60000.0, 59600.0, 400.0, "long", 1000, 0.001, P(max_leverage=100.0))[0]


def test_margin_skip_and_daily_limits():
    b, p, cs, r = decide(max_leverage=40.0)
    assert r["order"] is None and r["skips"][0]["reason"] == "margin"
    b, p, cs, r = decide(max_trades_per_day=1)
    assert r["order"] is not None
    t = r["order"]
    t.update({"state": "closed", "entry_at": t["order_at"], "exit_at": t["order_at"] + 10, "r_after": -3.2})
    agg = [dict(x, t=x["t"] + 600) for x in cdl.aggregate(to_1m(cs, "5m"), "5m")]       # 2 candles on: past the exit candle
    r2 = b.on_candle(cs[-1]["t"] + 300 * 5, agg, {**p, "max_trades_per_day": 5, "cooldown_bars": 0})
    assert r2["order"] is None and r2["skips"][0]["reason"] == "daily_limit" and "daily loss" in r2["why"]
    r3 = b.on_candle(cs[-1]["t"] + 300 * 5, agg, {**p, "cooldown_bars": 0, "daily_loss_limit_r": 9.0})
    assert r3["skips"][0]["reason"] == "daily_limit" and "1 trades today" in r3["why"]


def test_cooldown_bars_after_an_exit():
    b, p, cs, r = decide()
    t = r["order"]
    close = cs[-1]["t"] + 300
    t.update({"state": "closed", "entry_at": close + 10, "exit_at": close + 100, "r_after": 0.5})
    agg = cdl.aggregate(to_1m(cs, "5m"), "5m")
    nxt = agg[-1]["t"] + 300                                                    # the candle the exit happened in
    same = [dict(x, t=x["t"] + 300) for x in agg]
    assert b.on_candle(nxt + 302, same, p)["why"] == "cooldown (2 bars)"
    assert b.cooldown_bars_left(p, close + 120) == 3                           # the exit candle + 2 cooldown bars still blocked
    assert b.cooldown_bars_left(p, close + 700) == 1
    blocked = [dict(x, t=x["t"] + 3 * 300) for x in agg]                        # the 2nd cooldown bar: still blocked
    assert b.on_candle(nxt + 3 * 300 + 2, blocked, p)["why"] == "cooldown (2 bars)"
    later = [dict(x, t=x["t"] + 4 * 300) for x in agg]                          # 2 whole bars after the exit candle: allowed
    assert b.on_candle(nxt + 4 * 300 + 2, later, p)["order"] is not None


# --- 5 · the limit entry · 6 breakeven · 7 partial + runner -------------------------------------------------------------------------

def test_limit_entry_rests_never_chases_then_expires():
    b, p, cs, r = decide()
    t = r["order"]
    close = cs[-1]["t"] + 300
    assert t["entry_limit"] == cost.round_tick(cs[-1]["c"], 0.5) and t["state"] == "order"
    assert t["sl"] > t["entry_limit"] and t["r_pts"] == pytest.approx(t["sl"] - t["entry_limit"])
    b.on_tick(close + 5, t["entry_limit"] - 50)                                 # below a short's limit: rests
    assert b.store.open_trade()["state"] == "order"
    b.on_tick(close + 2 * 300, t["entry_limit"] + 50)                           # valid 2 bars: expired
    assert t["state"] == "cancelled" and b.store.open_trade() is None


def test_breakeven_stop_sits_at_entry_minus_offset_for_a_short():
    b, p, cs, r = decide()
    t = r["order"]
    close = cs[-1]["t"] + 300
    b.on_tick(close + 5, t["entry_limit"] + 1)                                  # filled at the limit (maker)
    assert t["state"] == "open" and t["entry_fill"] == t["entry_limit"]
    e, R = t["entry_fill"], t["r_pts"]
    b.on_tick(close + 10, e - 1.19 * R)
    assert t.get("be_at") is None
    b.on_tick(close + 11, e - 1.2 * R)
    off = e * cost.be_offset_pct(p) / 100
    assert t["be_at"] == close + 11 and t["sl"] == cost.away(e - off, "short", 0.5, "stop") and t["sl"] < e
    assert cost.be_offset_pct(p) == pytest.approx(cost.expected_cost_pct(p)["round_trip"])
    b.on_tick(close + 20, t["sl"] + 2)                                          # back up through it: breakeven
    assert t["state"] == "closed" and t["exit_reason"] == "breakeven" and t["r_before"] > 0
    x = t["state_json"]["exits"][-1]
    assert x["fill"] == pytest.approx((t["sl"] + 2) * 1.0001) and not x["maker"]        # the worse of level and trade + slippage


def test_partial_at_1_5r_then_runner_trail_from_the_best_close():
    b, p, cs, r = decide()
    t = r["order"]
    close = cs[-1]["t"] + 300
    b.on_tick(close + 5, t["entry_limit"])
    e, R = t["entry_fill"], t["r_pts"]
    b.on_tick(close + 30, t["partial_target"] - 1)
    assert t["state"] == "partial" and t["qty_partial"] == 500 and t["state_json"]["qty_open"] == 500
    assert t["state_json"]["exits"][0]["maker"] and t["partial_fill"] == t["partial_target"]
    atr = b.ind["atr14"]
    agg = cdl.aggregate(to_1m(cs, "5m"), "5m")
    k = {"t": close, "o": e - 1.4 * R, "h": e - 1.3 * R, "l": e - 2.6 * R, "c": e - 2.5 * R, "v": 10.0, "n": 5, "gap": False}
    b.on_candle(close + 300 + 2, agg + [k], p)
    assert t["runner_best_close"] == e - 2.5 * R
    trail = cost.away(e - 2.5 * R + 2 * b.ind["atr14"], "short", 0.5, "stop")
    assert t["sl"] == trail and t["state_json"]["sl_kind"] == "trail" and atr
    b.on_tick(close + 400, trail + 1)
    assert t["state"] == "closed" and t["exit_reason"] == "runner_trail"
    assert t["r_before"] == pytest.approx(0.5 * (e - t["partial_target"]) / R + 0.5 * (e - trail) / R, abs=1e-3)
    ex = rp.runner_extra([t])
    assert ex["runners"] == 1 and ex["r"] == pytest.approx(t["r_before"] - 1.5, abs=1e-3)


def test_max_hold_exits_at_market():
    b, p, cs, r = decide()
    t = r["order"]
    close = cs[-1]["t"] + 300
    b.on_tick(close + 5, t["entry_limit"])
    b.on_tick(close + 5 + 36 * 300, t["entry_limit"] - 10)
    assert t["exit_reason"] == "max_hold" and t["bars_held"] == 36 and t["fees_taker"] > 0


# --- 8 · data gaps · 9 gate diagnostics ---------------------------------------------------------------------------------------------

def test_a_candle_with_a_missing_minute_never_signals():
    cs = tf_series("5m")
    m1 = to_1m(cs, "5m")
    del m1[-2]
    agg = cdl.aggregate(m1, "5m")
    r = book().on_candle(cs[-1]["t"] + 302, agg, P())
    assert r["order"] is None and r["skips"][0]["reason"] == "data_gap" and r["skips"][0]["gate_json"] == {"n_1m": 4, "need": 5}


def test_gate_diagnostics_name_the_first_failing_gate():
    cs = tf_series("5m")
    ind = sc.indicators(cs)
    ind["rsi7"] = 60.0
    g = s2.gate_rejects(ind)
    assert any(x["side"] == "short" and x["gate"] == "rsi" and "short needs 25–55" in x["text"] for x in g)
    cs2 = [dict(x) for x in cs]
    lo5 = sc.indicators(cs)["lo5"]
    cs2[-1] = {**cs2[-1], "o": lo5 + 50, "h": lo5 + 51, "l": lo5 + 40, "c": lo5 + 50}   # no trigger A (not red), no B (above LO5)
    b = book()
    r = b.on_candle(cs[-1]["t"] + 302, cdl.aggregate(to_1m(cs2, "5m"), "5m"), P())
    assert r["order"] is None and {x["reason"] for x in r["skips"]} <= {"gate:trigger", "gate:vwap", "gate:rsi", "gate:trend"}
    assert r["skips"] and r["skips"][0]["reason"].startswith("gate:")


# --- 10 · validation and the hash ---------------------------------------------------------------------------------------------------

def test_validation_rejects_with_the_reason_and_config_hash():
    for bad, why in (({"timeframe": "7m"}, "timeframe"), ({"target_r": 1.2}, "target_r"), ({"partial_pct": 0}, "partial_pct"),
                     ({"partial_pct": 101}, "partial_pct"), ({"max_cost_r": 0}, "max_cost_r"), ({"qty": 0}, "qty"),
                     ({"sizing_mode": "risk", "risk_per_trade_inr": 0}, "risk_per_trade_inr")):
        assert why in cfgm.validate(P(**bad))
    assert cfgm.validate(P()) is None and cfgm.validate(cfgm.merged(cfgm.COMPAT)) is None
    assert cfgm.validate({**P(), "nope": 1}) == "unknown setting: nope"
    h = cfgm.config_hash(P())
    assert len(h) == 6 and h == cfgm.config_hash(P()) and h != cfgm.config_hash(P(qty=999))
    with pytest.raises(KeyError):
        cfgm.save_overrides("A", {"nope": 1})
    with pytest.raises(ValueError, match="timeframe"):
        cfgm.save_overrides("A", {"timeframe": "7m"})
    s = cfgm.save_overrides("B", {"timeframe": "1h"})
    assert s["max_hold_bars"] == 12 and cfgm.effective("B")["timeframe"] == "1h"
    assert cfgm.save_overrides("B", {}, reset=True)["timeframe"] == "15m"


def test_accounts_ship_off_with_their_timeframes():
    assert not cfgm.enabled("A") and not cfgm.enabled("B")
    assert cfgm.effective("A")["timeframe"] == "5m" and cfgm.effective("B")["timeframe"] == "15m"
    with get_db() as conn:
        assert [r[0] for r in conn.execute("SELECT id FROM crypto_scalp_accounts ORDER BY id")] == ["A", "B"]


# --- 12 · the mirror and v1 compatibility ---------------------------------------------------------------------------------------------

def _walk(mirror: bool) -> dict:
    b, p, cs, r = decide(mirror=mirror, breakeven_offset_pct=0.0)              # an offset in % of price would differ by price level
    t = r["order"]
    s = -1 if not mirror else 1
    close = cs[-1]["t"] + 300
    e = t["entry_limit"]
    R = t["r_pts"]
    for i, k in enumerate((0.0, 0.5, 1.3, 1.6, 0.9, -0.2)):
        b.on_tick(close + 5 + i * 30, e + s * k * R)
    return t


def test_a_short_is_the_mirror_of_the_long_on_mirrored_prices():
    sh, lo = _walk(False), _walk(True)
    assert (sh["side"], lo["side"]) == ("short", "long") and sh["trigger"] == lo["trigger"] == "A"
    assert sh["entry_limit"] + lo["entry_limit"] == pytest.approx(2 * 61000.0)
    assert sh["r_pts"] == pytest.approx(lo["r_pts"]) and sh["sl_initial"] + lo["sl_initial"] == pytest.approx(2 * 61000.0)
    assert sh["partial_target"] + lo["partial_target"] == pytest.approx(2 * 61000.0)
    for k in ("state", "exit_reason", "qty", "qty_partial", "r_before"):
        assert sh[k] == pytest.approx(lo[k]) if isinstance(sh[k], float) else sh[k] == lo[k]
    assert sh["exit_reason"] == "breakeven" and sh["r_after"] == pytest.approx(lo["r_after"], abs=0.05)


def _rand_1m(n=2500, seed=7, t0=DAY) -> list[dict]:
    rnd = random.Random(seed)
    c, out, drift = 60000.0, [], 0
    for i in range(n):
        if i % 120 == 0:
            drift = rnd.choice([-3, 3, 0])
        o = c
        c = o + drift + rnd.choice([-8, -5, -3, 0, 3, 5, 8])
        out.append({"t": t0 + i * 60, "o": o, "h": max(o, c) + rnd.choice([0, 2, 4]), "l": min(o, c) - rnd.choice([0, 2, 4]), "c": c,
                    "v": 10.0 + rnd.randint(0, 5)})
    return out


def _v1_driver(m1: list[dict]) -> list[dict]:
    """Today's engine, straight from scalper.py: decide on each closed 1m candle, enter at the next trade, phase steps
    on every trade of the same tick path."""
    p = dict(sc.DEFAULTS)
    closed, sig, pend, ind, out = [], None, None, None, []
    for b in m1:
        for at, px in rp.tick_path(b):
            if pend:
                side, pi = pend
                rk = sc.risk(px, pi, side, p)
                qa, qb = sc.lots(2)
                sig = {"id": 1, "side": side, "entry_level": px, "entry_seen": px, "entry_at": at, "qty_total": 2, "qty_a": qa, "qty_b": qb,
                       "dist": rk["dist"], "sl": rk["sl"], "target": rk["target"], "phase": "phase1", "runner_best": px, "events_json": []}
                pend = None
                continue
            if sig:
                sc.step(sig, px, ind, at, p)
                if sig["phase"] == "closed":
                    out.append(sig)
                    sig = None
        closed.append(b)
        ind = sc.indicators(closed[-sc.WINDOW:])
        if sig is None and pend is None and ind:
            e = sc.entry(ind)
            if e:
                pend = (e["side"], ind)
    return out


def test_compatibility_settings_reproduce_todays_engine():
    m1 = _rand_1m()
    old = _v1_driver(m1)
    st = rp.replay(m1, rp.compat_settings(), {"contract_value": 0.001, "tick_size": 0.01})
    new = [t for t in st.rows if t["state"] == "closed"]
    assert len(old) > 50 and len(new) == len(old)
    for a, b in zip(old, new):
        assert (b["side"], b["entry_fill"], b["r_pts"]) == (a["side"], a["entry_level"], a["dist"])
        assert b["entry_at"] == a["entry_at"] and b["exit_at"] == a["closed_at"]
        assert b["r_before"] == pytest.approx(a["r"], abs=1e-3)                 # v1's R = points ÷ (lots × 1R)
        assert b["r_before"] * b["r_pts"] * 2 == pytest.approx(a["pts_total"], abs=0.01)
        assert b["exit_reason"] == s2.V1_REASON[a["b_reason"] if a["qty_b"] else a["a_reason"]]
        assert b["fees_taker"] + b["fees_maker"] == pytest.approx(a["fees"] * 0.001, rel=0.01)   # v1's fees (points) at entry ×2


# --- routes · view · CSV · Telegram ----------------------------------------------------------------------------------------------------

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


def seed_world() -> float:
    """Account A (5m): a closed short (partial + runner trail), a skip, then a live short past its partial; B: a min 1R skip."""
    cs = tf_series("5m")
    feed.upsert("BTCUSD", "1m", to_1m(cs, "5m"))
    cfgm.set_enabled("A", True)
    b = s2.Book("A", s2.DbStore("A"), product=PROD, funding_rate=lambda at: None)
    close = cs[-1]["t"] + 300
    agg = cdl.aggregate(to_1m(cs, "5m"), "5m")
    t = b.on_candle(close + 2, agg, cfgm.effective("A"))["order"]
    e, R = t["entry_limit"], t["r_pts"]
    b.on_tick(close + 5, e)
    b.on_tick(close + 60, t["partial_target"] - 1)
    b.on_tick(close + 120, e - 0.2 * R)
    b.on_tick(close + 200, s2.load_trade(t["id"])["sl"] + 1)                    # the BE stop (+1.2R seen) closes the runner
    s2.DbStore("A").skip({"account": "A", "t": close + 300, "timeframe": "5m", "config_hash": t["config_hash"], "side": "long", "trigger": "A",
                          "reason": "gate:rsi", "gate_json": {"why": "RSI7 52 (long needs 45–75)"}})
    later = [dict(x, t=x["t"] + 4 * 300) for x in agg]
    t2 = b.on_candle(later[-1]["t"] + 302, later, cfgm.effective("A"))["order"]
    c2 = later[-1]["t"] + 300
    b.on_tick(c2 + 5, t2["entry_limit"])
    b.on_tick(c2 + 60, t2["partial_target"] - 1)
    b.on_tick(c2 + 90, t2["partial_target"] + 10)
    s2.DbStore("B").skip({"account": "B", "t": close, "timeframe": "15m", "config_hash": "abc123", "side": "short", "trigger": "B",
                          "reason": "min_r_pct", "r_pct": 0.31, "min_r_pct": 0.6173, "cost_r": 0.2987})
    sc.store_ticks("BTCUSD", [(int(c2 + 90), t2["partial_target"] + 10)])
    return c2 + 100


def test_routes_payload_report_compare_candles_settings_flat_export(api, monkeypatch):
    from backend.api import routes
    telegram(monkeypatch)
    now = seed_world()
    monkeypatch.setattr(sv, "_now", lambda: now)
    body = api.get("/api/crypto/scalp2").json()
    assert set(body) >= {"accounts", "usd_inr", "contract_value", "tick_size"} and body["usd_inr"] == 85.0
    a, b = body["accounts"]
    assert set(a) >= {"id", "name", "enabled", "timeframe", "effective", "config_hash", "equity_inr", "today", "live", "trades", "skips", "health"}
    assert (a["id"], a["name"], a["enabled"], a["timeframe"], b["id"], b["enabled"], b["timeframe"]) == ("A", "5m account", True, "5m", "B", False, "15m")
    assert set(a["today"]) >= {"trades", "max_trades", "loss_r", "loss_limit_r", "cooldown_bars_left"} and a["today"]["max_trades"] == 6
    assert set(a["health"]) >= {"candles_age_s", "ticker_age_s", "clock_offset_s", "state"}
    live = a["live"]
    assert live["state"] == "partial" and live["trigger_word"] == "A · EMA9 rejection" and live["phase_word"] == "runner"
    assert live["r_now"] is not None and live["costs_so_far_usd"] > 0 and live["tone"] == "open"
    done = [t for t in a["trades"] if t["state"] == "closed"][0]
    assert done["exit_reason_word"] == "breakeven" and done["r_after_fmt"].endswith("R") and done["net_inr_fmt"].startswith(("+₹", "−₹"))
    assert a["skips"][0]["text"] == "gate RSI7 52 (long needs 45–75)" and b["skips"][0]["text"].startswith("1R 0.31 % < min 0.62 %")
    assert a["equity_inr"] == pytest.approx(2000000 + done["net_inr"], abs=0.01)
    rep = api.get("/api/crypto/scalp2/report?account=A&period=all").json()
    assert rep["results"]["trades"] == 1 and rep["exits_by_reason"] == {"breakeven": 1} and rep["timeframe"] == "5m"
    assert set(rep["split"]) == {"side", "trigger"} and rep["split"]["side"]["short"]["trades"] == 1
    assert rep["skips"]["by_reason"] == {"gate:rsi": 1} and rep["runner_extra"]["runners"] == 1 and rep["open_not_counted"]
    assert api.get("/api/crypto/scalp2/report?account=C").status_code == 422
    assert api.get("/api/crypto/scalp2/report?period=2y").status_code == 422
    cmp_ = api.get("/api/crypto/scalp2/compare?period=all").json()
    assert [r["key"] for r in cmp_["rows"]] == ["A", "B", "old"] and cmp_["rows"][0]["trades"] == 1
    ch = api.get(f"/api/crypto/scalp2/candles?account=A&n=60&id={live['id']}").json()
    assert ch["tf"] == "5m" and ch["candles"] and ch["ema9"] and ch["vwap"] and ch["vwap_anchor"] == "day"
    assert all((x["time"] - ch["offset"]) % 300 == 0 for x in ch["candles"])
    assert {"order", "entry", "sl", "partial", "exit"} <= {m["kind"] for m in ch["marks"]}
    assert api.put("/api/crypto/scalp2/settings", json={"account": "A", "values": {"nope": 1}}).status_code == 422
    assert api.put("/api/crypto/scalp2/settings", json={"account": "A", "values": {"target_r": 1.0}}).status_code == 422
    assert api.put("/api/crypto/scalp2/settings", json={"account": "A", "values": {"timeframe": "1h"}}).status_code == 422   # a trade is open
    r = api.put("/api/crypto/scalp2/settings", json={"account": "B", "values": {"timeframe": "1h", "qty": 500}})
    assert r.status_code == 200 and r.json()["accounts"][1]["effective"]["max_hold_bars"] == 12 and r.json()["accounts"][1]["effective"]["qty"] == 500
    r = api.put("/api/crypto/scalp2/settings", json={"account": "B", "reset": True})
    assert r.json()["accounts"][1]["timeframe"] == "15m" and r.json()["accounts"][1]["overrides"] == {}
    r = api.put("/api/crypto/scalp2/account", json={"account": "B", "enabled": True})
    assert r.json()["accounts"][1]["enabled"] is True
    f = api.post("/api/crypto/scalp2/flat", json={"account": "A"}).json()
    assert f["ok"] and f["scalp2"]["accounts"][0]["live"] is None
    assert s2.load_trade(live["id"])["exit_reason"] == "owner"
    assert api.post("/api/crypto/scalp2/flat", json={"account": "A"}).json()["ok"] is False
    x = api.get("/api/crypto/scalp2/export.csv?account=A&days=3650")
    assert x.status_code == 200 and x.headers["content-type"].startswith("text/csv")
    head = x.text.splitlines()[0].split(",")
    assert {"fees_maker", "fees_taker", "gst", "slippage_cost", "funding", "cost_r", "r_after", "config_hash", "exit_reason"} <= set(head)
    assert len(x.text.strip().splitlines()) == 3
    assert "crypto_scalp2" in routes._stream_topics()


def test_print_scalp2_payload_for_the_frontend(api, monkeypatch):
    """Prints the seeded GET /api/crypto/scalp2 (pytest -s): the frontend's tests/fixtures/scalp2_payload.json shape."""
    telegram(monkeypatch)
    now = seed_world()
    monkeypatch.setattr(sv, "_now", lambda: now)
    body = api.get("/api/crypto/scalp2").json()
    print(json.dumps(body, indent=1, ensure_ascii=False))
    assert body["accounts"][0]["live"]


def test_telegram_per_account_prefix_and_levels(monkeypatch):
    tg = telegram(monkeypatch)
    c = cfg()
    cfgm.set_enabled("A", True)
    note = lambda key, lines, level="always": s2.send(c, "A", key, lines, level)    # noqa: E731
    b = s2.Book("A", s2.DbStore("A"), product=PROD, funding_rate=lambda at: None, notify=note)
    cs = tf_series("5m")
    close = cs[-1]["t"] + 300
    t = b.on_candle(close + 2, cdl.aggregate(to_1m(cs, "5m"), "5m"), cfgm.effective("A"))["order"]
    b.on_tick(close + 5, t["entry_limit"])
    b.on_tick(close + 9, t["sl"] + 1)
    msgs = [h for _, h in tg.sent]
    assert msgs[0].startswith(f"₿ 5m · #{t['id']} · order SHORT limit") and any("filled SHORT" in m for m in msgs)
    assert msgs[-1].startswith(f"₿ 5m · #{t['id']} SHORT · A · EMA9 rejection") and "after" in msgs[-1]
    n = len(tg.sent)
    cfgm.save_overrides("A", {"alerts": "off"})
    assert s2.send(c, "A", "k1", ["x"], "always") is False and len(tg.sent) == n
    cfgm.save_overrides("A", {"alerts": "day"})
    assert s2.send(c, "A", "k2", ["x"], "all") is False and s2.send(c, "A", "k3", ["day"], "day") is True


def test_service_logs_rules_and_steps_both_accounts(monkeypatch, caplog):
    telegram(monkeypatch)
    cs = tf_series("15m")
    m1 = to_1m(cs, "15m")
    close = cs[-1]["t"] + 900
    cfgm.set_enabled("B", True)
    fake = FakeDelta({"1m": m1}, ticker={"close": str(cs[-1]["c"]), "timestamp": str(int((close + 3 + 1.5) * 1e6)), "funding_rate": "0.01"})
    svc = s2.Scalp2Service(_State(cfg()), client=feed.DeltaClient(get=fake, sleep=lambda x: None), clock=lambda: close + 3)
    out = svc.tick(close + 3)
    assert out["A"]["order"] is None and out["B"]["order"] is not None and out["B"]["order"]["timeframe"] == "15m"
    assert len(fake.ticker_calls) == 1 and svc.clock_offset == pytest.approx(1.5)
    assert cost.funding_rate("BTCUSD", close + 10) == 0.01                    # the ticker's funding rate stored in crypto_ticks
    assert any("EMA9 rejection" in x for x in s2.rules_text())
