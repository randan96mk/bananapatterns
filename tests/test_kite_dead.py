"""🔑 A rejected Kite token pauses every Kite call until the next login: one warning on the first rejection, later
calls fail fast with KiteAuthError and no HTTP, a new token resumes, a restart with the same stored token stays
paused; InputException "invalid token" (an instrument code) is not a dead session."""

import logging
from datetime import date

import pytest
from kiteconnect import exceptions as kex

from backend.kite_api import client as kc
from backend.kite_api.client import KiteAuthError, KiteRequestError


@pytest.fixture
def warnings(caplog, monkeypatch):
    monkeypatch.setattr(logging.getLogger("bp.kite"), "propagate", True)
    caplog.set_level(logging.DEBUG, logger="bp.kite")
    yield lambda: [r for r in caplog.records if r.name == "bp.kite" and r.levelno >= logging.WARNING
                   and "session ended" in r.getMessage()]


def _client(fake_kite, make_client, token="tok-A"):
    c = make_client(fake_kite, max_retries=0)
    c.set_access_token(token)
    return c


def test_first_rejection_marks_dead_once_then_fails_fast(fake_kite, make_client, warnings):
    c = _client(fake_kite, make_client)
    fake_kite.fail_queue = [kex.TokenException("Incorrect `api_key` or `access_token`.")]
    with pytest.raises(KiteAuthError):
        c.historical_daily(7, date(2026, 10, 1), date(2026, 10, 2))
    assert c.session_dead and kc.session_dead("tok-A")
    assert len(warnings()) == 1
    n = len(fake_kite.calls)
    for _ in range(3):
        with pytest.raises(KiteAuthError, match="session ended"):
            c.historical_daily(7, date(2026, 10, 1), date(2026, 10, 2))
        with pytest.raises(KiteAuthError):
            c.instruments("NSE")
        with pytest.raises(KiteAuthError):
            c.profile()
    assert len(fake_kite.calls) == n                       # no HTTP while dead
    assert len(warnings()) == 1                            # and no more logs


def test_new_token_clears(fake_kite, make_client):
    c = _client(fake_kite, make_client)
    fake_kite.fail_queue = [kex.TokenException("expired")]
    with pytest.raises(KiteAuthError):
        c.instruments("NSE")
    c.set_access_token("tok-A")                            # the same token again: still dead
    assert c.session_dead
    data = c.generate_session("req1")                      # the login flow is never blocked
    assert data["access_token"] == "tok-req1" and not c.session_dead
    assert c.instruments("NSE") == []                      # Kite calls resume


def test_restart_keeps_dead_only_for_the_same_token(fake_kite, make_client):
    c = _client(fake_kite, make_client)
    fake_kite.fail_queue = [kex.TokenException("expired")]
    with pytest.raises(KiteAuthError):
        c.instruments("NSE")
    kc.clear_session_dead(persist=False)                   # a restart: the in-memory flag is gone
    assert kc.restore_session_dead("tok-A") is True and kc.session_dead("tok-A")
    kc.clear_session_dead(persist=False)
    assert kc.restore_session_dead("tok-B") is False and not kc.session_dead("tok-B")
    assert kc.restore_session_dead("tok-A") is False       # the stored flag was cleared by the new token


def test_input_exception_invalid_token_is_not_a_dead_session(fake_kite, make_client, warnings):
    c = _client(fake_kite, make_client)
    fake_kite.fail_queue = [kex.InputException("invalid token")]
    with pytest.raises(KiteRequestError):
        c.historical_daily(7, date(2026, 10, 1), date(2026, 10, 2))
    assert not c.session_dead and not warnings()
    assert c.historical_daily(7, date(2026, 10, 1), date(2026, 10, 2)) == []


def test_index_ticker_stays_quiet_while_dead(caplog, monkeypatch):
    from datetime import datetime

    from backend.config import IST
    from backend.ingest import indices as ix

    class Dead:
        def quote(self, keys):
            raise KiteAuthError("quote(5): Kite session ended (token rejected). Log in again.")

    monkeypatch.setattr(logging.getLogger("bp.indices"), "propagate", True)
    caplog.set_level(logging.DEBUG)
    s = ix.IndexTicker(Dead(), clock=lambda: datetime(2026, 10, 23, 11, 0, tzinfo=IST)).snapshot(live=True)
    assert "session ended" in s["error"]
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING and "Index ticker" in r.getMessage()]
