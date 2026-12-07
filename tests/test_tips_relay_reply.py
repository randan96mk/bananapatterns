"""↗ Tips relay keeps the reply link: a relayed post's forward id is stored per (channel, post, sha1 of the entry); a
reply post is forwarded as a reply to that forward, or (never relayed) as a cross-chat reply to the channel's post; any
error in the reply-forward falls back to the plain forward."""

import asyncio
import hashlib
from types import SimpleNamespace

from telethon.tl.functions.messages import ForwardMessagesRequest

from backend.database.models import get_db
from backend.tips import reader as rd

CHAN_PEER = SimpleNamespace(kind="input-channel")


class Tele:
    def __init__(self, fail_request=False):
        self.plain, self.requests, self.fail_request, self.next_id = [], [], fail_request, 900

    async def forward_messages(self, peer, m):
        self.next_id += 1
        self.plain.append((peer.name, m.id))
        return SimpleNamespace(id=self.next_id)

    async def get_input_entity(self, x):
        assert x == "chan-peer"
        return CHAN_PEER

    async def __call__(self, req):
        assert isinstance(req, ForwardMessagesRequest)
        if self.fail_request:
            raise RuntimeError("REPLY_TO_INVALID")
        self.next_id += 1
        self.requests.append(req)
        return SimpleNamespace(updates=[SimpleNamespace(message=SimpleNamespace(id=self.next_id))])


def post(mid, reply_to=None):
    return SimpleNamespace(id=mid, peer_id="chan-peer", message="x", media=None,
                           reply_to=SimpleNamespace(reply_to_msg_id=reply_to) if reply_to else None)


PEER = SimpleNamespace(name="@friend_one")


def relay(tele, m):
    return asyncio.run(rd._relay_one(tele, PEER, m, "chan", "@friend_one"))


def rows():
    with get_db() as conn:
        return [tuple(r) for r in conn.execute("SELECT channel, src_id, entry_hash, fwd_id FROM tips_relay_map ORDER BY src_id")]


H = hashlib.sha1(b"@friend_one").hexdigest()


def test_a_call_forwarded_stores_the_link_and_a_reply_chains_to_it():
    t = Tele()
    relay(t, post(101))
    assert t.plain == [("@friend_one", 101)] and rows() == [("chan", 101, H, 901)]
    relay(t, post(102, reply_to=101))
    req = t.requests[0]
    assert req.id == [102] and req.from_peer is CHAN_PEER and req.to_peer is PEER
    assert req.reply_to.reply_to_msg_id == 901 and req.reply_to.reply_to_peer_id is None
    assert len(t.plain) == 1
    relay(t, post(103, reply_to=102))                                # a reply to the reply chains too
    assert t.requests[1].reply_to.reply_to_msg_id == 902
    assert rows() == [("chan", 101, H, 901), ("chan", 102, H, 902), ("chan", 103, H, 903)]


def test_a_reply_whose_parent_was_never_relayed_replies_across_chats_to_the_channel_post():
    t = Tele()
    relay(t, post(205, reply_to=200))
    rt = t.requests[0].reply_to
    assert rt.reply_to_msg_id == 200 and rt.reply_to_peer_id is CHAN_PEER and t.plain == []


def test_the_reply_forward_raising_still_sends_the_plain_forward(caplog):
    t = Tele(fail_request=True)
    relay(t, post(101))
    relay(t, post(102, reply_to=101))
    assert t.plain == [("@friend_one", 101), ("@friend_one", 102)]
    lines = [r.getMessage() for r in caplog.records if "reply-forward failed" in r.getMessage()]
    assert len(lines) == 1 and "@friend_one" not in lines[0]
    assert [r[1] for r in rows()] == [101, 102]


def test_a_non_reply_post_is_the_plain_forward_unchanged():
    t = Tele()
    relay(t, post(300))
    assert t.plain == [("@friend_one", 300)] and t.requests == []
    assert all("friend" not in str(r) for r in rows())              # only the hash is stored
