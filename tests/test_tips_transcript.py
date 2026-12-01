"""💡 The day's channel transcript: posts in order (12-hour IST), the text unchanged, replies with their quoted post,
multi-line / edited / deleted / photo posts, an unknown quoted post; with_app interleaves the hints' own log lines;
the routes (text, download header, the days list) and the Telegram command `transcript 30 nov app` (a document)."""

import json
from datetime import datetime

from backend.alerts.commands import BotCommands
from backend.alerts.dispatch import Notifier
from backend.config import IST, AlertsConfig, AppConfig
from backend.database.models import get_db
from backend.tips import transcript as tx
from tests.test_login import BotTG, update
from tests.test_tips_api import api  # noqa: F401  (the TestClient fixture)

DAY = "2026-11-30"
NOW = datetime(2026, 12, 1, 16, 0, tzinfo=IST)
CALL = "buy sensex 84800 pe above 575 SL 500 3 lots"
FOOT = "— exported 4:00 PM, 1 Dec IST · the channel's text as posted, unchanged"


def _post(pid, hhmm, text, kind="chatter", day=DAY, media=None, reply_to=None, edited=False, deleted=False, has_media=False):
    with get_db() as conn:
        conn.execute("INSERT INTO tips_posts (channel, post_id, posted_at, edited_at, deleted_at, text, has_media, kind, source, created, "
                     "reply_to, media_path) VALUES ('ch', ?, ?, ?, ?, ?, ?, ?, 'live', ?, ?, ?)",
                     (pid, f"{day}T{hhmm}:00+05:30", f"{day}T15:00:00+05:30" if edited else None, f"{day}T15:01:00+05:30" if deleted else None,
                      text, int(has_media or bool(media)), kind, f"{day}T{hhmm}:00+05:30", reply_to, media))


def _day():
    _post(90, "15:10", "yesterday's post", day="2026-11-29")
    _post(101, "09:15", CALL, "hint")
    _post(102, "09:20", "Active now", "follow_up", reply_to=101)
    _post(103, "10:05", "Target 1 done\nBook half\nTrail SL to cost")
    _post(104, "11:00", "SL 520 now", edited=True)
    _post(105, "12:21", "see chart", "image", media="data/tips_media/ch_105.jpg")
    _post(106, "13:00", "wrong post", deleted=True)
    _post(107, "14:30", "Exit all", reply_to=999)
    evs = [{"t": f"{DAY}T09:16:30+05:30", "text": "Kite: entry filled 596.36 ×60 (3 lots) · SL 500 placed", "src": "kite"},
           {"t": "2026-11-29T15:00:00+05:30", "text": "not this day", "src": "code"},
           {"t": f"{DAY}T09:20:00+05:30", "text": "channel: active\nentry armed", "src": "channel"}]
    with get_db() as conn:
        conn.execute("INSERT INTO tips_hints (id, channel, post_id, created, posted_at, events) VALUES (44, 'ch', 101, ?, ?, ?)",
                     (f"{DAY}T09:15:00+05:30", f"{DAY}T09:15:00+05:30", json.dumps(evs)))


POSTS = ["[9:15 AM] " + CALL,
         '[9:20 AM] ↩ "' + CALL + '"',
         "           Active now",
         "[10:05 AM] Target 1 done",
         "           Book half",
         "           Trail SL to cost",
         "[11:00 AM] (edited) SL 520 now",
         "[12:21 PM] [photo] · ch_105.jpg see chart",
         "[1:00 PM] (deleted) wrong post",
         '[2:30 PM] ↩ "(post 999)"',
         "           Exit all"]


def test_the_day_block_by_block():
    _day()
    lines = tx.transcript(DAY, now=NOW).split("\n")
    assert lines[:2] == ["ch · Mon 30 Nov 2026 · 7 posts", ""]
    assert lines[2:-3] == POSTS
    assert lines[-3:] == ["", FOOT, ""]


def test_quote_is_first_line_up_to_80_chars():
    long = "x" * 90 + "\nsecond line"
    _post(1, "09:00", long)
    _post(2, "09:01", "ok", reply_to=1)
    assert tx.transcript(DAY, now=NOW).split("\n")[4] == '[9:01 AM] ↩ "' + "x" * 80 + '"'


def test_with_app_interleaves_hint_events_in_time_order():
    _day()
    lines = tx.transcript(DAY, with_app=True, now=NOW).split("\n")
    assert lines[2:9] == [POSTS[0],
                          "[9:16 AM] APP #44 · Kite: entry filled 596.36 ×60 (3 lots) · SL 500 placed",
                          POSTS[1], POSTS[2],                                     # a tie: the post first
                          "[9:20 AM] APP #44 · channel: active",
                          "           entry armed",
                          POSTS[3]]
    assert "not this day" not in "\n".join(lines) and lines[-2] == FOOT


def test_parse_day():
    t = NOW.date()
    assert tx.parse_day([], t) == "2026-12-01" and tx.parse_day(["yesterday"], t) == "2026-11-30"
    assert tx.parse_day(["30", "nov"], t) == "2026-11-30" and tx.parse_day(["2026-11-30"], t) == "2026-11-30"
    assert tx.parse_day(["5", "dec"], t) == "2025-12-05" and tx.parse_day(["30/11"], t) == "2026-11-30"
    assert tx.parse_day(["banana"], t) is None


def test_routes(api):  # noqa: F811
    _day()
    r = api.get("/api/tips/transcript", params={"day": DAY, "app": 1})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/plain")
    assert r.headers["content-disposition"] == f'inline; filename="tips_{DAY}.txt"'
    assert r.text.startswith("ch · Mon 30 Nov 2026 · 7 posts\n\n[9:15 AM] ") and "APP #44 · Kite: entry filled" in r.text
    d = api.get("/api/tips/transcript", params={"day": DAY, "download": 1})
    assert d.headers["content-disposition"] == f'attachment; filename="tips_{DAY}.txt"' and "APP #" not in d.text
    assert api.get("/api/tips/transcript", params={"day": "30 nov"}).status_code == 400
    assert api.get("/api/tips/transcript/days").json()["days"] == [DAY, "2026-11-29"]


class DocTG(BotTG):
    def send_document(self, chat, filename, data, caption_html=""):
        self.sent.append(("doc", filename, data.decode("utf-8")))


def test_telegram_transcript_30_nov_app_sends_a_document():
    _day()

    class St:
        config = AppConfig()
        token_source = "db"
    St.config.alerts = AlertsConfig(chat_id="42", intraday=False, filings=False)
    fake = DocTG([update(1, "transcript 30 nov app", at=NOW), update(2, "transcript banana", at=NOW)])
    b = BotCommands(St(), clock=lambda: NOW)
    assert b.poll_once(Notifier(St.config.alerts, fake)) == 2
    kind, name, text = fake.sent[0]
    assert (kind, name) == ("doc", "tips_2026-11-30.txt")
    assert text == tx.transcript(DAY, with_app=True, now=NOW) and "APP #44 · " in text
    assert fake.sent[1][0] == "msg" and "Not a day: banana" in fake.sent[1][1]
