"""🧹 Archive and vacuum: old log rows MOVE to data/archive.db (never deleted), the rest stays."""

import sqlite3
import threading
from datetime import datetime, timedelta

import pytest

from backend.config import IST, AppConfig
from backend.database import archive
from backend.database.models import get_db
from tests.test_api import api  # noqa: F401  (the app fixture)

NOW = datetime(2026, 11, 15, 3, 5, tzinfo=IST)          # a Sunday, 3:05 AM
OLD = (NOW - timedelta(days=200)).date().isoformat()     # past the 120-day cutoff
NEW = (NOW - timedelta(days=10)).date().isoformat()


def _seed(now=NOW):
    OLD = (now - timedelta(days=200)).date().isoformat()
    NEW = (now - timedelta(days=10)).date().isoformat()
    with get_db() as conn:
        for day in (OLD, NEW):
            for i in range(3):
                conn.execute("INSERT INTO options_chain_snap (ts, day, kind, expiry, strike, type, ltp) VALUES (?, ?, 'live', ?, ?, 'CE', 1)",
                             (f"{day}T10:0{i}:00+05:30", day, day, 24000 + i))
            conn.execute("INSERT INTO tips_quotes (hint_id, t, ltp) VALUES (1, ?, 5)", (f"{day}T10:00:00+05:30",))
            conn.execute("INSERT INTO ai_jobs (created, kind, key, status) VALUES (?, 'night', ?, 'done')", (f"{day}T20:00:00+05:30", day))
            conn.execute("INSERT INTO sent_alerts (key, sent_at, kind, text, ok) VALUES (?, ?, 'breakout', 'x', 1)",
                         (f"{day}|bases|ABC|breakout", f"{day}T18:30:00+05:30"))
        conn.execute("INSERT INTO ai_jobs (created, kind, key, status) VALUES (?, 'night', 'stuck', 'queued')", (f"{OLD}T20:00:00+05:30",))
        conn.execute("INSERT INTO sent_alerts (key, sent_at, kind, text, ok) VALUES (?, ?, 'breakout', 'x', 0)",
                     (f"{OLD}|bases|FAIL|breakout", f"{OLD}T18:30:00+05:30"))      # never sent: stays
        conn.execute("INSERT INTO sent_alerts (key, sent_at, kind, text, ok) VALUES ('near|bases|XYZ|100.0', ?, 'near', 'x', 1)",
                     (f"{OLD}T18:30:00+05:30",))                                       # once-per-base dedup: stays
        for job, day in (("eod", OLD), ("eod", NEW), ("weekly", OLD)):                # weekly: only an old row, the latest
            conn.execute("INSERT INTO job_runs (job, run_date, started_at, status) VALUES (?, ?, ?, 'ok')", (job, day, f"{day}T18:00:00"))


def _count(table, db=None):
    if db:
        c = sqlite3.connect(str(db))
        try:
            return c.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        finally:
            c.close()
    with get_db() as conn:
        return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def test_old_rows_move_young_stay_and_the_archive_gets_them():
    _seed()
    r = archive.run(AppConfig(), NOW)
    assert r["moved_by_table"] == {"options_chain_snap": 3, "tips_quotes": 1, "tips_ticks": 0, "tips_ai": 0, "tips_relay_map": 0, "market_reads": 0, "ai_jobs": 1, "job_runs": 1, "sent_alerts": 1,
                                   "crypto_candles": 0, "crypto_signals": 0}   # ₿ archived too (nothing that old here)
    assert r["moved"] == 7 and r["error"] is None and r["vacuumed"] is True
    with get_db() as conn:
        assert {x[0] for x in conn.execute("SELECT DISTINCT day FROM options_chain_snap")} == {NEW}
        assert [x[0] for x in conn.execute("SELECT key FROM ai_jobs ORDER BY id")] == [NEW, "stuck"]   # queued stays
        keys = {x[0] for x in conn.execute("SELECT key FROM sent_alerts")}
        assert keys == {f"{NEW}|bases|ABC|breakout", f"{OLD}|bases|FAIL|breakout", "near|bases|XYZ|100.0"}
        runs = {(x[0], x[1]) for x in conn.execute("SELECT job, run_date FROM job_runs WHERE job != 'archive'")}
        assert runs == {("eod", NEW), ("weekly", OLD)}                                 # the latest row per job stays
    db = archive.archive_path()
    assert db.exists() and db.parent == archive.db_path().parent
    assert _count("options_chain_snap", db) == 3 and _count("tips_quotes", db) == 1 and _count("sent_alerts", db) == 1
    assert _count("job_runs", db) == 1 and _count("ai_jobs", db) == 1
    c = sqlite3.connect(str(db))
    try:
        assert c.execute("SELECT strike FROM options_chain_snap ORDER BY strike").fetchall() == [(24000,), (24001,), (24002,)]
    finally:
        c.close()


def test_second_run_is_idempotent_and_nothing_is_lost():
    _seed()
    total = sum(_count(t) for t in archive.TABLES)
    archive.run(AppConfig(), NOW)
    again = archive.run(AppConfig(), NOW)
    assert again["moved"] == 0
    db = archive.archive_path()
    live_after = sum(_count(t) for t in archive.TABLES) - 2      # the two archive job_runs rows the runs added
    assert live_after + sum(_count(t, db) for t in archive.TABLES) == total


def test_a_half_finished_move_is_completed_without_duplicates():
    """A crash after the copy but before the delete leaves the rows in both files: the next run deletes the live copy only."""
    _seed()
    archive.run(AppConfig(), NOW)
    with get_db() as conn:                                          # put one archived row back, as if its delete never ran
        conn.execute("INSERT INTO tips_quotes (hint_id, t, ltp) VALUES (1, ?, 5)", (f"{OLD}T10:00:00+05:30",))
    r = archive.run(AppConfig(), NOW)
    assert r["moved_by_table"]["tips_quotes"] == 1 and _count("tips_quotes", archive.archive_path()) == 1


def test_respects_archive_days_and_vacuum_off():
    _seed()
    cfg = AppConfig()
    cfg.maintenance.archive_days = 365
    cfg.maintenance.vacuum = False
    r = archive.run(cfg, NOW)
    assert r["moved"] == 0 and r["vacuumed"] is False


def test_busy_while_running():
    archive._lock.acquire()
    try:
        with pytest.raises(archive.Busy):
            archive.run(AppConfig(), NOW)
    finally:
        archive._lock.release()


def test_due_once_a_week_at_the_set_time():
    cfg = AppConfig()
    sun = NOW.replace(hour=2, minute=59)
    assert archive.due(sun, cfg, set()) == []
    assert archive.due(sun.replace(hour=3, minute=0), cfg, set()) == ["archive"]
    assert archive.due(sun.replace(hour=22), cfg, set()) == ["archive"]                # missed: catches up that day
    assert archive.due(sun.replace(hour=4), cfg, {"archive"}) == []                     # once
    assert archive.due(sun + timedelta(days=1), cfg, set()) == []                       # Monday
    cfg.maintenance.enabled = False
    assert archive.due(sun.replace(hour=4), cfg, set()) == []
    cfg.maintenance.enabled, cfg.maintenance.day, cfg.maintenance.time = True, "monday", "01:30"
    assert archive.due((sun + timedelta(days=1)).replace(hour=1, minute=30), cfg, set()) == ["archive"]
    assert archive.next_at(AppConfig(), sun) == "2026-11-15T03:00:00+05:30"
    assert archive.next_at(AppConfig(), sun.replace(hour=5), {"at": "2026-11-15T03:00:00+05:30"}) == "2026-11-22T03:00:00+05:30"


def test_scheduler_runs_the_job_and_records_it(monkeypatch):
    from backend.alerts.jobs import Scheduler

    class St:
        config = AppConfig()
    _seed()
    s = Scheduler(St())
    out = s.run_archive(NOW)
    assert out["status"] == "ok" and out["moved"] == 7
    assert "archive" in Scheduler.done_today(NOW.date())
    with get_db() as conn:
        msg = conn.execute("SELECT message FROM job_runs WHERE job = 'archive'").fetchone()[0]
    assert "moved 7 rows" in msg and "options_chain_snap 3" in msg and "archive" in msg and "MB" in msg


def test_settings_section_and_validation():
    cfg = AppConfig()
    assert cfg.section("maintenance").archive_days == 120 and cfg.maintenance.vacuum is True
    assert cfg.maintenance.day == "sunday" and cfg.maintenance.time == "03:00" and cfg.maintenance.enabled is True
    with pytest.raises(ValueError):
        cfg.update_section("maintenance", {"day": "funday"})
    with pytest.raises(ValueError):
        cfg.update_section("maintenance", {"time": "25:00"})
    assert cfg.maintenance.day == "sunday" and cfg.maintenance.time == "03:00"     # rolled back
    assert cfg.update_section("maintenance", {"day": "Saturday"})["day"] == "saturday"


def test_health_row():
    from backend.engine import health
    row = {c["key"]: c for c in health.checks(AppConfig(), has_token=False)}["archive"]
    assert row["ok"] and not row["warn"] and row["state"] == "not run yet"
    archive.run(AppConfig(), NOW)
    assert archive.health_row(AppConfig(), NOW.date() + timedelta(days=3))["warn"] is False
    old = archive.health_row(AppConfig(), NOW.date() + timedelta(days=11))
    assert old["warn"] is True and "11 d ago" in old["state"]


def test_api_status_run_and_409(api):  # noqa: F811
    tc, routes = api
    _seed(datetime.now(IST))
    s = tc.get("/api/maintenance").json()
    assert s["last_run"] is None and s["settings"]["archive_days"] == 120 and s["next_at"] and s["running"] is False
    r = tc.post("/api/maintenance/archive")
    assert r.status_code == 200 and r.json()["moved"] == 7          # the cutoff is from today: the 200-day-old rows go
    s = tc.get("/api/maintenance").json()
    assert s["last_run"]["moved"] == 7 and s["moved_by_table"]["options_chain_snap"] == 3
    assert s["archive_mb"] > 0 and s["live_mb"] > 0
    started, release = threading.Event(), threading.Event()

    def slow(config, now):
        started.set()
        release.wait(5)
        return {}
    import backend.database.archive as mod
    orig = mod._run
    mod._run = slow
    try:
        t = threading.Thread(target=lambda: mod.run(AppConfig()))
        t.start()
        started.wait(5)
        assert tc.post("/api/maintenance/archive").status_code == 409
        assert tc.get("/api/maintenance").json()["running"] is True
        release.set()
        t.join(5)
    finally:
        mod._run = orig


# --- ₿ the removed v2 scalper: its three tables move whole to archive.db, once --------------------------------------------------

SCALP2_SHAPES = (
    "CREATE TABLE crypto_scalp_accounts (id TEXT PRIMARY KEY, name TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 0, overrides_json TEXT, created REAL)",
    "CREATE TABLE crypto_scalp_trades (id INTEGER PRIMARY KEY AUTOINCREMENT, account TEXT NOT NULL, symbol TEXT NOT NULL, timeframe TEXT NOT NULL, "
    "side TEXT NOT NULL, net_usd REAL, state TEXT NOT NULL DEFAULT 'order')",
    "CREATE TABLE crypto_scalp_skips (id INTEGER PRIMARY KEY AUTOINCREMENT, account TEXT NOT NULL, t INTEGER NOT NULL, timeframe TEXT NOT NULL, "
    "reason TEXT NOT NULL, cost_r REAL)",
)


def test_scalp2_tables_move_to_the_archive_once(tmp_db):
    from backend.crypto import pebuy as pb
    with get_db() as conn:
        conn.execute("DELETE FROM app_settings WHERE key = ?", (archive.SCALP2_KEY,))   # a DB from before the removal
        for sql in SCALP2_SHAPES:
            conn.execute(sql)
        conn.executemany("INSERT INTO crypto_scalp_accounts VALUES (?, ?, 0, ?, 1)", [("A", "5m account", '{"usd_inr": 88.5}'), ("B", "15m account", "{}")])
        conn.executemany("INSERT INTO crypto_scalp_trades (account, symbol, timeframe, side, net_usd, state) VALUES (?, 'BTCUSD', ?, ?, ?, 'closed')",
                         [("A", "5m", "long", 1.5), ("A", "5m", "short", None), ("B", "15m", "long", -2.0)])
        conn.executemany("INSERT INTO crypto_scalp_skips (account, t, timeframe, reason, cost_r) VALUES (?, ?, '5m', 'cost', ?)", [("A", 100, 0.4), ("B", 200, None)])
    arch = tmp_db.parent / "archive.db"
    arch.mkdir()                                            # the archive cannot be opened: nothing is dropped, retried later
    assert archive.migrate_scalp2(tmp_db) is None
    assert _count("crypto_scalp_trades") == 3 and _count("crypto_scalp_accounts") == 2
    with get_db() as conn:
        assert conn.execute("SELECT 1 FROM app_settings WHERE key = ?", (archive.SCALP2_KEY,)).fetchone() is None
    arch.rmdir()
    assert archive.migrate_scalp2(tmp_db) == {"crypto_scalp_accounts": 2, "crypto_scalp_trades": 3, "crypto_scalp_skips": 2}
    with get_db() as conn:
        assert not conn.execute("SELECT name FROM sqlite_master WHERE name LIKE 'crypto_scalp_accounts' OR name LIKE 'crypto_scalp_trades' "
                                "OR name LIKE 'crypto_scalp_skips'").fetchall()
    assert (_count("crypto_scalp_accounts", arch), _count("crypto_scalp_trades", arch), _count("crypto_scalp_skips", arch)) == (2, 3, 2)
    c = sqlite3.connect(str(arch))
    try:
        assert c.execute("SELECT overrides_json FROM crypto_scalp_accounts WHERE id = 'A'").fetchone()[0] == '{"usd_inr": 88.5}'
        assert c.execute("SELECT net_usd FROM crypto_scalp_trades ORDER BY id").fetchall() == [(1.5,), (None,), (-2.0,)]
    finally:
        c.close()
    assert pb.rules()["usd_inr"] == 88.5 and pb.usd_inr() == 88.5      # account A's USD → ₹ carried over to the PE buyer
    assert archive.migrate_scalp2(tmp_db) is None                     # once
    from backend.database.models import init_db
    init_db()                                                          # a restart: no tables come back, the archive is untouched
    assert _count("crypto_scalp_trades", arch) == 3


def test_scalp2_usd_inr_not_seeded_over_a_saved_pebuy_rule(tmp_db):
    from backend.crypto import pebuy as pb
    pb.save_rules({"usd_inr": 90})
    with get_db() as conn:
        conn.execute("DELETE FROM app_settings WHERE key = ?", (archive.SCALP2_KEY,))
        conn.execute(SCALP2_SHAPES[0])
        conn.execute("INSERT INTO crypto_scalp_accounts VALUES ('A', '5m account', 0, '{\"usd_inr\": 80}', 1)")
    assert archive.migrate_scalp2(tmp_db) == {"crypto_scalp_accounts": 1}
    assert pb.rules()["usd_inr"] == 90


OPTIONS_BOOK_SHAPES = (
    "CREATE TABLE options_days (day TEXT PRIMARY KEY, payload TEXT NOT NULL)",
    "CREATE TABLE options_trades (id INTEGER PRIMARY KEY AUTOINCREMENT, day TEXT NOT NULL, payload TEXT NOT NULL)",
    "CREATE TABLE options_state (id INTEGER PRIMARY KEY, payload TEXT NOT NULL)",
    "CREATE TABLE options_equity (day TEXT PRIMARY KEY, equity REAL NOT NULL, gross REAL NOT NULL, nifty REAL)",
)


def test_old_options_book_tables_move_to_the_archive_once(tmp_db):
    """🧩 The NIFTY range breakout replaced the old options book: its trades, days, state and equity rows are copied to
    archive.db, checked, then the live tables dropped (once; never deleted); the contracts and chain snapshots stay."""
    with get_db() as conn:
        conn.execute("DELETE FROM app_settings WHERE key = ?", (archive.OPTIONS_BOOK_KEY,))    # a DB from before the change
        for sql in OPTIONS_BOOK_SHAPES:
            conn.execute(sql)
        conn.executemany("INSERT INTO options_trades (day, payload) VALUES (?, ?)", [("2026-11-17", '{"net": -583.0}'), ("2026-11-18", '{"net": 1200.0}')])
        conn.executemany("INSERT INTO options_days (day, payload) VALUES (?, ?)", [("2026-11-17", "{}"), ("2026-11-18", "{}"), ("2026-11-19", "{}")])
        conn.execute("INSERT INTO options_state (id, payload) VALUES (1, '{\"capital\": 300000}')")
        conn.execute("INSERT INTO options_equity (day, equity, gross, nifty) VALUES ('2026-11-18', 300617.0, 300617.0, 25100.0)")
        conn.execute("INSERT INTO options_contracts VALUES ('2026-11-18', '2026-11-25', 25000, 'CE', 1, 'NIFTY26NOV25000CE', 75)")
    arch = tmp_db.parent / "archive.db"
    arch.mkdir()                                            # the archive cannot be opened: nothing is dropped, retried later
    assert archive.migrate_options_book(tmp_db) is None and _count("options_trades") == 2
    arch.rmdir()
    assert archive.migrate_options_book(tmp_db) == {"options_trades": 2, "options_days": 3, "options_state": 1, "options_equity": 1}
    with get_db() as conn:
        left = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name LIKE 'options%'")}
    assert left == {"options_contracts", "options_chain_snap"} and _count("options_contracts") == 1
    assert (_count("options_trades", arch), _count("options_days", arch), _count("options_state", arch), _count("options_equity", arch)) == (2, 3, 1, 1)
    c = sqlite3.connect(str(arch))
    try:
        assert c.execute("SELECT day, payload FROM options_trades ORDER BY id").fetchall() == [("2026-11-17", '{"net": -583.0}'), ("2026-11-18", '{"net": 1200.0}')]
    finally:
        c.close()
    assert archive.migrate_options_book(tmp_db) is None                # once
    from backend.database.models import init_db
    init_db()                                                          # a restart: no old tables come back, the archive is untouched
    assert _count("options_trades", arch) == 2
    with get_db() as conn:
        assert not conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'options_trades'").fetchone()
