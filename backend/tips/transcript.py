"""💡 The day's channel transcript, copyable as written: every post of the day in posted order (12-hour IST), the
channel's text reproduced unchanged (no decoding, no rewording), replies with their quoted post, edits / deletions /
photos marked; with_app adds the app's own log lines (each hint's stored events) in time order, `APP #<id> · `.
Read-only. GET /api/tips/transcript, the Telegram command `transcript [day] [app]`."""

import json
import os
import re
from datetime import date, datetime, timedelta
from typing import Optional

from backend.config import IST
from backend.database.models import get_db
from backend.timefmt import ampm, ampm_date

PAD = " " * 11                                           # "[12:21 PM] " — continuation lines line up under the text
MONTHS = {m: i + 1 for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"))}


def _ist(iso: str) -> datetime:
    d = datetime.fromisoformat(iso)
    return (d if d.tzinfo else d.replace(tzinfo=IST)).astimezone(IST)


def _block(head: str, lines: list[str]) -> list[str]:
    """The head, then the first line after it; every further line indented under the text."""
    lines = lines or [""]
    return [f"{head} {lines[0]}".rstrip()] + [PAD + x if x else "" for x in lines[1:]]


def _post_lines(p: dict, quoted: dict) -> list[str]:
    head = f"[{ampm(_ist(p['posted_at']))}]" + (" (edited)" if p["edited_at"] else "") + (" (deleted)" if p["deleted_at"] else "")
    text = (p["text"] or "").split("\n") if p["text"] else []
    if p["has_media"]:
        mark = "[photo]" + (f" · {os.path.basename(p['media_path'])}" if p.get("media_path") else "")
        text = [f"{mark} {text[0]}".rstrip()] + text[1:] if text else [mark]
    if p.get("reply_to") is not None:
        q = quoted.get(p["reply_to"])
        qt = f'"{q}"' if q is not None else f'"(post {p["reply_to"]})"'
        return _block(head, [f"↩ {qt}"] + (text or [""]))
    return _block(head, text)


def days(limit: int = 60, channel: Optional[str] = None) -> list[str]:
    """The days that have posts, newest first."""
    q = "SELECT DISTINCT substr(posted_at, 1, 10) d FROM tips_posts" + (" WHERE channel = ?" if channel else "") + " ORDER BY d DESC LIMIT ?"
    with get_db() as conn:
        return [r[0] for r in conn.execute(q, ((channel.lower(),) if channel else ()) + (int(limit),))]


def transcript(day: str, with_app: bool = False, channel: Optional[str] = None, now: Optional[datetime] = None) -> str:
    d = date.fromisoformat(day)
    now = now or datetime.now(IST)
    where, args = "substr(posted_at, 1, 10) = ?", [day]
    if channel:
        where += " AND channel = ?"
        args.append(channel.lower())
    with get_db() as conn:
        posts = [dict(r) for r in conn.execute(f"SELECT * FROM tips_posts WHERE {where} ORDER BY posted_at, post_id", args)]
        quoted = {}
        for p in posts:
            if p.get("reply_to") is not None and (p["channel"], p["reply_to"]) not in quoted:
                r = conn.execute("SELECT text, has_media FROM tips_posts WHERE channel = ? AND post_id = ?", (p["channel"], p["reply_to"])).fetchone()
                quoted[(p["channel"], p["reply_to"])] = None if r is None else ((r["text"] or "").split("\n")[0][:80] or ("[photo]" if r["has_media"] else ""))
        hints = []
        if with_app:
            hq = "SELECT id, events FROM tips_hints WHERE events LIKE ?" + (" AND channel = ?" if channel else "") + " ORDER BY id"
            hints = [dict(r) for r in conn.execute(hq, [f'%"{day}T%'] + ([channel.lower()] if channel else []))]
    items = []                                           # (time, 0 post / 1 app, order, lines)
    for i, p in enumerate(posts):
        q = {k[1]: v for k, v in quoted.items() if k[0] == p["channel"]}
        items.append((_ist(p["posted_at"]), 0, i, _post_lines(p, q)))
    for h in hints:
        try:
            evs = json.loads(h["events"] or "[]")
        except (TypeError, ValueError):
            evs = []
        for j, e in enumerate(evs if isinstance(evs, list) else []):
            try:
                t = _ist(e["t"])
            except (KeyError, TypeError, ValueError):
                continue
            if t.date() == d:
                items.append((t, 1, h["id"] * 100000 + j, _block(f"[{ampm(t)}] APP #{h['id']} ·", str(e.get("text", "")).split("\n"))))
    items.sort(key=lambda x: (x[0], x[1], x[2]))
    names = channel or " + ".join(dict.fromkeys(p["channel"] for p in posts)) or "tips"
    n = len(posts)
    out = [f"{names} · {d:%a} {d.day} {d:%b %Y} · {n} post{'' if n == 1 else 's'}", ""]
    for it in items:
        out += it[3]
    out += ["", f"— exported {ampm_date(now.astimezone(IST))} IST · the channel's text as posted, unchanged"]
    return "\n".join(out) + "\n"


def parse_day(words: list[str], today: date) -> Optional[str]:
    """"" / today → today · yesterday · 2026-11-30 · 30 nov [2026] · nov 30 · 30/11[/2026]. None when not a day."""
    s = " ".join(w.lower() for w in words).strip()
    if s in ("", "today"):
        return today.isoformat()
    if s == "yesterday":
        return (today - timedelta(days=1)).isoformat()
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
            return date.fromisoformat(s).isoformat()
        m = re.fullmatch(r"(\d{1,2})\s+([a-z]{3})[a-z]*\.?(?:\s+(\d{4}))?", s) or re.fullmatch(r"([a-z]{3})[a-z]*\.?\s+(\d{1,2})(?:\s+(\d{4}))?", s)
        if m:
            a, b, y = m.groups()
            dd, mon = (a, b) if a.isdigit() else (b, a)
            if mon not in MONTHS:
                return None
            mo, dd = MONTHS[mon], int(dd)
        else:
            m = re.fullmatch(r"(\d{1,2})/(\d{1,2})(?:/(\d{4}))?", s)
            if not m:
                return None
            dd, mo, y = int(m.group(1)), int(m.group(2)), m.group(3)
        if y:
            return date(int(y), mo, dd).isoformat()
        got = date(today.year, mo, dd)
        return (got if got <= today else date(today.year - 1, mo, dd)).isoformat()
    except ValueError:
        return None
