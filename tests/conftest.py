"""Shared fixtures: isolated SQLite DB per test and a fake Kite SDK."""

import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.config import IST  # noqa: E402


def _offline(*a, **kw):
    raise RuntimeError("no network in tests")


def _no_ai(*a, **kw):
    from backend.ai.client import AIError
    raise AIError("service unreachable (tests)")


@pytest.fixture(autouse=True)
def tmp_db(tmp_path, monkeypatch):
    db = tmp_path / "test.db"
    monkeypatch.setenv("BP_DB_PATH", str(db))
    monkeypatch.setattr("backend.ingest.events.refresh_from_nse", _offline)     # tests never call NSE
    monkeypatch.setattr("backend.ingest.filings.refresh_from_nse", _offline)
    monkeypatch.setattr("backend.ingest.holders.refresh_from_nse", _offline)
    monkeypatch.setattr("backend.ai.client._http", _no_ai)                       # 🤖 no AI service in tests (test_ai_* fake it)
    monkeypatch.setattr("backend.alerts.dispatch._now", lambda: datetime(2026, 11, 17, 12, 0, tzinfo=IST))   # 🤖 outside the quiet hours
    monkeypatch.setattr("backend.tips.vision.MEDIA_DIR", tmp_path / "tips_media")   # 📷 screenshots never touch data/
    monkeypatch.setattr("backend.market.reads.queue_hint", lambda *a, **kw: False)
    monkeypatch.setenv("BP_DEPLOY_STATE", str(tmp_path / "auto_update.json"))     # 🚀 the auto-deploy state file never read from data/   # 📈 no background market reads (test_market_read turns them on)
    from backend.database.models import init_db
    from backend.market import reads as _rd
    _rd.invalidate()                                                             # ⏱ the scorecard / index-facts cache never crosses a test
    from backend.kite_api import client as _kc
    _kc.clear_session_dead(persist=False)                                        # 🔑 a dead Kite session never crosses a test
    init_db()
    return db


def make_series(start: date, end: date, base: float = 100.0, step: float = 1.0):
    """Weekday bars with close = base + step*i (dates as tz-aware datetimes, like the SDK)."""
    rows, d, i = [], start, 0
    while d <= end:
        if d.weekday() < 5:
            c = base + step * i
            rows.append({"date": datetime(d.year, d.month, d.day, tzinfo=IST),
                         "open": c, "high": c + 1, "low": c - 1, "close": c, "volume": 1000 + i})
            i += 1
        d += timedelta(days=1)
    return rows


class FakeKite:
    """Mimics the subset of kiteconnect.KiteConnect we use."""

    def __init__(self, series=None, instruments=None):
        self.series = series or {}          # token -> list of SDK-style rows
        self._instruments = instruments or []
        self.calls = []
        self.fail_queue = []                # exceptions raised by the next calls, in order
        self.access_token = None

    def set_access_token(self, t):
        self.access_token = t

    def _maybe_fail(self):
        if self.fail_queue:
            raise self.fail_queue.pop(0)

    def historical_data(self, token, from_s, to_s, interval, continuous=False, oi=False):
        self.calls.append(("historical_data", token, from_s, to_s, interval))
        self._maybe_fail()
        lo, hi = from_s[:10], to_s[:10]
        return [r for r in self.series.get(token, []) if lo <= r["date"].date().isoformat() <= hi]

    def instruments(self, exchange=None):
        self.calls.append(("instruments", exchange))
        self._maybe_fail()
        return self._instruments

    def profile(self):
        self._maybe_fail()
        return {"user_id": "AB1234"}

    def generate_session(self, request_token, api_secret):
        self._maybe_fail()
        return {"access_token": "tok-" + request_token, "user_id": "AB1234"}


@pytest.fixture
def fake_kite():
    return FakeKite()


@pytest.fixture
def make_client():
    from backend.config import IngestConfig, KiteConfig
    from backend.kite_api.client import KiteClient

    def _make(kite, **ingest_overrides):
        cfg = IngestConfig(**{"backoff_base_sec": 0.0, **ingest_overrides})
        return KiteClient(KiteConfig(api_key="key123", api_secret="sec"), cfg, kite=kite, sleep=lambda s: None)
    return _make


@pytest.fixture(autouse=True)
def _fresh_delta_guard():
    """The Delta backup / verify timers live in the module: each test starts with none."""
    from backend.crypto import pebuy_delta as dx
    dx._beyond.clear()
    dx._verified.clear()
    yield
