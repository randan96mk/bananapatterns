"""🤖 The AI guard: a Tips review the guard refused for a passing reason is retried (every 10 minutes, 3 times at most,
the count on the ai_jobs row), the night batch picks up a review still missing (written once, Telegram once), and the
scheduler's tick gauge leaves out the time the model itself kept the box busy (queue jobs and every model call). No
network anywhere; the worker thread is not started (the tests drive `queue._run` themselves)."""

import time as _t
from datetime import datetime

import pytest

from backend.ai import client, guard
from backend.ai import queue as q
from backend.config import IST
from backend.database.models import get_db, now_ist
from backend.tips import ai4
from tests.test_ai_infra import St
from tests.test_tips_ai4 import GOOD, ai_cfg, closed_kite, mk
from tests.test_tips_kite_auto import pushed  # noqa: F401
from tests.tips_world import DAY, at

TRANSIENT = "app tick 2.3 s over 2 s"


class FakeTimer:
    """threading.Timer that only records its delay (nothing fires on its own)."""
    made: list = []

    def __init__(self, delay, fn):
        self.delay, self.fn, self.daemon = delay, fn, False
        FakeTimer.made.append(self)

    def start(self):
        pass

    def cancel(self):
        pass


@pytest.fixture(autouse=True)
def no_worker(monkeypatch):
    """No worker thread and no real timers: the tests pop the queue's line and run each job themselves."""
    FakeTimer.made = []
    monkeypatch.setattr(q.threading, "Timer", FakeTimer)
    monkeypatch.setattr(q, "_ensure_worker", lambda: None)
    q.clear("test setup")
    with guard._busy_lock:
        guard._busy.clear()
    guard.record_tick(120)
    yield
    q.clear("test teardown")
    with guard._busy_lock:
        guard._busy.clear()
    guard.record_tick(120)


def refuse(monkeypatch, why=TRANSIENT):
    monkeypatch.setattr(guard, "allowed", lambda kind, now=None, config=None, *a, **k: (False, why))


def allow(monkeypatch):
    monkeypatch.setattr(guard, "allowed", lambda kind, now=None, config=None, *a, **k: (True, "ok"))


def new_job(kind: str, key: str = "k") -> int:
    with get_db() as conn:
        return conn.execute("INSERT INTO ai_jobs (created, kind, key, status) VALUES (?, ?, ?, 'queued')",
                            (now_ist(), kind, key)).lastrowid


def drain(cfg) -> int:
    """Run every job waiting in the worker's line (what the worker thread would do); how many ran."""
    n = 0
    while True:
        try:
            job_id, config, fn = q._items.get_nowait()
        except q._q.Empty:
            return n
        q._items.task_done()
        q._run(job_id, config, fn)
        n += 1


# --- change 1: a Tips job refused for a passing reason is retried ---------------------------------------------------------

def test_tips_review_refused_waits_10_minutes_three_times_then_skips(monkeypatch):
    c = ai_cfg()
    refuse(monkeypatch)
    jid = new_job("tips_ai_review", "tips_ai_review:17:2026-11-17")
    ran = []
    for n in (1, 2, 3):
        q._run(jid, c, lambda: ran.append(1) or {})
        row = q._row(jid)
        assert row["status"] == "queued" and row["tries"] == n
        assert row["note"].startswith(f"waiting · {TRANSIENT} · retry {n} of 3 at ") and row["note"][-2:] in ("AM", "PM")
        assert FakeTimer.made[-1].delay == q.RETRY_TIPS_S == 600
    assert len(FakeTimer.made) == 3 and not ran
    q._run(jid, c, lambda: ran.append(1) or {})                                       # the 4th refusal
    row = q._row(jid)
    assert row["status"] == "skipped" and row["error"] == f"after 3 retries · {TRANSIENT}" and len(FakeTimer.made) == 3 and not ran


def test_retry_note_time_is_12_hour_ist(monkeypatch):
    c = ai_cfg()
    refuse(monkeypatch)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 11, 23, 15, 40, tzinfo=IST)
    monkeypatch.setattr(q, "datetime", Clock)
    jid = new_job("tips_ai_review")
    with get_db() as conn:
        conn.execute("UPDATE ai_jobs SET tries = 1, created = ? WHERE id = ?", ("2026-11-23T15:30:00+05:30", jid))
    q._run(jid, c, lambda: {})
    assert q._row(jid)["note"] == f"waiting · {TRANSIENT} · retry 2 of 3 at 3:50 PM"


def test_every_tips_kind_retries_a_permanent_refusal_skips_at_once_night_keeps_retry_s(monkeypatch):
    c = ai_cfg()
    refuse(monkeypatch)
    for kind in ("tips_ai_weekly", "tips_ai_grade", "tips_ai_preflight"):
        jid = new_job(kind)
        q._run(jid, c, lambda: {})
        assert q._row(jid)["status"] == "queued" and q._row(jid)["tries"] == 1 and FakeTimer.made[-1].delay == 600
    assert q.tips_kind("tips_ai_review") and not q.tips_kind("tips") and not q.tips_kind("night") and not q.tips_kind("ask")
    refuse(monkeypatch, "AI switched off")
    jid = new_job("tips_ai_review")
    q._run(jid, c, lambda: {})
    assert q._row(jid)["status"] == "skipped" and q._row(jid)["error"] == "AI switched off" and q._row(jid)["tries"] == 0
    refuse(monkeypatch)
    n = len(FakeTimer.made)
    jid = new_job("night")
    q._run(jid, c, lambda: {})
    row = q._row(jid)
    assert row["status"] == "queued" and row["note"] == f"waiting · {TRANSIENT}" and row["tries"] == 0
    assert len(FakeTimer.made) == n + 1 and FakeTimer.made[-1].delay == q.RETRY_S == 60.0
    jid = new_job("ask")                                                                # an ask answers at once
    q._run(jid, c, lambda: {})
    assert q._row(jid)["status"] == "skipped"


def test_tries_column_is_added_with_default_0():
    with get_db() as conn:
        cols = {r[1]: r for r in conn.execute("PRAGMA table_info(ai_jobs)")}
    assert "tries" in cols and str(cols["tries"][4]) == "0"
    assert q._row(new_job("x"))["tries"] == 0


# --- change 1: the night batch picks up the review still missing ------------------------------------------------------------

def test_a_refused_review_is_picked_up_by_the_night_hook_once_with_one_telegram(monkeypatch, pushed):  # noqa: F811
    from backend.alerts import jobs
    c = ai_cfg()
    h = mk(at("09:50"), kite=closed_kite(DAY))
    refuse(monkeypatch)
    ids = ai4.review_day(c, at("15:35"))                                               # the 3:35 PM day check
    assert len(ids) == 1
    for _ in range(4):                                                                   # refused, 3 retries, skipped
        drain(c)
        for t in FakeTimer.made:
            t.fn()
        FakeTimer.made = []
    with get_db() as conn:
        rows = [dict(r) for r in conn.execute("SELECT * FROM ai_jobs WHERE kind = 'tips_ai_review'")]
    assert [r["status"] for r in rows] == ["skipped"] and rows[0]["error"].startswith("after 3 retries")
    assert ai4.load(ids[0])["ok"] is None and pushed == []                              # no review, no Telegram yet

    allow(monkeypatch)
    monkeypatch.setattr(ai4, "GENERATE", lambda system, user: GOOD)
    calls = []
    real = ai4.review_day
    monkeypatch.setattr(ai4, "review_day", lambda *a, **k: calls.append((a, k)) or real(*a, **k))
    sch = jobs.Scheduler(St(c), notifier_factory=lambda cf: type("N", (), {"send": lambda *a, **k: False, "system": lambda *a, **k: None, "hold": None})())
    out = sch.run_ai_tips_review(at("18:31"))                                          # the night batch starts
    assert out["status"] == "ok" and out["queued"] == ids and len(calls) == 1 and calls[0][1] == {"notify": True}
    assert drain(c) == 1
    row = ai4.load(ids[0])
    assert row["ok"] == 1 and [x["label"] for x in row["lines_json"]["lines"]] == list(ai4.LABELS["review"])
    assert len(pushed) == 1 and f"#{h['id']}" in pushed[0]                              # the day's Telegram, once
    assert sch.run_ai_tips_review(at("19:00"))["queued"] == [] and drain(c) == 0 and len(pushed) == 1
    assert not ai4.send_review_day(c, DAY.isoformat(), at("19:01")) and len(pushed) == 1


def test_night_hook_past_midnight_uses_the_close_day_and_never_raises(monkeypatch):
    from backend.alerts import jobs
    c = ai_cfg()
    seen = []
    monkeypatch.setattr(ai4, "review_day", lambda config, now, notify=True: seen.append(now) or [])
    sch = jobs.Scheduler(St(c), notifier_factory=lambda cf: None)
    sch.run_ai_tips_review(datetime(2026, 11, 18, 1, 10, tzinfo=IST))
    assert seen[-1].date() == DAY and seen[-1].hour == 23
    sch.run_ai_tips_review(at("20:00"))
    assert seen[-1] == at("20:00")
    monkeypatch.setattr(ai4, "review_day", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    assert sch.run_ai_tips_review(at("20:00"))["status"] == "failed"
    c.ai.enabled = False
    assert sch.run_ai_tips_review(at("20:00")) == {"status": "off"}


def test_run_eod_calls_the_night_hook(monkeypatch):
    from backend.alerts import jobs
    c = ai_cfg()
    sch = jobs.Scheduler(St(c), notifier_factory=lambda cf: None)
    seen = []
    for name in ("run_ai_notes", "run_ai_why", "run_ai_suggest", "run_ai_view", "run_ai_week_story", "run_ai_tips_review"):
        monkeypatch.setattr(sch, name, lambda now, name=name: seen.append(name) or {"status": "ok"})
    monkeypatch.setattr(sch, "_run_eod", lambda now, force: {"status": "ok"})
    out = sch.run_eod(at("18:31"))
    assert seen[-1] == "run_ai_tips_review" and out["ai_tips_review"] == {"status": "ok"}


# --- change 2: the tick leaves out the model's own busy time -----------------------------------------------------------------

def test_record_tick_subtracts_the_busy_overlap_and_keeps_the_raw_figure():
    c = ai_cfg()
    t0 = _t.monotonic() - 2.3
    with guard._busy_lock:
        guard._busy.append([t0 + 0.1, t0 + 2.1])                                        # 2000 ms busy inside a 2300 ms tick
    guard.record_tick(2300, t0)
    ms = guard.server()["app_tick_ms"]
    assert abs(ms - 300) < 30 and guard.tick_raw_ms() == 2300.0
    srv = {"ram_free_gb": 10.0, "app_tick_ms": ms, "app_tick_raw_ms": guard.tick_raw_ms()}
    models = {"night": {"present": True}, "day": {"present": True}, "error": None}
    assert guard.allowed("tips_ai_review", at("15:40"), c, srv, models) == (True, "ok")
    assert guard.tick_text() == "tick 0.3 s (2.3 s raw, model busy)"
    guard.record_tick(2300)                                                             # no t0: the raw figure
    assert guard.server()["app_tick_ms"] == 2300.0 == guard.tick_raw_ms() and guard.tick_text() == "tick 2.3 s"
    srv = {"ram_free_gb": 10.0, "app_tick_ms": 2300.0, "app_tick_raw_ms": 2300.0}
    assert guard.allowed("tips_ai_review", at("15:40"), c, srv, models) == (False, "app tick 2.3 s over 2 s")
    srv = {"ram_free_gb": 10.0, "app_tick_ms": 2600.0, "app_tick_raw_ms": 4900.0}
    assert guard.allowed("tips_ai_review", at("15:40"), c, srv, models) == (False, "app tick 2.6 s over 2 s (4.9 s raw)")


def test_busy_intervals_union_open_interval_and_cap():
    t0 = _t.monotonic() - 3.0
    with guard._busy_lock:
        guard._busy.extend([[t0 + 0.5, t0 + 1.5], [t0 + 1.0, t0 + 2.0]])               # overlapping: 1.5 s, not 2 s
    assert abs(guard.busy_overlap_ms(t0, t0 + 3.0) - 1500) < 1
    assert abs(guard.busy_overlap_ms(t0 + 1.8, t0 + 3.0) - 200) < 1                    # clipped to the tick
    tok = guard.busy_begin()                                                            # still busy: counts up to now
    assert tok[1] is None and guard.busy_overlap_ms(tok[0] - 1.0) >= 0
    guard.busy_end(tok)
    assert tok[1] is not None
    for _ in range(15):
        guard.busy_end(guard.busy_begin())
    assert len(guard._busy) == guard.BUSY_KEEP == 10


def test_server_reports_both_ticks():
    t0 = _t.monotonic() - 2.3
    with guard._busy_lock:
        guard._busy.append([t0, t0 + 2.0])
    guard.record_tick(2300, t0)
    s = guard.server()
    assert s["app_tick_raw_ms"] == 2300.0 and s["app_tick_ms"] < 400 and s["app_tick_text"].endswith("(2.3 s raw, model busy)")


def test_queue_marks_the_model_busy_around_a_job(monkeypatch):
    c = ai_cfg()
    allow(monkeypatch)
    seen = []

    def work():
        seen.append([iv[:] for iv in guard._busy])
        return {"tokens": 1}
    jid = new_job("night")
    q._run(jid, c, work)
    assert q._row(jid)["status"] == "done"
    assert len(seen[0]) == 1 and seen[0][0][1] is None                                  # open while the job runs
    assert guard._busy[-1][1] is not None                                               # closed after
    jid = new_job("night", "boom")
    q._run(jid, c, lambda: (_ for _ in ()).throw(RuntimeError("x")))
    assert q._row(jid)["status"] == "failed" and all(iv[1] is not None for iv in guard._busy)


def test_client_generate_and_warm_mark_busy_around_the_http_call(monkeypatch):
    seen = []

    def fake_http(method, path, body=None, timeout=5, stream=False):
        seen.append((path, [iv[1] is None for iv in guard._busy]))
        if body.get("prompt") == "fail":
            raise client.AIError("no answer from /api/generate within 1 s")
        return '{"model": "m", "response": "hi", "eval_count": 3, "total_duration": 5000000}'
    monkeypatch.setattr(client, "_http", fake_http)
    r = client.generate("m", "p")
    assert r["text"] == "hi" and seen[-1] == ("/api/generate", [True])               # busy during the call
    assert all(iv[1] is not None for iv in guard._busy)                                 # not after
    client.warm("m")
    assert seen[-1][1] == [False, True] and all(iv[1] is not None for iv in guard._busy)
    with pytest.raises(client.AIError):
        client.generate("m", "fail")
    assert all(iv[1] is not None for iv in guard._busy) and len(guard._busy) == 3


def test_late_job_at_8_05_pm_after_the_evening_job_queues_the_missing_reviews_once(monkeypatch):
    """A 6:35 PM review refused at 6:35, 6:45, 6:55 and 7:05 is skipped; tips_ai_late (8:05 PM, after the evening job)
    queues it once more and records its run."""
    from backend.alerts import jobs
    c = ai_cfg()
    assert ai4.due(at("20:05"), c, {ai4.EVENING_JOB}, True) == [ai4.LATE_JOB]
    assert ai4.due(at("20:04"), c, {ai4.EVENING_JOB}, True) == []              # not before 8:05 PM
    assert ai4.due(at("20:05"), c, set(), True) == [ai4.EVENING_JOB]           # the evening job first
    assert ai4.due(at("20:05"), c, {ai4.EVENING_JOB, ai4.LATE_JOB}, True) == []  # once a day
    assert ai4.due(at("20:05"), c, {ai4.EVENING_JOB}, False) == []            # trading days only
    seen = []
    monkeypatch.setattr(ai4, "review_day", lambda config, now, notify=True: seen.append(now) or [7])
    sch = jobs.Scheduler(St(c), notifier_factory=lambda cf: None)
    out = sch.run_tips_ai_late(at("20:05"))
    assert out["status"] == "ok" and out["queued"] == [7] and seen == [at("20:05")]
    with get_db() as conn:
        row = conn.execute("SELECT status, message FROM job_runs WHERE job = ? ORDER BY id DESC", (ai4.LATE_JOB,)).fetchone()
    assert row and row["status"] == "ok" and "1 review(s) queued again" in row["message"]
