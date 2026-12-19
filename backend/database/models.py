"""SQLite (WAL) schema and data-access helpers."""

import json
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Iterable, Optional

from backend.config import IST, db_path


def now_ist() -> str:
    return datetime.now(IST).isoformat(timespec="seconds")


def get_connection(path: Optional[str] = None) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path or db_path()), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=30000")
    return conn


@contextmanager
def get_db(path: Optional[str] = None):
    conn = get_connection(path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


SCHEMA = """
CREATE TABLE IF NOT EXISTS app_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS system_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT NOT NULL,
    level TEXT NOT NULL,
    source TEXT NOT NULL,
    message TEXT NOT NULL,
    details TEXT
);
CREATE INDEX IF NOT EXISTS idx_logs_timestamp ON system_logs(timestamp);

-- Kite instruments dump (NSE EQ + indices). Refreshed daily; tokens can change.
CREATE TABLE IF NOT EXISTS instruments (
    instrument_token INTEGER PRIMARY KEY,
    exchange_token INTEGER,
    tradingsymbol TEXT NOT NULL,
    name TEXT,
    exchange TEXT NOT NULL,
    segment TEXT NOT NULL,
    instrument_type TEXT,
    tick_size REAL,
    lot_size INTEGER,
    fetched_on TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_instr_symbol ON instruments(segment, tradingsymbol);

-- Dated index membership snapshots (avoid survivorship bias in backtests).
CREATE TABLE IF NOT EXISTS universe_snapshots (
    snapshot_date TEXT NOT NULL,
    index_name TEXT NOT NULL,
    symbol TEXT NOT NULL,
    company TEXT,
    industry TEXT,
    series TEXT,
    isin TEXT,
    PRIMARY KEY (snapshot_date, index_name, symbol)
);

-- Adjusted daily OHLCV from Kite. date = trading date (YYYY-MM-DD, IST).
CREATE TABLE IF NOT EXISTS candles_daily (
    instrument_token INTEGER NOT NULL,
    date TEXT NOT NULL,
    open REAL NOT NULL,
    high REAL NOT NULL,
    low REAL NOT NULL,
    close REAL NOT NULL,
    volume INTEGER NOT NULL,
    PRIMARY KEY (instrument_token, date)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS ingest_status (
    instrument_token INTEGER PRIMARY KEY,
    tradingsymbol TEXT NOT NULL,
    first_date TEXT,
    last_date TEXT,
    bars INTEGER NOT NULL DEFAULT 0,
    last_full_fetch TEXT,
    last_incremental TEXT,
    last_error TEXT,
    last_error_at TEXT,
    updated_at TEXT NOT NULL
);

-- Stage of each stock per as-of date (rows only for stocks in some stage).
CREATE TABLE IF NOT EXISTS scan_results (
    as_of TEXT NOT NULL,
    screen TEXT NOT NULL,
    symbol TEXT NOT NULL,
    stage TEXT NOT NULL,
    payload TEXT NOT NULL,
    PRIMARY KEY (as_of, screen, symbol)
);
CREATE INDEX IF NOT EXISTS idx_scan_stage ON scan_results(as_of, screen, stage);

-- What changed since the previous close (stage moves), per as-of date.
CREATE TABLE IF NOT EXISTS scan_changes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    as_of TEXT NOT NULL,
    screen TEXT NOT NULL,
    symbol TEXT NOT NULL,
    kind TEXT NOT NULL,
    text TEXT NOT NULL,
    change_pct REAL,
    close REAL
);
CREATE INDEX IF NOT EXISTS idx_changes_asof ON scan_changes(as_of, screen);

-- Per-stock metrics on each as-of date (every scanned stock, not only staged ones).
CREATE TABLE IF NOT EXISTS stock_metrics (
    as_of TEXT NOT NULL,
    symbol TEXT NOT NULL,
    rs INTEGER,
    rs_score REAL,
    industry TEXT,
    industry_rank INTEGER,
    industry_of INTEGER,
    tt_passed INTEGER NOT NULL,
    tt_of INTEGER NOT NULL,
    payload TEXT NOT NULL,
    PRIMARY KEY (as_of, symbol)
);

CREATE TABLE IF NOT EXISTS scan_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    as_of TEXT NOT NULL,
    ran_at TEXT NOT NULL,
    scanned INTEGER NOT NULL,
    stale INTEGER NOT NULL,
    counts TEXT NOT NULL,
    config TEXT NOT NULL
);

-- Telegram alerts already sent (dedup key) and what was sent.
CREATE TABLE IF NOT EXISTS sent_alerts (
    key TEXT PRIMARY KEY,
    sent_at TEXT NOT NULL,
    kind TEXT NOT NULL,
    symbol TEXT,
    text TEXT NOT NULL,
    ok INTEGER NOT NULL DEFAULT 1,
    error TEXT
);
CREATE INDEX IF NOT EXISTS idx_alerts_sent_at ON sent_alerts(sent_at);

-- Summary alert style: the evening's alerts held for the evening report (batch = the scan date); the full text is
-- kept for the report's Details button and the chart captions. meta: tier, change, stop, distance ... for its lines.
CREATE TABLE IF NOT EXISTS alert_outbox (
    batch TEXT NOT NULL,
    key TEXT NOT NULL,
    kind TEXT NOT NULL,
    symbol TEXT,
    html TEXT NOT NULL,
    meta TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    PRIMARY KEY (batch, key)
);

-- Automatic jobs (evening job, reminders, intraday checks, weekly refresh).
CREATE TABLE IF NOT EXISTS job_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job TEXT NOT NULL,
    run_date TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL DEFAULT 'running',
    message TEXT
);
CREATE INDEX IF NOT EXISTS idx_jobs ON job_runs(job, run_date);

-- One-time Kite login links (Telegram button / bot /login). A newer link from the same source supersedes older ones.
CREATE TABLE IF NOT EXISTS login_links (
    nonce TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    used_at TEXT,
    superseded INTEGER NOT NULL DEFAULT 0
);

-- Intraday events per stock per day: crossed the pivot, failed, 15:15 verdict (close_holding/_weak/_extended).
CREATE TABLE IF NOT EXISTS intraday_flags (
    day TEXT NOT NULL,
    symbol TEXT NOT NULL,
    flag TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT,
    PRIMARY KEY (day, symbol, flag)
);

-- Daily market health (status + signals), written by each scan.
CREATE TABLE IF NOT EXISTS market_health (
    as_of TEXT PRIMARY KEY,
    status TEXT NOT NULL,
    payload TEXT NOT NULL
);

-- Tonight's ranked setups for the next session (Top N message, morning plan, gap check).
CREATE TABLE IF NOT EXISTS daily_plan (
    as_of TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    payload TEXT NOT NULL
);

-- Positions the guard follows (from Kite holdings / positions; read-only, never orders).
CREATE TABLE IF NOT EXISTS guard_positions (
    symbol TEXT PRIMARY KEY,
    qty INTEGER NOT NULL,
    avg_price REAL NOT NULL,
    first_seen TEXT NOT NULL,
    pivot REAL,
    stop REAL NOT NULL,
    stop_source TEXT NOT NULL,
    flags TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL
);

-- Bot buttons: watched names always alert; muted names get no buy-side alerts until `until`.
CREATE TABLE IF NOT EXISTS watchlist (
    symbol TEXT PRIMARY KEY,
    added_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS muted (
    symbol TEXT PRIMARY KEY,
    until TEXT NOT NULL
);

-- NSE event calendar: board meetings for results / dividends / fund raising (backend/ingest/events.py).
CREATE TABLE IF NOT EXISTS corp_events (
    symbol TEXT NOT NULL,
    date TEXT NOT NULL,
    kind TEXT NOT NULL,
    purpose TEXT NOT NULL,
    descr TEXT NOT NULL DEFAULT '',
    fetched_at TEXT NOT NULL,
    PRIMARY KEY (symbol, date, purpose)
);
CREATE INDEX IF NOT EXISTS idx_corp_events_kind_date ON corp_events (kind, date);

-- NSE corporate announcements (backend/ingest/filings.py), kept KEEP_DAYS.
CREATE TABLE IF NOT EXISTS filings (
    seq_id TEXT PRIMARY KEY,
    symbol TEXT NOT NULL,
    dt TEXT NOT NULL,
    category TEXT NOT NULL,
    text TEXT NOT NULL DEFAULT '',
    url TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL,
    fetched_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_filings_symbol_dt ON filings (symbol, dt);

-- Bulk / block deals and SAST Reg 29 holder disclosures (backend/ingest/holders.py), kept KEEP_DAYS.
CREATE TABLE IF NOT EXISTS deals (
    date TEXT NOT NULL,
    symbol TEXT NOT NULL,
    client TEXT NOT NULL,
    side TEXT NOT NULL,
    qty REAL NOT NULL,
    price REAL NOT NULL,
    source TEXT NOT NULL,
    pct REAL,
    after_pct REAL,
    promoter INTEGER NOT NULL DEFAULT 0,
    url TEXT NOT NULL DEFAULT '',
    fetched_at TEXT NOT NULL,
    PRIMARY KEY (date, symbol, client, side, qty, price, source)
);
CREATE INDEX IF NOT EXISTS idx_deals_symbol_date ON deals (symbol, date);

-- 📝 Paper trading (backend/engine/paper.py): the account state (cash, positions, the next open's orders) and the
-- append-only record (fills, closed trades, the account each session); never rewritten.
-- One account per variant; E+ is the only one since Nov 2026 (A rows are deleted on start by _migrate_drop_paper_a).
CREATE TABLE IF NOT EXISTS paper_state (account TEXT PRIMARY KEY, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS paper_trades (id INTEGER PRIMARY KEY AUTOINCREMENT, account TEXT NOT NULL DEFAULT 'E',
                                         payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS paper_fills (id INTEGER PRIMARY KEY AUTOINCREMENT, account TEXT NOT NULL DEFAULT 'E',
                                        day TEXT NOT NULL, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS paper_equity (account TEXT NOT NULL DEFAULT 'E', day TEXT NOT NULL, equity REAL NOT NULL,
                                         gross REAL NOT NULL, nifty REAL, PRIMARY KEY (account, day));

-- 💰 Real trading (backend/engine/real.py): the account, every webhook sent to Tradetron (never deleted; the token
-- is never stored), closed trades and the account each session.
CREATE TABLE IF NOT EXISTS real_state (id INTEGER PRIMARY KEY, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS real_orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    key TEXT NOT NULL UNIQUE,              -- day|symbol|action: each order is sent once
    day TEXT NOT NULL, created_at TEXT NOT NULL, symbol TEXT NOT NULL, action TEXT NOT NULL, qty INTEGER,
    reason TEXT, status TEXT NOT NULL,     -- sent / failed / skipped
    reply TEXT, payload TEXT, price REAL
);
CREATE TABLE IF NOT EXISTS real_trades (id INTEGER PRIMARY KEY AUTOINCREMENT, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS real_equity (day TEXT PRIMARY KEY, equity REAL NOT NULL, gross REAL NOT NULL, nifty REAL);

-- Splits / bonuses found in the daily candles.
CREATE TABLE IF NOT EXISTS corp_actions (
    instrument_token INTEGER NOT NULL, date TEXT NOT NULL, ratio REAL NOT NULL, PRIMARY KEY (instrument_token, date));
-- Downloaded market data, kept after the Intraday Flow / Futures removal (20 Nov 2026): never dropped, no longer
-- refreshed: candles_intraday (1-minute bars, one compressed row per stock per day) and, below, futures_contracts,
-- candles_fut_daily, fo_ban.
CREATE TABLE IF NOT EXISTS candles_intraday (
    instrument_token INTEGER NOT NULL, day TEXT NOT NULL, interval INTEGER NOT NULL DEFAULT 1, bars BLOB NOT NULL,
    n INTEGER NOT NULL, source TEXT NOT NULL, complete INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (instrument_token, day));
-- kept for history after the Intraday Flow / Futures removal (20 Nov 2026): no code reads or writes them.
-- flow_runs, flow_positions, flow_backtests, flow_signals (the Intraday Flow book's runs, paper positions, backtests, signals).
CREATE TABLE IF NOT EXISTS flow_runs (id INTEGER PRIMARY KEY AUTOINCREMENT, day TEXT NOT NULL, at TEXT NOT NULL, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS flow_positions (id INTEGER PRIMARY KEY AUTOINCREMENT, day TEXT NOT NULL, symbol TEXT NOT NULL,
    status TEXT NOT NULL, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS flow_backtests (id INTEGER PRIMARY KEY AUTOINCREMENT, setup TEXT NOT NULL, period TEXT NOT NULL,
    created TEXT NOT NULL, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS flow_signals (day TEXT NOT NULL, symbol TEXT NOT NULL, at TEXT NOT NULL, payload TEXT NOT NULL,
    PRIMARY KEY (day, symbol));

-- Trend Breakout backtest (backend/engine/trend_breakout.py): the latest run (summary, splits, years, robustness,
-- curves, trades) as one JSON document.
CREATE TABLE IF NOT EXISTS screen_follow (
    symbol TEXT NOT NULL, breakout_date TEXT NOT NULL, status TEXT NOT NULL, payload TEXT NOT NULL,
    PRIMARY KEY (symbol, breakout_date));
CREATE TABLE IF NOT EXISTS breakout_runs (
    id INTEGER PRIMARY KEY,
    updated_at TEXT NOT NULL,
    payload TEXT NOT NULL
);

-- Downloaded stock futures data (kept, never dropped, no longer refreshed after the Futures removal, 20 Nov 2026): NFO
-- contracts per underlying and day, continuous daily futures candles with OI, the MWPL F&O ban list per day.
CREATE TABLE IF NOT EXISTS futures_contracts (
    underlying TEXT NOT NULL, month TEXT NOT NULL, tradingsymbol TEXT NOT NULL, token INTEGER NOT NULL,
    expiry TEXT NOT NULL, lot_size INTEGER NOT NULL, lot_value REAL, oi INTEGER, oi_rank INTEGER, as_of TEXT NOT NULL,
    PRIMARY KEY (as_of, underlying, month));
CREATE TABLE IF NOT EXISTS candles_fut_daily (
    underlying TEXT NOT NULL, date TEXT NOT NULL, open REAL NOT NULL, high REAL NOT NULL, low REAL NOT NULL,
    close REAL NOT NULL, volume INTEGER NOT NULL DEFAULT 0, oi INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (underlying, date)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS fo_ban (date TEXT NOT NULL, symbol TEXT NOT NULL, PRIMARY KEY (date, symbol));
-- kept for history after the Intraday Flow / Futures removal (20 Nov 2026): no code reads or writes them.
-- futures_runs (Backtest F), futures_state, futures_orders, futures_trades, futures_equity (the futures book).
CREATE TABLE IF NOT EXISTS futures_runs (id INTEGER PRIMARY KEY AUTOINCREMENT, payload TEXT NOT NULL, ran_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS futures_state (id INTEGER PRIMARY KEY, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS futures_orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    key TEXT NOT NULL UNIQUE,              -- day|account|symbol|action: each order once
    day TEXT NOT NULL, created_at TEXT NOT NULL, account TEXT NOT NULL, symbol TEXT NOT NULL, action TEXT NOT NULL,
    lots INTEGER, contract TEXT, reason TEXT, status TEXT NOT NULL, reply TEXT, price REAL
);
CREATE TABLE IF NOT EXISTS futures_trades (id INTEGER PRIMARY KEY AUTOINCREMENT, account TEXT NOT NULL, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS futures_equity (account TEXT NOT NULL, day TEXT NOT NULL, equity REAL NOT NULL, gross REAL NOT NULL,
                                           nifty REAL, PRIMARY KEY (account, day));

-- 🧩 NIFTY options helpers (backend/options): the weekly contracts per day (history kept: the latest as_of wins) and the
-- option-chain snapshots (one at each range-breakout entry; older rows move to data/archive.db weekly). The old options
-- book's tables (options_days / _trades / _state / _equity) moved whole to data/archive.db (archive.migrate_options_book).
CREATE TABLE IF NOT EXISTS options_contracts (
    as_of TEXT NOT NULL, expiry TEXT NOT NULL, strike REAL NOT NULL, type TEXT NOT NULL, token INTEGER NOT NULL,
    tradingsymbol TEXT NOT NULL, lot_size INTEGER NOT NULL, PRIMARY KEY (as_of, tradingsymbol));
CREATE TABLE IF NOT EXISTS options_chain_snap (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, day TEXT NOT NULL, kind TEXT NOT NULL, expiry TEXT NOT NULL,
    strike REAL NOT NULL, type TEXT NOT NULL, ltp REAL, bid REAL, ask REAL, oi INTEGER, iv REAL, delta REAL, spot REAL);
CREATE INDEX IF NOT EXISTS idx_opt_snap_day ON options_chain_snap(day, kind);
-- 🧩 NIFTY range breakout (backend/options/rangebrk.py): one row per trading day (its range, the edit history, the
-- candles seen, the alerts) and one row per entry (paper / real, open / closed). Never deleted.
CREATE TABLE IF NOT EXISTS nrange_days (day TEXT PRIMARY KEY, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS nrange_trades (
    id INTEGER PRIMARY KEY AUTOINCREMENT, day TEXT NOT NULL, n INTEGER NOT NULL, mode TEXT NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('open', 'closed')), payload TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS idx_nrange_trades_day ON nrange_trades(day);
-- its Kite orders (Real; backend/options/rangebrk_kite.py, tag bprange): one row per order sent (entry / stop / exit),
-- refused ones too, with Kite's status, average price and words. Never deleted.
CREATE TABLE IF NOT EXISTS nrange_orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT, day TEXT NOT NULL, trade_id INTEGER, leg TEXT NOT NULL, side TEXT NOT NULL,
    qty INTEGER NOT NULL, order_type TEXT NOT NULL, price REAL, trigger REAL, order_id TEXT, status TEXT NOT NULL,
    avg_price REAL, filled_qty INTEGER, note TEXT, tradingsymbol TEXT, placed_at TEXT NOT NULL, updated_at TEXT);
CREATE INDEX IF NOT EXISTS idx_nrange_orders_day ON nrange_orders(day);

-- 💡 Tips (backend/tips): a Telegram channel's posts (every one, with its kind), the hints decoded from them, the quotes
-- sampled while a hint is open or waiting (thinned to one a minute after it closes), the Tips paper book's fills and its
-- equity per day, the option / MCX contracts the hints resolve to. Standalone: no other book reads these. Never deleted.
CREATE TABLE IF NOT EXISTS tips_posts (
    id INTEGER PRIMARY KEY AUTOINCREMENT, channel TEXT NOT NULL, post_id INTEGER NOT NULL, posted_at TEXT NOT NULL,
    edited_at TEXT, deleted_at TEXT, text TEXT NOT NULL DEFAULT '', has_media INTEGER NOT NULL DEFAULT 0,
    kind TEXT NOT NULL CHECK(kind IN ('chatter', 'promo', 'image', 'hint', 'follow_up')), hint_id INTEGER,
    classified_by TEXT NOT NULL DEFAULT 'code', model TEXT, ms INTEGER, source TEXT NOT NULL DEFAULT 'live',
    created TEXT NOT NULL, UNIQUE (channel, post_id));
CREATE INDEX IF NOT EXISTS idx_tips_posts_at ON tips_posts(posted_at);
CREATE TABLE IF NOT EXISTS tips_hints (
    id INTEGER PRIMARY KEY AUTOINCREMENT, channel TEXT NOT NULL, post_id INTEGER NOT NULL, created TEXT NOT NULL,
    posted_at TEXT NOT NULL, raw TEXT NOT NULL DEFAULT '', source TEXT NOT NULL DEFAULT 'live',
    symbol TEXT, side TEXT, instrument TEXT NOT NULL DEFAULT 'unknown'
        CHECK(instrument IN ('option', 'future', 'cash', 'commodity', 'crypto', 'unknown')),
    strike REAL, opt_type TEXT, expiry TEXT, expiry_src TEXT, tradingsymbol TEXT, exchange TEXT, lot_size INTEGER,
    entry TEXT, stop TEXT, targets TEXT, open_ended INTEGER NOT NULL DEFAULT 0, size_hint TEXT, decoded TEXT, plan TEXT,
    status TEXT NOT NULL DEFAULT 'new'
        CHECK(status IN ('new', 'waiting', 'active', 'paused', 'closed', 'skipped', 'expired')),
    ended TEXT, taken INTEGER NOT NULL DEFAULT 0, lots REAL, entry_px REAL, exit_px REAL, pnl REAL,
    events TEXT NOT NULL DEFAULT '[]', tracked INTEGER NOT NULL DEFAULT 0, untracked_why TEXT,
    run TEXT, pos TEXT, score TEXT, updated TEXT, kite TEXT, UNIQUE (channel, post_id));
CREATE INDEX IF NOT EXISTS idx_tips_hints_status ON tips_hints(status);
CREATE TABLE IF NOT EXISTS tips_quotes (hint_id INTEGER NOT NULL, t TEXT NOT NULL, ltp REAL, spot REAL, PRIMARY KEY (hint_id, t));
CREATE TABLE IF NOT EXISTS tips_trades (
    id INTEGER PRIMARY KEY AUTOINCREMENT, hint_id INTEGER NOT NULL, opened_at TEXT, closed_at TEXT NOT NULL, side TEXT,
    symbol TEXT, lots REAL, qty INTEGER, entry_px REAL, exit_px REAL, gross REAL, charges REAL, net REAL, why TEXT);
CREATE TABLE IF NOT EXISTS tips_equity (day TEXT PRIMARY KEY, equity REAL NOT NULL, realised REAL, open_pnl REAL);
CREATE TABLE IF NOT EXISTS tips_instruments (
    as_of TEXT NOT NULL, exchange TEXT NOT NULL, tradingsymbol TEXT NOT NULL, name TEXT NOT NULL, expiry TEXT,
    strike REAL, type TEXT, token INTEGER, lot_size INTEGER, PRIMARY KEY (as_of, exchange, tradingsymbol));
CREATE INDEX IF NOT EXISTS idx_tips_instr_name ON tips_instruments(name, as_of);
-- ↗ the Tips relay's reply links (backend/tips/reader.py): which forwarded message each relayed post became per relay_to
-- entry (entry_hash = sha1 of the entry, never the entry itself), so a reply post is forwarded as a reply to it. The weekly
-- archive job MOVES rows older than 2 days to data/archive.db; never deleted.
CREATE TABLE IF NOT EXISTS tips_relay_map (channel TEXT NOT NULL, src_id INTEGER NOT NULL, entry_hash TEXT NOT NULL,
    fwd_id INTEGER NOT NULL, at TEXT NOT NULL, PRIMARY KEY (channel, src_id, entry_hash));
-- ⚡ Tips → Kite orders (backend/tips/kite_orders.py): every order the app sent to Kite for a hint (only ours: tag
-- bptips), its leg, its status from the last sync and its fill. Never deleted. A dry run's rows (by 'dry' / order ids
-- DRY-n, the simulator) end 'voided' when the owner clears the dry run; the connection test's row is hint 0, leg 'test'.
CREATE TABLE IF NOT EXISTS tips_orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT, hint_id INTEGER NOT NULL,
    leg TEXT NOT NULL CHECK(leg IN ('entry', 'stop', 't1', 't2', 't3', 'exit', 'test', 'add')), side TEXT, qty INTEGER, order_type TEXT,
    price REAL, "trigger" REAL, status TEXT NOT NULL DEFAULT 'placed'
        CHECK(status IN ('placed', 'open', 'complete', 'rejected', 'cancelled', 'failed', 'voided')),
    order_id TEXT, filled_px REAL, filled_qty INTEGER, placed_at TEXT, updated_at TEXT,
    "by" TEXT CHECK("by" IN ('click', 'app', 'auto', 'dry', 'test')), note TEXT, day TEXT);
CREATE INDEX IF NOT EXISTS idx_tips_orders_day ON tips_orders(day);
CREATE INDEX IF NOT EXISTS idx_tips_orders_hint ON tips_orders(hint_id);
-- ⚡ the Kite ledger (backend/tips/kite_book.py): one row per closed Kite hint (book 'kite' = real fills, 'dry' = the dry
-- run's simulator), written when the position closes and backfilled once from the hints' kite JSON + tips_orders fills.
-- Append-only: INSERT OR IGNORE on (hint_id, book); never updated, never deleted. exits = JSON [{leg, qty, px, at}].
CREATE TABLE IF NOT EXISTS tips_kite_trades (
    id INTEGER PRIMARY KEY AUTOINCREMENT, hint_id INTEGER NOT NULL, book TEXT NOT NULL CHECK(book IN ('kite', 'dry')), day TEXT,
    opened_at TEXT, closed_at TEXT NOT NULL, side TEXT, symbol TEXT, tradingsymbol TEXT, lots REAL, qty INTEGER, entry_px REAL,
    exit_px REAL, exits TEXT, gross REAL, charges REAL, net REAL, why TEXT, "by" TEXT, UNIQUE(hint_id, book));
CREATE INDEX IF NOT EXISTS idx_tips_kite_trades_day ON tips_kite_trades(book, day);
-- 💡 the Tips card's tick store (backend/tips/facts.py): every quote the Tips poll reads for a hint while it is armed /
-- open on Kite (any mode but off; a dry run's rows carry dry = 1) and for 10 min after it closes. Kept for future AI
-- features; never deleted (the archive job MOVES rows older than 180 days to data/archive.db).
CREATE TABLE IF NOT EXISTS tips_ticks (hint_id INTEGER NOT NULL, at TEXT NOT NULL, ltp REAL, spot REAL NULL, bid REAL NULL,
    ask REAL NULL, dry INTEGER NOT NULL DEFAULT 0);
CREATE UNIQUE INDEX IF NOT EXISTS idx_tips_ticks_hint_at ON tips_ticks(hint_id, at);
-- 💡 one row per trading day, written by the 3:35 PM Kite day check: calls, taken, won / lost, realised, net, the cap
-- used, the slowest fill, the reader's down minutes, AI disagreements, how the positions closed (JSON).
CREATE TABLE IF NOT EXISTS tips_day_facts (day TEXT PRIMARY KEY, json TEXT NOT NULL);
-- 🤖 AI on Tips (backend/tips/ai4.py): the evening review, the call grade, the pre-flight read and the weekly channel
-- profile. input_json = the numbers code gave the model (and the code grade); lines_json = the labelled lines kept, the
-- dropped ones and the raw reply. ok NULL = pending. Never deleted: the archive job MOVES rows older than 180 days.
CREATE TABLE IF NOT EXISTS tips_ai (
    id INTEGER PRIMARY KEY AUTOINCREMENT, hint_id INTEGER NULL,
    kind TEXT NOT NULL CHECK(kind IN ('review', 'grade', 'preflight', 'weekly', 'market')), day TEXT NOT NULL, at TEXT NOT NULL,
    model TEXT, prompt_v TEXT, input_json TEXT NOT NULL, lines_json TEXT, ok INTEGER NULL, ms INTEGER);
CREATE INDEX IF NOT EXISTS idx_tips_ai_hint ON tips_ai(hint_id, kind);
CREATE INDEX IF NOT EXISTS idx_tips_ai_day ON tips_ai(kind, day);
-- 📈 the market read (backend/market): one row per candle-model read (Kronos in its own process). symbol = the index or the
-- option's tradingsymbol; touch_json = {level: share of sampled paths where it is the first level crossed}; paths_json =
-- the close quantiles per step, the last price, the basis (index / premium), the named levels; outcome_json = the scoring
-- (6:40 PM): actual close side, range, the level touched first, direction_right, touch_right. Never deleted: the archive
-- job MOVES rows older than 180 days. tips_ai kind 'market' holds the local model's sentences about them.
CREATE TABLE IF NOT EXISTS market_reads (
    id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, symbol TEXT NOT NULL, interval TEXT NOT NULL, horizon INTEGER NOT NULL,
    p_up REAL, exp_range REAL, touch_json TEXT, paths_json TEXT, version TEXT NOT NULL, ms INTEGER, hint_id INTEGER NULL,
    scored_at TEXT NULL, outcome_json TEXT NULL);
CREATE INDEX IF NOT EXISTS idx_market_reads_at ON market_reads(symbol, horizon, at);
CREATE INDEX IF NOT EXISTS idx_market_reads_hint ON market_reads(hint_id);
CREATE INDEX IF NOT EXISTS idx_market_reads_unscored ON market_reads(scored_at);

-- 🤖 Local AI (backend/ai): every job the queue ran (queued / running / done / failed / skipped) and the notes the
-- model wrote (filled from PR 2). Nothing here is ever deleted.
CREATE TABLE IF NOT EXISTS ai_jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT, created TEXT NOT NULL, started TEXT, finished TEXT, kind TEXT NOT NULL,
    key TEXT NOT NULL, model TEXT, status TEXT NOT NULL DEFAULT 'queued'
        CHECK(status IN ('queued', 'running', 'done', 'failed', 'skipped')),
    ms INTEGER, tokens INTEGER, error TEXT, note TEXT);
CREATE INDEX IF NOT EXISTS idx_ai_jobs_status ON ai_jobs(status);
CREATE TABLE IF NOT EXISTS ai_notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT, created TEXT NOT NULL, day TEXT NOT NULL, kind TEXT NOT NULL, symbol TEXT,
    book TEXT, severity TEXT, title TEXT, text TEXT, data TEXT, model TEXT, prompt_version TEXT, ms INTEGER);
CREATE INDEX IF NOT EXISTS idx_ai_notes_day ON ai_notes(day, kind);
-- 🤖 suggestions (PR 3): what the AI proposes for the next session; code decides the kind, the evidence, the expiry and
-- the outcome, the model writes the one-line why. Never deleted; one per kind, symbol and day.
CREATE TABLE IF NOT EXISTS ai_suggestions (
    id INTEGER PRIMARY KEY AUTOINCREMENT, created TEXT NOT NULL, day TEXT NOT NULL, for_day TEXT, kind TEXT NOT NULL,
    symbol TEXT NOT NULL DEFAULT '', book TEXT, title TEXT NOT NULL, why TEXT, evidence TEXT, action TEXT, confidence TEXT,
    expires_at TEXT, status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open', 'accepted', 'dismissed', 'expired')),
    decided_at TEXT, reason TEXT, outcome TEXT, note_id INTEGER, model TEXT, prompt_version TEXT, data TEXT,
    UNIQUE (kind, symbol, day));
CREATE INDEX IF NOT EXISTS idx_ai_sugg_status ON ai_suggestions(status, expires_at);
-- 🤖 ask: every question put to the app (page or Telegram), the tool the model picked, the answer; never deleted
CREATE TABLE IF NOT EXISTS ai_asks (
    id INTEGER PRIMARY KEY AUTOINCREMENT, created TEXT NOT NULL, who TEXT NOT NULL, question TEXT NOT NULL, tool TEXT,
    args TEXT, answer TEXT, ms INTEGER, model TEXT, ok INTEGER NOT NULL DEFAULT 0, error TEXT);
CREATE INDEX IF NOT EXISTS idx_ai_asks_created ON ai_asks(created);
-- 🤖 AI view: a rating beside every system-suggested stock (score, verdict by code, reasons, levels picked from the
-- candidates code found, the facts it got, the outcome 5 / 10 / 20 sessions later, the shuffle score). Never deleted.
CREATE TABLE IF NOT EXISTS ai_views (
    id INTEGER PRIMARY KEY AUTOINCREMENT, created TEXT NOT NULL, day TEXT NOT NULL, symbol TEXT NOT NULL, source TEXT NOT NULL,
    book TEXT, rank_in_source INTEGER, score INTEGER, verdict TEXT, verdict_model TEXT, confidence REAL, reasons TEXT, change TEXT,
    would_change TEXT, levels TEXT, candidates TEXT, features TEXT, previous_id INTEGER, model TEXT, prompt_version TEXT, ms INTEGER,
    status TEXT NOT NULL DEFAULT 'ok' CHECK(status IN ('ok', 'failed')), outcome TEXT, shuffle_score INTEGER,
    UNIQUE (day, symbol, source));
CREATE INDEX IF NOT EXISTS idx_ai_views_symbol ON ai_views(symbol, day);

-- ₿ BTC pivot patterns (backend/crypto): Delta Exchange candles (t = the candle's open, unix seconds UTC) and every
-- detection (state sent | quiet | mark | confirm_wait | dropped; why = the reason a row was dropped or not sent).
-- Never deleted: the archive job MOVES rows older than crypto.archive_days (365) to data/archive.db; the snapshot PNGs
-- (data/crypto/snaps/<id>.png) move with them to data/crypto/snaps/archive/.
CREATE TABLE IF NOT EXISTS crypto_candles (symbol TEXT NOT NULL, tf TEXT NOT NULL, t INTEGER NOT NULL, o REAL NOT NULL,
    h REAL NOT NULL, l REAL NOT NULL, c REAL NOT NULL, v REAL, PRIMARY KEY (symbol, tf, t));
CREATE TABLE IF NOT EXISTS crypto_signals (
    id INTEGER PRIMARY KEY AUTOINCREMENT, symbol TEXT NOT NULL, tf TEXT NOT NULL, t INTEGER NOT NULL, pattern TEXT NOT NULL,
    dir TEXT NOT NULL CHECK(dir IN ('long', 'short')), level_name TEXT, level_px REAL, entry REAL, stop REAL, r1 REAL,
    ema_ok INTEGER, vol_ok INTEGER,
    state TEXT NOT NULL CHECK(state IN ('sent', 'quiet', 'mark', 'confirm_wait', 'dropped')),
    sent_at TEXT, ai_json TEXT, png_path TEXT, why TEXT, facts_json TEXT, created_at TEXT, digest_at TEXT);
CREATE INDEX IF NOT EXISTS idx_crypto_signals_t ON crypto_signals(symbol, tf, t);
CREATE TABLE IF NOT EXISTS crypto_ticks (symbol TEXT NOT NULL, t INTEGER NOT NULL, oi REAL, funding REAL, mark REAL,
    PRIMARY KEY (symbol, t));
-- ₿ The 1-minute trend-pullback scalper (backend/crypto/scalper.py; PAPER only: nothing reaches Delta's private API).
-- Times are unix seconds. A session = 60 minutes back to back while crypto.scalper is on; a signal = one entry with its two
-- lots (A fixed target, B the runner); each fill logged two ways (the SL / target LEVEL = the official fill, and the price
-- SEEN on the ticker). crypto_scalp_ticks = the 1-second last traded price while a signal is open (+ 60 s before entry).
-- Never deleted.
CREATE TABLE IF NOT EXISTS crypto_scalp_sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT, symbol TEXT NOT NULL, started REAL NOT NULL, ends REAL NOT NULL, ended REAL,
    mode TEXT NOT NULL DEFAULT 'paper' CHECK(mode IN ('paper', 'real')), signals INTEGER NOT NULL DEFAULT 0,
    losses INTEGER NOT NULL DEFAULT 0, points_level REAL NOT NULL DEFAULT 0, points_seen REAL NOT NULL DEFAULT 0,
    fees REAL NOT NULL DEFAULT 0, net_level REAL NOT NULL DEFAULT 0, reason_end TEXT, params_json TEXT);
CREATE INDEX IF NOT EXISTS idx_crypto_scalp_sessions ON crypto_scalp_sessions(symbol, started);
CREATE TABLE IF NOT EXISTS crypto_scalp_signals (
    id INTEGER PRIMARY KEY AUTOINCREMENT, session_id INTEGER NOT NULL, symbol TEXT NOT NULL,
    mode TEXT NOT NULL DEFAULT 'paper' CHECK(mode IN ('paper', 'real')), side TEXT NOT NULL CHECK(side IN ('long', 'short')),
    t_signal INTEGER NOT NULL, entry_seen REAL, entry_level REAL, entry_at REAL, qty_total INTEGER, qty_a INTEGER, qty_b INTEGER,
    dist REAL, sl REAL, target REAL, be_moved_at REAL, phase TEXT NOT NULL DEFAULT 'phase1', gate_json TEXT,
    a_exit_at REAL, a_exit_seen REAL, a_exit_level REAL, a_reason TEXT, a_pts REAL,
    b_exit_at REAL, b_exit_seen REAL, b_exit_level REAL, b_reason TEXT, b_pts REAL,
    runner_sl REAL, runner_floor REAL, runner_best REAL, pts_total REAL, pts_fixed_only REAL, runner_edge REAL, fees REAL,
    net REAL, r REAL, is_loss INTEGER, closed_at REAL, events_json TEXT);
CREATE INDEX IF NOT EXISTS idx_crypto_scalp_signals ON crypto_scalp_signals(session_id, id);
CREATE TABLE IF NOT EXISTS crypto_scalp_ticks (symbol TEXT NOT NULL, t INTEGER NOT NULL, ltp REAL NOT NULL, PRIMARY KEY (symbol, t));
-- ₿ PE buyer (backend/crypto/pebuy*.py): one ITM BTC put a day on Delta Exchange India, trend-filtered (BTC under the
-- EMAs), paper by default (real only with the keys in .env and the Real switch). day = the trading day (17:30 → 17:29 IST)
-- as YYYY-MM-DD; times unix seconds; prices USD; size in contracts (contract_value BTC each). Never deleted.
CREATE TABLE IF NOT EXISTS crypto_pe_config (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated REAL);
CREATE TABLE IF NOT EXISTS crypto_pe_trades (
    id INTEGER PRIMARY KEY AUTOINCREMENT, day TEXT NOT NULL, mode TEXT NOT NULL DEFAULT 'paper' CHECK(mode IN ('paper', 'real')),
    symbol TEXT NOT NULL, product_id INTEGER, strike REAL, expiry_at REAL, size INTEGER NOT NULL, contract_value REAL NOT NULL,
    entry_at REAL NOT NULL, entry_px REAL NOT NULL, entry_bid REAL, entry_ask REAL, entry_mark REAL, delta_in REAL, btc_in REAL,
    ema_fast REAL, ema_slow REAL, target_px REAL, stop_px REAL, max_loss_usd REAL, max_loss_px REAL, time_exit_at REAL,
    exit_at REAL, exit_px REAL, exit_bid REAL, exit_mark REAL, exit_reason TEXT, btc_out REAL, delta_out REAL,
    fees_usd REAL, pnl_usd REAL, pnl_inr REAL, usd_inr REAL, r REAL, entry_order_ids TEXT, exit_order_ids TEXT,
    last_mark REAL, last_bid REAL, last_delta REAL, last_btc REAL, last_at REAL, exit_error TEXT,
    state TEXT NOT NULL DEFAULT 'open' CHECK(state IN ('open', 'closed')), rules_json TEXT, events_json TEXT);
CREATE INDEX IF NOT EXISTS idx_crypto_pe_trades_day ON crypto_pe_trades(day, id);
CREATE TABLE IF NOT EXISTS crypto_pe_days (day TEXT PRIMARY KEY, decided_at REAL NOT NULL, mode TEXT NOT NULL DEFAULT 'paper',
    decision TEXT NOT NULL CHECK(decision IN ('trade', 'no_trade')), reason TEXT, checks_json TEXT, trade_id INTEGER);
-- ₿ Strangle seller (backend/crypto/strangle.py): one BTC call + one put sold each night (21:30–21:45 IST) on Delta
-- Exchange India, the next daily expiry, each leg with its own stop / target / time exit and a night loss cap. night = the
-- evening's IST date (17:30 → 17:29 IST) as YYYY-MM-DD; side call | put; times unix seconds; prices USD; size in contracts.
-- sl_* = the exchange-side stop on REAL legs (pebuy_delta.enter_protected). Never deleted.
CREATE TABLE IF NOT EXISTS crypto_strangle_config (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated REAL);
CREATE TABLE IF NOT EXISTS crypto_strangle_trades (
    id INTEGER PRIMARY KEY AUTOINCREMENT, night TEXT NOT NULL, mode TEXT NOT NULL DEFAULT 'paper' CHECK(mode IN ('paper', 'real')),
    side TEXT NOT NULL CHECK(side IN ('call', 'put')), symbol TEXT NOT NULL, product_id INTEGER, strike REAL, expiry_at REAL,
    size INTEGER NOT NULL, contract_value REAL NOT NULL, entry_at REAL NOT NULL, entry_px REAL NOT NULL, entry_bid REAL, entry_ask REAL,
    entry_mark REAL, btc_in REAL, stop_px REAL, target_px REAL, time_exit_at REAL, exit_at REAL, exit_px REAL, exit_ask REAL,
    exit_mark REAL, exit_reason TEXT, btc_out REAL, fees_usd REAL, pnl_usd REAL, pnl_inr REAL, usd_inr REAL, entry_order_ids TEXT,
    exit_order_ids TEXT, last_mark REAL, last_bid REAL, last_ask REAL, last_btc REAL, last_at REAL, exit_error TEXT,
    state TEXT NOT NULL DEFAULT 'open' CHECK(state IN ('open', 'closed')), rules_json TEXT, events_json TEXT,
    sl_mode TEXT, sl_order_ids TEXT, tp_order_ids TEXT, bracket_id TEXT, delta_sl REAL, delta_tp REAL, sl_log TEXT);
CREATE INDEX IF NOT EXISTS idx_crypto_strangle_trades_night ON crypto_strangle_trades(night, side, id);
CREATE TABLE IF NOT EXISTS crypto_strangle_days (night TEXT NOT NULL, side TEXT NOT NULL CHECK(side IN ('call', 'put', 'night')),
    decided_at REAL NOT NULL, mode TEXT NOT NULL DEFAULT 'paper', decision TEXT NOT NULL CHECK(decision IN ('skipped', 'off')),
    reason TEXT, PRIMARY KEY (night, side));
-- 🥇 Gold breakout (backend/crypto/goldbrk.py): the XAUTUSD perpetual on Delta Exchange India, the morning range (the
-- 6:00–6:30 IST 30m candle) broken on the 7:00 / 7:30 closes, one trade a day in two units (A to a 3R target, B trailed).
-- day = the IST date of the box; crypto_gold_days = the box, the signal closes, the plan and how the day ended;
-- crypto_gold_positions = the shared stop / best price / Delta orders; crypto_gold_trades = one row per unit. Never deleted.
CREATE TABLE IF NOT EXISTS crypto_gold_config (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated REAL);
CREATE TABLE IF NOT EXISTS crypto_gold_days (
    day TEXT PRIMARY KEY, mode TEXT NOT NULL DEFAULT 'paper', status TEXT NOT NULL DEFAULT 'waiting', box_hi REAL, box_lo REAL,
    signals_json TEXT, plan_json TEXT, plans_json TEXT, reason TEXT, position_id INTEGER, rules_json TEXT, decided_at REAL, updated REAL);
CREATE TABLE IF NOT EXISTS crypto_gold_positions (
    id INTEGER PRIMARY KEY AUTOINCREMENT, day TEXT NOT NULL, mode TEXT NOT NULL DEFAULT 'paper' CHECK(mode IN ('paper', 'real')),
    side TEXT NOT NULL CHECK(side IN ('long', 'short')), symbol TEXT NOT NULL, product_id INTEGER, contract_value REAL NOT NULL,
    size INTEGER NOT NULL, size_a INTEGER NOT NULL, size_b INTEGER NOT NULL, entry_level REAL, trigger_px REAL, struct_stop REAL,
    atr_in REAL, entry_at REAL NOT NULL, fill_px REAL NOT NULL, r REAL NOT NULL, r_capped INTEGER, stop_px REAL, stop_kind TEXT,
    target_px REAL, best_px REAL, atr_now REAL, be_at REAL, trail_at REAL, last_move_at REAL, time_exit_at REAL,
    state TEXT NOT NULL DEFAULT 'open' CHECK(state IN ('open', 'closed')), exit_at REAL, exit_reason TEXT,
    last_mark REAL, last_bid REAL, last_ask REAL, last_at REAL, exit_error TEXT, stop_log TEXT, events_json TEXT, rules_json TEXT,
    usd_inr REAL, entry_order_ids TEXT, sl_mode TEXT, sl_order_ids TEXT, tp_order_ids TEXT, bracket_id TEXT, delta_sl REAL, sl_log TEXT);
CREATE TABLE IF NOT EXISTS crypto_gold_trades (
    id INTEGER PRIMARY KEY AUTOINCREMENT, position_id INTEGER NOT NULL, day TEXT NOT NULL,
    mode TEXT NOT NULL DEFAULT 'paper' CHECK(mode IN ('paper', 'real')), unit TEXT NOT NULL CHECK(unit IN ('A', 'B')),
    side TEXT NOT NULL CHECK(side IN ('long', 'short')), symbol TEXT NOT NULL, size INTEGER NOT NULL, contract_value REAL NOT NULL,
    entry_at REAL NOT NULL, entry_px REAL NOT NULL, r REAL, stop_in REAL, target_px REAL, exit_at REAL, exit_px REAL, exit_reason TEXT,
    fees_usd REAL, pnl_usd REAL, pnl_inr REAL, usd_inr REAL, exit_order_ids TEXT,
    state TEXT NOT NULL DEFAULT 'open' CHECK(state IN ('open', 'closed')));
CREATE INDEX IF NOT EXISTS idx_crypto_gold_trades_day ON crypto_gold_trades(day, position_id, unit);
-- ₿ Daily seller (backend/crypto/dailysell.py): one BTC daily-expiry option sold a day at 16:00–16:04 IST on Delta Exchange
-- India, the side from BTC vs the 1h EMA 200 (above → put, below → call), |delta| ≤ 0.40; stop 2× the sell, target the
-- premium ≤ $1, time exit 17:28. day = the IST date; times unix seconds; prices USD. Never deleted.
CREATE TABLE IF NOT EXISTS crypto_daily_config (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated REAL);
CREATE TABLE IF NOT EXISTS crypto_daily_trades (
    id INTEGER PRIMARY KEY AUTOINCREMENT, day TEXT NOT NULL, mode TEXT NOT NULL DEFAULT 'paper' CHECK(mode IN ('paper', 'real')),
    side TEXT NOT NULL CHECK(side IN ('call', 'put')), trend TEXT, symbol TEXT NOT NULL, product_id INTEGER, strike REAL, expiry_at REAL,
    size INTEGER NOT NULL, contract_value REAL NOT NULL, entry_at REAL NOT NULL, entry_px REAL NOT NULL, entry_bid REAL, entry_ask REAL,
    entry_mark REAL, delta_in REAL, btc_in REAL, ema_in REAL, stop_px REAL, target_px REAL, time_exit_at REAL, exit_at REAL, exit_px REAL,
    exit_ask REAL, exit_mark REAL, exit_reason TEXT, btc_out REAL, fees_usd REAL, pnl_usd REAL, pnl_inr REAL, usd_inr REAL,
    entry_order_ids TEXT, exit_order_ids TEXT, last_mark REAL, last_bid REAL, last_ask REAL, last_btc REAL, last_at REAL, exit_error TEXT,
    state TEXT NOT NULL DEFAULT 'open' CHECK(state IN ('open', 'closed')), rules_json TEXT, events_json TEXT,
    sl_mode TEXT, sl_order_ids TEXT, tp_order_ids TEXT, bracket_id TEXT, delta_sl REAL, delta_tp REAL, sl_log TEXT);
CREATE INDEX IF NOT EXISTS idx_crypto_daily_trades_day ON crypto_daily_trades(day, id);
CREATE TABLE IF NOT EXISTS crypto_daily_days (day TEXT PRIMARY KEY, decided_at REAL NOT NULL, mode TEXT NOT NULL DEFAULT 'paper',
    decision TEXT NOT NULL CHECK(decision IN ('off', 'no_trade')), reason TEXT);
CREATE TABLE IF NOT EXISTS ingest_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL DEFAULT 'running'
        CHECK(status IN ('running', 'ok', 'partial', 'failed', 'aborted')),
    total INTEGER NOT NULL DEFAULT 0,
    done INTEGER NOT NULL DEFAULT 0,
    failed INTEGER NOT NULL DEFAULT 0,
    refetched INTEGER NOT NULL DEFAULT 0,
    message TEXT
);
"""


def init_db(path: Optional[str] = None) -> None:
    p = Path(path or db_path())
    p.parent.mkdir(parents=True, exist_ok=True)
    with get_db(str(p)) as conn:
        _migrate_scan_tables(conn)
        dropped = _migrate_orb(conn)
        _migrate_paper(conn)
        tips_orders_old = _migrate_tips_orders(conn)
        tips_ai_old = _migrate_tips_ai_market(conn)
        conn.executescript(SCHEMA)
        if tips_orders_old:
            _copy_tips_orders(conn)
        if tips_ai_old:
            _copy_tips_ai(conn)
        _migrate_drop_paper_a(conn)
        _migrate_capital_300k(conn)
        _migrate_real_confirm(conn)
        _add_column(conn, "guard_positions", "source", "TEXT NOT NULL DEFAULT 'sync'")   # sync / manual (kite: removed)
        _migrate_ai_notes(conn)
        _add_column(conn, "tips_orders", "tradingsymbol", "TEXT")    # ⚡ PR C: the contract each order went out on (the order check)
        _migrate_tips_orders_add(conn)                               # 📏 leg 'add' (the channel's one add, opt-in)
        _migrate_tips_orders_t3(conn)                                # 🎯 leg 't3' (the T3 runner, kite_t2_part)
        _add_column(conn, "market_reads", "book", "TEXT NULL")       # 📈 "real": a read on a Real position (NULL: Tips / index rows)
        _add_column(conn, "tips_relay_map", "hint_id", "INTEGER")    # ↗ a relayed reply copy: its card id (#82) ...
        _add_column(conn, "tips_relay_map", "seq", "INTEGER")        # ↗ ... and its follow-up number in that chat (· 1, 2, 3)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_market_reads_book ON market_reads(book, interval, symbol, at)")
        _drop_track_record(conn)
        _migrate_crypto_scores(conn)
        for c, decl in (("sl_mode", "TEXT"), ("sl_order_ids", "TEXT"), ("tp_order_ids", "TEXT"), ("bracket_id", "TEXT"),
                        ("delta_sl", "REAL"), ("delta_tp", "REAL"), ("sl_log", "TEXT")):
            _add_column(conn, "crypto_pe_trades", c, decl)           # ₿ the PE buyer's SL on Delta (real trades only)
        n = conn.execute("DELETE FROM guard_positions WHERE source = 'kite'").rowcount   # Kite holdings: never again
        if n:
            print(f"Removed {n} guard position(s) that came from Kite holdings (the app no longer reads them)")
    from backend.database import archive                # ₿ once: the removed v2 scalper's tables move to data/archive.db
    archive.migrate_scalp2(p)
    archive.migrate_options_book(p)                     # 🧩 once: the old options book's tables move to data/archive.db
    if dropped:                                         # give the ~400 MB of 5-minute candles back to the disk
        conn = sqlite3.connect(str(p), timeout=30, isolation_level=None)
        try:
            conn.execute("VACUUM")
        except sqlite3.Error as exc:
            print(f"VACUUM after dropping the ORB tables failed: {exc}")
        finally:
            conn.close()


def _migrate_paper(conn) -> None:
    """Paper trading became one account per variant (Oct 2026): the single account becomes account A (which
    _migrate_drop_paper_a then deletes: A, the 200-day filter, was removed in Nov 2026)."""
    cols = lambda t: [r[1] for r in conn.execute(f"PRAGMA table_info({t})")]
    if "id" in cols("paper_state"):
        conn.execute("ALTER TABLE paper_state RENAME TO paper_state_old")
        conn.execute("CREATE TABLE paper_state (account TEXT PRIMARY KEY, payload TEXT NOT NULL)")
        conn.execute("INSERT INTO paper_state (account, payload) SELECT 'A', payload FROM paper_state_old")
        conn.execute("DROP TABLE paper_state_old")
    for t in ("paper_trades", "paper_fills"):
        if cols(t) and "account" not in cols(t):
            conn.execute(f"ALTER TABLE {t} ADD COLUMN account TEXT NOT NULL DEFAULT 'A'")
    if cols("paper_equity") and "account" not in cols("paper_equity"):
        conn.execute("ALTER TABLE paper_equity RENAME TO paper_equity_old")
        conn.execute("CREATE TABLE paper_equity (account TEXT NOT NULL DEFAULT 'A', day TEXT NOT NULL, "
                     "equity REAL NOT NULL, gross REAL NOT NULL, nifty REAL, PRIMARY KEY (account, day))")
        conn.execute("INSERT INTO paper_equity (account, day, equity, gross, nifty) "
                     "SELECT 'A', day, equity, gross, nifty FROM paper_equity_old")
        conn.execute("DROP TABLE paper_equity_old")


PAPER_TABLES = ("paper_state", "paper_trades", "paper_fills", "paper_equity")


def _migrate_drop_paper_a(conn) -> None:
    """Trend Breakout A (the 200-day filter) was removed in Nov 2026: E+ is the only swing variant. Once, on the
    first start after the upgrade: Paper A's rows (account = 'A') are deleted from the paper tables and the A
    variant is dropped from the saved backtest run. Nothing else is touched (E's rows, candles, settings, any other
    table). Idempotent: running it again finds nothing to do and is silent."""
    removed = {}
    for t in PAPER_TABLES:
        n = conn.execute(f"DELETE FROM {t} WHERE account = 'A'").rowcount
        if n:
            removed[t] = n
    for rid, raw in conn.execute("SELECT id, payload FROM breakout_runs").fetchall():
        try:
            payload = json.loads(raw)
        except (TypeError, ValueError):
            continue
        variants = payload.get("variants")
        if isinstance(variants, dict) and "A" in variants:
            del variants["A"]
            payload.pop("stale", None)
            conn.execute("UPDATE breakout_runs SET payload = ? WHERE id = ?", (json.dumps(payload), rid))
            removed["breakout_runs.variants"] = 1
    if removed:
        print("Trend Breakout A removed (E+ is the only variant): deleted "
              + ", ".join(f"{n} {t} row(s)" if not t.startswith("breakout_runs") else "the A variant from the saved backtest run"
                          for t, n in removed.items()))


OLD_CAPITAL, NEW_CAPITAL = 200_000.0, 300_000.0
CAPITAL_DONE_KEY = "capital.300k.done"


def _migrate_capital_300k(conn) -> list[str]:
    """The capital became Rs 3,00,000 everywhere (Nov 2026). Once, guarded by the app_settings key
    `capital.300k.done`: every saved setting still at the old default is set to the new one (`breakout.capital`,
    `paper.capital` and `real.capital` at 2,00,000), and a running Real / Paper account that started with 2,00,000 gets +1,00,000 through the same deposit
    path as the capital box (cash moves, the deposit is recorded, never counted as profit). A value the owner already
    changed is left alone; nothing else (candles, trades, curves) is touched. Returns what changed, also printed."""
    if get_setting(conn, CAPITAL_DONE_KEY):
        return []
    changed = []
    for name in ("breakout", "paper", "real"):           # the saved config sections
        raw = get_setting(conn, f"config.{name}")
        if not raw:
            continue
        try:
            sec = json.loads(raw)
        except (TypeError, ValueError):
            continue
        if isinstance(sec, dict) and sec.get("capital") == OLD_CAPITAL:
            sec["capital"] = NEW_CAPITAL
            set_setting(conn, f"config.{name}", json.dumps(sec))
            changed.append(f"{name}.capital")
    # running accounts: +1,00,000 as a deposit (the engines' own helpers, saved on this connection)
    from backend.engine import paper, real
    r = conn.execute("SELECT payload FROM real_state WHERE id = 1").fetchone()
    if r:
        st = json.loads(r[0])
        if st.get("capital") == OLD_CAPITAL:
            real.apply_deposit(st, NEW_CAPITAL, _config_from(conn))
            st["updated_at"] = now_ist()
            conn.execute("UPDATE real_state SET payload = ? WHERE id = 1", (json.dumps(st),))
            changed.append("Real account +1,00,000 deposit")
    for acct, raw in conn.execute("SELECT account, payload FROM paper_state").fetchall():
        st = json.loads(raw)
        if st.get("capital") == OLD_CAPITAL:
            paper.apply_deposit(st, NEW_CAPITAL)
            conn.execute("UPDATE paper_state SET payload = ? WHERE account = ?", (json.dumps(st), acct))
            changed.append(f"Paper {acct} +1,00,000 deposit")
    set_setting(conn, CAPITAL_DONE_KEY, now_ist())
    if changed:
        print("Capital is Rs 3,00,000 everywhere now: " + "; ".join(changed))
    return changed


REAL_CONFIRM_DONE_KEY = "real.confirm.migrated"


def _migrate_real_confirm(conn) -> list[str]:
    """💰 Fill confirmation (after the 18 Nov 2026 incident): every Real position booked from now on starts unconfirmed
    and gets no EXIT until its fill is confirmed. Once, guarded by `real.confirm.migrated`: the positions open before
    this update (reconciled by hand by the owner that day) are marked confirmed, by "migration". A position that
    already carries the flag is left alone. Returns the symbols marked."""
    if get_setting(conn, REAL_CONFIRM_DONE_KEY):
        return []
    marked = []
    r = conn.execute("SELECT payload FROM real_state WHERE id = 1").fetchone()
    if r:
        st = json.loads(r[0])
        for sym, pos in (st.get("positions") or {}).items():
            if "confirmed" not in pos:
                pos.update(confirmed=True, confirmed_at=now_ist(), confirmed_by="migration", unconfirmed_since=None)
                marked.append(sym)
        if marked:
            conn.execute("UPDATE real_state SET payload = ? WHERE id = 1", (json.dumps(st),))
    set_setting(conn, REAL_CONFIRM_DONE_KEY, now_ist())
    if marked:
        print(f"Real fill confirmation: {len(marked)} open position(s) marked confirmed (by migration): {', '.join(sorted(marked))}")
    return marked


def _config_from(conn):
    """The saved config read on this connection (load_config opens its own, which may be another file)."""
    from dataclasses import fields
    from backend.config import AppConfig
    config = AppConfig()
    for name in ("breakout", "real"):
        raw = get_setting(conn, f"config.{name}")
        if not raw:
            continue
        sec = config.section(name)
        known = {f.name for f in fields(sec)}
        for key, value in json.loads(raw).items():
            if key in known:
                setattr(sec, key, value)
    return config


def _migrate_orb(conn) -> bool:
    """The ORB backtests (Oct 2026) were replaced by the daily Trend Breakout: their results, saved settings and the
    5-minute candles (only they used them) are dropped. True when something was dropped (worth a VACUUM).
    Runs on every start, so it is one cheap sqlite_master lookup and nothing else once the tables are gone."""
    names = ("orb_trades", "orb_signals", "candles_5m", "candles_5m_days")
    old = [r[0] for r in conn.execute(f"SELECT name FROM sqlite_master WHERE type = 'table' AND name IN "
                                      f"({','.join('?' * len(names))})", names)]
    if not old:
        return False
    for t in old:
        conn.execute(f"DROP TABLE {t}")
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'app_settings'").fetchone():
        conn.execute("DELETE FROM app_settings WHERE key LIKE 'orb.%' OR key = 'config.orb'")
    return True


def _drop_track_record(conn) -> None:
    """The Track record tab was removed (Oct 2026): drop its result tables and settings. The 5-minute candles stay."""
    conn.execute("DROP TABLE IF EXISTS track_signals")
    conn.execute("DROP TABLE IF EXISTS track_intraday")
    conn.execute("DELETE FROM app_settings WHERE key LIKE 'track.%' OR key LIKE 'track\\_intraday.%' ESCAPE '\\' "
                 "OR key IN ('config.track', 'config.intraday')")


TIPS_ORDER_COLS = ('id, hint_id, leg, side, qty, order_type, price, "trigger", status, order_id, filled_px, filled_qty, '
                   'placed_at, updated_at, "by", note, day')


def _migrate_tips_orders(conn) -> bool:
    """⚡ PR B (dry run + connection test): tips_orders' CHECKs gain leg 'test', status 'voided' and by 'dry' / 'test'.
    SQLite cannot change a CHECK in place: the old table is renamed here (its indexes dropped), the schema creates the new
    one and _copy_tips_orders moves every row across. Nothing is lost; runs once."""
    r = conn.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'tips_orders'").fetchone()
    if not r or "'voided'" in (r[0] or ""):
        return False
    conn.execute("DROP INDEX IF EXISTS idx_tips_orders_day")
    conn.execute("DROP INDEX IF EXISTS idx_tips_orders_hint")
    conn.execute("ALTER TABLE tips_orders RENAME TO tips_orders_pr_a")
    return True


def _migrate_tips_orders_add(conn) -> bool:
    """📏 Tips sizing: tips_orders' leg CHECK gains 'add'. SQLite cannot change a CHECK in place: the table is renamed,
    created again from the schema, every row copied across (tradingsymbol included) and the old one dropped only when
    the row counts match. Nothing is lost; runs once."""
    r = conn.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'tips_orders'").fetchone()
    if not r or "'add'" in (r[0] or ""):
        return False
    conn.execute("DROP INDEX IF EXISTS idx_tips_orders_day")
    conn.execute("DROP INDEX IF EXISTS idx_tips_orders_hint")
    conn.execute("ALTER TABLE tips_orders RENAME TO tips_orders_pr_c")
    m = re.search(r"CREATE TABLE IF NOT EXISTS tips_orders \(.*?\);\n(?:CREATE INDEX[^\n]*tips_orders[^\n]*\n)*", SCHEMA, re.S)
    conn.executescript(m.group(0))
    _add_column(conn, "tips_orders", "tradingsymbol", "TEXT")
    cols = TIPS_ORDER_COLS + ", tradingsymbol"
    conn.execute(f"INSERT INTO tips_orders ({cols}) SELECT {cols} FROM tips_orders_pr_c")
    a = conn.execute("SELECT COUNT(*) FROM tips_orders").fetchone()[0]
    b = conn.execute("SELECT COUNT(*) FROM tips_orders_pr_c").fetchone()[0]
    if a == b:
        conn.execute("DROP TABLE tips_orders_pr_c")
    return True


def _migrate_tips_orders_t3(conn) -> bool:
    """🎯 The T3 runner: tips_orders' leg CHECK gains 't3'. The same move as _migrate_tips_orders_add: renamed, created
    again from the schema, every row copied across, the old table dropped only when the row counts match. Runs once."""
    r = conn.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'tips_orders'").fetchone()
    if not r or "'t3'" in (r[0] or ""):
        return False
    old = "tips_orders_pr_t3"
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (old,)).fetchone():
        old = f"tips_orders_pr_t3_{int(__import__('time').time())}"
    conn.execute("DROP INDEX IF EXISTS idx_tips_orders_day")
    conn.execute("DROP INDEX IF EXISTS idx_tips_orders_hint")
    conn.execute(f"ALTER TABLE tips_orders RENAME TO {old}")
    m = re.search(r"CREATE TABLE IF NOT EXISTS tips_orders \(.*?\);\n(?:CREATE INDEX[^\n]*tips_orders[^\n]*\n)*", SCHEMA, re.S)
    conn.executescript(m.group(0))
    _add_column(conn, "tips_orders", "tradingsymbol", "TEXT")
    cols = TIPS_ORDER_COLS + ", tradingsymbol"
    conn.execute(f"INSERT INTO tips_orders ({cols}) SELECT {cols} FROM {old}")
    a = conn.execute("SELECT COUNT(*) FROM tips_orders").fetchone()[0]
    b = conn.execute(f"SELECT COUNT(*) FROM {old}").fetchone()[0]
    if a == b:
        conn.execute(f"DROP TABLE {old}")
    return True


def _copy_tips_orders(conn) -> None:
    conn.execute(f"INSERT INTO tips_orders ({TIPS_ORDER_COLS}) SELECT {TIPS_ORDER_COLS} FROM tips_orders_pr_a")
    conn.execute("DROP TABLE tips_orders_pr_a")


TIPS_AI_COLS = "id, hint_id, kind, day, at, model, prompt_v, input_json, lines_json, ok, ms"


def _migrate_tips_ai_market(conn) -> bool:
    """📈 the market read: tips_ai's kind CHECK gains 'market'. SQLite cannot change a CHECK in place: the old table is
    renamed (its indexes dropped), the schema creates the new one and _copy_tips_ai copies every row across (ids kept),
    then the renamed copy goes. Nothing is lost; runs once."""
    r = conn.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'tips_ai'").fetchone()
    if not r or "'market'" in (r[0] or ""):
        return False
    conn.execute("DROP INDEX IF EXISTS idx_tips_ai_hint")
    conn.execute("DROP INDEX IF EXISTS idx_tips_ai_day")
    conn.execute("ALTER TABLE tips_ai RENAME TO tips_ai_pre_market")
    return True


def _copy_tips_ai(conn) -> None:
    conn.execute(f"INSERT INTO tips_ai ({TIPS_AI_COLS}) SELECT {TIPS_AI_COLS} FROM tips_ai_pre_market")
    n_old = conn.execute("SELECT COUNT(*) FROM tips_ai_pre_market").fetchone()[0]
    n_new = conn.execute("SELECT COUNT(*) FROM tips_ai").fetchone()[0]
    if n_new >= n_old:                                  # every row is across: only then the renamed copy goes
        conn.execute("DROP TABLE tips_ai_pre_market")


def _add_column(conn, table: str, column: str, decl: str) -> None:
    if column not in [r[1] for r in conn.execute(f"PRAGMA table_info({table})")]:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")


def _migrate_ai_notes(conn) -> None:
    """🤖 PR 2: `source_key` (the filing's seq_id / the deal group's symbol|date) and the guard that notes a source once
    per prompt version. Added with ALTER TABLE behind a PRAGMA check; nothing is dropped."""
    _add_column(conn, "ai_notes", "source_key", "TEXT")
    _add_column(conn, "ai_jobs", "tries", "INTEGER DEFAULT 0")        # 🤖 a Tips AI job's guard retries so far (backend/ai/queue.py)
    _add_column(conn, "tips_posts", "reply_to", "INTEGER")        # 💡 the post a reply quotes (Telegram's reply-to id)
    _add_column(conn, "tips_hints", "kite", "TEXT")               # ⚡ the hint's Kite legs (JSON; Tips → Kite orders)
    _add_column(conn, "tips_posts", "media_path", "TEXT")         # 📷 the downloaded screenshot (data/tips_media/…; the file goes after 2 days)
    _add_column(conn, "tips_posts", "ocr", "TEXT")                # 📷 the OCR read (JSON: lines + facts + ms + engine + error; kept forever)
    _add_column(conn, "tips_hints", "shot", "TEXT")               # 📷 the hint's screenshot facts / mismatch (JSON)
    _add_column(conn, "tips_hints", "adds", "TEXT")               # 📏 the call's own add ("ADD MORE NEAR 125"; JSON list, logged only by default)
    _add_column(conn, "tips_hints", "facts", "TEXT")              # 💡 the trade facts (JSON; backend/tips/facts.py, its own UPDATE)
    _add_column(conn, "tips_hints", "either", "INTEGER")          # ↔ "take whichever activates first": the other call's id
    _add_column(conn, "tips_hints", "stop_note", "TEXT")          # 🛑 the call's SL read as a typo (wrong side of the entry)
    _add_column(conn, "tips_hints", "targets_posted", "TEXT")     # 🎯 the targets as posted when re-ordered ("695/640/690"; JSON)
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_ai_notes_source ON ai_notes(kind, source_key, prompt_version) "
                 "WHERE source_key IS NOT NULL")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_ai_notes_symbol ON ai_notes(symbol, created)")


def _migrate_crypto_scores(conn) -> None:
    """₿ Outcomes, grade, forecast rows: columns added behind a PRAGMA check, nothing dropped. outcome_json {state won |
    lost | neither, r, mins, px_at, scored_at} (never rescored) · grade / grade_json (the record + the context at insert) ·
    kind pattern | forecast · fc_json (the candle model's read for this signal, shadow; `right` once scored)."""
    _add_column(conn, "crypto_signals", "outcome_json", "TEXT")
    _add_column(conn, "crypto_signals", "grade", "TEXT")
    _add_column(conn, "crypto_signals", "grade_json", "TEXT")
    _add_column(conn, "crypto_signals", "kind", "TEXT DEFAULT 'pattern'")
    _add_column(conn, "crypto_signals", "fc_json", "TEXT")
    # ₿ v2 (levels that matter · sweep & reclaim · sessions · Delta OI / funding): added, never dropped. Old rows: trigger
    # 'touch', counted 1, the session from t (IST: Asia 5:30 AM–1:30 PM · London –6:30 PM · New York the rest); no re-detection.
    for col, decl in (("trigger", "TEXT"), ("shape", "TEXT"), ("levels_json", "TEXT"), ("session", "TEXT"), ("approach_atr", "REAL"),
                      ("approach_n", "INTEGER"), ("derivs_json", "TEXT"), ("counted", "INTEGER DEFAULT 1")):
        _add_column(conn, "crypto_signals", col, decl)
    conn.execute("UPDATE crypto_signals SET trigger = 'touch' WHERE trigger IS NULL")
    conn.execute("UPDATE crypto_signals SET counted = 1 WHERE counted IS NULL")
    conn.execute("UPDATE crypto_signals SET session = CASE WHEN (t + 19800) % 86400 >= 19800 AND (t + 19800) % 86400 < 48600 THEN 'asia' "
                 "WHEN (t + 19800) % 86400 >= 48600 AND (t + 19800) % 86400 < 66600 THEN 'london' ELSE 'ny' END WHERE session IS NULL")


def _migrate_scan_tables(conn) -> None:
    """Scan tables are derived data: if they predate the `screen` column, drop them so
    they are recreated and the next scan (startup scan when behind) refills them."""
    cols = [r[1] for r in conn.execute("PRAGMA table_info(scan_results)")]
    if cols and "screen" not in cols:
        conn.executescript("DROP TABLE IF EXISTS scan_results; DROP TABLE IF EXISTS scan_changes; "
                           "DROP TABLE IF EXISTS scan_runs;")


# --- Settings ---

def get_setting(conn, key: str, default: Optional[str] = None) -> Optional[str]:
    row = conn.execute("SELECT value FROM app_settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def set_setting(conn, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO app_settings (key, value, updated_at) VALUES (?, ?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
        (key, value, now_ist()),
    )


# --- Logs ---

def insert_log(conn, level: str, source: str, message: str, details: Optional[str] = None) -> None:
    conn.execute(
        "INSERT INTO system_logs (timestamp, level, source, message, details) VALUES (?, ?, ?, ?, ?)",
        (now_ist(), level, source, message, details),
    )


def get_logs(conn, level: Optional[str] = None, limit: int = 200) -> list[dict]:
    q, params = "SELECT * FROM system_logs", []
    if level:
        q += " WHERE level = ?"
        params.append(level)
    q += " ORDER BY id DESC LIMIT ?"
    params.append(limit)
    return [dict(r) for r in conn.execute(q, params)]


# --- Instruments ---

def replace_instruments(conn, rows: Iterable[dict]) -> int:
    rows = list(rows)
    fetched = now_ist()
    conn.execute("DELETE FROM instruments")
    conn.executemany(
        "INSERT OR REPLACE INTO instruments (instrument_token, exchange_token, tradingsymbol, name, exchange, "
        "segment, instrument_type, tick_size, lot_size, fetched_on) VALUES (?,?,?,?,?,?,?,?,?,?)",
        [(r["instrument_token"], r.get("exchange_token"), r["tradingsymbol"], r.get("name"), r["exchange"],
          r["segment"], r.get("instrument_type"), r.get("tick_size"), r.get("lot_size"), fetched) for r in rows],
    )
    return len(rows)


def find_instrument(conn, tradingsymbol: str, segment: str = "NSE") -> Optional[dict]:
    row = conn.execute(
        "SELECT * FROM instruments WHERE segment = ? AND tradingsymbol = ?", (segment, tradingsymbol)
    ).fetchone()
    return dict(row) if row else None


# --- Universe ---

def save_universe_snapshot(conn, snapshot_date: str, index_name: str, members: list[dict]) -> int:
    conn.execute("DELETE FROM universe_snapshots WHERE snapshot_date = ? AND index_name = ?",
                 (snapshot_date, index_name))
    conn.executemany(
        "INSERT INTO universe_snapshots (snapshot_date, index_name, symbol, company, industry, series, isin) "
        "VALUES (?,?,?,?,?,?,?)",
        [(snapshot_date, index_name, m["symbol"], m.get("company"), m.get("industry"), m.get("series"),
          m.get("isin")) for m in members],
    )
    return len(members)


def latest_universe(conn, index_name: str = "NIFTY 500") -> tuple[Optional[str], list[dict]]:
    row = conn.execute("SELECT MAX(snapshot_date) AS d FROM universe_snapshots WHERE index_name = ?",
                       (index_name,)).fetchone()
    if not row or not row["d"]:
        return None, []
    members = conn.execute(
        "SELECT * FROM universe_snapshots WHERE snapshot_date = ? AND index_name = ? ORDER BY symbol",
        (row["d"], index_name),
    ).fetchall()
    return row["d"], [dict(m) for m in members]


# --- Candles ---

def upsert_candles(conn, token: int, candles: Iterable[dict]) -> int:
    rows = [(token, c["date"], c["open"], c["high"], c["low"], c["close"], int(c["volume"])) for c in candles]
    conn.executemany(
        "INSERT INTO candles_daily (instrument_token, date, open, high, low, close, volume) VALUES (?,?,?,?,?,?,?) "
        "ON CONFLICT(instrument_token, date) DO UPDATE SET open=excluded.open, high=excluded.high, "
        "low=excluded.low, close=excluded.close, volume=excluded.volume",
        rows,
    )
    return len(rows)


def delete_candles(conn, token: int) -> None:
    conn.execute("DELETE FROM candles_daily WHERE instrument_token = ?", (token,))


def get_candles(conn, token: int, start: Optional[str] = None, limit: Optional[int] = None,
                adjusted: bool = True) -> list[dict]:
    """Candles in ascending date order; `limit` keeps the most recent N. adjusted: prices before each split / bonus
    in `corp_actions` are scaled by its ratio (volume the other way), so a 1:2 split is not a 50% crash."""
    q, params = "SELECT date, open, high, low, close, volume FROM candles_daily WHERE instrument_token = ?", [token]
    if start:
        q += " AND date >= ?"
        params.append(start)
    if limit:
        q = f"SELECT * FROM ({q} ORDER BY date DESC LIMIT ?) ORDER BY date"
        params.append(limit)
    else:
        q += " ORDER BY date"
    rows = [dict(r) for r in conn.execute(q, params)]
    if adjusted and rows:
        acts = conn.execute("SELECT date, ratio FROM corp_actions WHERE instrument_token = ? AND date > ? ORDER BY date DESC",
                            (token, rows[0]["date"])).fetchall()
        if acts:
            f, k = 1.0, 0
            for r in reversed(rows):
                while k < len(acts) and acts[k][0] > r["date"]:
                    f *= acts[k][1]
                    k += 1
                if f != 1.0:
                    for key in ("open", "high", "low", "close"):
                        r[key] = round(r[key] * f, 2)
                    r["volume"] = int(round(r["volume"] / f))
    return rows


def candle_stats(conn, token: int) -> dict:
    row = conn.execute(
        "SELECT MIN(date) AS first_date, MAX(date) AS last_date, COUNT(*) AS bars "
        "FROM candles_daily WHERE instrument_token = ?", (token,)
    ).fetchone()
    return dict(row)


# --- Ingest status / runs ---

def update_ingest_status(conn, token: int, symbol: str, *, full: bool = False, error: Optional[str] = None) -> None:
    stats = candle_stats(conn, token)
    now = now_ist()
    conn.execute(
        """INSERT INTO ingest_status (instrument_token, tradingsymbol, first_date, last_date, bars,
               last_full_fetch, last_incremental, last_error, last_error_at, updated_at)
           VALUES (?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(instrument_token) DO UPDATE SET
               tradingsymbol = excluded.tradingsymbol,
               first_date = excluded.first_date, last_date = excluded.last_date, bars = excluded.bars,
               last_full_fetch = COALESCE(excluded.last_full_fetch, ingest_status.last_full_fetch),
               last_incremental = COALESCE(excluded.last_incremental, ingest_status.last_incremental),
               last_error = excluded.last_error,
               last_error_at = COALESCE(excluded.last_error_at, ingest_status.last_error_at),
               updated_at = excluded.updated_at""",
        (token, symbol, stats["first_date"], stats["last_date"], stats["bars"],
         now if full and not error else None, now if not full and not error else None,
         error, now if error else None, now),
    )


def start_run(conn, kind: str, total: int) -> int:
    cur = conn.execute("INSERT INTO ingest_runs (kind, started_at, total) VALUES (?, ?, ?)",
                       (kind, now_ist(), total))
    return cur.lastrowid


def update_run(conn, run_id: int, **fields) -> None:
    if not fields:
        return
    sets = ", ".join(f"{k} = ?" for k in fields)
    conn.execute(f"UPDATE ingest_runs SET {sets} WHERE id = ?", [*fields.values(), run_id])


def get_runs(conn, limit: int = 10) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT * FROM ingest_runs ORDER BY id DESC LIMIT ?", (limit,))]
