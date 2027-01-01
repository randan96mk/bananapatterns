"""📡 The Kite WebSocket quote stream for Tips (tips.quote_stream, OFF by default: with it off nothing here is created and
the 5 s quote poll in track.py is the whole path, exactly as before).

  supervisor   `tips-stream`, every SUPERVISE_S or when poked (a Kite login / logout, Settings saved). The socket is
               wanted while tips.quote_stream is on, the client holds a token that token_valid() accepts, the session
               of a tracked hint's exchange is open (NSE / BSE / MCX) and no other app process holds the lease. Wanted and not running: one
               KiteTicker(reconnect=True, reconnect_max_delay=60), connect(threaded=True). Not wanted (the 6 AM token
               death, a logout, the setting off, the app stopping): close(). A new token closes and reopens it. When
               Kite gives up reconnecting (on_noreconnect) the state is "poll" and the supervisor retries after a
               backoff of 5 s doubling to 5 min.
  subscriptions  recomputed each pass from the poll's own selectors (track.tracked_hints with a plan whose record or
               paper position still runs, track.kite_tick_hints with facts.wants_ticks) plus each hint's underlying
               (track.spot_key: the index cross of an armed_watch). Keys map to tokens through tips_instruments /
               instruments, else the last REST quote's instrument_token, else the index tokens below. MODE_FULL for
               the tick-store hints (bid / ask from the depth), MODE_LTP for the rest. Capped at tips.stream_max
               instruments (Kite hints first); a hint over the cap simply stays on the poll.
  ticks        on_ticks runs on Twisted's reactor thread: it only keeps the latest (ltp, bid, ask) per token in a dict
               and sets an Event. It never touches SQLite.
  worker       `tips-stream-eval` drains that dict every EVAL_S at most: each touched hint is reloaded and stepped
               (track.step_hint, the poll's own body) under track._STEP_LOCK in ONE immediate transaction per drain;
               at most one tips_quotes / tips_ticks row per hint per second; the 15-minute spot close cached per
               bucket. It never takes kite_orders._LOCK: an either-or paper fill is handed to the poll
               (track.PENDING_OTHER), which closes the other call.
  fallback     fresh(hid): seconds since the stream last evaluated the hint. The poll skips a hint fresher than
               track.STREAM_FRESH_S, so it takes the hint back within one pass when its ticks stop.

Kite allows 3 WebSocket connections per API key (3000 instruments each): this uses one per app process; a second
process (another uvicorn worker, a second copy of the app) sees the lease and stays on the poll.
KiteTicker.stop() is NEVER called: it stops Twisted's reactor, which cannot run twice in a process. Only close() /
stop_retry()."""

import json
import os
import socket
import threading
import time
from datetime import datetime
from typing import Callable, Optional

from backend.config import IST
from backend.database.models import get_db, get_setting, set_setting
from backend.logging_config.logger import setup_logger
from backend.tips import facts as fx

logger = setup_logger("tips")

SUPERVISE_S = 5                       # the supervisor's pass (subscriptions, token, session, lease)
EVAL_S = 0.25                         # a hint is evaluated at most this often
BACKOFF_MIN_S, BACKOFF_MAX_S = 5, 300  # after Kite gives up reconnecting: 5 s doubling to 5 min
RECONNECT_MAX_DELAY_S = 60
LEASE_KEY = "tips.stream.lease"       # {pid, host, at}: one stream per API key across app processes
LEASE_TTL_S = 30
MODE_FULL, MODE_LTP = "full", "ltp"   # KiteTicker.MODE_FULL / MODE_LTP
INDEX_TOKENS = {"NSE:NIFTY 50": 256265, "NSE:NIFTY BANK": 260105, "NSE:NIFTY FIN SERVICE": 257801,
                "NSE:NIFTY MID SELECT": 288009, "BSE:SENSEX": 265, "BSE:BANKEX": 274441}
INF = float("inf")

STREAM: Optional["Stream"] = None     # the one stream of this process (only while tips.quote_stream is on)


def _kite_ticker(api_key: str, access_token: str):
    from kiteconnect import KiteTicker
    return KiteTicker(api_key, access_token, reconnect=True, reconnect_max_delay=RECONNECT_MAX_DELAY_S)


def _reactor_call(fn, *a, **kw) -> None:
    """Run `fn` on Twisted's reactor thread when it runs (the ticker's sends are not thread-safe), else here."""
    from twisted.internet import reactor
    if reactor.running:
        reactor.callFromThread(fn, *a, **kw)
    else:
        fn(*a, **kw)


def _direct_call(fn, *a, **kw) -> None:
    fn(*a, **kw)


def _ident() -> tuple[int, str]:
    return os.getpid(), socket.gethostname()


class Stream:
    """The quote stream: the supervisor and the worker threads, the ticker's callbacks. `ticker_factory(api_key,
    token)` is injectable (tests use a fake ticker; nothing reaches Kite), as are `clock` (monotonic seconds) and
    `now_fn` (an IST datetime)."""

    def __init__(self, state, ticker_factory: Optional[Callable] = None, clock: Callable[[], float] = time.monotonic,
                 now_fn: Optional[Callable[[], datetime]] = None):
        self.state = state
        self.ticker_factory = ticker_factory or _kite_ticker
        self._defer = _reactor_call if ticker_factory is None else _direct_call
        self.clock = clock
        self.now_fn = now_fn or (lambda: datetime.now(IST))
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._tick = threading.Event()
        self._tlock = threading.Lock()        # the latest-tick dict: the reactor thread writes, the worker swaps
        self._mlock = threading.Lock()        # the subscription map: the supervisor writes, the worker / poll read
        self._slock = threading.RLock()       # one supervisor pass / stop at a time
        self._latest: dict = {}               # token -> (ltp, bid, ask, mono): ticks not drained yet
        self.px: dict = {}                    # token -> (ltp, bid, ask, mono): the last known (worker-owned)
        self.ticker = None
        self.token_used: Optional[str] = None
        self.connected = False
        self._dead = False
        self.subscribed: dict = {}            # token -> mode asked of the ticker
        self.routes: dict = {}                # hid -> {opt, spot, tick, plan, key}
        self.rb_tokens: dict = {}             # token -> quote key: the range breakout's NIFTY + option
        self.over_cap = 0
        self.reconnects = 0
        self.backoff = 0.0
        self.next_try = 0.0
        self.last_tick: Optional[float] = None
        self.evaluated: dict = {}             # hid -> mono of the last stream evaluation
        self.rows_at: dict = {}               # hid -> the second of the last row written
        self._s15: dict = {}                  # hid -> (15-minute edge, spot close)
        self._pending: set = set()            # hids touched but throttled: evaluated on the next drain
        self._tokens: dict = {}               # quote key -> token (cleared on close)
        self.reason: Optional[str] = "starting"
        self.wanted = False
        self._threads: list = []

    # --- lifecycle ---------------------------------------------------------------------------------------------------------

    def tips_on(self) -> bool:
        return bool(getattr(self.state.config.tips, "quote_stream", False))

    def rb_keys(self) -> list:
        """🧩 the NIFTY range breakout's open trade (NIFTY + its option), streamed whatever tips.quote_stream says."""
        try:
            from backend.options import rangebrk as rb
            return rb.stream_keys()
        except Exception:
            logger.exception("Range breakout stream keys failed")
            return []

    def enabled(self) -> bool:
        return not self._stop.is_set() and (self.tips_on() or bool(self.rb_keys()))

    def start(self) -> None:
        if any(t.is_alive() for t in self._threads):
            return
        self._stop.clear()
        self._threads = [threading.Thread(target=self._sup_loop, name="tips-stream", daemon=True),
                         threading.Thread(target=self._eval_loop, name="tips-stream-eval", daemon=True)]
        for t in self._threads:
            t.start()

    def stop(self) -> None:
        with self._slock:
            self._stop.set()
            self._close("stopped")
            self._lease_release()
        self._wake.set()
        self._tick.set()

    def poke(self) -> None:
        """A supervisor pass now (a Kite login / logout, Settings saved)."""
        self._wake.set()

    def _sup_loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.supervise()
            except Exception:
                logger.exception("Tips stream supervisor pass failed")
            self._wake.wait(SUPERVISE_S)
            self._wake.clear()

    def _eval_loop(self) -> None:
        while not self._stop.is_set():
            self._tick.wait(1.0)
            self._tick.clear()
            if self._stop.is_set():
                break
            try:
                self.drain()
            except Exception:
                logger.exception("Tips stream drain failed")
            self._stop.wait(EVAL_S)
            if self._pending:
                self._tick.set()

    # --- the supervisor -------------------------------------------------------------------------------------------------------

    def _want(self, now: datetime) -> tuple[bool, Optional[str]]:
        from backend.tips import track as tr
        if not self.enabled():
            return False, "off"
        cl = getattr(self.state, "client", None)
        if cl is None or not getattr(cl, "has_token", False):
            return False, "no Kite login"
        tv = getattr(self.state, "token_valid", None)
        if callable(tv) and not tv():
            return False, "Kite login expired"
        if getattr(cl, "session_dead", False) is True:                 # Kite rejected the token: wait for the next login
            return False, "Kite session ended"
        exchs = ({h.get("exchange") for h in tr.tracked_hints() if h.get("exchange")} if self.tips_on() else set()) or {"NFO"}
        if not any(tr.session_open(x, now) for x in exchs):          # the sessions of the hints it would carry
            return False, "market closed"
        other = self._lease_other()
        if other:
            return False, other
        return True, None

    def supervise(self, now: Optional[datetime] = None) -> dict:
        """One pass: open / close / reopen the socket, the subscriptions, the lease. The status."""
        with self._slock:
            if self._stop.is_set():
                return self.status()
            now = now or self.now_fn()
            want, why = self._want(now)
            self.wanted = want
            if self.ticker is not None and self._dead:
                self._close("Kite stopped reconnecting")
                self._failed("Kite stopped reconnecting")
            cl = self.state.client
            token = getattr(cl.config, "access_token", None) if cl is not None else None
            if self.ticker is not None and not want:
                self._close(why)
            elif self.ticker is not None and token != self.token_used:
                self._close("new Kite token")
            if not want:
                self.reason = why
                if why != "another app process holds the stream":
                    self._lease_release()
                return self.status()
            self._lease_write()
            if self.ticker is None:
                if self.clock() < self.next_try:
                    return self.status()
                self._open(token)
            if self.ticker is not None:
                self._resubscribe(now)
            return self.status()

    def _open(self, token: str) -> None:
        cl = self.state.client
        try:
            t = self.ticker_factory(cl.config.api_key, token)
            t.on_ticks = self._on_ticks
            t.on_connect = self._on_connect
            t.on_close = self._on_close
            t.on_error = self._on_error
            t.on_reconnect = self._on_reconnect
            t.on_noreconnect = self._on_noreconnect
            self.ticker, self.token_used, self._dead, self.connected, self.subscribed = t, token, False, False, {}
            self.reason = "connecting"
            self._defer(t.connect, threaded=True)
            logger.info("Tips stream: connecting")
        except Exception as exc:
            self.ticker = None
            self._failed(f"connect failed: {type(exc).__name__}: {str(exc)[:120]}")

    def _failed(self, why: str) -> None:
        self.backoff = min(BACKOFF_MAX_S, self.backoff * 2) if self.backoff else BACKOFF_MIN_S
        self.next_try = self.clock() + self.backoff
        self.reconnects += 1
        self.reason = f"{why} · retry in {int(self.backoff)} s"
        logger.warning("Tips stream: %s", self.reason)

    def _close(self, why: Optional[str]) -> None:
        t, self.ticker = self.ticker, None
        self.connected, self._dead, self.subscribed, self.token_used = False, False, {}, None
        with self._mlock:
            self.routes = {}
        self._tokens = {}
        if t is None:
            return
        for fn in (t.stop_retry, t.close):            # never t.stop(): it ends Twisted's reactor for the process
            try:
                self._defer(fn)
            except Exception as exc:
                logger.warning("Tips stream close: %s", str(exc)[:120])
        logger.info("Tips stream closed: %s", why)

    # --- the lease (one stream per API key across app processes) ----------------------------------------------------------

    def _lease_other(self) -> Optional[str]:
        try:
            with get_db() as conn:
                v = json.loads(get_setting(conn, LEASE_KEY) or "null")
        except Exception:
            return None
        if not isinstance(v, dict):
            return None
        pid, host = _ident()
        if (v.get("pid"), v.get("host")) == (pid, host):
            return None
        if time.time() - float(v.get("at") or 0) > LEASE_TTL_S:
            return None
        return "another app process holds the stream"

    def _lease_write(self) -> None:
        pid, host = _ident()
        with get_db() as conn:
            set_setting(conn, LEASE_KEY, json.dumps({"pid": pid, "host": host, "at": time.time()}))

    def _lease_release(self) -> None:
        try:
            with get_db() as conn:
                v = json.loads(get_setting(conn, LEASE_KEY) or "null")
                pid, host = _ident()
                if isinstance(v, dict) and (v.get("pid"), v.get("host")) == (pid, host):
                    set_setting(conn, LEASE_KEY, "null")
        except Exception:
            pass

    # --- subscriptions ----------------------------------------------------------------------------------------------------

    def token_of(self, key: Optional[str]) -> Optional[int]:
        """A quote key's instrument token: tips_instruments / instruments, else the last REST quote's, else the index's."""
        from backend.tips import track as tr
        if not key:
            return None
        if key in self._tokens:
            return self._tokens[key]
        exch, _, sym = key.partition(":")
        tok = None
        with get_db() as conn:
            r = conn.execute("SELECT token FROM tips_instruments WHERE exchange = ? AND tradingsymbol = ? AND token > 0 "
                             "ORDER BY as_of DESC LIMIT 1", (exch, sym)).fetchone()
            if r:
                tok = int(r[0])
            else:
                r = conn.execute("SELECT instrument_token FROM instruments WHERE exchange = ? AND tradingsymbol = ? LIMIT 1",
                                 (exch, sym)).fetchone()
                tok = int(r[0]) if r else None
        tok = tok or tr.QUOTE_TOKENS.get(key) or INDEX_TOKENS.get(key)
        if tok:
            self._tokens[key] = tok
        return tok

    def plan_subs(self, now: datetime) -> tuple[dict, dict, int]:
        """(routes {hid: {opt, spot, tick, plan, key}}, modes {token: mode}, hints over the cap) from the poll's selectors."""
        from backend.tips import kite_orders as ko
        from backend.tips import track as tr
        cfg = self.state.config
        on = self.tips_on()                       # off: only the range breakout's trade rides the stream
        hs = tr.tracked_hints() if on else []
        kh = [h for h in tr.kite_tick_hints(now) if fx.wants_ticks(h, ko.mode(cfg), now)] if on else []
        tick_ids = {h["id"] for h in kh}
        seen = {h["id"] for h in hs}
        cands = []
        for h in hs:
            if not h.get("plan"):
                continue
            pos = h.get("pos") if h.get("taken") else None
            runs = (h.get("run") or {}).get("state") != "closed" or (pos and pos.get("state") in ("armed", "open"))
            if runs or h["id"] in tick_ids:
                cands.append((h, True))
        cands += [(h, False) for h in kh if h["id"] not in seen]
        cands.sort(key=lambda c: (0 if c[0]["id"] in tick_ids else 1 if c[0].get("taken") else 2, c[0]["id"]))
        cap = int(getattr(cfg.tips, "stream_max", 200) or 200)
        routes, modes, over = {}, {}, 0
        for h, is_plan in cands:
            qk = tr.quote_key(h)
            if not qk or not tr.session_open(h.get("exchange"), now):
                continue
            sk = tr.spot_key(h)
            opt, spot = self.token_of(qk), self.token_of(sk) if sk else None
            if opt is None or (sk and spot is None):
                continue                                  # no token: the poll keeps it
            tick = h["id"] in tick_ids
            need = {opt: MODE_FULL if tick else MODE_LTP}
            if spot is not None and spot != opt:
                need[spot] = MODE_LTP
            if len(modes) + len([t for t in need if t not in modes]) > cap:
                over += 1                                 # over tips.stream_max: the poll keeps it
                continue
            for t, m in need.items():
                if modes.get(t) != MODE_FULL:
                    modes[t] = m
            routes[h["id"]] = {"opt": opt, "spot": spot, "tick": tick, "plan": is_plan, "key": qk}
        rb = {}
        for k in self.rb_keys():
            tok = self.token_of(k)
            if tok is not None:
                rb[tok] = k
                modes.setdefault(tok, MODE_LTP)
        self.rb_tokens = rb
        return routes, modes, over

    def _resubscribe(self, now: datetime) -> None:
        routes, modes, over = self.plan_subs(now)
        with self._mlock:
            self.routes = routes
        self.over_cap = over
        t = self.ticker
        if t is None or not self.connected:
            return
        drop = [k for k in self.subscribed if k not in modes]
        add = [k for k in modes if k not in self.subscribed]
        if drop:
            self._defer(t.unsubscribe, drop)
        if add:
            self._defer(t.subscribe, add)
        for m in (MODE_FULL, MODE_LTP):
            ks = [k for k in modes if modes[k] == m and (k in add or self.subscribed.get(k) != m)]
            if ks:
                self._defer(t.set_mode, m, ks)
        self.subscribed = dict(modes)

    # --- the ticker's callbacks (Twisted's reactor thread: no SQLite here) ------------------------------------------------

    def _on_ticks(self, ws, ticks) -> None:
        try:
            if ws is not self.ticker:
                return
            m = self.clock()
            with self._tlock:
                for x in ticks or []:
                    tok, ltp = x.get("instrument_token"), x.get("last_price")
                    if tok is None or not ltp:
                        continue
                    bid, ask = fx.depth(x) if x.get("depth") else (None, None)
                    self._latest[int(tok)] = (float(ltp), bid, ask, m)
            self.last_tick = m
            self._tick.set()
        except Exception:
            logger.exception("Tips stream on_ticks failed")

    def _on_connect(self, ws, response=None) -> None:
        try:
            if ws is not self.ticker:
                return
            self.connected, self.backoff, self.reason = True, 0.0, None
            logger.info("Tips stream connected")
            self._wake.set()                      # the supervisor subscribes now
        except Exception:
            logger.exception("Tips stream on_connect failed")

    def _on_close(self, ws, code=None, reason=None) -> None:
        try:
            if ws is self.ticker:
                self.connected = False
                self.reason = f"closed ({code})" if code else "closed"
        except Exception:
            pass

    def _on_error(self, ws, code=None, reason=None) -> None:
        try:
            logger.warning("Tips stream error %s: %s", code, str(reason)[:160])
        except Exception:
            pass

    def _on_reconnect(self, ws, attempts=None) -> None:
        try:
            if ws is self.ticker:
                self.reconnects += 1
                self.reason = f"reconnecting (attempt {attempts})"
        except Exception:
            pass

    def _on_noreconnect(self, ws) -> None:
        try:
            if ws is self.ticker:
                self._dead, self.connected, self.reason = True, False, "Kite stopped reconnecting"
                self._wake.set()
        except Exception:
            pass

    # --- the worker ---------------------------------------------------------------------------------------------------------

    def _s15_of(self, conn, h: dict, plan: dict, now: datetime):
        """The last completed 15-minute spot close, computed once per bucket (the rows before the edge are fixed)."""
        from backend.tips import plan as pl
        from backend.tips import track as tr
        edge = now.replace(minute=now.minute - now.minute % 15, second=0, microsecond=0).isoformat()
        c = self._s15.get(h["id"])
        if c and c[0] == edge:
            return c[1]
        v = pl.spot_close15(tr._spot_samples(conn, h["id"], now.date().isoformat()), now)
        self._s15[h["id"]] = (edge, v)
        return v

    def drain(self, now: Optional[datetime] = None) -> int:
        """Evaluate the hints the new ticks touched (each at most once per EVAL_S), in one transaction under
        track._STEP_LOCK. The number evaluated."""
        from backend.tips import book as bk
        from backend.tips import track as tr
        m = self.clock()
        with self._tlock:
            got, self._latest = self._latest, {}
        self.px.update(got)
        rbt = self.rb_tokens
        if rbt and any(k in got for k in rbt):
            try:
                from backend.options import rangebrk as rb
                rb.on_ticks(self.state, {rbt[k]: got[k][0] for k in rbt if k in got}, m)
            except Exception:
                logger.exception("Range breakout stream exit failed")
        with self._mlock:
            routes = dict(self.routes)
        hids, self._pending = set(self._pending), set()
        for hid, r in routes.items():
            if r["opt"] in got or (r["spot"] is not None and r["spot"] in got):
                hids.add(hid)
        todo = []
        for hid in sorted(hids):
            r = routes.get(hid)
            if r is None or r["opt"] not in self.px:
                continue
            if m - self.evaluated.get(hid, -INF) < EVAL_S:
                self._pending.add(hid)
                continue
            todo.append((hid, r))
        if not todo:
            return 0
        now = now or self.now_fn()
        t = now.isoformat(timespec="seconds")
        cfg = self.state.config
        lines, filled, n, wrote = [], [], 0, False
        with tr._STEP_LOCK, get_db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            for hid, r in todo:
                ltp, bid, ask, _ = self.px[r["opt"]]
                spot = self.px[r["spot"]][0] if r["spot"] is not None and r["spot"] in self.px else None
                h = bk.load(hid, conn)
                if not h:
                    continue
                write = self.rows_at.get(hid) != t
                if r["plan"]:
                    if not h.get("plan"):
                        continue
                    out = tr.step_hint(conn, cfg, h, ltp, spot, now, bid, ask, tick=r["tick"], has_token=True, write=write,
                                       t=t, s15=self._s15_of)
                    lines += out["lines"]
                    if out["paper_filled"]:
                        filled.append(hid)
                elif write:
                    tr.step_extra(conn, h, ltp, spot, t, bid, ask)
                if write:
                    self.rows_at[hid], wrote = t, True
                self.evaluated[hid] = m
                n += 1
            if wrote:
                set_setting(conn, "tips.quotes_at", t)
        tr.PENDING_OTHER.extend(filled)               # the poll closes the other call (it may take the order lock)
        for key, html in lines:
            if key.startswith("tips|reach|") and not cfg.tips.push_hints:
                continue
            bk.push(cfg, key, html)
        return n

    def fresh(self, hid: int) -> float:
        """Seconds since the stream last evaluated the hint (inf: never, or not on the stream now)."""
        with self._mlock:
            if hid not in self.routes:
                return INF
        t = self.evaluated.get(hid)
        return INF if t is None else max(0.0, self.clock() - t)

    # --- the views ---------------------------------------------------------------------------------------------------------

    def status(self) -> dict:
        m = self.clock()
        on = self.ticker is not None and self.connected
        age = round(m - self.last_tick, 1) if self.last_tick is not None else None
        with self._mlock:
            n_h = len(self.routes)
        cap = int(getattr(self.state.config.tips, "stream_max", 200) or 200)
        if on:
            text = f"quotes: stream · {len(self.subscribed)} instruments" + (f" · last tick {age} s ago" if age is not None else " · no tick yet")
        else:
            text = "quotes: poll every 5 s" + (f" · {self.reason}" if self.reason else "")
        if self.over_cap:
            text += f" · {self.over_cap} over the cap of {cap} on the poll"
        return {"state": "stream" if on else "poll", "last_tick_age": age, "subscribed": len(self.subscribed), "hints": n_h,
                "over_cap": self.over_cap, "max": cap, "reconnects": self.reconnects, "reason": None if on else self.reason,
                "wanted": self.wanted, "text": text}

    def hint_view(self, hid: int) -> dict:
        f = self.fresh(hid)
        if f < 5:
            return {"via": "stream", "age_s": round(f, 1), "text": f"quotes: stream · {f:.1f} s"}
        return {"via": "poll", "age_s": None, "text": "quotes: poll · every 5 s"}

    def health_row(self) -> dict:
        s = self.status()
        return {"key": "tips_stream", "name": "Tips quote stream", "ok": True, "warn": bool(s["wanted"] and s["state"] != "stream"),
                "state": s["text"].replace("quotes: ", ""), "at": None,
                "detail": f"Kite WebSocket · one per app (Kite allows 3 per API key) · {s['reconnects']} reconnects · the 5 s poll covers anything it misses"}


def ensure(state, ticker_factory: Optional[Callable] = None) -> Optional[dict]:
    """Create and start the stream when tips.quote_stream is on (and this process runs the Tips threads:
    state.tips_stream_ok), stop and drop it otherwise. The status, or None (off)."""
    global STREAM
    on = bool(getattr(state.config.tips, "quote_stream", False))
    try:                                          # 🧩 the range breakout's open trade wants it too
        from backend.options import rangebrk as rb
        on = on or bool(rb.stream_keys())
    except Exception:
        pass
    if on and getattr(state, "tips_stream_ok", False):
        if STREAM is None:
            STREAM = Stream(state, ticker_factory)
            state.tips_stream = STREAM
        STREAM.start()
        STREAM.poke()
        return STREAM.status()
    if STREAM is not None:
        STREAM.stop()
        STREAM = None
        state.tips_stream = None
    return None
