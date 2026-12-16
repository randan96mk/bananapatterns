"""Delta error health for the BTC loops (₿ PE buyer, Strangle seller).

  - http_error_text / clean_error: an HTML error page becomes "HTTP 503 · Service Temporarily Unavailable"
    (the status + the page's <title>), never raw HTML.
  - DeltaErrors (mixin): `last_error` is the current error text (None once cleared); the episode keeps
    {"text", "at", "cleared_at"}. A successful market read clears it. One Telegram line when the errors last over
    ALERT_AFTER_S, and one "Delta back" line when it recovers after such an alert.
  - health_line: the page line — red "Delta not answering since 11:58 AM · retrying every 5 s" while failing, grey
    "last hiccup 11:58 AM · recovered 11:59 AM" when cleared today (IST), nothing when older.
  - db_locked: sqlite "database is locked" / "busy" (the Sunday 03:00 archive): the loops retry quietly.
"""

import re
import sqlite3
import time as _time
from datetime import datetime
from html import unescape
from typing import Optional

from backend.config import IST
from backend.timefmt import ampm

ALERT_AFTER_S = 120

_HTML = re.compile(r"<\s*(!doctype|html|head|body|title)\b", re.I)
_TITLE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)
_TAGS = re.compile(r"<[^>]+>")


def _title(body: str) -> str:
    m = _TITLE.search(body or "")
    return " ".join(unescape(m.group(1)).split()) if m else ""


def http_error_text(status: int, body: Optional[str]) -> str:
    """'HTTP 503 · Service Temporarily Unavailable' for an HTML body; 'HTTP 400: <body, 120 chars>' otherwise."""
    body = body or ""
    if _HTML.search(body):
        title = re.sub(rf"^{status}\s*", "", _title(body)).strip()
        return f"HTTP {status} · {title}" if title else f"HTTP {status}"
    text = " ".join(body.split())[:120]
    return f"HTTP {status}: {text}" if text else f"HTTP {status}"


def clean_error(text: str) -> str:
    """Any error text with raw HTML in it: the HTML replaced by its <title> (or dropped)."""
    text = str(text or "")
    m = _HTML.search(text)
    if not m:
        return text
    head = text[:m.start()].rstrip(" :·-")
    title = _title(text[m.start():])
    if not title:
        title = " ".join(_TAGS.sub(" ", text[m.start():]).split())[:80]
    return " · ".join(x for x in (head, title) if x)


def db_locked(exc: BaseException) -> bool:
    """sqlite3 'database is locked' / 'busy' (the weekly archive holds the database for a moment)."""
    msg = str(exc).lower()
    return isinstance(exc, sqlite3.OperationalError) and ("locked" in msg or "busy" in msg)


def _day(t: float) -> str:
    return datetime.fromtimestamp(t, IST).date().isoformat()


def health_line(info: Optional[dict], now: float, retry_s: float) -> Optional[dict]:
    """{tone: 'red'|'grey', text, detail} for the page, or None (no error, or cleared before today)."""
    if not info or not info.get("text") or info.get("at") is None:
        return None
    at = ampm(datetime.fromtimestamp(info["at"], IST))
    if info.get("cleared_at") is None:
        return {"tone": "red", "text": f"Delta not answering since {at} · retrying every {int(retry_s)} s",
                "detail": info["text"]}
    if _day(info["cleared_at"]) != _day(now):
        return None
    return {"tone": "grey", "text": f"last hiccup {at} · recovered {ampm(datetime.fromtimestamp(info['cleared_at'], IST))}",
            "detail": info["text"]}


class DeltaErrors:
    """Mixin for a loop with `clock()` and `send(key, lines)`. Assign `self.last_error = "..."` on an error;
    call error_cleared(now) after a successful market read and error_watch(now) once per pass."""

    ERR_NAME = "BTC"
    _err_text: Optional[str] = None
    _err_at: Optional[float] = None
    _err_cleared_at: Optional[float] = None
    _err_alerted = False

    def _err_now(self) -> float:
        try:
            return float(self.clock())
        except Exception:
            return _time.time()

    @property
    def last_error(self) -> Optional[str]:
        """The current error text; None when there is none or it has cleared."""
        return self._err_text if self._err_cleared_at is None else None

    @last_error.setter
    def last_error(self, text: Optional[str]) -> None:
        if text is None:
            self.error_cleared()
            return
        if self._err_text is None or self._err_cleared_at is not None:   # a new episode
            self._err_at, self._err_cleared_at, self._err_alerted = self._err_now(), None, False
        self._err_text = clean_error(text)

    @property
    def last_error_at(self) -> Optional[float]:
        return self._err_at

    def error_info(self) -> Optional[dict]:
        if self._err_text is None:
            return None
        return {"text": self._err_text, "at": self._err_at, "cleared_at": self._err_cleared_at}

    def _err_send(self, key: str, line: str) -> None:
        try:
            self.send(key, [line])
        except Exception:  # pragma: no cover - a Telegram hiccup never breaks the loop
            pass

    def error_cleared(self, now: Optional[float] = None) -> None:
        """A good market read: the current error (if any) becomes 'recovered'."""
        if self._err_text is None or self._err_cleared_at is not None:
            return
        now = self._err_now() if now is None else float(now)
        self._err_cleared_at = now
        if self._err_alerted:
            self._err_alerted = False
            self._err_send(f"delta-back|{self.ERR_NAME}|{int(self._err_at or 0)}",
                           f"₿ {self.ERR_NAME}: Delta back · {ampm(datetime.fromtimestamp(now, IST))}")

    def error_watch(self, now: Optional[float] = None) -> None:
        """One Telegram line once the current error has lasted over ALERT_AFTER_S."""
        if self.last_error is None or self._err_alerted or self._err_at is None:
            return
        now = self._err_now() if now is None else float(now)
        if now - self._err_at > ALERT_AFTER_S:
            self._err_alerted = True
            self._err_send(f"delta-down|{self.ERR_NAME}|{int(self._err_at)}",
                           f"₿ {self.ERR_NAME}: Delta not answering since "
                           f"{ampm(datetime.fromtimestamp(self._err_at, IST))} · retrying")
