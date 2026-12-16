"""🏠 Home · "₿ Delta · REAL · running" (backend/crypto/real_open.py, GET /api/crypto/real_open): only REAL open positions of
the four Delta strategies; paper and closed never; the sums; the stop tag (on Delta / app watching); empty → count 0."""

import json

import pytest

from backend.crypto import dailysell as dsl
from backend.crypto import goldbrk as gb
from backend.crypto import pebuy as pb
from backend.crypto import real_open as ro
from backend.crypto import strangle as st
from backend.database.models import get_db

NOW = 1_797_000_000.0          # any fixed moment
TE = NOW + 3 * 3600 + 15 * 60  # the time exit 3h 15m later


def _ins(table: str, row: dict) -> int:
    row = {k: (json.dumps(v) if isinstance(v, (dict, list)) else v) for k, v in row.items()}
    with get_db() as conn:
        return conn.execute(f"INSERT INTO {table} ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", tuple(row.values())).lastrowid


def leg(table: str, mode: str = "real", state: str = "open", sl_mode: str = "bracket_entry", **kw) -> int:
    """A short option leg (strangle / daily seller): sold $68, mark $22.10, 1000 × 0.001 BTC, entry fees $1.00."""
    row = {"mode": mode, "side": "call", "symbol": "C-BTC-93500-171226", "product_id": 1, "strike": 93500, "expiry_at": TE + 300,
           "size": 1000, "contract_value": 0.001, "entry_at": NOW - 3600, "entry_px": 68.0, "stop_px": 204.0, "target_px": 10.2,
           "time_exit_at": TE, "fees_usd": 1.0, "usd_inr": 85.0, "state": state, "rules_json": {"target_pct": 15.0, "stop_mult": 3.0},
           "events_json": [], "last_mark": 22.1, "sl_mode": sl_mode if mode == "real" else None, "delta_sl": 204.0 if mode == "real" else None,
           "delta_tp": 10.2 if mode == "real" else None}
    row.update({"night": "2026-12-16"} if table == "crypto_strangle_trades" else {"day": "2026-12-16"})
    row.update(kw)
    return _ins(table, row)


def pe(mode: str = "real", state: str = "open", sl_mode: str = "app_watch", **kw) -> int:
    row = {"day": "2026-12-16", "mode": mode, "symbol": "P-BTC-89000-171226", "product_id": 2, "strike": 89000, "expiry_at": TE + 300,
           "size": 100, "contract_value": 0.001, "entry_at": NOW - 600, "entry_px": 900.0, "target_px": 1035.0, "stop_px": 720.0,
           "max_loss_usd": 30.0, "max_loss_px": 600.0, "time_exit_at": TE, "fees_usd": 0.5, "usd_inr": 84.0, "state": state,
           "rules_json": {"target_pct": 15.0, "stop_pct": 20.0}, "events_json": [], "last_mark": 950.0,
           "sl_mode": sl_mode if mode == "real" else None}
    row.update(kw)
    return _ins("crypto_pe_trades", row)


def gold(mode: str = "real", a_closed: bool = True) -> int:
    pid = _ins("crypto_gold_positions", {
        "day": "2026-12-16", "mode": mode, "side": "long", "symbol": gb.SYMBOL, "product_id": 3, "contract_value": 0.001, "size": 1000,
        "size_a": 500, "size_b": 500, "entry_at": NOW - 7200, "fill_px": 3995.6, "r": 8.0, "stop_px": 4027.0, "stop_kind": "trail",
        "target_px": 4019.6, "best_px": 4040.0, "time_exit_at": TE, "state": "open", "stop_log": [], "events_json": [],
        "rules_json": {"trail_atr": 1.5}, "usd_inr": 85.0, "sl_mode": "standalone" if mode == "real" else None,
        "delta_sl": 4027.0 if mode == "real" else None, "last_mark": 4033.0})
    _ins("crypto_gold_trades", {"position_id": pid, "day": "2026-12-16", "mode": mode, "unit": "A", "side": "long", "symbol": gb.SYMBOL,
                                "size": 500, "contract_value": 0.001, "entry_at": NOW - 7200, "entry_px": 3995.6, "r": 8.0,
                                "fees_usd": 0.1, "usd_inr": 85.0, "state": "closed" if a_closed else "open",
                                "exit_at": NOW - 3600, "exit_px": 4019.6, "exit_reason": "target", "pnl_usd": 12.0, "pnl_inr": 1020.0})
    _ins("crypto_gold_trades", {"position_id": pid, "day": "2026-12-16", "mode": mode, "unit": "B", "side": "long", "symbol": gb.SYMBOL,
                                "size": 500, "contract_value": 0.001, "entry_at": NOW - 7200, "entry_px": 3995.6, "r": 8.0,
                                "fees_usd": 0.1, "usd_inr": 85.0, "state": "open"})
    return pid


def test_empty_is_count_zero():
    d = ro.real_open(NOW)
    assert d == {"count": 0, "strategies": 0, "pnl_usd": 0, "pnl_inr": 0, "priced": 0, "rows": []}


def test_paper_and_closed_never_included():
    leg("crypto_strangle_trades", mode="paper")
    leg("crypto_strangle_trades", state="closed")
    leg("crypto_daily_trades", mode="paper")
    pe(mode="paper")
    pe(state="closed")
    gold(mode="paper")
    assert ro.real_open(NOW)["count"] == 0
    keep = leg("crypto_strangle_trades")
    d = ro.real_open(NOW)
    assert d["count"] == 1 and [r["id"] for r in d["rows"]] == [keep] and d["rows"][0]["key"] == "strangle"


def test_rows_counts_sums_and_stop_tags():
    s1 = leg("crypto_strangle_trades")                                               # +45.9 − 1.00 fees = +44.9
    s2 = leg("crypto_strangle_trades", side="put", symbol="P-BTC-89000-171226", strike=89000, entry_px=64.0, last_mark=71.3,
             stop_px=192.0, delta_sl=192.0, target_px=9.6, delta_tp=9.6)              # −7.3 − 1.00 = −8.3
    d1 = leg("crypto_daily_trades", sl_mode="app_watch", side="put", symbol="P-BTC-44000-161226", strike=44000, entry_px=95.0,
             last_mark=121.0, stop_px=190.0, delta_sl=None, delta_tp=None, target_px=1.0, rules_json={"target_usd": 1.0, "stop_mult": 2.0},
             size=200)                                                               # (95 − 121) × 0.2 = −5.2 − 1.00 = −6.2
    gid = gold()
    pid = pe()                                                                       # (950 − 900) × 0.1 = +5.0 − 0.5 = +4.5
    d = ro.real_open(NOW)
    assert d["count"] == 5 and d["strategies"] == 4 and d["priced"] == 5
    by = {(r["key"], r["id"]): r for r in d["rows"]}
    assert [r["key"] for r in d["rows"]] == ["pebuy", "strangle", "strangle", "goldbrk", "dailysell"]

    a = by[("strangle", s1)]
    assert a["pnl_usd"] == pytest.approx(44.9) and a["pnl_inr"] == pytest.approx(round(44.9 * 85.0))
    assert a["on_delta"] is True and a["stop_text"] == "SL on Delta $204"
    assert a["instrument"] == "CALL 93,500 · sold $68.00 · now $22.10" and a["target_text"] == "target $10.20 · 15 %"
    assert a["href"] == "#/strategies/crypto/strangle" and a["label"] == "Strangle seller"
    assert a["time_exit_label"].endswith(("AM", "PM")) and a["time_left"] == "3h 15m"
    assert by[("strangle", s2)]["pnl_usd"] == pytest.approx(-8.3)

    dd = by[("dailysell", d1)]
    assert dd["on_delta"] is False and dd["stop_text"] == "App watching $190" and dd["pnl_usd"] == pytest.approx(-6.2)
    assert dd["target_text"] == "target $1.00" and dd["href"] == "#/strategies/crypto/dailysell"

    p = by[("pebuy", pid)]
    assert p["on_delta"] is False and p["stop_text"] == "App watching $720"          # the closer of stop 720 and max loss 600
    assert p["pnl_usd"] == pytest.approx(4.5) and p["pnl_inr"] == pytest.approx(round(4.5 * 84.0))

    g = by[("goldbrk", gid)]
    gv = gb.position_view(gb.positions("id = ?", (gid,))[0], NOW)
    assert g["on_delta"] is True and g["stop_text"] == "SL on Delta 4,027.00" and g["pnl_usd"] == gv["pnl_usd"]
    assert g["instrument"] == "LONG XAUT · B 500 · 3,995.60 → 4,033.00" and g["target_text"] == "trailing · A closed +$12.0"

    assert d["pnl_usd"] == pytest.approx(round(sum(r["pnl_usd"] for r in d["rows"]), 2))
    assert d["pnl_inr"] == pytest.approx(sum(r["pnl_inr"] for r in d["rows"]))


def test_no_stop_on_delta_when_app_watch_and_no_mark_is_unpriced():
    leg("crypto_strangle_trades", sl_mode="app_watch", last_mark=None)
    d = ro.real_open(NOW)
    r = d["rows"][0]
    assert r["on_delta"] is False and r["stop_text"].startswith("App watching") and r["pnl_usd"] is None
    assert d["count"] == 1 and d["priced"] == 0 and d["pnl_usd"] == 0


def test_the_modules_own_views_are_used(monkeypatch):
    leg("crypto_daily_trades")
    seen = []
    real = dsl.leg_view
    monkeypatch.setattr(dsl, "leg_view", lambda t, now: seen.append(t["id"]) or real(t, now))
    ro.real_open(NOW)
    assert seen and st.open_legs() == [] and pb.open_trades() == []


@pytest.fixture
def api(monkeypatch, fake_kite, make_client):
    monkeypatch.setenv("BP_NO_SCHEDULER", "1")
    monkeypatch.setenv("BP_NO_CRYPTO", "1")
    monkeypatch.delenv("KITE_ACCESS_TOKEN", raising=False)
    monkeypatch.delenv("DELTA_API_KEY", raising=False)
    monkeypatch.delenv("DELTA_API_SECRET", raising=False)
    monkeypatch.setenv("KITE_API_KEY", "key123")
    monkeypatch.setenv("KITE_API_SECRET", "sec")
    from fastapi.testclient import TestClient

    from backend import main
    client = make_client(fake_kite, history_years=1)
    client.config.access_token = ""
    monkeypatch.setattr(main, "KiteClient", lambda kc, ic: client)
    with TestClient(main.app) as tc:
        yield tc


def test_route_and_stream(api):
    assert api.get("/api/crypto/real_open").json()["count"] == 0
    leg("crypto_strangle_trades")
    leg("crypto_strangle_trades", mode="paper")
    d = api.get("/api/crypto/real_open").json()
    assert d["count"] == 1 and d["strategies"] == 1 and d["rows"][0]["on_delta"] is True
    assert "event: crypto_real_open" in api.get("/api/stream?topics=crypto_real_open&once=1").text
