"""₿ Delta errors on the PE buyer + Strangle seller: an HTML error page reads "HTTP 503 · Service Temporarily
Unavailable" (never raw HTML), the error keeps {text, at, cleared_at} and clears on the next good market read, the page
line (red while failing, grey when recovered today, hidden when older), one Telegram line after 2 minutes + one "Delta
back", and a locked database (the weekly archive) retried quietly in the loops."""

import logging
import sqlite3

import pytest

from backend.crypto import delta_health as dh
from backend.crypto import feed
from backend.crypto import pebuy as pb
from backend.crypto import strangle as st

HTML = ("<!DOCTYPE html><html><head><title>503 Service Temporarily Unavailable</title></head>"
        "<body><center><h1>503 Service Temporarily Unavailable</h1></center></body></html>")
T = 1765886280.0                         # Tue 16 Dec 2025 5:28 PM IST


def test_http_error_text_is_status_and_title():
    assert dh.http_error_text(503, HTML) == "HTTP 503 · Service Temporarily Unavailable"
    assert dh.http_error_text(502, "<html><body>bad</body></html>") == "HTTP 502"
    assert dh.http_error_text(400, '{"error": "bad_schema"}') == 'HTTP 400: {"error": "bad_schema"}'
    assert dh.clean_error(f"FeedError: HTTP 503: {HTML[:90]}") == "FeedError: HTTP 503 · 503 Service Temporarily Unavailable"


def test_feed_error_never_carries_html(monkeypatch):
    class R:
        status_code, text = 503, HTML
    import httpx
    monkeypatch.setattr(httpx, "get", lambda *a, **k: R())
    with pytest.raises(feed.FeedError) as e:
        feed.DeltaClient()._http("https://x", {})
    assert str(e.value) == "HTTP 503 · Service Temporarily Unavailable" and "<" not in str(e.value)


class Flaky:
    def __init__(self):
        self.down = True

    def __call__(self, url, params):
        if self.down:
            raise feed.FeedError(dh.http_error_text(503, HTML))
        return {"result": {"mark_price": "91000", "close": "91000"}}


@pytest.mark.parametrize("mod,cls", [(pb, "PeBuy"), (st, "Strangle")])
def test_error_lifecycle_and_telegram(mod, cls):
    sent, clock = [], [T]
    w = Flaky()
    e = getattr(mod, cls)(None, client=feed.DeltaClient(get=w, sleep=lambda s: None), clock=lambda: clock[0],
                          notify=lambda key, text: sent.append(text) or True)
    mod._save("switches", {**mod.SWITCHES, "telegram": True})
    e.option("P-BTC-1")
    assert e.last_error == "option ticker: FeedError: HTTP 503 · Service Temporarily Unavailable"
    line = mod.state(e, now=T + 30)["health"]
    assert line["last_error"]["at"] == T and line["last_error"]["cleared_at"] is None
    assert line["line"] == {"tone": "red", "text": "Delta not answering since 5:28 PM · retrying every 5 s",
                            "detail": e.last_error}
    clock[0] = T + 60
    e.option("P-BTC-1")
    e.error_watch()
    assert sent == []                                            # under 2 minutes: no Telegram
    clock[0] = T + 125
    e.error_watch()
    e.error_watch()
    assert sent == [f"₿ {e.ERR_NAME}: Delta not answering since 5:28 PM · retrying"]
    w.down = False
    clock[0] = T + 150
    e.option("P-BTC-1")                                          # a good read clears it
    assert e.last_error is None
    h = mod.state(e, now=T + 200)["health"]
    assert h["last_error"]["cleared_at"] == T + 150
    assert h["line"]["tone"] == "grey" and h["line"]["text"] == "last hiccup 5:28 PM · recovered 5:30 PM"
    assert sent[-1] == f"₿ {e.ERR_NAME}: Delta back · 5:30 PM" and len(sent) == 2
    assert mod.state(e, now=T + 86400)["health"]["line"] is None  # cleared before today: hidden


def test_short_hiccup_sends_nothing():
    sent, clock = [], [T]
    w = Flaky()
    e = pb.PeBuy(None, client=feed.DeltaClient(get=w, sleep=lambda s: None), clock=lambda: clock[0],
                 notify=lambda key, text: sent.append(text) or True)
    pb._save("switches", {**pb.SWITCHES, "telegram": True})
    e.option("X")
    w.down = False
    clock[0] = T + 30
    e.option("X")
    e.error_watch()
    assert sent == [] and e.error_info()["cleared_at"] == T + 30


@pytest.mark.parametrize("mod,cls,on", [(pb, "PeBuy", "enabled"), (st, "Strangle", "enabled")])
def test_locked_database_is_retried_quietly(mod, cls, on, caplog, monkeypatch):
    monkeypatch.setattr(mod.logger, "propagate", True)
    caplog.set_level(logging.DEBUG)
    e = getattr(mod, cls)(None, client=feed.DeltaClient(get=Flaky(), sleep=lambda s: None))
    mod._save("switches", {**mod.SWITCHES, on: True})

    def step():
        e._stop.set()
        e._wake.set()
        raise sqlite3.OperationalError("database is locked")
    e.step = step
    e._loop()
    assert e.last_error is None and e.error_info() is None
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]


def test_crypto_tick_locked_database_is_quiet(caplog, monkeypatch):
    monkeypatch.setattr(feed.logger, "propagate", True)
    caplog.set_level(logging.DEBUG)

    class Cfg:
        class crypto:
            enabled = True
            tf = "5m"
            forming = False

    class State:
        config = Cfg
    svc = feed.CryptoService(State(), client=feed.DeltaClient(get=Flaky(), sleep=lambda s: None))

    def tick():
        svc._stop.set()
        svc._wake.set()
        raise sqlite3.OperationalError("database is locked")
    svc.tick = tick
    svc._loop()
    assert svc.errors == 0 and svc.last_error is None
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]
