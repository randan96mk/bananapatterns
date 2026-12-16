from datetime import date, datetime

import pytest
from kiteconnect import exceptions as kex

from backend.config import IST, IngestConfig
from backend.database.models import get_candles, get_db, get_runs
from backend.ingest import candles as cd
from backend.ingest import universe as uni
from tests.conftest import make_series
from tests.test_universe import CSV, INSTRUMENTS, Resp

END = date(2026, 10, 23)


def test_eod_cutoff():
    cfg = IngestConfig()
    assert cd.last_complete_session_date(cfg, datetime(2026, 10, 23, 11, 0, tzinfo=IST)) == date(2026, 10, 22)
    assert cd.last_complete_session_date(cfg, datetime(2026, 10, 23, 16, 0, tzinfo=IST)) == date(2026, 10, 23)


def test_full_then_incremental(fake_kite, make_client):
    fake_kite.series[7] = make_series(date(2018, 1, 1), date(2026, 10, 20))
    client = make_client(fake_kite)
    r1 = cd.sync_symbol(client, client.ingest, 7, "X", date(2026, 10, 20))
    assert r1["outcome"] == "full" and r1["bars"] > 2000
    n_hist = len([c for c in fake_kite.calls if c[0] == "historical_data"])
    assert n_hist == 2  # 8 years = 2 chunks

    fake_kite.series[7] = make_series(date(2018, 1, 1), END)  # same history + 3 new bars
    r2 = cd.sync_symbol(client, client.ingest, 7, "X", END)
    assert r2["outcome"] == "incremental" and r2["added"] == 3
    with get_db() as conn:
        assert get_candles(conn, 7, limit=1)[0]["date"] == "2026-10-23"
        st = dict(conn.execute("SELECT * FROM ingest_status WHERE instrument_token = 7").fetchone())
    assert st["bars"] == r2["bars"] and st["last_error"] is None

    r3 = cd.sync_symbol(client, client.ingest, 7, "X", END)
    assert r3["outcome"] == "uptodate"


def test_split_triggers_full_refetch(fake_kite, make_client):
    fake_kite.series[7] = make_series(date(2024, 1, 1), date(2026, 10, 20), base=1000)
    client = make_client(fake_kite, history_years=3)
    cd.sync_symbol(client, client.ingest, 7, "X", date(2026, 10, 20))
    # 1:2 split => Kite now returns all history halved
    fake_kite.series[7] = make_series(date(2024, 1, 1), END, base=500, step=0.5)
    r = cd.sync_symbol(client, client.ingest, 7, "X", END)
    assert r["outcome"] == "refetched"
    with get_db() as conn:
        first = get_candles(conn, 7)[0]
    assert first["close"] == pytest.approx(500.0)


def test_empty_refetch_keeps_history(fake_kite, make_client):
    fake_kite.series[7] = make_series(date(2025, 1, 1), date(2026, 10, 20))
    client = make_client(fake_kite, history_years=2)
    cd.sync_symbol(client, client.ingest, 7, "X", date(2026, 10, 20))
    fake_kite.series[7] = []
    with pytest.raises(RuntimeError):
        cd.sync_symbol(client, client.ingest, 7, "X", END, force_full=True)
    with get_db() as conn:
        assert len(get_candles(conn, 7)) > 300


def _setup_universe(fake_kite, make_client, **kw):
    fake_kite._instruments = INSTRUMENTS
    client = make_client(fake_kite, history_years=1, **kw)
    uni.refresh_universe(client, client.ingest, http_get=lambda u: Resp(CSV))
    for tok in (3329, 408065, 3, 268041):
        fake_kite.series[tok] = make_series(date(2025, 10, 1), END)
    return client


def test_run_sync_records_per_symbol_failure_and_continues(fake_kite, make_client):
    client = _setup_universe(fake_kite, make_client, max_retries=0)
    original = fake_kite.historical_data

    def flaky(token, *a, **k):
        if token == 3329:
            raise kex.InputException("invalid instrument")
        return original(token, *a, **k)
    fake_kite.historical_data = flaky
    state = cd.JobState()
    snap = cd.run_sync(client, client.ingest, state, now=datetime(2026, 10, 23, 18, 0, tzinfo=IST))
    assert snap["status"] == "partial" and snap["total"] == 4 and snap["failed"] == 1
    assert snap["errors"][0]["symbol"] == "ABB"
    with get_db() as conn:
        assert "invalid instrument" in conn.execute("SELECT last_error FROM ingest_status WHERE instrument_token = 3329").fetchone()[0]
        assert get_runs(conn)[0]["status"] == "partial"


def test_run_sync_aborts_on_token_expiry(fake_kite, make_client):
    client = _setup_universe(fake_kite, make_client)
    fake_kite.fail_queue = [kex.TokenException("expired")]
    snap = cd.run_sync(client, client.ingest, cd.JobState(), now=datetime(2026, 10, 23, 18, 0, tzinfo=IST))
    assert snap["status"] == "aborted" and "Log in again" in snap["message"]
    assert snap["done"] == 0


def test_revised_latest_close_refreshes_the_overlap_without_a_full_refetch(fake_kite, make_client):
    """Kite serves a provisional close the same evening and the exchange's final one the next day: only the newest
    bar differs, which is not a split; the overlap upsert takes the revised bar, no full refetch (that once took 15
    minutes across every stock)."""
    fake_kite.series[7] = make_series(date(2024, 1, 1), date(2026, 10, 20), base=1000)
    client = make_client(fake_kite, history_years=3)
    cd.sync_symbol(client, client.ingest, 7, "X", date(2026, 10, 20))
    fake_kite.series[7] = make_series(date(2024, 1, 1), END, base=1000)
    last = [c for c in fake_kite.series[7] if c["date"].date() == date(2026, 10, 20)][0]
    last["close"] = round(last["close"] * 1.02, 2)                                           # +2%: over the 0.5% tolerance, newest bar only
    r = cd.sync_symbol(client, client.ingest, 7, "X", END)
    assert r["outcome"] != "refetched"
    with get_db() as conn:
        rows = {c["date"]: c for c in get_candles(conn, 7)}
    assert rows["2026-10-20"]["close"] == pytest.approx(last["close"])


def test_stale_instrument_code_refreshes_the_list_once_and_retries(fake_kite, make_client):
    """HFCL / HEGRAPHITE: Kite's InputException "invalid token" for a stale code → one instrument-list refresh per run,
    the symbol re-resolved and retried once under its new code (old rows kept); a symbol gone from the list gets one
    clear line instead of the error."""
    client = _setup_universe(fake_kite, make_client, max_retries=0)
    with get_db() as conn:
        from backend.database.models import upsert_candles
        upsert_candles(conn, 3, [{"date": "2025-09-30", "open": 1, "high": 1, "low": 1, "close": 1, "volume": 1}])
    moved = [dict(i) for i in INSTRUMENTS if i["tradingsymbol"] not in ("ABB",)]
    for i in moved:
        if i["tradingsymbol"] == "HFCL-BE":
            i["instrument_token"] = 33                          # HFCL got a new code; ABB left the list
    fake_kite._instruments = moved
    fake_kite.series[33] = make_series(date(2025, 10, 1), END)
    original = fake_kite.historical_data

    def stale(token, *a, **k):
        if token in (3, 3329):
            raise kex.InputException("invalid token")
        return original(token, *a, **k)
    fake_kite.historical_data = stale
    snap = cd.run_sync(client, client.ingest, cd.JobState(), now=datetime(2026, 10, 23, 18, 0, tzinfo=IST))
    assert len([c for c in fake_kite.calls if c[0] == "instruments"]) == 2      # the setup + one refresh this run
    assert snap["failed"] == 1 and snap["errors"][0]["symbol"] == "ABB"
    assert "not in Kite's instrument list any more (renamed or delisted?)" in snap["errors"][0]["error"]
    with get_db() as conn:
        assert len(get_candles(conn, 33)) > 200                                  # synced under the new code
        assert len(get_candles(conn, 3)) == 1                                    # the old rows stay
        st = conn.execute("SELECT last_error FROM ingest_status WHERE instrument_token = 33").fetchone()
    assert st[0] is None


def test_invalid_token_without_a_new_code_is_still_recorded(fake_kite, make_client):
    client = _setup_universe(fake_kite, make_client, max_retries=0)
    original = fake_kite.historical_data

    def stale(token, *a, **k):
        if token == 408065:
            raise kex.InputException("invalid token")
        return original(token, *a, **k)
    fake_kite.historical_data = stale
    snap = cd.run_sync(client, client.ingest, cd.JobState(), now=datetime(2026, 10, 23, 18, 0, tzinfo=IST))
    assert snap["failed"] == 1 and "invalid token" in snap["errors"][0]["error"]
    assert not client.session_dead
