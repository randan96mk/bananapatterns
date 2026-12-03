"""✎ The Tips card's editable fields: the owner changes a plan value on the card (PUT /api/tips/hints/{hid}/edit).

Before the fill (no Kite position entered, no paper position open): entry (mode above | below | at | zone | market and
its level / zone), stop, targets, size (lots), expiry, strike and option type. After the fill: the entry, the contract,
the expiry and the size are LOCKED ("filled · cannot change"); the stop and the targets stay editable.

Every edit is logged with src "owner" ("owner: entry 690 → 672"); the field is marked decoded[field] = "owner" and the
post's value is kept once in decoded["posted"][field] (the card strikes it through beside the owner chip). The stop goes
through book.set_stop (the existing owner-stop path: the channel's SL still replaces it, pl.REPLACEABLE). An owner-edited
entry is never overridden by the channel's later bare-level correction: `correct_level_guarded` keeps it, stores the
channel's level in entry["channel_level"] and logs "the channel corrected to 680 · your entry 672 kept · tap to apply";
the card's Apply sends field "channel_level".

Nothing reaches Kite without the page's confirm: an edit of the entry / contract / expiry / size while an entry is
armed (resting on Kite, watched or waiting) is refused with 409 unless the request carries confirm=True; then an armed
entry is cancelled (ko.disarm, or kite_auto.on_edited for the entry: auto re-arms it by its own rules). Every edit runs
under kite_orders._LOCK with a rev check (`edit_rev`: a version of the editable values; a stale one is refused)."""

import copy
import json
import zlib
from datetime import date, datetime
from typing import Optional

from backend.config import IST
from backend.logging_config.logger import setup_logger
from backend.tips import book as bk
from backend.tips import plan as pl
from backend.tips.book import TipsError

logger = setup_logger("tips")

FIELDS = ("entry", "stop", "targets", "lots", "expiry", "strike", "opt_type", "channel_level")
PRE_FILL = ("entry", "lots", "expiry", "strike", "opt_type", "channel_level")   # locked once the entry filled
CONTRACT = ("expiry", "strike", "opt_type")
MODES = ("above", "below", "at", "zone", "market")
LOCKED = "filled · cannot change"
RESTING = "cancel the resting order first"
MAX_TARGETS, MAX_LOTS = 6, 20


# --- helpers --------------------------------------------------------------------------------------------------------------

def edit_rev(h: dict) -> int:
    """The editable values' version: a stale page (anything it could edit changed since it loaded) is refused."""
    e = h.get("entry") or {}
    st = h.get("stop") or {}
    k = h.get("kite") if isinstance(h.get("kite"), dict) else {}
    key = [e.get("mode"), e.get("lo"), e.get("hi"), bool(e.get("owner")), (e.get("channel_level") or {}).get("lo"),
           st.get("value"), st.get("src"), st.get("rev"), list(h.get("targets") or []), (h.get("size_hint") or {}).get("lots"),
           h.get("expiry"), h.get("strike"), h.get("opt_type"), h.get("symbol"), h.get("status"), k.get("state") or "none",
           ((h.get("pos") or {}).get("state") if h.get("taken") else None)]
    return zlib.crc32(json.dumps(key, default=str).encode()) & 0x7FFFFFFF


def owner_entry(h: dict) -> bool:
    """True when the owner set the entry on the card: the channel's later bare-level correction asks first."""
    return bool((h.get("entry") or {}).get("owner"))


def resting(h: dict) -> bool:
    from backend.tips import kite_orders as ko
    return ko.kstate(h)["state"] in ko.ARMED


def locked_fields(h: dict) -> list:
    return list(PRE_FILL) if bk.filled(h) else []


def _num(v, what: str) -> float:
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise TipsError(400, f"{what} must be a number")
    if x <= 0:
        raise TipsError(400, f"{what} must be more than 0")
    return x


def _lvl(e: dict) -> str:
    if (e.get("mode") or "market") == "market" or e.get("lo") is None:
        return "market"
    return pl.fmt(e.get("lo")) + (f"–{pl.fmt(e.get('hi'))}" if e.get("mode") == "zone" else "")


def _entry_words(e0: dict, e1: dict) -> str:
    """"690 → 672" (same mode) / "above 690 → at 672"."""
    if (e0.get("mode") or "market") == (e1.get("mode") or "market"):
        return f"{_lvl(e0)} → {_lvl(e1)}"
    w = lambda e: _lvl(e) if (e.get("mode") or "market") == "market" else f"{e.get('mode')} {_lvl(e)}"  # noqa: E731
    return f"{w(e0)} → {w(e1)}"


def _posted(h: dict, field: str, value) -> dict:
    """decoded[field] = "owner" and the post's value kept once in decoded["posted"][field]."""
    dec = dict(h.get("decoded") or {})
    posted = dict(dec.get("posted") or {})
    posted.setdefault(field, value)
    dec["posted"], dec[field] = posted, "owner"
    h["decoded"] = dec
    return dec


def listed_expiries(h: dict, today: Optional[date] = None) -> list:
    """The symbol's listed expiries from today (the stored instrument dump), for the expiry select."""
    from backend.tips import track as tr
    if not h.get("symbol") or h.get("instrument") == "cash":
        return []
    exch = h.get("exchange") or tr.exchange_of(h)
    if not exch:
        return []
    d = today or datetime.now(IST).date()
    rows = tr.contracts(tr.dump_name(h["symbol"]), exch)
    return sorted({str(r["expiry"]) for r in rows if str(r["expiry"]) >= d.isoformat()})


def _restart(config, h: dict) -> None:
    """The plan rebuilt; the record run (and a paper take still waiting) restarted when nothing has filled (the same as
    reader.complete_plan / correct_level)."""
    posted = datetime.fromisoformat(h["posted_at"])
    h["plan"] = pl.build(h, config.tips, posted)
    run = h.get("run") or {}
    if not bk.filled(h) and run.get("state") in (None, "waiting"):
        h["run"] = pl.new_run(h["plan"])
        for key in ("allowed", "paused", "seen"):
            if run.get(key):
                h["run"][key] = run[key]
        pos = h.get("pos") if h.get("taken") else None
        if pos and pos.get("state") == "armed":
            prun = pos.get("run") or {}
            pos["run"] = pl.new_run(h["plan"])
            pos["run"]["allowed"], pos["run"]["paused"] = bool(prun.get("allowed")), bool(prun.get("paused"))


def _entry_to(h: dict, mode: str, lo: Optional[float], hi: Optional[float], owner: bool) -> dict:
    """h["entry"] = the new level (when_comes off, premium unless index-sized, the old level in corrected_from)."""
    from backend.tips import decode as dc
    e0 = dict(h.get("entry") or {})
    e = {**e0, "mode": mode, "lo": lo, "hi": hi, "corrected_from": e0.get("lo"), "when_comes": False}
    for x in ("suspect", "channel_level"):
        e.pop(x, None)
    if mode == "market":
        e.pop("level_kind", None)
        e.pop("index", None)
    elif dc.level_kind("", lo, h.get("strike"), h.get("symbol")) == "spot":
        e["level_kind"] = "spot"
        e["index"] = h.get("symbol") if h.get("symbol") in dc.INDEX_LEVELS else (h.get("symbol") or "spot")
    else:
        e["level_kind"] = "premium"
        e.pop("index", None)
    e["needs_activation"] = bool(e.get("wait_words") and mode in ("at", "zone", "market"))
    if owner:
        e["owner"] = True
    else:
        e.pop("owner", None)
    h["entry"] = e
    if pl.stop_src(h.get("stop")) == "provisional":          # 🛑 the provisional stop follows the new level
        h["stop"] = {"kind": "none", "value": None}
    return e


# --- the channel's correction of an owner-edited entry ----------------------------------------------------------------------

def correct_level_guarded(config, h: dict, text: str, posted: datetime) -> Optional[str]:
    """reader.correct_level, except for an entry the owner set on the card: the channel's level is NOT applied; it is
    kept in entry["channel_level"] (the card's Apply) and the line says so. To be called by reader.correct_level's
    caller (or a guard at its top) — see the module doc."""
    from backend.tips import decode as dc
    from backend.tips import reader as rd
    if not owner_entry(h):
        return rd.correct_level(config, h, text, posted)
    lv = dc.level_of(text)
    if not lv:
        return None
    if bk.filled(h):
        return rd.correct_level(config, h, text, posted)         # "level … noted (already filled)"
    e = h["entry"]
    mode = lv.get("mode") or e.get("mode") or "at"
    new = {"mode": mode, "lo": lv["lo"], "hi": lv["hi"]}
    if (e.get("mode"), e.get("lo"), e.get("hi")) == (mode, lv["lo"], lv["hi"]):
        e.pop("channel_level", None)
        return f"the channel's level {_lvl(new)} = your entry · nothing new"
    e["channel_level"] = {**new, "at": posted.isoformat(timespec="seconds")}
    h["entry"] = e
    return f"the channel corrected to {_lvl(new)} · your entry {_lvl(e)} kept · tap to apply"


# --- the edit -------------------------------------------------------------------------------------------------------------

def _parse(h: dict, field: str, value):
    """The validated value of one field (TipsError 400 on bad input)."""
    if field == "entry":
        if not isinstance(value, dict):
            raise TipsError(400, "entry needs {mode, lo, hi}")
        mode = str(value.get("mode") or "").lower()
        if mode not in MODES:
            raise TipsError(400, "entry mode must be above, below, at, zone or market")
        if mode == "market":
            return {"mode": "market", "lo": None, "hi": None}
        lo = _num(value.get("lo"), "the entry level")
        hi = _num(value.get("hi"), "the zone's top") if mode == "zone" else lo
        if mode == "zone" and hi <= lo:
            raise TipsError(400, "the zone's top must be above its bottom")
        return {"mode": mode, "lo": lo, "hi": hi}
    if field == "stop":
        return _num(value, "the stop")
    if field == "targets":
        if isinstance(value, str):
            value = [x for x in value.replace("/", ",").split(",") if x.strip()]
        if not isinstance(value, list) or not 1 <= len(value) <= MAX_TARGETS:
            raise TipsError(400, f"targets: 1 to {MAX_TARGETS} prices")
        tg = [_num(x, "a target") for x in value]
        return sorted(set(tg), reverse=h.get("side") == "SELL")
    if field == "lots":
        try:
            n = float(value)
        except (TypeError, ValueError):
            raise TipsError(400, "lots must be a whole number")
        if n != int(n) or not 1 <= n <= MAX_LOTS:
            raise TipsError(400, f"lots must be a whole number, 1 to {MAX_LOTS}")
        return int(n)
    if field == "expiry":
        s = str(value or "")
        try:
            date.fromisoformat(s)
        except ValueError:
            raise TipsError(400, "expiry must be YYYY-MM-DD")
        listed = listed_expiries(h, datetime.fromisoformat(h["posted_at"]).date())
        if s not in listed:
            raise TipsError(400, f"{s} is not a listed expiry of {h.get('symbol') or 'this symbol'}"
                                 + (f" ({', '.join(listed[:4])})" if listed else ""))
        return s
    if field == "strike":
        return _num(value, "the strike")
    if field == "opt_type":
        v = str(value or "").upper()
        if v not in ("CE", "PE"):
            raise TipsError(400, "option type must be CE or PE")
        return v
    if field == "channel_level":
        cl = (h.get("entry") or {}).get("channel_level")
        if not cl:
            raise TipsError(409, "no channel correction to apply")
        return cl
    raise TipsError(400, "field must be one of " + ", ".join(FIELDS))


def edit(config, hid: int, field: str, value, rev: Optional[int] = None, confirm: bool = False, who: str = "page",
         now: Optional[datetime] = None, client=None) -> dict:
    """One field of a hint changed by the owner. Returns the hint (stored). TipsError 400 bad value · 404 · 409 closed,
    stale `rev`, locked after the fill ("filled · cannot change"), or an armed entry without `confirm`."""
    from backend.tips import kite_orders as ko
    now = now or bk._now()
    if field not in FIELDS:
        raise TipsError(400, "field must be one of " + ", ".join(FIELDS))
    with ko._LOCK:
        h = bk._get(hid)
        if h.get("status") in ("closed", "expired", "skipped") or ko.kstate(h)["state"] == "closed":
            raise TipsError(409, f"#{hid} is over: nothing to edit")
        if rev is not None and int(rev) != edit_rev(h):
            raise TipsError(409, "the card changed since you opened it · look again and save")
        if field in PRE_FILL and bk.filled(h):
            raise TipsError(409, LOCKED)
        v = _parse(h, field, value)
        if field == "stop":
            return bk.set_stop(config, hid, v, who=who, now=now, client=_client(h, client))
        armed = resting(h)
        if armed and field != "targets" and not confirm:
            raise TipsError(409, RESTING)
        if field in ("entry", "channel_level"):
            return _edit_entry(config, h, v, field == "entry", now, client)
        if field == "targets":
            return _edit_targets(config, h, v, now)
        if field == "lots":
            return _edit_lots(config, h, v, now, client)
        return _edit_contract(config, h, field, v, now, client)


def _client(h: dict, client):
    from backend.tips import kite_auto as ka
    from backend.tips import kite_orders as ko
    return ko.sim() if ko.kstate(h).get("dry") else (client if client is not None else ka.app_client())


def _save(h: dict) -> dict:
    bk.refresh(h)
    bk.save(h)
    return bk.load(h["id"]) or h


def _edit_entry(config, h: dict, v: dict, owner: bool, now: datetime, client) -> dict:
    from backend.tips import kite_auto as ka
    e0 = dict(h.get("entry") or {})
    before = {"entry": copy.deepcopy(e0), "strike": h.get("strike"), "opt_type": h.get("opt_type"), "symbol": h.get("symbol")}
    if owner and (e0.get("mode") or "market", e0.get("lo"), e0.get("hi")) == (v["mode"], v["lo"], v["hi"]):
        raise TipsError(400, f"the entry already is {_lvl(e0)}")
    _posted(h, "entry", {"mode": e0.get("mode") or "market", "lo": e0.get("lo"), "hi": e0.get("hi")})
    e1 = _entry_to(h, v["mode"], v["lo"], v["hi"], owner)
    dec = dict(h.get("decoded") or {})
    if not owner:
        dec["entry"] = "channel"
        h["decoded"] = dec
    _restart(config, h)
    words = _entry_words(e0, e1)
    bk.event(h, now, f"owner: entry {words}" if owner else f"owner: applied the channel's correction · entry {words}", "owner")
    out = _save(h)
    if before["entry"] != (out.get("entry") or {}) and resting(out):
        try:                                                   # the resting order cancelled; auto re-arms by its rules
            ka.on_edited(config, _client(out, client), out["id"], before, now, why="your edit")
        except Exception:
            logger.exception("Tips: the armed entry after your edit failed (#%s)", out["id"])
        out = bk.load(out["id"]) or out
    return out


def _edit_targets(config, h: dict, tg: list, now: datetime) -> dict:
    old = list(h.get("targets") or [])
    if old == tg:
        raise TipsError(400, "the targets already are " + "/".join(pl.fmt(t) for t in tg))
    _posted(h, "targets", old)
    h["targets"] = tg
    h.pop("targets_posted", None)
    _restart(config, h)
    bk.event(h, now, "owner: targets " + ("/".join(pl.fmt(t) for t in old) or "none") + " → " + "/".join(pl.fmt(t) for t in tg), "owner")
    return _save(h)


def _edit_lots(config, h: dict, n: int, now: datetime, client) -> dict:
    from backend.tips import kite_orders as ko
    sh = dict(h.get("size_hint") or {})
    old = sh.get("lots")
    _posted(h, "lots", old)
    h["size_hint"] = {"lots": n, "owner": True}
    bk.event(h, now, f"owner: size {pl.fmt(old) + ' lots' if old else 'not stated'} → {n} lot{'s' if n != 1 else ''}", "owner")
    out = _save(h)
    if resting(out):
        k = ko.kstate(out)
        line = _replan_size(config, _client(out, client), out, n, now)
        ko._log(k, now, line)
        ko.save_kite(out)
        out = bk.load(out["id"]) or out
    return out


def _replan_size(config, cl, h: dict, n: int, now: datetime) -> str:
    """An armed entry re-planned to the owner's lots (the size path of kite_auto._on_size: lots ×N, the cap, the risk
    guard; a resting order's quantity modified on Kite). Returns the Kite log line."""
    from backend.tips import kite_orders as ko
    from backend.tips import sizing
    k = ko.kstate(h)
    lot = int(h.get("lot_size") or 0) or 1
    n = n * sizing.mult_of(config)
    if n > sizing.max_lots(config):
        return f"Kite: your size {n} lots · not re-planned: {n} lots > the cap {sizing.max_lots(config)}"
    g = sizing.check(config, h, n, bk.last_ltp(h))
    if g["held"]:
        return f"Kite: your size {n} lots · not re-planned: {sizing.held_text(g)}"
    old = int(k.get("lots") or 0)
    if n == old:
        return f"Kite: your size {n} lots · the armed entry already is {n} lots"
    if k["state"] == "armed":
        lg = k["legs"].get("entry") or {}
        if lg.get("status") in ko.LIVE:
            try:
                cl.modify_order(lg["order_id"], quantity=n * lot)
                ko._update(lg["row"], qty=n * lot)
                lg["qty"] = n * lot
            except Exception as exc:
                return f"Kite: your size {n} lots · the resting entry could not be resized: {str(exc)[:80]}"
    k.update(lots=n, qty=n * lot)
    return f"Kite: size re-planned {old} → {n} lots ({n * lot} qty) · your edit before the fill"


def _edit_contract(config, h: dict, field: str, v, now: datetime, client) -> dict:
    """expiry / strike / option type: a different contract. An armed entry (confirmed) is cancelled first (ko.disarm),
    the contract re-resolved (tr.resolve), the plan rebuilt; auto re-arms it by its own rules."""
    from backend.tips import kite_auto as ka
    from backend.tips import kite_orders as ko
    from backend.tips import track as tr
    from backend.tips import vision as vs
    old = h.get(field)
    if (float(old) if field == "strike" and old is not None else old) == v:
        raise TipsError(400, f"the {field.replace('_', ' ')} already is {v}")
    was_armed = resting(h)
    if was_armed:
        if not ko.disarm(config, _client(h, client), h, now, f"your edit ({field.replace('_', ' ')} changed)"):
            raise TipsError(409, "the resting order could not be cancelled · cancel it in Kite first")
        h = bk._get(h["id"])
    old_ts = h.get("tradingsymbol")
    _posted(h, field, old)
    if field == "expiry":
        h["expiry"], h["expiry_src"] = v, "post"               # "post": tr.resolve takes it as the explicit expiry
        h["tradingsymbol"], h["lot_size"] = None, None
        tr.resolve(h, None, datetime.fromisoformat(h["posted_at"]).date())
        h["tracked"] = bool(h.get("tradingsymbol"))
        h["untracked_why"] = None if h["tracked"] else (h.get("untracked_why") or "no instrument")
        _restart(config, h)
    else:
        vs._retarget(config, h, strike=v if field == "strike" else None, opt_type=v if field == "opt_type" else None, src="owner")
    word = {"expiry": "expiry", "strike": "strike", "opt_type": "option type"}[field]
    fmtv = (lambda x: pl.fmt(x) if field == "strike" and x is not None else str(x or "—"))
    bk.event(h, now, f"owner: {word} {fmtv(old)} → {fmtv(v)} · " + (f"contract {h['tradingsymbol']}" if h.get("tradingsymbol")
             else f"no contract: {h.get('untracked_why')}") + (f" (was {old_ts})" if old_ts and old_ts != h.get("tradingsymbol") else "")
             + (" · the resting order cancelled" if was_armed else ""), "owner")
    out = _save(h)
    if was_armed:                                              # ⚡ auto re-arms the new contract by its own rules
        try:
            k = ko.kstate(out)
            if k["state"] == "none" and ko.mode(config) == "auto":
                k["auto"] = {**(k.get("auto") or {}), "rearm": True}
                ko.save_kite(out)
                ka.on_new(config, client if client is not None else ka.app_client(), out["id"], now)
        except Exception:
            logger.exception("Tips Kite auto after your contract edit failed (#%s)", out["id"])
        out = bk.load(out["id"]) or out
    return out


def view(h: dict) -> dict:
    """The page's edit facts for one hint: {rev, locked, resting, expiries, channel_level}."""
    return {"rev": edit_rev(h), "locked": locked_fields(h), "resting": resting(h),
            "expiries": listed_expiries(h, datetime.fromisoformat(h["posted_at"]).date()) if h.get("posted_at") else [],
            "channel_level": (h.get("entry") or {}).get("channel_level")}
