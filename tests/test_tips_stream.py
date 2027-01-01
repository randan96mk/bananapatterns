"""📡 The Kite WebSocket quote stream for Tips: off = no ticker and the poll as before; the socket follows the token, the
6 AM expiry and the session; the subscriptions (tokens, modes, the index for armed_watch, the stream_max cap); a tick
writes the poll's rows; a fill and a stop happen once when the stream and the poll overlap; the 250 ms throttle and the
one-row-per-second cap; the poll skips a stream-fresh hint and takes it back after 5 s; the reconnect backoff; the
status ages; the lease of a second process. A FakeTicker stands in for KiteTicker (nothing reaches Kite)."""

import json
import time
from types import SimpleNamespace

import pytest

from backend.config import check_tips
from backend.database.models import get_db, set_setting
from backend.tips import book as bk
from backend.tips import kite_orders as ko
from backend.tips import stream as qs
from backend.tips import track as tr
from tests.tips_world import BN13, KEY12, KEY13, SPOT_BN, at, cfg, seed, world

SPOT_TOK = qs.INDEX_TOKENS[SPOT_BN]


class FakeTicker:
    """Records subscribe / set_mode / unsubscribe / close; ticks and connects are fired by hand."""
    made: list = []

    def __init__(self, api_key, token):
        self.api_key, self.token = api_key, token
        self.subs, self.modes = set(), {}
        self.connected = self.closed = self.retry_stopped = False
        FakeTicker.made.append(self)

    def connect(self, threaded=False):
        self.connected = True

    def subscribe(self, toks):
        self.subs |= set(toks)

    def unsubscribe(self, toks):
        self.subs -= set(toks)
        for t in toks:
            self.modes.pop(t, None)

    def set_mode(self, mode, toks):
        for t in toks:
            self.modes[t] = mode

    def close(self, *a):
        self.closed = True

    def stop_retry(self):
        self.retry_stopped = True

    def stop(self):                                           # it would stop Twisted's reactor for the process
        raise AssertionError("KiteTicker.stop() must never be called")

    def open(self):
        self.on_connect(self, {})

    def fire(self, ticks):
        self.on_ticks(self, ticks)


class Clock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t


def _world(**prices):
    w = world(**prices)
    w.config = SimpleNamespace(api_key="k", access_token="tok")
    return w


def _setup(monkeypatch, on=True, **prices):
    FakeTicker.made = []
    c, w = cfg(), _world(**prices)
    c.tips.quote_stream = on
    state = SimpleNamespace(config=c, client=w, token_valid=lambda: bool(w.has_token), tips_stream=None, tips_stream_ok=True)
    clk = Clock()
    s = qs.Stream(state, FakeTicker, clock=clk, now_fn=lambda: at("09:44"))
    monkeypatch.setattr(qs, "STREAM", s)
    return c, w, state, s, clk


def _opt_token(key: str) -> int:
    ex, _, ts = key.partition(":")
    with get_db() as conn:
        return int(conn.execute("SELECT token FROM tips_instruments WHERE exchange = ? AND tradingsymbol = ?", (ex, ts)).fetchone()[0])


def _connected(s, now) -> FakeTicker:
    s.supervise(now)
    t = FakeTicker.made[-1]
    t.open()
    s.supervise(now)
    return t


def _quotes(hid):
    with get_db() as conn:
        return [tuple(r) for r in conn.execute("SELECT t, ltp, spot FROM tips_quotes WHERE hint_id = ? ORDER BY t", (hid,))]


def _events(hid, text):
    return [e for e in bk.load(hid)["events"] if text in e["text"]]


def test_off_means_no_ticker_and_the_poll_unchanged(monkeypatch):
    monkeypatch.setattr(qs, "STREAM", None)
    FakeTicker.made = []
    c, w = cfg(), _world(**{KEY12: 280.0, SPOT_BN: 50200.0})
    assert c.tips.quote_stream is True and c.tips.stream_max == 200          # on by default (owner, 3 Dec)
    c.tips.quote_stream = False                                            # this test: the switch off
    state = SimpleNamespace(config=c, client=w, token_valid=lambda: True, tips_stream=None, tips_stream_ok=True)
    assert qs.ensure(state, FakeTicker) is None and qs.STREAM is None and not FakeTicker.made
    hid = seed(c, w)["hint_id"]
    assert tr.poll(c, w, at("09:44"))["quoted"] == 1
    assert _quotes(hid) == [("2026-11-17T09:44:00+05:30", 280.0, 50200.0)]
    assert len([k for k in w.calls if k[0] == "quote"]) == 1
    s = tr.summary(c, at("09:45"))
    assert "quote_stream" not in s and "quotes" not in s["hints"][0]          # off: the API keys as before
    assert "tips_stream" not in [r["key"] for r in tr.health_rows(c)]
    c.tips.quote_stream = True                                  # on, but this process does not run the Tips threads
    state.tips_stream_ok = False
    assert qs.ensure(state, FakeTicker) is None and not FakeTicker.made


def test_settings_check_stream_max():
    c = cfg()
    c.tips.stream_max = 0
    with pytest.raises(ValueError):
        check_tips(c.tips)
    c.tips.stream_max = 3000
    check_tips(c.tips)


def test_starts_with_a_token_and_closes_on_clear_new_token_6am_and_the_close(monkeypatch):
    c, w, state, s, clk = _setup(monkeypatch)
    seed(c, w)
    assert s.supervise(at("08:30"))["reason"] == "market closed" and not FakeTicker.made
    t = _connected(s, at("09:44"))
    assert t.connected and (t.api_key, t.token) == ("k", "tok") and s.status()["state"] == "stream"
    w.has_token = False                                         # Kite logout
    assert s.supervise(at("09:45"))["state"] == "poll" and t.closed and t.retry_stopped
    w.has_token = True
    t2 = _connected(s, at("09:46"))
    assert t2 is not t and not t2.closed
    w.config.access_token = "tok2"                              # a new token: close and reopen
    s.supervise(at("09:47"))
    assert t2.closed and FakeTicker.made[-1].token == "tok2"
    t3 = FakeTicker.made[-1]
    state.token_valid = lambda: False                           # the 6 AM token death
    assert s.supervise(at("09:48"))["reason"] == "Kite login expired" and t3.closed
    state.token_valid = lambda: True
    t4 = _connected(s, at("09:49"))
    s.supervise(at("15:31"))                                    # the session is over
    assert t4.closed and s.status()["reason"] == "market closed"
    s.stop()
    assert s.fresh(1) == float("inf")


def test_subscribes_option_and_index_with_modes(monkeypatch):
    c, w, state, s, clk = _setup(monkeypatch)
    hid = seed(c, w)["hint_id"]
    opt = _opt_token(KEY12)
    t = _connected(s, at("09:44"))
    assert t.subs == {opt, SPOT_TOK} and t.modes == {opt: "ltp", SPOT_TOK: "ltp"}
    c.tips.kite_mode = "dry"                                    # armed_watch on Kite: the tick store wants depth (FULL)
    h = bk.load(hid)
    h["kite"] = {"state": "armed_watch", "dry": True}
    ko.save_kite(h)
    s.supervise(at("09:44"))
    assert t.modes == {opt: "full", SPOT_TOK: "ltp"} and s.routes[hid]["tick"]
    h["kite"] = {"state": "none"}                               # the record closed and nothing on Kite: unsubscribed
    ko.save_kite(h)
    h = bk.load(hid)
    h["run"]["state"] = "closed"
    h["status"] = "closed"
    bk.save(h)
    s.supervise(at("09:45"))
    assert t.subs == set() and s.routes == {}


def test_a_tick_writes_the_polls_rows_and_the_tick_store(monkeypatch):
    c, w, state, s, clk = _setup(monkeypatch)
    hid = seed(c, w)["hint_id"]
    c.tips.kite_mode = "dry"
    h = bk.load(hid)
    h["kite"] = {"state": "armed", "dry": True}
    ko.save_kite(h)
    opt = _opt_token(KEY12)
    t = _connected(s, at("09:44"))
    t.fire([{"instrument_token": opt, "last_price": 280.0, "depth": {"buy": [{"price": 279.5}], "sell": [{"price": 280.5}]}},
            {"instrument_token": SPOT_TOK, "last_price": 50200.0}])
    assert s.drain(at("09:44")) == 1
    assert _quotes(hid) == [("2026-11-17T09:44:00+05:30", 280.0, 50200.0)]       # the poll's row, the same shape
    with get_db() as conn:
        tk = [tuple(r) for r in conn.execute("SELECT at, ltp, spot, bid, ask, dry FROM tips_ticks WHERE hint_id = ?", (hid,))]
        qat = conn.execute("SELECT value FROM app_settings WHERE key = 'tips.quotes_at'").fetchone()[0]
    assert tk == [("2026-11-17T09:44:00+05:30", 280.0, 50200.0, 279.5, 280.5, 1)]
    assert qat == "2026-11-17T09:44:00+05:30"
    h = bk.load(hid)
    assert h["tracked"] is True and h["run"]["seen"] is True and not [k for k in w.calls if k[0] == "quote"]


def test_fill_and_stop_once_when_stream_and_poll_overlap(monkeypatch):
    c, w, state, s, clk = _setup(monkeypatch, **{KEY12: 262.0, SPOT_BN: 50200.0})
    hid = seed(c, w)["hint_id"]
    opt = _opt_token(KEY12)
    t = _connected(s, at("09:44"))
    t.fire([{"instrument_token": opt, "last_price": 262.0}, {"instrument_token": SPOT_TOK, "last_price": 50200.0}])
    s.drain(at("09:44", sec=1))
    assert len(_events(hid, "entry reached")) == 1 and bk.load(hid)["run"]["state"] == "active"
    r = tr.poll(c, w, at("09:44", sec=2))                       # stream-fresh: skipped, no quote call
    assert r["quoted"] == 0 and not [k for k in w.calls if k[0] == "quote"]
    clk.t += 6                                                  # the poll takes it back: the same price, no second fill
    tr.poll(c, w, at("09:44", sec=8))
    assert len(_events(hid, "entry reached")) == 1 and len([k for k in w.calls if k[0] == "quote"]) == 1
    t.fire([{"instrument_token": opt, "last_price": 185.0}])    # under the SL 190: the stop, once
    s.drain(at("09:44", sec=9))
    assert len(_events(hid, "record: stop")) == 1 and bk.load(hid)["run"]["state"] == "closed"
    w.prices[KEY12] = 180.0
    clk.t += 6
    tr.poll(c, w, at("09:44", sec=15))
    t.fire([{"instrument_token": opt, "last_price": 179.0}])
    clk.t += 1
    s.drain(at("09:44", sec=16))
    assert len(_events(hid, "record: stop")) == 1 and len(_events(hid, "entry reached")) == 1


def test_throttle_250ms_and_one_row_per_second(monkeypatch):
    c, w, state, s, clk = _setup(monkeypatch)
    hid = seed(c, w)["hint_id"]
    opt = _opt_token(KEY12)
    t = _connected(s, at("09:44"))
    t.fire([{"instrument_token": opt, "last_price": 280.0}, {"instrument_token": SPOT_TOK, "last_price": 50200.0}])
    assert s.drain(at("09:44")) == 1
    clk.t += 0.1
    t.fire([{"instrument_token": opt, "last_price": 281.0}])
    assert s.drain(at("09:44")) == 0 and hid in s._pending         # inside 250 ms: held for the next drain
    clk.t += 0.2
    assert s.drain(at("09:44")) == 1                                # the pending hint, no new tick needed
    assert _quotes(hid) == [("2026-11-17T09:44:00+05:30", 280.0, 50200.0)]   # the same second: one row
    assert bk.load(hid)["run"]["last_ltp"] == 281.0                 # ... but the plan saw the newer price
    clk.t += 0.3
    t.fire([{"instrument_token": opt, "last_price": 282.0}])
    s.drain(at("09:44", sec=1))
    assert [r[1] for r in _quotes(hid)] == [280.0, 282.0]


def test_poll_skips_a_fresh_hint_and_resumes_after_5s(monkeypatch):
    c, w, state, s, clk = _setup(monkeypatch, **{KEY12: 280.0, SPOT_BN: 50200.0})
    hid = seed(c, w)["hint_id"]
    opt = _opt_token(KEY12)
    t = _connected(s, at("09:44"))
    t.fire([{"instrument_token": opt, "last_price": 280.0}])
    s.drain(at("09:44"))
    clk.t += 4.9
    assert tr.poll(c, w, at("09:44", sec=5))["quoted"] == 0
    clk.t += 0.2                                                  # 5.1 s of silence
    assert tr.poll(c, w, at("09:44", sec=10))["quoted"] == 1
    assert [k[1] for k in w.calls if k[0] == "quote"] == [tuple(sorted({KEY12, SPOT_BN}))]
    assert len(_quotes(hid)) == 2


def test_reconnect_backoff_and_noreconnect_falls_back_to_poll(monkeypatch):
    c, w, state, s, clk = _setup(monkeypatch)
    seed(c, w)
    t = _connected(s, at("09:44"))
    t.on_noreconnect(t)
    assert s.status()["state"] == "poll"
    st = s.supervise(at("09:44"))
    assert t.closed and st["reconnects"] == 1 and s.backoff == 5 and "retry in 5 s" in st["reason"]
    s.supervise(at("09:44"))
    assert len(FakeTicker.made) == 1                             # still backing off
    clk.t += 5
    t2 = _connected(s, at("09:44"))
    assert len(FakeTicker.made) == 2 and s.backoff == 0          # a connect resets the backoff
    t2.on_noreconnect(t2)
    s.supervise(at("09:44"))
    clk.t += 5
    t2.on_noreconnect(t2)
    s._failed("again")
    assert s.backoff == 10
    for _ in range(10):
        s._failed("again")
    assert s.backoff == qs.BACKOFF_MAX_S

    def boom(k, tok):
        raise OSError("refused")
    s.ticker_factory = boom
    s.backoff, s.next_try = 0, 0
    s._close("test")
    st = s.supervise(at("09:44"))
    assert st["state"] == "poll" and "connect failed" in st["reason"] and s.backoff == 5


def test_stream_max_overflow_stays_on_the_poll(monkeypatch):
    c, w, state, s, clk = _setup(monkeypatch, **{KEY12: 280.0, KEY13: 46.0, SPOT_BN: 50200.0})
    c.tips.stream_max = 2
    a = seed(c, w)["hint_id"]
    b = seed(c, w, BN13, "09:46", 2)["hint_id"]
    t = _connected(s, at("09:46"))
    assert set(s.routes) == {a} and s.over_cap == 1 and len(t.subs) == 2
    assert "1 over the cap of 2" in s.status()["text"]
    t.fire([{"instrument_token": _opt_token(KEY12), "last_price": 280.0}, {"instrument_token": SPOT_TOK, "last_price": 50200.0}])
    s.drain(at("09:46"))
    tr.poll(c, w, at("09:46", sec=1))
    assert [k[1] for k in w.calls if k[0] == "quote"] == [tuple(sorted({KEY13, SPOT_BN}))]
    assert s.fresh(b) == float("inf") and len(_quotes(b)) == 1


def test_status_ages_card_and_health(monkeypatch):
    c, w, state, s, clk = _setup(monkeypatch)
    hid = seed(c, w)["hint_id"]
    assert s.status()["last_tick_age"] is None
    t = _connected(s, at("09:44"))
    t.fire([{"instrument_token": _opt_token(KEY12), "last_price": 280.0}])
    s.drain(at("09:44"))
    clk.t += 0.3
    st = s.status()
    assert (st["state"], st["last_tick_age"], st["subscribed"], st["hints"], st["reconnects"]) == ("stream", 0.3, 2, 1, 0)
    assert s.hint_view(hid) == {"via": "stream", "age_s": 0.3, "text": "quotes: stream · 0.3 s"}
    summ = tr.summary(c, at("09:44"))
    assert summ["quote_stream"]["state"] == "stream" and summ["hints"][0]["quotes"]["via"] == "stream"
    row = next(r for r in tr.health_rows(c) if r["key"] == "tips_stream")
    assert row["ok"] and not row["warn"] and "stream · 2 instruments" in row["state"]
    clk.t += 6
    assert s.hint_view(hid)["via"] == "poll" and s.status()["last_tick_age"] == 6.3


def test_a_second_process_holding_the_lease_keeps_the_poll(monkeypatch):
    c, w, state, s, clk = _setup(monkeypatch)
    seed(c, w)
    with get_db() as conn:
        set_setting(conn, qs.LEASE_KEY, json.dumps({"pid": -1, "host": "elsewhere", "at": time.time()}))
    st = s.supervise(at("09:44"))
    assert st["reason"] == "another app process holds the stream" and not FakeTicker.made
    with get_db() as conn:                                        # a stale lease (the other process died): ours
        set_setting(conn, qs.LEASE_KEY, json.dumps({"pid": -1, "host": "elsewhere", "at": time.time() - 120}))
    _connected(s, at("09:44"))
    assert FakeTicker.made and s.status()["state"] == "stream"


def test_the_stream_never_takes_the_order_lock(monkeypatch):
    c, w, state, s, clk = _setup(monkeypatch)
    hid = seed(c, w)["hint_id"]
    t = _connected(s, at("09:44"))
    held = []

    def probe(*a, **kw):
        held.append(ko._LOCK._is_owned())
        return orig(*a, **kw)
    orig = tr.step_hint
    monkeypatch.setattr(tr, "step_hint", probe)
    t.fire([{"instrument_token": _opt_token(KEY12), "last_price": 262.0}])
    s.drain(at("09:44"))
    assert held == [False] and hid in s.evaluated


def test_the_range_breakout_trade_rides_the_stream_even_with_tips_streaming_off(monkeypatch):
    """🧩 An open NIFTY range breakout trade: the socket carries NIFTY (Tips hints stay on their poll) and each tick goes
    to rangebrk.on_ticks; with no open trade and the switch off, no stream."""
    from backend.options import rangebrk as rb
    keys, got = ["NSE:NIFTY 50"], []
    monkeypatch.setattr(rb, "stream_keys", lambda: list(keys))
    monkeypatch.setattr(rb, "on_ticks", lambda state, prices, mono, now=None: got.append(prices))
    monkeypatch.setattr(qs, "STREAM", None)
    FakeTicker.made = []
    c, w = cfg(), _world(**{KEY12: 280.0, SPOT_BN: 50200.0})
    c.tips.quote_stream = False
    seed(c, w)
    state = SimpleNamespace(config=c, client=w, token_valid=lambda: True, tips_stream=None, tips_stream_ok=True)
    assert qs.ensure(state, FakeTicker) is not None
    s = qs.STREAM
    s.clock, s.now_fn = Clock(), (lambda: at("09:44"))
    t = _connected(s, at("09:44"))
    assert t.subs == {256265} and s.routes == {}                         # NIFTY only; the Tips hint keeps its poll
    t.fire([{"instrument_token": 256265, "last_price": 25301.5}])
    s.drain(at("09:44"))
    assert got == [{"NSE:NIFTY 50": 25301.5}]
    keys.clear()                                                         # the trade closed
    assert qs.ensure(state, FakeTicker) is None and qs.STREAM is None
