"""↗ Tips relay: a call is forwarded as-is (its forward id stored per channel, post, sha1 of the entry); a reply post is
sent as a COPY: "↪ <channel title>", the "#<card> · <n>" tag, the post's text (entities shifted), its media, as a reply
to the parent's relayed message (no relayed parent: no reply_to, a quote line when the parent's text is known); any
error in the copy falls back to the plain forward."""

import asyncio
import hashlib
from types import SimpleNamespace

from telethon.tl.types import MessageEntityBold, MessageEntityItalic

from backend.database.models import get_db
from backend.tips import reader as rd

TITLE = "Index Options Buying with Aakanksha"
HEAD = f"↪ {TITLE}\n"


class Tele:
    def __init__(self, fail_send=False):
        self.plain, self.sent, self.fail_send, self.next_id = [], [], fail_send, 900

    async def forward_messages(self, peer, m):
        self.next_id += 1
        self.plain.append((peer.name, m.id))
        return SimpleNamespace(id=self.next_id)

    async def get_entity(self, x):
        assert x == "chan-peer"
        return SimpleNamespace(title=TITLE)

    async def send_message(self, peer, text, file=None, formatting_entities=None, reply_to=None):
        if self.fail_send:
            raise RuntimeError("CHAT_WRITE_FORBIDDEN")
        self.next_id += 1
        self.sent.append(SimpleNamespace(peer=peer, text=text, file=file, entities=formatting_entities or [], reply_to=reply_to))
        return SimpleNamespace(id=self.next_id)


def post(mid, reply_to=None, text="x", media=None, entities=None):
    return SimpleNamespace(id=mid, peer_id="chan-peer", message=text, media=media, entities=entities,
                           reply_to=SimpleNamespace(reply_to_msg_id=reply_to) if reply_to else None)


def stored(mid, text, hint_id=None, kind="follow_up"):
    with get_db() as conn:
        conn.execute("INSERT INTO tips_posts (channel, post_id, posted_at, text, kind, hint_id, created) VALUES (?, ?, ?, ?, ?, ?, ?)",
                     ("chan", mid, "2026-12-08T09:26:00+05:30", text, kind, hint_id, "2026-12-08T09:26:00+05:30"))


PEER = SimpleNamespace(name="@friend_one")


def relay(tele, m, hint_id=None):
    return asyncio.run(rd._relay_one(tele, PEER, m, "chan", "@friend_one", hint_id))


def rows():
    with get_db() as conn:
        return [tuple(r) for r in conn.execute("SELECT channel, src_id, entry_hash, fwd_id, hint_id, seq FROM tips_relay_map ORDER BY src_id")]


H = hashlib.sha1(b"@friend_one").hexdigest()


def test_a_call_is_forwarded_and_its_replies_are_tagged_copies_that_chain():
    t = Tele()
    relay(t, post(101), 82)
    assert t.plain == [("@friend_one", 101)] and rows() == [("chan", 101, H, 901, None, None)]
    ents = [MessageEntityItalic(offset=0, length=1)]
    relay(t, post(102, reply_to=101, text="3 lots", entities=ents), 82)
    s = t.sent[0]
    assert s.reply_to == 901 and s.peer is PEER and s.file is None
    assert s.text == HEAD + "#82 · 1 3 lots"
    prefix = len((HEAD + "#82 · 1 ").encode("utf-16-le")) // 2
    bold, it = s.entities
    assert isinstance(bold, MessageEntityBold) and (bold.offset, bold.length) == (len(HEAD), len("#82 · 1"))
    assert isinstance(it, MessageEntityItalic) and (it.offset, it.length) == (prefix, 1)
    assert ents[0].offset == 0                                         # the post's own entity is not mutated
    relay(t, post(104, reply_to=101, text="add 3 lots"), 82)          # a second follow-up to the call
    assert t.sent[1].text.startswith(HEAD + "#82 · 2 ") and t.sent[1].reply_to == 901
    relay(t, post(105, reply_to=104, text="111 active"), 82)          # a reply to the reply: same card, next n, chains
    assert t.sent[2].text == HEAD + "#82 · 3 111 active" and t.sent[2].reply_to == 903
    assert len(t.plain) == 1
    assert rows()[1:] == [("chan", 102, H, 902, 82, 1), ("chan", 104, H, 903, 82, 2), ("chan", 105, H, 904, 82, 3)]


def test_the_card_id_is_read_from_the_tips_store_when_not_passed():
    stored(102, "3 lots", hint_id=83)
    t = Tele()
    relay(t, post(101))
    relay(t, post(102, reply_to=101, text="3 lots"))
    assert t.sent[0].text == HEAD + "#83 · 1 3 lots"


def test_a_reply_whose_parent_was_never_relayed_has_no_reply_to_and_quotes_the_parent():
    stored(200, "buy sensex 84000 pe above 520+ " + "y" * 60, hint_id=83, kind="hint")
    t = Tele()
    relay(t, post(205, reply_to=200, text="not active , avoid"), 83)
    s = t.sent[0]
    quote = "› " + ("buy sensex 84000 pe above 520+ " + "y" * 60)[:60] + "…\n"
    assert s.reply_to is None and s.text == HEAD + quote + "#83 · 1 not active , avoid" and t.plain == []
    relay(t, post(206, reply_to=199, text="ok"), 83)                  # parent unknown too: no quote
    assert t.sent[1].text == HEAD + "#83 · 2 ok"


def test_the_copy_raising_still_sends_the_plain_forward(caplog):
    t = Tele(fail_send=True)
    relay(t, post(101), 82)
    relay(t, post(102, reply_to=101), 82)
    assert t.plain == [("@friend_one", 101), ("@friend_one", 102)]
    lines = [r.getMessage() for r in caplog.records if "reply copy failed" in r.getMessage()]
    assert lines == ["Tips relay reply copy failed (RuntimeError); sent as a plain forward"]
    assert [r[1] for r in rows()] == [101, 102]


def test_a_media_reply_is_copied_with_its_file():
    photo = SimpleNamespace(kind="photo")
    t = Tele()
    relay(t, post(101), 82)
    relay(t, post(102, reply_to=101, text="chart", media=photo), 82)
    assert t.sent[0].file is photo and t.plain == [("@friend_one", 101)]


def test_a_reply_without_a_card_has_no_tag():
    t = Tele()
    relay(t, post(101))
    relay(t, post(102, reply_to=101, text="good morning"))
    s = t.sent[0]
    assert s.text == HEAD + "good morning" and s.entities == [] and s.reply_to == 901
    assert rows()[1] == ("chan", 102, H, 902, None, None)


def test_a_non_reply_post_is_the_plain_forward_unchanged():
    t = Tele()
    relay(t, post(300))
    assert t.plain == [("@friend_one", 300)] and t.sent == []
    assert all("friend" not in str(r) for r in rows())              # only the hash is stored
