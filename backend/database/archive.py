"""🧹 Archive and vacuum: old rows of the fast-growing log tables MOVE to data/archive.db (next to the live DB);
nothing is ever deleted without its copy in the archive first. The one exception (the owner's rule): the Tips
screenshot files under data/tips_media are deleted after 2 days (backend/tips/vision.py sweep, daily and here); their
OCR text stays on the post forever.

`run(config, now)` ATTACHes the archive file, creates the same table shapes there (the live CREATE TABLE text) and,
per table in TABLES, moves the rows older than `maintenance.archive_days`:
  1. copy  (one transaction, batches of BATCH rows): INSERT OR IGNORE into the archive
  2. delete (one transaction, batches of BATCH rows): only live rows whose exact copy (key + time column) is now in
     the archive. Copy and delete are separate commits on purpose: SQLite does not make a commit across two ATTACHed
     files atomic in WAL mode, so a crash between them leaves at worst a row in both files (the next run finishes the
     move), never a row in neither.
Then `PRAGMA wal_checkpoint(TRUNCATE)` and, with `maintenance.vacuum`, VACUUM the live DB.

Kept in the live DB whatever their age: the latest job_runs row per job, ai_jobs still queued/running, sent_alerts not
sent yet (ok = 0, retried by the notifier) and the sent_alerts dedup keys that are not dated (e.g. near|... once per
base: archiving them could send the alert again). Read the archive back with:
    ATTACH 'data/archive.db' AS a;  SELECT * FROM a.options_chain_snap WHERE day = '2026-03-02';
"""

import json
import re
import sqlite3
import threading
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Optional

from backend.config import IST, WEEKDAYS, AppConfig, db_path
from backend.database.models import get_db, get_setting, now_ist, set_setting
from backend.logging_config.logger import setup_logger
from backend.timefmt import ampm

logger = setup_logger("archive")

JOB = "archive"
BATCH = 20000
LAST_KEY = "maintenance.last"           # app_settings: the last run's summary (GET /api/maintenance)

# table -> (time column, key columns that identify a row, SQL of rows kept whatever their age or None)
TABLES = {
    "options_chain_snap": ("day", ("id",), None),
    "tips_quotes": ("t", ("hint_id", "t"), None),
    "tips_ticks": ("at", ("hint_id", "at"), None),
    "tips_ai": ("at", ("id",), None),
    "tips_relay_map": ("at", ("channel", "src_id", "entry_hash"), None),
    "market_reads": ("at", ("id",), None),
    "ai_jobs": ("created", ("id",), "status IN ('queued', 'running')"),
    "job_runs": ("run_date", ("id",), "id IN (SELECT MAX(id) FROM main.job_runs GROUP BY job)"),
    "sent_alerts": ("sent_at", ("key",), "ok = 0 OR key NOT GLOB '[0-9][0-9][0-9][0-9]*'"),
    "crypto_candles": ("t", ("symbol", "tf", "t"), None),
    "crypto_signals": ("t", ("id",), "state = 'confirm_wait'"),
}
# ₿ tables whose time column is unix seconds (an INTEGER always sorts before TEXT in SQLite: the cutoff must be a number)
UNIX_TIME = ("crypto_candles", "crypto_signals")

# a table kept longer (or shorter) than maintenance.archive_days in the live DB (days): the Tips card's tick store and the Tips AI
# reads (tips_ai), 180 days; the relay's reply links (tips_relay_map), 2 days
TABLE_DAYS = {"tips_ticks": 180, "tips_ai": 180, "market_reads": 180, "tips_relay_map": 2}   # ↗ relay reply links: 2 days
# 📈 an archive copy made before a live CHECK widened (tips_ai kind 'market'): rebuilt in the archive with the live shape
# (renamed, created, copied, the old copy dropped only once every row is across) so the move never skips a row
WIDENED = {"tips_ai": "'market'"}

_lock = threading.Lock()


class Busy(RuntimeError):
    """An archive run is already going (POST /api/maintenance/archive answers 409)."""


def archive_path() -> Path:
    return db_path().parent / "archive.db"


def running() -> bool:
    return _lock.locked()


def _mb(p: Path) -> float:
    size = sum(f.stat().st_size for f in (p, p.with_name(p.name + "-wal")) if f.exists())
    return round(size / 1e6, 1)


def _cutoff(config: AppConfig, now: datetime, table: Optional[str] = None):
    if table in UNIX_TIME:                                 # ₿ crypto.archive_days (365), as unix seconds
        day = now.date() - timedelta(days=int(getattr(getattr(config, "crypto", None), "archive_days", 365)))
        return int(datetime(day.year, day.month, day.day, tzinfo=IST).timestamp())
    days = TABLE_DAYS.get(table or "", int(config.maintenance.archive_days))
    return (now.date() - timedelta(days=int(days))).isoformat()


def _ensure_table(conn, table: str, col: Optional[str] = None) -> list[str]:
    """The archive copy of `table` (same CREATE TABLE text, plus an index on the time column); columns added to the
    live table since are added to the archive too. Returns the live column names."""
    sql = conn.execute("SELECT sql FROM main.sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone()
    if not sql:
        return []
    create = re.sub(r"^\s*CREATE\s+TABLE\s+(IF\s+NOT\s+EXISTS\s+)?[\"`\[]?\w+[\"`\]]?",
                    f"CREATE TABLE IF NOT EXISTS a.{table}", sql[0], count=1, flags=re.I)
    old = conn.execute("SELECT sql FROM a.sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone()
    mark = WIDENED.get(table)
    if old and mark and mark in sql[0] and mark not in (old[0] or ""):
        cols = [r[1] for r in conn.execute(f"PRAGMA a.table_info({table})")]
        conn.execute(f"DROP INDEX IF EXISTS a.idx_arch_{table}_{col or TABLES[table][0]}")
        conn.execute(f"ALTER TABLE a.{table} RENAME TO {table}_pre_widen")
        conn.execute(create)
        names = ", ".join(f'"{c}"' for c in cols)
        conn.execute(f"INSERT INTO a.{table} ({names}) SELECT {names} FROM a.{table}_pre_widen")
        if conn.execute(f"SELECT COUNT(*) FROM a.{table}").fetchone()[0] >= conn.execute(f"SELECT COUNT(*) FROM a.{table}_pre_widen").fetchone()[0]:
            conn.execute(f"DROP TABLE a.{table}_pre_widen")
    conn.execute(create)
    col = col or TABLES[table][0]
    conn.execute(f"CREATE INDEX IF NOT EXISTS a.idx_arch_{table}_{col} ON {table}({col})")
    live = [r[1] for r in conn.execute(f"PRAGMA main.table_info({table})")]
    have = {r[1] for r in conn.execute(f"PRAGMA a.table_info({table})")}
    for r in conn.execute(f"PRAGMA main.table_info({table})").fetchall():
        if r[1] not in have:
            conn.execute(f"ALTER TABLE a.{table} ADD COLUMN \"{r[1]}\" {r[2] or ''}")
    return live


def _move(conn, table: str, cutoff: str) -> int:
    """Copy then delete the old rows of one table (see the module doc). Returns the rows removed from the live DB."""
    col, keys, keep = TABLES[table]
    cols = _ensure_table(conn, table)
    conn.commit()
    if not cols:
        return 0
    old = f"{col} < ?" + (f" AND NOT ({keep})" if keep else "")
    names = ", ".join(f'"{c}"' for c in cols)
    last = 0
    conn.execute("BEGIN IMMEDIATE")                      # 1. copy, one transaction, BATCH rows at a time
    try:
        while True:
            hi = conn.execute(f"SELECT MAX(r) FROM (SELECT rowid AS r FROM main.{table} WHERE {old} AND rowid > ? "
                              f"ORDER BY rowid LIMIT {BATCH})", (cutoff, last)).fetchone()[0]
            if hi is None:
                break
            conn.execute(f"INSERT OR IGNORE INTO a.{table} ({names}) SELECT {names} FROM main.{table} "
                         f"WHERE {old} AND rowid > ? AND rowid <= ?", (cutoff, last, hi))
            last = hi
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    same = " AND ".join(f"x.{k} IS m.{k}" for k in dict.fromkeys((*keys, col)))
    moved = 0
    conn.execute("BEGIN IMMEDIATE")                      # 2. delete only what the archive now holds, one transaction
    try:
        while True:
            n = conn.execute(f"DELETE FROM main.{table} WHERE rowid IN (SELECT m.rowid FROM main.{table} m WHERE m.{old} "
                             f"AND EXISTS (SELECT 1 FROM a.{table} x WHERE {same}) LIMIT {BATCH})", (cutoff,)).rowcount
            moved += n
            if n < BATCH:
                break
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return moved


def run(config: AppConfig, now: Optional[datetime] = None) -> dict:
    """Move the old rows, checkpoint, VACUUM; records a job_runs row and the summary. Raises Busy while one runs."""
    if not _lock.acquire(blocking=False):
        raise Busy("an archive run is already going")
    try:
        return _run(config, now or datetime.now(IST))
    finally:
        _lock.release()


def _run(config: AppConfig, now: datetime) -> dict:
    started, live, arch = now_ist(), db_path(), archive_path()
    cutoff = _cutoff(config, now)
    moved: dict[str, int] = {}
    conn = sqlite3.connect(str(live), timeout=30, isolation_level=None)   # explicit BEGIN / COMMIT below
    error, vacuumed = None, False
    try:
        conn.execute("PRAGMA busy_timeout=30000")
        conn.execute("ATTACH DATABASE ? AS a", (str(arch),))
        for table in TABLES:
            try:
                if table == "crypto_signals":             # ₿ the snapshot PNGs of the rows about to move go with them
                    snaps = [r[0] for r in conn.execute("SELECT png_path FROM main.crypto_signals WHERE t < ? AND state != 'confirm_wait' "
                                                        "AND png_path IS NOT NULL", (_cutoff(config, now, table),))]
                moved[table] = _move(conn, table, _cutoff(config, now, table))
                if table == "crypto_signals" and moved[table]:
                    _move_snaps(snaps)
            except sqlite3.Error as exc:                  # one table failing leaves the others (and its rows) alone
                logger.exception("Archive of %s failed", table)
                error = f"{table}: {exc}"
                moved[table] = 0
        conn.execute("DETACH DATABASE a")
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        if config.maintenance.vacuum:
            try:
                conn.execute("VACUUM")
                vacuumed = True
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            except sqlite3.Error as exc:
                logger.warning("VACUUM after the archive failed: %s", exc)
                error = error or f"vacuum: {exc}"
    finally:
        conn.close()
    total = sum(moved.values())
    try:                                                   # 📷 the one deletion of downloaded data: screenshots after 2 days
        from backend.tips import vision as vs
        media = vs.sweep(now)
    except Exception:
        logger.exception("Tips media sweep in the archive run failed")
        media = {"removed": 0}
    out = {"tips_media_removed": media.get("removed", 0), "at": now.isoformat(timespec="seconds"), "cutoff": cutoff, "moved_by_table": moved, "moved": total,
           "live_mb": _mb(live), "archive_mb": _mb(arch), "vacuumed": vacuumed,
           "archive_file": str(arch), "error": error}
    message = (f"moved {total} rows older than {cutoff} (" + ", ".join(f"{t} {n}" for t, n in moved.items())
               + f") · live {out['live_mb']} MB · archive {out['archive_mb']} MB" + (f" · {error}" if error else ""))
    with get_db() as c:
        c.execute("INSERT INTO job_runs (job, run_date, started_at, finished_at, status, message) VALUES (?, ?, ?, ?, ?, ?)",
                  (JOB, now.date().isoformat(), started, now_ist(), "partial" if error else "ok", message))
        set_setting(c, LAST_KEY, json.dumps(out))
    logger.info("Archive: %s", message)
    return out


def _move_snaps(paths: list) -> int:
    """₿ Move (never delete) archived detections' snapshot PNGs into data/crypto/snaps/archive/."""
    n = 0
    for p in paths:
        src = Path(p)
        if not src.is_file():
            continue
        dst = src.parent / "archive" / src.name
        dst.parent.mkdir(parents=True, exist_ok=True)
        src.replace(dst)
        n += 1
    return n


# --- schedule ------------------------------------------------------------------------------------------------------------

def _at(config: AppConfig) -> tuple[int, int, int]:
    m = config.maintenance
    h, _, mi = str(m.time).partition(":")
    return WEEKDAYS.index(str(m.day).lower()), int(h), int(mi)


def due(now: datetime, config: AppConfig, done: set) -> list[str]:
    """["archive"] on `maintenance.day` from `maintenance.time` until midnight, once that day (pure)."""
    m = config.maintenance
    if not m.enabled or JOB in done:
        return []
    wd, h, mi = _at(config)
    return [JOB] if now.weekday() == wd and (now.hour, now.minute) >= (h, mi) else []


def next_at(config: AppConfig, now: datetime, last: Optional[dict] = None) -> Optional[str]:
    """The next scheduled run (ISO, IST): this week's slot when still ahead or due and not yet run today, else next week."""
    if not config.maintenance.enabled:
        return None
    wd, h, mi = _at(config)
    day = now.date() + timedelta(days=(wd - now.weekday()) % 7)
    slot = datetime(day.year, day.month, day.day, h, mi, tzinfo=IST)
    ran_today = bool(last and str(last.get("at", ""))[:10] == now.date().isoformat())
    if slot < now and (day != now.date() or ran_today):
        slot += timedelta(days=7)
    return slot.isoformat(timespec="seconds")


# --- reading -------------------------------------------------------------------------------------------------------------

def last_run() -> Optional[dict]:
    with get_db() as conn:
        raw = get_setting(conn, LAST_KEY)
    return json.loads(raw) if raw else None


def status(config: AppConfig, now: Optional[datetime] = None) -> dict:
    """GET /api/maintenance: {last_run, moved_by_table, live_mb, archive_mb, next_at, running, settings}."""
    from dataclasses import asdict
    now = now or datetime.now(IST)
    last = last_run()
    label = None
    if last:
        try:
            t = datetime.fromisoformat(last["at"])
            label = f"{t:%a} {ampm(t)}"
        except (KeyError, ValueError):
            pass
    return {"last_run": last, "last_label": label, "moved_by_table": (last or {}).get("moved_by_table", {}),
            "moved": (last or {}).get("moved", 0), "live_mb": _mb(db_path()), "archive_mb": _mb(archive_path()),
            "next_at": next_at(config, now, last), "running": running(), "archive_file": str(archive_path()),
            "settings": asdict(config.maintenance)}


def health_row(config: AppConfig, today: Optional[date] = None) -> dict:
    """🩺 archive: green when it ran in the last 10 days (or never yet / switched off), amber when the last run is older."""
    today = today or datetime.now(IST).date()
    last = last_run()
    if not config.maintenance.enabled:
        return {"key": "archive", "name": "Archive", "ok": True, "warn": False, "state": "off",
                "detail": "weekly move of old log rows to data/archive.db", "at": last.get("at") if last else None}
    if not last:
        return {"key": "archive", "name": "Archive", "ok": True, "warn": False, "state": "not run yet",
                "detail": f"weekly, {config.maintenance.day.title()} {ampm(config.maintenance.time)}", "at": None}
    age = (today - date.fromisoformat(last["at"][:10])).days
    return {"key": "archive", "name": "Archive", "ok": True, "warn": age > 10,
            "state": f"{age} d ago · {last.get('moved', 0)} rows moved" if age else f"today · {last.get('moved', 0)} rows moved",
            "detail": f"live {last.get('live_mb')} MB · archive {last.get('archive_mb')} MB", "at": last["at"]}


# ₿ the v2 BTC scalper ("scalper · paper accounts") was removed (Dec 2026): its tables MOVE whole to the archive, once
SCALP2_TABLES = {"crypto_scalp_accounts": "id", "crypto_scalp_trades": "id", "crypto_scalp_skips": "t"}   # table -> indexed column
SCALP2_KEY = "migrated.scalp2_archive"


def _seed_pebuy_usd_inr(conn) -> None:
    """Account A's overridden USD → ₹ becomes the PE buyer's saved rule (only when the PE buyer has none saved yet)."""
    try:
        row = conn.execute("SELECT overrides_json FROM main.crypto_scalp_accounts WHERE id = 'A'").fetchone()
        v = float(json.loads(row[0] or "{}").get("usd_inr")) if row else None
    except (sqlite3.Error, TypeError, ValueError, AttributeError):
        return
    if v is None or not 50 <= v <= 200:
        return
    r = conn.execute("SELECT value FROM main.crypto_pe_config WHERE key = 'rules'").fetchone()
    try:
        saved = json.loads(r[0]) if r else {}
    except ValueError:
        saved = {}
    if not isinstance(saved, dict) or "usd_inr" in saved:
        return
    saved["usd_inr"] = v
    conn.execute("INSERT INTO main.crypto_pe_config (key, value, updated) VALUES ('rules', ?, strftime('%s','now')) "
                 "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated = excluded.updated", (json.dumps(saved),))
    logger.info("₿ PE buyer: USD → ₹ %s carried over from the removed scalper's account A", v)


def migrate_scalp2(live: Path) -> Optional[dict]:
    """Once (app_settings SCALP2_KEY): every row of the removed v2 scalper's tables is copied to archive.db (next to the
    live DB, same table names), checked row for row, and only then are the live tables dropped. Any failure: a warning,
    nothing dropped, tried again on the next start. Returns {table: rows archived}, or None when there was nothing to do."""
    return _move_whole(live, SCALP2_TABLES, SCALP2_KEY, "₿ removed scalper v2", _seed_pebuy_usd_inr, "crypto_scalp_accounts")


# 🧩 the old NIFTY options book (opening-range bias option buying, Dec 2026) was replaced by the NIFTY range breakout: its
# tables MOVE whole to the archive, once (the contracts and the chain snapshots stay: the new strategy uses them)
OPTIONS_BOOK_TABLES = {"options_trades": "day", "options_days": "day", "options_state": "id", "options_equity": "day"}
OPTIONS_BOOK_KEY = "migrated.options_book_archive"


def migrate_options_book(live: Path) -> Optional[dict]:
    """Once (app_settings OPTIONS_BOOK_KEY): the old options book's trades, days, state and equity rows are copied to
    archive.db (same table names), checked row for row, then the live tables are dropped. Read them back with
    ATTACH 'data/archive.db' AS a; SELECT * FROM a.options_trades. Same guarantees as migrate_scalp2."""
    return _move_whole(live, OPTIONS_BOOK_TABLES, OPTIONS_BOOK_KEY, "🧩 old options book")


def _move_whole(live: Path, tables: dict, key: str, label: str, prep=None, prep_table: Optional[str] = None) -> Optional[dict]:
    """Copy every row of `tables` (table -> the column the archive copy is indexed on) to archive.db, check each row is
    there, then drop the live tables and record `key`. `prep(conn)` runs first when `prep_table` exists (one transaction)."""
    live = Path(live)
    conn = sqlite3.connect(str(live), timeout=30, isolation_level=None)   # explicit BEGIN / COMMIT (ATTACH needs no open transaction)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA busy_timeout=30000")
        if get_setting(conn, key):
            return None
        have = [t for t in tables
                if conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (t,)).fetchone()]
        if have:
            if prep and prep_table in have:
                conn.execute("BEGIN IMMEDIATE")
                prep(conn)
                conn.execute("COMMIT")
            moved = {}
            conn.execute("ATTACH DATABASE ? AS a", (str(live.parent / "archive.db"),))
            try:
                conn.execute("BEGIN IMMEDIATE")
                try:
                    for t in have:
                        cols = _ensure_table(conn, t, tables[t])
                        names = ", ".join(f'"{c}"' for c in cols)
                        conn.execute(f"INSERT OR IGNORE INTO a.{t} ({names}) SELECT {names} FROM main.{t}")
                        missing = conn.execute(f"SELECT COUNT(*) FROM (SELECT {names} FROM main.{t} EXCEPT SELECT {names} FROM a.{t})").fetchone()[0]
                        if missing:
                            raise sqlite3.DatabaseError(f"{t}: {missing} row(s) not in the archive")
                        moved[t] = conn.execute(f"SELECT COUNT(*) FROM main.{t}").fetchone()[0]
                    conn.execute("COMMIT")
                except Exception:
                    conn.execute("ROLLBACK")
                    raise
            finally:
                conn.execute("DETACH DATABASE a")
            conn.execute("BEGIN IMMEDIATE")                # the copies are committed: now the live tables go
            for t in have:
                conn.execute(f"DROP TABLE IF EXISTS main.{t}")
            set_setting(conn, key, json.dumps(moved))
            conn.execute("COMMIT")
            logger.info("%s: moved to archive.db and dropped: %s", label, moved)
            return moved
        set_setting(conn, key, "{}")
        return None
    except Exception as exc:                               # never dropped without its copy; the next start tries again
        logger.warning("%s: archiving its tables failed (%s); kept in the live DB, retried next start", label, exc)
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        return None
    finally:
        conn.close()
