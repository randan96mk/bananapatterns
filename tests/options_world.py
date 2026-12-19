"""🧩 The fake Kite for the options tests (moved from the removed tests/test_options_book.py): the NFO dump, a spot path,
Black-Scholes option quotes off it and 1-minute NIFTY bars. `wicks` ({'HH:MM': (high, low)}) gives a minute bar a high /
low beyond its close (a wick)."""

from dataclasses import replace
from datetime import date, datetime, timedelta

from backend.config import IST, AppConfig
from backend.database.models import get_db, upsert_candles
from backend.options import bias as bs
from backend.options import greeks
from backend.options import instruments as oi

DAY = date(2026, 11, 17)                      # a Tuesday; 2026-11-24 is a holiday, so the dump's expiry is the 25th
EXPIRY, NEXT = date(2026, 11, 25), date(2026, 12, 2)
PREV = {"date": "2026-11-16", "open": 24950.0, "high": 25080.0, "low": 24900.0, "close": 25000.0, "volume": 0}
FUT_TOKEN, LOT = 53000000, 75
BASIS = 40.0                                  # the fake future trades this much over the index


def minutes(start="09:15", end="15:40"):
    s, e = bs.hm(start), bs.hm(end)
    m = s.hour * 60 + s.minute
    while m <= e.hour * 60 + e.minute:
        yield f"{m // 60:02d}:{m % 60:02d}"
        m += 1


def at(hhmm: str, day: date = DAY) -> datetime:
    return datetime.combine(day, bs.hm(hhmm), tzinfo=IST).replace(second=5)


def path(points: dict):
    """A spot path from {'HH:MM': level, ...}: the level holds from its minute until the next point; before the first
    point the range alternates 25000 / 25100."""
    keys = sorted(points)

    def spot(t):
        lvl = None
        for k in keys:
            if t >= k:
                lvl = points[k]
        if lvl is None:
            return 25000.0 if int(t[3:5]) % 2 else 25100.0
        return float(lvl)
    return spot


def oi_default(strike, kind, t):
    """Puts: a wall at 24800, more OI than calls (PCR > 1.1), building after 9:30 near the money; calls: a wall at
    25300, flat."""
    if kind == "PE":
        base = 300000 if strike == 24800 else 100000
        return base + (20000 if t >= "09:31" and 24600 <= strike <= 25700 else 0)
    return 350000 if strike == 25300 else 80000


class World:
    """The fake Kite: instruments(), quote() (Black-Scholes off the spot path at the current minute), historical_minute()."""

    def __init__(self, spot, oi_fn=oi_default, iv=0.12, vix=14.0, expiry=EXPIRY, nxt=NEXT, day=DAY, has_token=True, basis=BASIS):
        self.spot, self.oi_fn, self.iv, self.vix, self.expiry, self.nxt, self.day = spot, oi_fn, iv, vix, expiry, nxt, day
        self.basis = basis
        self.has_token = has_token
        self.wicks = {}
        self.now = "09:15"
        self.calls = {"quote": 0, "minute": 0, "instruments": 0}
        self.by_symbol = {}
        for e in (expiry, nxt):
            for k in range(23000, 27050, 50):
                for kind in ("CE", "PE"):
                    sym = f"NIFTY{e:%y%b%d}{k}{kind}".upper()
                    self.by_symbol[sym] = {"expiry": e, "strike": float(k), "type": kind}

    def instruments(self, exchange):
        self.calls["instruments"] += 1
        rows = [{"instrument_token": 1000 + i, "tradingsymbol": s, "name": "NIFTY", "expiry": v["expiry"], "strike": v["strike"],
                 "instrument_type": v["type"], "segment": "NFO-OPT", "lot_size": LOT} for i, (s, v) in enumerate(sorted(self.by_symbol.items()))]
        rows.append({"instrument_token": FUT_TOKEN, "tradingsymbol": "NIFTY26NOVFUT", "name": "NIFTY", "expiry": self.expiry, "strike": 0,
                     "instrument_type": "FUT", "segment": "NFO-FUT", "lot_size": LOT})
        rows.append({"instrument_token": FUT_TOKEN + 1, "tradingsymbol": "NIFTY26DECFUT", "name": "NIFTY", "expiry": self.nxt, "strike": 0,
                     "instrument_type": "FUT", "segment": "NFO-FUT", "lot_size": LOT})
        rows.append({"instrument_token": 7, "tradingsymbol": "BANKNIFTY26NOV55000CE", "name": "BANKNIFTY", "expiry": self.expiry, "strike": 55000,
                     "instrument_type": "CE", "segment": "NFO-OPT", "lot_size": 30})
        rows.append({"instrument_token": 8, "tradingsymbol": "NIFTY25OCT25000CE", "name": "NIFTY", "expiry": self.day - timedelta(days=30), "strike": 25000,
                     "instrument_type": "CE", "segment": "NFO-OPT", "lot_size": LOT})
        return rows

    def T(self, t):
        return greeks.time_to_expiry(oi.sessions_to_expiry(self.expiry, self.day), bs.hm(t))

    def premium(self, strike, kind, t=None):
        t = t or self.now
        return round(greeks.price(self.spot(t), strike, self.T(t), self.iv, kind), 2)

    def quote(self, keys):
        self.calls["quote"] += 1
        out = {}
        for k in keys:
            if k == "NSE:NIFTY 50":
                out[k] = {"last_price": self.spot(self.now)}
            elif k == "NSE:INDIA VIX":
                out[k] = {"last_price": self.vix}
            else:
                v = self.by_symbol.get(k.split(":", 1)[1])
                if not v or v["expiry"] != self.expiry:
                    continue
                px = self.premium(v["strike"], v["type"])
                out[k] = {"last_price": max(0.05, px - 0.25), "oi": self.oi_fn(v["strike"], v["type"], self.now),
                          "depth": {"buy": [{"price": max(0.05, px - 0.5)}], "sell": [{"price": px + 0.5}]}}
        return out

    def historical_minute(self, token, start, end):
        """Complete 1-minute bars from 9:15 to the minute before now (index: the spot; future: spot + BASIS, volume)."""
        self.calls["minute"] += 1
        rows = []
        for t in minutes("09:15", "15:29"):
            if t >= self.now:
                break
            px = self.spot(t) + (self.basis if token == FUT_TOKEN else 0.0)
            hi, lo = self.wicks.get(t, (px, px)) if token != FUT_TOKEN else (px, px)
            rows.append({"date": datetime.combine(self.day, bs.hm(t), tzinfo=IST), "open": px, "high": max(hi, px), "low": min(lo, px), "close": px,
                         "volume": 1000 if token == FUT_TOKEN else 0})
        return rows


def cfg_for(**opts) -> AppConfig:
    """The saved defaults with overrides."""
    c = AppConfig()
    c.options = replace(c.options, **opts)
    return c


def seed_prev_day():
    with get_db() as conn:
        upsert_candles(conn, oi.INDEX_TOKEN, [PREV])
