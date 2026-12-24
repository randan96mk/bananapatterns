"""💡 Decode a channel post into a hint, by code (regex); the local model may only fill a field code left empty, and only
with a figure / name that is in the text (`decoded[field] = "ai"`).

Shapes seen in the channel (Jul 2021 → Jul 2025):
  Buy bank nifty 50300 PE near 250-270 when comes · Sl 190 · Tgt 320-350-400++
  BANKNIFTY 49600 PE BUY ABOVE 50 · SL 40 · TG 60 80 100 PLUS
  NIFTY 24150 PE · At 190-195 · SL 170 · TG 210/230/250+++++          (no side word: a buy, from the targets)
  Open Trade - · Sell SENSEX 75200 Ce at 40 SL 50 Target 0              (an option sell held to expiry)
  For 8th November, 2023 expiry · Sell Bank nifty 43600 CE at 36 · target 0 · Stop loss - 15 mins candle above 43450 spot
  Buy CRUDE 5300 PE NEAR 267 AND 263 · SL 250 · TGT 275-285-300-325-350-400-450
Aliases: BNF / BN / bank nifty → BANKNIFTY, FN / fin nifty → FINNIFTY, MIDCP → MIDCPNIFTY, crude (oil) → CRUDE (MCX)."""

import re
from datetime import date, datetime
from typing import Callable, Optional

INDEX_NAMES = ("NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "SENSEX", "BANKEX")
COMMODITIES = {"CRUDE": "CRUDEOIL", "NATURALGAS": "NATURALGAS", "GOLD": "GOLD", "SILVER": "SILVER"}   # name -> MCX name
CRYPTO = ("BTC", "ETH")
ALIASES = [                                   # order matters: the longer names first
    ("BANKNIFTY", r"bank\s*nifty|banknifty|nifty\s*bank|\bbnf\b|\bbn\b"),
    ("FINNIFTY", r"fin\s*nifty|finnifty|\bfn\b"),
    ("MIDCPNIFTY", r"midcp\s*nifty|midcpnifty|midcap\s*nifty|\bmidcp\b"),
    ("SENSEX", r"\bsensex\b"),
    ("BANKEX", r"\bbankex\b"),
    ("NIFTY", r"\bnifty(?:\s*50)?\b"),
    ("CRUDE", r"\bcrude\s*oil\b|\bcrudeoil\b|\bcrude\b"),
    ("NATURALGAS", r"\bnatural\s*gas\b|\bnaturalgas\b"),
    ("GOLD", r"\bgold\b"),
    ("SILVER", r"\bsilver\b"),
    ("BTC", r"\bbtc\b|\bbitcoin\b"),
    ("ETH", r"\beth\b|\bethereum\b"),
]
MONTHS = {m: i + 1 for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"))}
NUM = r"(\d+(?:\.\d+)?)"
STOP_WORDS = {"buy", "sell", "short", "long", "at", "near", "above", "below", "around", "cmp", "sl", "tgt", "target", "tg",
              "ce", "pe", "call", "put", "open", "trade", "for", "expiry", "and", "the", "in", "when", "comes", "more", "add",
              "lot", "lots", "qty", "stop", "loss", "fut", "futures", "future", "spot", "index", "option", "options", "rs",
              "only", "now", "then", "today", "intraday", "weekly", "monthly", "new", "fresh", "trade-", "from", "of", "on",
              "avoid", "wait", "active", "done", "hit", "exit", "book", "booked", "level", "levels", "zone", "plus",
              "abv", "strike", "premium", "price", "with", "if", "will", "can", "this", "that", "is", "a", "an", "to",
              "jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec", "april", "march"}
FIELDS = ("symbol", "side", "instrument", "strike", "opt_type", "expiry", "entry", "stop", "targets", "size_hint", "adds")
DONE_WORDS = re.compile(r"\b(done|hit|booked|reached|achieved|triggered|gone|went|made|became)\b", re.I)
SL_RE = re.compile(r"\b(stop\s*loss|stoploss|sl|stop)\b\s*[-:=]?\s*", re.I)
TGT_RE = re.compile(r"\b(targets?|tgts?|tg)\b\s*[-:=]?\s*", re.I)
ABOVE_WORDS = ("above", "abv", "abb", "ab")         # 7 Dec: "ABB 700++" / "ab 700": the channel's short forms of "above"
ENTRY_RE = re.compile(r"\b(above|abv|abb|ab|below|near|around|at|cmp|from)\b\s*(?:rs\.?\s*)?" + NUM +
                      r"(?:\s*(?:-|–|to|and|/)\s*" + NUM + r")?|@\s*" + NUM, re.I)
BARE_RE = re.compile(r"[ \t]*[:\-–]?[ \t]*(\d+(?:\.\d+)?)(?:[ \t]*(?:-|–|to)[ \t]*(\d+(?:\.\d+)?))?(?![\d.])(?![ \t]*(?:lots?|qty|quantity|%|x\b|times))", re.I)
LOTS_AFTER_RE = re.compile(r"\s*(?:lots?|qty|quantity)\b", re.I)
STRIKE_RE = re.compile(r"(?<![\d.])(\d{3,6}(?:\.\d+)?)\s*(?:([a-z]+)\s+)?(ce|pe|call|put)\b|(?<![\d.])(\d{3,6})(c|p)\b", re.I)


STRIKE_BANDS = (("NIFTY", 18000, 32000), ("BANKNIFTY", 44000, 68000), ("SENSEX", 70000, 98000))   # bands, Nov 2026 levels
INDEX_LEVELS = {"NIFTY": 25900, "BANKNIFTY": 58000, "FINNIFTY": 27500, "MIDCPNIFTY": 13500, "SENSEX": 84500, "BANKEX": 63000}   # ~Nov 2026
IDX_WORDS = r"(?:spot|index|nifty(?:\s*50)?|bank\s*nifty|banknifty|nifty\s*bank|sensex|bankex|fin\s*nifty|finnifty|midcp\s*nifty|midcpnifty|bnf)"
SPOT_LEVEL_RE = re.compile(r"\b" + IDX_WORDS + r"\s*(?:is\s*|trades?\s*|sustains?\s*|closes?\s*)?(above|abv|abb|below|crosses|cross|crossing)\s*(?:the\s*)?"
                           r"(\d{4,6}(?:\.\d+)?)|\b(above|abv|abb|below)\s*(\d{4,6}(?:\.\d+)?)\s*(?:spot|index|level\s*(?:on|in)\s*(?:spot|index))\b", re.I)
WAIT_RE = re.compile(r"\bwait\s*for\s*(?:the\s*|our\s*)?(?:activation|conditional\s*buy|confirmation|activ)|\bdo\s*n'?o?t\s*enter\s*now|\bdon'?t\s*enter\s*now|"
                     r"\bdont\s*enter\s*now", re.I)
ADD_RE = re.compile(r"^\W*add\b|\badd\s+(?:more|\d+\s*(?:-\s*\d+\s*)?lots?)\b", re.I)


def level_kind(text: str, lo: float, strike: Optional[float] = None, symbol: Optional[str] = None) -> str:
    """"premium" (the option's own price) or "spot" (the index / underlying level) for an entry level, in order: the
    words spot / index / the index name right before the number ("sensex above 82400", "above 82400 spot", "nifty
    crosses 25300") -> spot; a level within ±6 % of the strike (or of the known index level) -> spot; a level under
    35 % of the strike -> premium; else premium."""
    if lo is None:
        return "premium"
    v = float(lo)
    num = re.escape(str(_num(str(lo))))
    if re.search(r"\b" + IDX_WORDS + r"\s*(?:is\s*|trades?\s*|sustains?\s*|closes?\s*)?(?:above|abv|abb|below|crosses|cross|crossing|near|at)\s*(?:the\s*)?" + num + r"(?![\d.])", text, re.I) \
            or re.search(r"(?<![\d.])" + num + r"\s*(?:spot|index)\b", text, re.I):
        return "spot"
    ref = float(strike) if strike else (INDEX_LEVELS.get(symbol or "") or None)
    if ref and abs(v - ref) <= 0.06 * ref:
        return "spot"
    if not strike and symbol in INDEX_LEVELS and INDEX_LEVELS[symbol] and abs(v - INDEX_LEVELS[symbol]) <= 0.06 * INDEX_LEVELS[symbol]:
        return "spot"
    return "premium"


def _strip_levels(text: str) -> str:
    """The text without its SL / target lines (a spot stop "15 mins candle above 43450 spot" is never an entry)."""
    out = []
    for ln in (text or "").split("\n"):
        m = SL_RE.search(ln) or TGT_RE.search(ln)
        out.append(ln[:m.start()] if m else ln)
    return "\n".join(out)


def spot_entry(text: str) -> Optional[dict]:
    """An index-level entry the post states in words ("nifty above 25300 buy 25300 ce", "above 82400 spot")."""
    m = SPOT_LEVEL_RE.search(_strip_levels(text))
    if not m:
        return None
    word = (m.group(1) or m.group(3) or "").lower()
    lo = _num(m.group(2) or m.group(4))
    mode = "below" if word == "below" else "above"
    return {"mode": mode, "lo": lo, "hi": lo, "when_comes": False, "level_kind": "spot"}


def index_from_strike(strike: float) -> Optional[str]:
    """The index an option strike belongs to when the post names none (NIFTY ~25k, BANKNIFTY ~55-62k, SENSEX ~80k+).
    FINNIFTY / MIDCPNIFTY / BANKEX overlap those bands and are never inferred."""
    for name, lo, hi in STRIKE_BANDS:
        if lo <= float(strike) <= hi:
            return name
    return None


def symbol_of(text: str) -> Optional[str]:
    """The first alias found (bank nifty before nifty), else None."""
    low = text.lower()
    best = None
    for name, pat in ALIASES:
        m = re.search(pat, low)
        if m and (best is None or m.start() < best[1] or (m.start() == best[1] and len(m.group(0)) > best[2])):
            best = (name, m.start(), len(m.group(0)))
    return best[0] if best else None


def _num(s: Optional[str]) -> Optional[float]:
    if s is None:
        return None
    v = float(s)
    return int(v) if v == int(v) else v


def _expand(lo: float, hi: float) -> float:
    """'50200-300' -> 50300 (the short form of the upper bound)."""
    if hi < lo and float(hi).is_integer() and float(lo).is_integer():
        a, b = str(int(lo)), str(int(hi))
        if len(b) < len(a):
            v = int(a[:len(a) - len(b)] + b)
            if v >= lo:
                return v
    return hi


def _segment(text: str, rx: re.Pattern) -> Optional[str]:
    """The text after the first SL / target marker up to the end of its line (the next line when that one has no
    number), cut at the next marker of the other kind."""
    m = rx.search(text)
    if not m:
        return None
    rest = text[m.end():]
    line, _, after = rest.partition("\n")
    if not re.search(r"\d", line):
        nxt = next((ln for ln in after.split("\n") if ln.strip()), "")
        line = line + " " + nxt
    other = TGT_RE if rx is SL_RE else SL_RE
    o = other.search(line)
    return line[:o.start()] if o else line


def _side(text: str, targets: list, entry_lo: Optional[float]) -> tuple[Optional[str], str]:
    low = text.lower()
    b = re.search(r"\b(buy|long|bought)\b", low)
    s = re.search(r"\b(sell|short|write)\b", low)
    if b and (not s or b.start() < s.start()):
        return "BUY", "code"
    if s:
        return "SELL", "code"
    if targets and targets[0] == 0:
        return "SELL", "code"
    if targets and entry_lo is not None:
        return ("BUY" if targets[0] > entry_lo else "SELL"), "code"
    return None, "code"


def _expiry(text: str, posted: date) -> Optional[str]:
    """An explicit date in the post ('For 8th November, 2023 expiry', 'Sensex 22nd April'); the year from the post when
    missing (the next year when that date is well before the post)."""
    m = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?,?\s*(\d{4})?", text, re.I)
    if not m:
        return None
    day, mon = int(m.group(1)), MONTHS[m.group(2).lower()[:3]]
    year = int(m.group(3)) if m.group(3) else posted.year
    try:
        d = date(year, mon, day)
    except ValueError:
        return None
    if not m.group(3) and (posted - d).days > 30:
        d = date(year + 1, mon, day)
    return d.isoformat()


SERIES_RE = re.compile(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+series\b|\bmonthly(?:\s+expiry)?\b|\bseries\b", re.I)


def _series(text: str, posted: date) -> Optional[str]:
    """"NOV SERIES" / "monthly" / "monthly expiry" / "series": the MONTHLY expiry of that month (the post's month when
    none is named; a month already past is next year's). Returns a placeholder date in that month (its last day); the
    instrument list decides the real one (track.resolve: the LAST listed expiry of the month)."""
    m = SERIES_RE.search(text or "")
    if not m:
        return None
    mon = MONTHS[m.group(1).lower()[:3]] if m.group(1) else posted.month
    year = posted.year + (1 if mon < posted.month else 0)
    nxt = date(year + (mon == 12), mon % 12 + 1, 1)
    return date.fromordinal(nxt.toordinal() - 1).isoformat()


def _adds(text: str, posted: date, side: Optional[str] = None) -> Optional[list]:
    """The call's own add ("ADD MORE NEAR 125", "Add 2 lots near 660 if comes after activation"): [{lots, level, cond,
    at}] (logged on the card; acted on only with tips.kite_follow_adds), or None. A range add: the side's end (add_of)."""
    from backend.tips.plan import adds_of
    got = [a for a in adds_of(text, side) if a.get("level") is not None]     # 📏 7 Dec: "675/650 2-2 lots": one per level
    if not got:
        return None
    return [{**a, "at": posted.isoformat()} for a in got]


def _stop(seg: Optional[str], side: Optional[str], opt_type: Optional[str]) -> dict:
    """{kind premium|spot|none, value, dir above|below (spot), tf minutes (spot)}."""
    if seg is None:
        return {"kind": "none", "value": None}
    low = seg.lower()
    tf = re.search(r"(\d+)\s*(?:mins?|minutes?|m)\b", low)
    nums = [float(x) for x in re.findall(r"(?<![\d.])(\d+(?:\.\d+)?)(?!\s*(?:mins?|minutes?)\b)", low)]
    if tf:
        nums = [n for n in nums if n != float(tf.group(1))] or nums
    if not nums:
        return {"kind": "none", "value": None}
    if "spot" in low or "candle" in low or "close" in low:
        val = max(nums)
        d = "above" if "above" in low else "below" if "below" in low else None
        if d is None:                                   # the side that hurts: short CE / long PE -> above
            bad_up = (side == "SELL" and opt_type == "CE") or (side == "BUY" and opt_type == "PE")
            d = "above" if bad_up else "below"
        return {"kind": "spot", "value": _num(str(val)), "dir": d, "tf": int(tf.group(1)) if tf else 15}
    return {"kind": "premium", "value": _num(str(nums[0]))}


def _targets(seg: Optional[str]) -> tuple[list, bool]:
    if seg is None:
        return [], False
    nums = re.findall(r"(?<![\d.])(\d+(?:\.\d+)?)", seg)
    out = [_num(n) for n in nums]
    open_ended = bool(re.search(r"\+|\bplus\b|\bopen\b", seg, re.I))
    return out, open_ended


def order_targets(tg: list, side: Optional[str]) -> tuple[list, Optional[list]]:
    """🎯 The targets in the trade's direction (ascending for a BUY, descending for a SELL): (the list, the posted list
    when it had to be re-ordered, else None). "TGT 695/640/690" on a buy (3 Dec) -> ([640, 690, 695], [695, 640, 690])."""
    if side not in ("BUY", "SELL") or len(tg or []) < 2 or any(t is None for t in tg):
        return list(tg or []), None
    want = sorted(tg, reverse=side == "SELL")
    return (want, list(tg)) if want != list(tg) else (list(tg), None)


def plausible_targets(tg: list, ref) -> tuple[list, list]:
    """🎯 (the targets within 0.2× – 5× of the entry `ref`, the ones outside it): "635/690/73" on a 572 entry ->
    ([635, 690], [73]), a typo dropped ALONE. No ref: (tg, [])."""
    if not ref or not tg:
        return list(tg or []), []
    r = float(ref)
    keep = [t for t in tg if t is None or 0.2 * r <= float(t) <= 5 * r]
    return keep, [t for t in tg if t is not None and not 0.2 * r <= float(t) <= 5 * r]


def typo_note(dropped: list) -> str:
    """"73 ignored (looks like a typo)"."""
    from backend.tips.plan import fmt
    return "/".join(fmt(t) for t in dropped) + " ignored (looks like a typo)"


def reorder_note(posted: list) -> str:
    """"targets re-ordered (posted 695/640/690)"."""
    from backend.tips.plan import fmt
    return "targets re-ordered (posted " + "/".join(fmt(t) for t in posted) + ")"


def _entry(text: str, after: int, strike: Optional[float]) -> dict:
    """{mode at|zone|above|below|market, lo, hi, when_comes} from the first price word after the strike (SL / target
    lines excluded)."""
    when = bool(re.search(r"when\s+(it\s+)?comes?", text, re.I))
    body = text[after:]
    for rx in (SL_RE, TGT_RE):                           # never read the stop or a target as the entry
        m = rx.search(body)
        if m:
            body = body[:m.start()] + "\n" + "\n".join(body[m.start():].split("\n")[1:])
    bare = BARE_RE.match(body)                           # "BUY nifty 25400 ce 191-198": a zone; "buy 82000 ce 460": at 460
    if bare and not (strike is not None and float(bare.group(1)) == float(strike)):
        lo = _num(bare.group(1))
        hi = _num(bare.group(2)) if bare.group(2) else None
        if hi is not None:
            hi = _expand(lo, hi)
            a, b = min(lo, hi), max(lo, hi)
            if b <= a * 1.6 and b != a:
                return {"mode": "zone", "lo": a, "hi": b, "when_comes": when}
        return {"mode": "at", "lo": lo, "hi": lo, "when_comes": when}
    for m in ENTRY_RE.finditer(body):
        word = (m.group(1) or "@").lower()
        lo = _num(m.group(2) or m.group(4))
        hi = _num(m.group(3)) if m.group(3) else None
        if lo is None or (strike is not None and lo == strike):
            continue
        if LOTS_AFTER_RE.match(body, m.end()):            # 24 Dec #173: "AT CMP\n\n2 LOTS" is a size, not a level of 2
            continue
        if hi is not None:
            hi = _expand(lo, hi)
            a, b = min(lo, hi), max(lo, hi)
            if b > a * 1.6 or b == a:
                hi, a, b = None, lo, lo
            lo, hi = a, b
        if word in ABOVE_WORDS:
            return {"mode": "above", "lo": lo, "hi": lo, "when_comes": when}
        if word == "below":
            return {"mode": "below", "lo": lo, "hi": lo, "when_comes": when}
        if hi is not None and hi != lo:
            return {"mode": "zone", "lo": lo, "hi": hi, "when_comes": when}
        return {"mode": "at", "lo": lo, "hi": lo, "when_comes": when}
    return {"mode": "market", "lo": None, "hi": None, "when_comes": False}


_RANGE = NUM + r"(?:\s*(?:-|–|to|/)\s*" + NUM + r")?"
LEVEL_ONLY_RE = re.compile(r"\s*(?:(above|abv|abb|ab|below|near|around|at)\s*(?:rs\.?\s*)?" + _RANGE + r"|" + _RANGE +
                           r"\s*(above|abv|abb|below|near))\s*(?:\+|\bonly\b|\bnow\b)*[\s.!+*]*", re.I)


LEVEL_LOTS_RE = re.compile(r"\s*(?:[/,|]|\band\b|\n)\s*(\d{1,2})\s*(?:-\s*\d{1,2}\s*)?lots?\W*$", re.I)


def level_of(text: str) -> Optional[dict]:
    """A post that is ONLY an entry phrase ("ABOVE 272", "abv 272", "272 above", "near 520/30", "below 410"): {word,
    mode above|below|at|zone, lo, hi}, else None (the channel's correction of a level it just posted, 27 Nov). 7 Dec:
    a size after it ("ABOVE 700 / 2 LOTS", "above 700\n2 lots") adds lots N (the level and the size both corrected)."""
    t = (text or "").strip()
    sz = LEVEL_LOTS_RE.search(t)
    lots = int(sz.group(1)) if sz and sz.start() > 0 and int(sz.group(1)) > 0 else None
    if lots:
        t = t[:sz.start()]
    m = LEVEL_ONLY_RE.fullmatch(t)
    if not m:
        return None
    out = _level_dict(m)
    if out and lots:
        out["lots"] = lots
    return out


def _level_dict(m: re.Match) -> Optional[dict]:
    word = (m.group(1) or m.group(6) or "").lower()
    lo = _num(m.group(2) or m.group(4))
    hi = _num(m.group(3) or m.group(5)) if (m.group(3) or m.group(5)) else None
    if lo is None or lo <= 0:
        return None
    if hi is not None:
        hi = _expand(lo, hi)
        a, b = min(lo, hi), max(lo, hi)
        lo, hi = (a, b) if (b != a and b <= a * 1.6) else (lo, None)
    if word in ABOVE_WORDS:
        return {"word": word, "mode": "above", "lo": lo, "hi": lo}
    if word == "below":
        return {"word": word, "mode": "below", "lo": lo, "hi": lo}
    if hi is not None:
        return {"word": word, "mode": "zone", "lo": lo, "hi": hi}
    return {"word": word, "mode": "at", "lo": lo, "hi": lo}


def _size(text: str) -> Optional[dict]:
    m = re.search(r"(?<![\d.])(\d{1,3})\s*lots?\b", text, re.I)
    if m and int(m.group(1)) > 0:
        return {"lots": int(m.group(1))}
    m = re.search(r"\b(?:qty|quantity)\s*[:\-]?\s*(\d{1,6})\b", text, re.I)
    if m and int(m.group(1)) > 0:
        return {"qty": int(m.group(1))}
    return None


def _stock(text: str, strike_at: Optional[int]) -> Optional[str]:
    """A stock name: the word right before the strike (or after buy / sell) that is no known word."""
    words = re.findall(r"[A-Za-z][A-Za-z&\-]{1,19}", text[:strike_at] if strike_at is not None else text)
    for w in reversed(words[-3:] if strike_at is not None else words[:4]):
        lw = w.lower()
        if lw in STOP_WORDS or re.fullmatch(r"(ce|pe|sl|tgt|tg)", lw):
            continue
        return w.upper()
    return None


def decode(text: str, posted_at, fill: Optional[Callable[[str, list], dict]] = None) -> dict:
    """The hint fields from one post: {symbol, side, instrument, strike, opt_type, expiry, expiry_src, entry, stop,
    targets, open_ended, size_hint, decoded {field: code|ai}}. `fill(text, missing)` (the model) may return values for
    missing fields; a value is kept only when it can be found in the text."""
    text = text or ""
    posted = posted_at if isinstance(posted_at, date) and not isinstance(posted_at, datetime) else \
        (posted_at.date() if isinstance(posted_at, datetime) else date.fromisoformat(str(posted_at)[:10]))
    out: dict = {k: None for k in FIELDS}
    decoded: dict = {}
    sym = symbol_of(text)
    m = STRIKE_RE.search(text)
    strike = opt = None
    strike_at = None
    if m:
        strike = _num(m.group(1) or m.group(4))
        t = (m.group(3) or m.group(5) or "").lower()
        opt = "CE" if t in ("ce", "call", "c") else "PE"
        strike_at = m.start()
    if sym is None and m is not None and re.search(r"\b(buy|sell)\b", text, re.I):
        sym = _stock(text, strike_at)
    if sym is None and m is None:
        bs = re.search(r"\b(buy|sell)\s+([A-Za-z][A-Za-z&\-]{2,19})\b", text, re.I)
        if bs and bs.group(2).lower() not in STOP_WORDS:
            sym = bs.group(2).upper()
    if sym is None and strike is not None and opt:
        sym = index_from_strike(strike)                   # "buy 82400 pe near 680" names no index: the level says SENSEX
        if sym:
            out["symbol"], decoded["symbol"] = sym, "strike"
    if sym and "symbol" not in decoded:
        out["symbol"], decoded["symbol"] = sym, "code"
    if strike is not None:
        out["strike"], out["opt_type"] = strike, opt
        decoded["strike"] = decoded["opt_type"] = "code"
    if sym in COMMODITIES:
        inst = "commodity"
    elif sym in CRYPTO:
        inst = "crypto"
    elif strike is not None:
        inst = "option"
    elif re.search(r"\bfut(ure)?s?\b", text, re.I):
        inst = "future"
    elif sym:
        inst = "cash"
    else:
        inst = "unknown"
    out["instrument"], decoded["instrument"] = inst, "code"
    tg, open_ended = _targets(_segment(text, TGT_RE))
    if tg:
        out["targets"], decoded["targets"] = tg, "code"
    out["open_ended"] = open_ended
    entry = _entry(text, m.end() if m else 0, strike)
    if entry["mode"] == "market":
        se = spot_entry(text)
        if se:
            entry = se
    elif entry.get("lo") is not None:
        entry["level_kind"] = level_kind(text, entry["lo"], strike, sym)
    if entry["mode"] != "market":
        entry.setdefault("level_kind", "premium")
        if entry["level_kind"] == "spot":
            entry["index"] = sym if sym in INDEX_LEVELS else (sym or "spot")
        decoded["entry_kind"] = "code"
    wait = bool(WAIT_RE.search(text))
    entry["wait_words"] = wait
    entry["needs_activation"] = bool(wait and entry["mode"] in ("at", "zone", "market"))
    out["entry"] = entry
    if entry["mode"] != "market":
        decoded["entry"] = "code"
    ref = entry.get("lo") or entry.get("hi")
    if tg and entry.get("level_kind") == "premium" and ref:     # 🎯 "TGT 635/690/73": the typo alone is dropped
        keep, drop = plausible_targets(tg, ref)
        if drop and any(t is not None for t in keep):
            tg, out["targets"], out["targets_typo"] = keep, keep, drop
    side, how = _side(text, tg, entry.get("lo"))
    if side:
        out["side"], decoded["side"] = side, how
    if tg:                                              # 🎯 "TGT 695/640/690" on a buy: sorted, the posted order kept
        out["targets"], posted_tg = order_targets(tg, side)
        if posted_tg:
            out["targets_posted"] = posted_tg
        if entry.get("level_kind") == "premium" and plausible_targets(out["targets"], ref)[0] and not plausible_targets(out["targets"], ref)[1]:
            # 🎯 a target on the wrong side of the entry: dropped, the rest stay (targets no price could be, "Tgt 5/8": as before)
            from backend.tips.plan import entry_level, wrong_side_targets
            out["targets"], side_note = wrong_side_targets(out["targets"], side, entry_level({"side": side, "entry": entry}))
            if side_note:
                out["targets_side_note"] = side_note
    st = _stop(_segment(text, SL_RE), side, opt)
    if st["kind"] == "premium":                         # 🛑 an SL on the wrong side of the entry is a typo: not applied
        from backend.tips.plan import stop_typo
        typo = stop_typo({"side": side, "entry": entry}, st["value"])
        if typo:
            out["stop_note"], decoded["stop"] = typo, "code"
            st = {"kind": "none", "value": None}
    out["stop"] = st
    if st["kind"] != "none":
        decoded["stop"] = "code"
    exp = _expiry(text, posted)
    if exp:
        out["expiry"], decoded["expiry"], out["expiry_src"] = exp, "code", "post"
    elif _series(text, posted):
        out["expiry"], decoded["expiry"], out["expiry_src"] = _series(text, posted), "series", "series"
    ad = _adds(text, posted, out.get("side"))
    if ad:
        out["adds"], decoded["adds"] = ad, "code"
    sz = _size(text)
    if sz:
        out["size_hint"], decoded["size_hint"] = sz, "code"
    if fill is not None:
        missing = [f for f in ("symbol", "side", "strike", "opt_type", "entry", "stop", "targets") if f not in decoded]
        if missing:
            try:
                got = fill(text, missing) or {}
            except Exception:
                got = {}
            _apply_fill(out, decoded, got, text, missing)
    out["decoded"] = decoded
    out["targets"] = out["targets"] or []
    if out["entry"] is None:
        out["entry"] = {"mode": "market", "lo": None, "hi": None, "when_comes": False}
    return out


def _in_text(v, text: str) -> bool:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return False
    return any(abs(float(n) - f) < 1e-9 for n in re.findall(r"\d+(?:\.\d+)?", text))


def _apply_fill(out: dict, decoded: dict, got: dict, text: str, missing: list) -> None:
    """The model's values for the missing fields, each checked against the text (a figure not in the text is dropped)."""
    low = text.lower()
    for f in missing:
        v = got.get(f)
        if v in (None, "", [], {}):
            continue
        if f == "symbol":
            s = str(v).upper().replace(" ", "")
            alias = symbol_of(str(v)) or s
            if symbol_of(text) == alias or s.lower() in low.replace(" ", ""):
                out["symbol"], decoded["symbol"] = alias, "ai"
        elif f == "side":
            s = str(v).upper()
            if s in ("BUY", "SELL"):
                out["side"], decoded["side"] = s, "ai"
        elif f == "opt_type":
            s = str(v).upper()
            if s in ("CE", "PE") and re.search(r"\b" + s.lower() + r"\b|call|put", low):
                out["opt_type"], decoded["opt_type"] = s, "ai"
        elif f == "strike":
            if _in_text(v, text):
                out["strike"], decoded["strike"] = _num(str(v)), "ai"
                if out["instrument"] in ("cash", "unknown"):
                    out["instrument"] = "option"
        elif f == "entry" and isinstance(v, dict):
            lo, hi = v.get("lo"), v.get("hi", v.get("lo"))
            mode = v.get("mode") or ("zone" if hi not in (None, lo) else "at")
            if mode in ("at", "zone", "above", "below") and _in_text(lo, text) and (hi is None or _in_text(hi, text)):
                out["entry"] = {"mode": mode, "lo": _num(str(lo)), "hi": _num(str(hi if hi is not None else lo)),
                                "when_comes": bool(re.search(r"when\s+comes", low))}
                decoded["entry"] = "ai"
        elif f == "stop":
            val = v.get("value") if isinstance(v, dict) else v
            if _in_text(val, text):
                kind = (v.get("kind") if isinstance(v, dict) else None) or "premium"
                out["stop"] = {"kind": "spot" if kind == "spot" else "premium", "value": _num(str(val))}
                if kind == "spot":
                    out["stop"].update(dir=(v.get("dir") if isinstance(v, dict) else None) or "below", tf=15)
                decoded["stop"] = "ai"
        elif f == "targets" and isinstance(v, list):
            keep = [_num(str(x)) for x in v if _in_text(x, text)]
            ref = (out.get("entry") or {}).get("lo")                 # 🎯 the model's targets face the same plausibility
            keep, bad = plausible_targets([x for x in keep if x is not None], ref) if ref else (keep, [])   # check as the code's
            if bad:                                                  # (4 Dec: the strike 83,500 filled in as the target)
                decoded["targets_dropped"] = bad
            if keep:
                out["targets"], decoded["targets"] = keep, "ai"


RULES_RE = re.compile(r"\bbuffer\s*rules?\b|\bguide\s*lines?\b|\bdisclaimer\b|^\W*note\s*[-:]|\brules?\b|\bhow\s+we\s+trade\b", re.I)


def rules_post(text: str) -> bool:
    """📜 7 Dec: the channel's standing rules ("BUFFER RULE … buy above levels add Rs 50 buffer …", guidelines, a
    disclaimer, "Note- …", "how we trade") with no strike + CE/PE: never a call, never a follow-up."""
    return bool(RULES_RE.search(text or "")) and not STRIKE_RE.search(text or "")


def index_level_call(d: dict) -> bool:
    """An explicit index-level call with no strike ("BUY SENSEX ABOVE 84000", "nifty above 25300 spot"): the entry is a
    spot level and index-sized (0.5× – 1.5× the index's INDEX_LEVELS figure)."""
    e = d.get("entry") or {}
    ref = INDEX_LEVELS.get(d.get("symbol") or "")
    return bool(ref and e.get("level_kind") == "spot" and e.get("lo") is not None and 0.5 * ref <= float(e["lo"]) <= 1.5 * ref)


def names_a_call(d: dict, text: str) -> bool:
    """7 Dec: a call names a strike + CE/PE, or (an index with no strike) is an explicit index-level call; a stock /
    commodity / crypto name stays a call as before. A rules-only post is never one ("BUY SENSEX above 50 · SL 600" from
    the channel's Buffer Rule, card #76)."""
    if d.get("strike") is not None and d.get("opt_type"):
        return True
    if rules_post(text):
        return False
    if d.get("symbol") in INDEX_LEVELS:
        return index_level_call(d)
    return bool(d.get("symbol"))


def looks_like_hint(d: dict, text: str) -> bool:
    """A new call, by code: something to trade (a strike + CE/PE, or a commodity / stock name with a side word), a
    price to act on (an entry price with a side word, a stop or targets), and no "done / hit / booked" words (those are
    follow-ups)."""
    if DONE_WORDS.search(text or ""):
        return False
    if d.get("strike") is None and ADD_RE.search(text or ""):
        return False                                    # "add more near 440" / "add 5 lots at 560": an add-on, never a call
    tradable = (d.get("strike") is not None and d.get("opt_type")) or \
        (d.get("symbol") and d.get("instrument") in ("commodity", "cash", "future", "crypto") and d.get("side"))
    if not tradable or not names_a_call(d, text):
        return False
    has_side_word = bool(re.search(r"\b(buy|sell)\b", text or "", re.I))
    stop_or_tg = (d.get("stop") or {}).get("kind") not in (None, "none") or bool(d.get("targets"))
    entry_px = (d.get("entry") or {}).get("mode") not in (None, "market")
    return bool(stop_or_tg and (entry_px or has_side_word)) or bool(has_side_word and entry_px)


def title(h: dict) -> str:
    """'BUY BANKNIFTY 50300 PE' / 'SELL CRUDE' / 'BUY RELIANCE'."""
    bits = [h.get("side") or "?", h.get("symbol") or "?"]
    if h.get("strike") is not None:
        s = h["strike"]
        bits.append(f"{s:g}" if isinstance(s, float) else str(s))
    if h.get("opt_type"):
        bits.append(h["opt_type"])
    if h.get("instrument") == "future":
        bits.append("FUT")
    return " ".join(bits)
