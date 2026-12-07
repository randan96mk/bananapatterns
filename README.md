# 🍌 Banana Patterns — personal VCP swing-trading screener (NSE)

A personal end-of-day screener for NSE stocks, modelled on the ideas behind
[bananapatterns.com/screens](https://bananapatterns.com/screens) (especially its
**VCP — Volatility Contraction Pattern** screen), built on the **Zerodha Kite Connect** API.

> **Status: Phase 1 (Foundation) complete; Phase 2 in progress.** You can log in to Kite, load the
> Nifty 500, backfill ~8 years of adjusted daily candles into SQLite and browse them in the dashboard.
> Phase 2 so far: **base detection** (B1…Bn boxes, pivot, breakout markers, breakout card on every chart) and
> the **stage board** home page (Forming / Fresh breakouts / Climbing / Played out + "what changed since last
> close"), **RS rating + Trend Template** on every stock, and the **VCP screen** (classic VCP rules, scoring, VCP check on
> every chart), plus **Telegram alerts and the automatic evening job** (Phase 4 core). The card view with mini
> charts is next. See [Roadmap](#roadmap) and [Development log](#development-log).

**Personal use only.** Screen-only mode: there is **no order or GTT code** in phases 1–4.
This is not investment advice; neither this project nor bananapatterns.com is a SEBI-registered
RA/IA. Offering signals to others would fall under a different regulatory regime.
bananapatterns.com's terms forbid scraping: it is used only for design inspiration and manual spot-checks.

---

## Contents
1. [Quick start (Mac)](#quick-start-mac)
2. [Run with Docker](#run-with-docker-mac-later-a-cloud-server)
   - [Cloud (Oracle + Tailscale)](#cloud-oracle--tailscale): full runbook in [docs/CLOUD.md](docs/CLOUD.md)
   - [Auto-deploy (the server pulls main)](#auto-deploy-the-server-pulls-main)
3. [Daily workflow](#daily-workflow)
4. [Architecture](#architecture)
5. [Project layout (code guide)](#project-layout-code-guide)
6. [Database schema](#database-schema)
7. [Kite Connect integration](#kite-connect-integration)
8. [Data pipeline](#data-pipeline)
9. [Base detection (engine)](#base-detection-engine)
10. [Stage board (Screens home)](#stage-board-screens-home)
11. [RS rating and Trend Template](#rs-rating-and-trend-template)
12. [VCP screen](#vcp-screen)
14. [Index ticker bar](#index-ticker-bar)
15. [Bull flag screen](#bull-flag-screen)
16. [Results calendar](#results-calendar)
17. [Exchange filings (news)](#exchange-filings-news)
18. [Red flags and fund buying](#red-flags-and-fund-buying)
19. [Telegram alerts and automatic jobs](#telegram-alerts-and-automatic-jobs)
19a. [💡 Tips · a Telegram channel's calls](#-tips--a-telegram-channels-calls-decoded-tracked-and-scored)
19b. [📈 Market read](#-market-read--code-chart-facts--the-kronos-candle-model--the-local-models-words)
19c. [₿ BTC pivot patterns](#-btc-pivot-patterns--alerts-only)
20. [REST API](#rest-api)
21. [CLI](#cli)
22. [Configuration](#configuration)
23. [Frontend](#frontend)
24. [Testing](#testing)
25. [Troubleshooting](#troubleshooting)
26. [Roadmap](#roadmap)
27. [Decisions log](#decisions-log)
28. [Development log](#development-log)
---

## Quick start (Mac)

Requirements: Python 3.12+, Node.js 18+, a Kite Connect app with historical data.

```bash
git clone https://github.com/randan96mk/bananapatterns.git && cd bananapatterns
./setup.sh                      # venv, pip + npm install, .env from template, DB init
# edit .env: KITE_API_KEY, KITE_API_SECRET
./start.sh                      # backend :8000 + dashboard :3000
```

Or in VS Code: **Terminal → Run Task → "BP: Setup (first time)"**, then **"BP: Start (dev)"**.

Then in the dashboard (http://localhost:3000):
1. **Login with Kite** (top bar). You are redirected back, and the status turns *connected*.
2. **Data → 1. Refresh universe**. This downloads the Nifty 500 list from NSE and the Kite instruments.
3. **Data → 2. Sync candles**. The first run is a full backfill of ~1,000 calls at 3/s, roughly 6–7 minutes.
4. **Universe** tab: about 498 stocks (REITs excluded) plus the NIFTY 500 / NIFTY 50 indices. Click a row to open its chart.

> The Kite developer console redirect URL is `http://localhost:8000/api/kite/callback`. Only one token per Kite
> app is active: if another program uses the same API key, a login in either one logs the other out.

## Cloud (Oracle + Tailscale)

The app runs 24×7 on a free **Oracle Cloud** server (Ubuntu 24.04 ARM, Docker) and is opened from the Mac,
iPhone and Android at `https://banana.<tailnet>.ts.net`, a private **Tailscale** address with HTTPS that nobody
outside your Tailscale account can reach. This section is the command guide; **[docs/CLOUD.md](docs/CLOUD.md)** has
the full runbook (Oracle console clicks, troubleshooting table, maintenance).

Every block below says **where** to run it:
- 🍎 **Mac**: the Terminal app on your Mac (prompt ends with `%`, e.g. `you@Mac ~ %`)
- 🖥 **Server**: the cloud server, after Step 0 (prompt `ubuntu@banana:~$`)

Run **one copy** only: the cloud and the Mac share one Kite API key, one Kite redirect URL and one Telegram bot.

### Step 0: log in to the server (before any 🖥 Server command)

**Already logged in?** If your Terminal prompt shows `ubuntu@banana`, skip this step.

🍎 Mac (Tailscale on, in the menu bar):
```bash
ssh ubuntu@banana                  # over Tailscale; or: ssh ubuntu@<public-ip>
```
Enter your SSH key passphrase if you set one. To leave the server later: `exit`.

🖥 Server: go to the app folder (every 🖥 command below runs from here):
```bash
cd ~/bananapatterns
```

### Every day

Kite logs out at **6:00 AM IST** every day. Tap **🔑 Log in to Kite** in Telegram (sent at 6:01 AM and 8:45 AM
when needed), or send `/login` to the bot, or use **Login with Kite** on the dashboard. Nothing to run on the server.

### After a PR is merged (update the app)

🖥 Server (after Step 0):
```bash
./docker.sh update                 # git pull + rebuild + restart + docker image prune -f, about 3-5 min
./docker.sh status                 # "healthy" and {"status":"ok"} = done
```
Then reload the dashboard (Mac: ⌘⇧R; iPhone: close the app and reopen it). If `update` stops with "local changes
would be overwritten" on `config/nse_holidays.json`:
```bash
git checkout -- config/nse_holidays.json && ./docker.sh update
```

### Check that it's running / see what it's doing

🖥 Server (after Step 0):
```bash
./docker.sh status                 # container state + health
./docker.sh logs                   # live log (Ctrl+C stops following, not the app)
./docker.sh restart                # after editing .env
tailscale serve status             # https://banana.<tailnet>.ts.net -> 127.0.0.1:8000
df -h / ; free -h                  # disk and memory
```
🍎 Mac: `ping -c 3 banana` (is the server reachable?) and open `https://banana.<tailnet>.ts.net`.

### Backups

🖥 Server (after Step 0):
```bash
scripts/backup.sh                  # back up now: database + .env + config/, checked, kept 14 days
scripts/backup.sh --list           # the backups kept (~/banana-backups/YYYY-MM-DD)
scripts/backup.sh --install-cron   # once: every night at 11:30 PM IST (skip if crontab -l shows it)
tail -20 logs/backup.log           # history; a failure also comes to Telegram
```
🍎 Mac, in the bananapatterns folder (copy the server's backups to the Mac, e.g. weekly):
```bash
cd ~/bananapatterns && git pull && scripts/pull-backups.sh      # -> ~/banana-backups-cloud/
```

### Restore a backup

🖥 Server (after Step 0):
```bash
./docker.sh down
ls ~/banana-backups                                              # pick a day
mv data/bananapatterns.db data/bananapatterns.db.broken
rm -f data/bananapatterns.db-wal data/bananapatterns.db-shm
gunzip -c ~/banana-backups/<day>/bananapatterns.db.gz > data/bananapatterns.db
./docker.sh up
```

### 🧹 Archive and vacuum

Once a week (Settings › 🧹 Archive: `maintenance.day` **sunday**, `maintenance.time` **03:00** IST, `enabled` true) the
`archive` job MOVES old rows of the fast-growing log tables out of the live database into **`data/archive.db`** (the same
folder as the live DB; with `BP_DB_PATH` set, next to that file). Nothing is deleted: every row is copied into the archive
first, and only rows whose exact copy is in the archive are then removed from the live DB.

| Table | Moved when older than `maintenance.archive_days` (120) by | Always kept in the live DB |
|---|---|---|
| `options_chain_snap` | `day` | — (the options replay reads at most 90 days; its window is capped at `archive_days`) |
| `tips_quotes` | `t` | — |
| `tips_ticks` | `at` (kept **180 days**, whatever `archive_days` says) | — |
| `ai_jobs` | `created` | jobs still queued / running |
| `job_runs` | `run_date` | the latest row of every job |
| `sent_alerts` | `sent_at` | alerts not sent yet (`ok = 0`) and undated dedup keys (e.g. `near|…`, once per base) |

Nothing else is touched. After the move: `PRAGMA wal_checkpoint(TRUNCATE)` and, with `maintenance.vacuum` (true),
`VACUUM` of the live DB (needs free disk about the size of the database while it runs). Each run writes a `job_runs`
row (rows moved per table, the two file sizes). The Data page shows `archive: live … · archive … · last Sun 3:00 AM ·
n rows moved` with **Run now** (asks first; `POST /api/maintenance/archive`, 409 while one is running);
`GET /api/maintenance` has the details and the next run; the health row `archive` turns amber when the last run is
more than 10 days old.

Read archived rows back (the archive has the same table shapes):
```bash
sqlite3 data/bananapatterns.db
sqlite> ATTACH 'data/archive.db' AS a;
sqlite> SELECT * FROM a.options_chain_snap WHERE day = '2026-03-02' UNION ALL SELECT * FROM options_chain_snap WHERE day = '2026-03-02';
```
`scripts/backup.sh` backs up `data/archive.db` next to the live DB (as `archive.db.gz`) whenever the file exists.

### Roll back to an earlier version

🖥 Server (after Step 0):
```bash
git log --oneline -10              # pick the last good commit
git checkout <commit> && ./docker.sh rebuild
git checkout main && ./docker.sh update                          # later, back to the latest
```

### Edit a setting in .env (Kite / Telegram keys, URLs, dashboard password)

🖥 Server (after Step 0):
```bash
nano .env                          # Ctrl+O Enter to save, Ctrl+X to exit
chmod 600 .env && ./docker.sh restart
```
Never paste the contents of `.env` anywhere: it holds your keys.

### Server maintenance (monthly)

🖥 Server (after Step 0):
```bash
sudo apt-get update && sudo apt-get -y full-upgrade              # Ubuntu updates
cat /var/run/reboot-required       # prints a line when a reboot is due ...
sudo reboot                        # ... then reboot (after 11:30 PM or at a weekend); app + Tailscale come back
docker image prune -f              # remove old app images after updates
```

### First-time setup (once; already done for the current server)

Skip this unless you are setting up a new server. Console steps in [docs/CLOUD.md](docs/CLOUD.md#part-1-first-time-setup).

1. **Oracle console**: Budget alert → Pay As You Go → **VCN Wizard** (`banana-vcn`, "with Internet Connectivity")
   → Create instance: Ubuntu 24.04, VM.Standard.A1.Flex 2 OCPU / 12 GB (baseline 100%), public subnet, public IPv4
   on, your SSH public key, 50 GB boot volume.
2. 🍎 Mac: an SSH key (skip if `ls ~/.ssh/id_ed25519.pub` shows one) and the setup script:
   ```bash
   ssh-keygen -t ed25519 -C "banana-oracle"
   pbcopy < ~/.ssh/id_ed25519.pub                                # paste it into Oracle's "SSH keys"
   cd ~/bananapatterns && scp scripts/server-setup.sh ubuntu@<public-ip>:
   ssh ubuntu@<public-ip>
   ```
3. 🖥 Server: updates, IST clock, swap, Docker, Tailscale (open the printed link, same account as the Mac), deploy
   key, NSE / Kite / Telegram check:
   ```bash
   bash server-setup.sh
   exit                                                          # log out and in again for docker without sudo
   ```
4. **Tailscale admin** (login.tailscale.com/admin): Machines → `banana` → Disable key expiry; DNS → MagicDNS and
   HTTPS Certificates on.
5. **GitHub** → bananapatterns → Settings → Deploy keys → Add the key `server-setup.sh` printed (write access off).
6. 🖥 Server (after Step 0, but before `cd ~/bananapatterns`, which doesn't exist yet):
   ```bash
   git clone git@github.com:randan96mk/bananapatterns.git ~/bananapatterns && cd ~/bananapatterns
   cp .env.example .env && ./docker.sh up                        # first build 5-10 min
   sudo tailscale serve --bg 8000
   ```
7. **Move the data from the Mac** (after the evening scan). 🖥 Server: `./docker.sh down && mv data data.empty`.
   🍎 Mac:
   ```bash
   cd ~/bananapatterns && ./docker.sh down
   rsync -av --progress .env config data ubuntu@banana:~/bananapatterns/
   ```
   🖥 Server: set the URLs, then start:
   ```bash
   URL=https://banana.<tailnet>.ts.net
   sed -i "s|^KITE_REDIRECT_URL=.*|KITE_REDIRECT_URL=$URL/api/kite/callback|" .env
   grep -q '^PUBLIC_BASE_URL=' .env && sed -i "s|^PUBLIC_BASE_URL=.*|PUBLIC_BASE_URL=$URL|" .env || echo "PUBLIC_BASE_URL=$URL" >> .env
   chmod 600 .env && ./docker.sh up
   scripts/backup.sh && scripts/backup.sh --install-cron
   ```
8. **Kite developer console**: Redirect URL = `https://banana.<tailnet>.ts.net/api/kite/callback`. Then log in to Kite
   from the dashboard.
9. **Phones**: install Tailscale (same account), open the URL, Share → Add to Home Screen.

---

## Run with Docker (Mac, later a cloud server)

The same app in one container: the dashboard is built inside the image and served by the backend on port 8000,
with the scheduler, Telegram bot and alerts running as usual. Your existing `data/`, `logs/` and `config/`
folders are mounted in, so it uses the **same database, settings and Kite login** as `./start.sh`.

**One time:** install [Docker Desktop](https://www.docker.com/products/docker-desktop/) or
[OrbStack](https://orbstack.dev) (both free for personal use; pick the Apple Silicon or Intel build) and open it.
Keep your `.env` as it is: it is read at start-up and never copied into the image.

```bash
./docker.sh up        # start in the background (the first time it builds the image, ~3-5 min)
./docker.sh logs      # follow what it is doing (Ctrl+C stops following, not the app)
./docker.sh status    # running / healthy?
./docker.sh update    # after a PR is merged: git pull + rebuild + restart (~1 min), then `docker image prune -f` drops the old images
./docker.sh rebuild   # rebuild from the code as it is (no pull), e.g. after checking out an older version
./docker.sh down      # stop
```

- Dashboard: **http://localhost:8000**. The port is open to this Mac only, and the Kite redirect URL stays
  `http://localhost:8000/api/kite/callback` (no Kite console change).
- It restarts on its own after a crash, and starts again whenever Docker Desktop / OrbStack starts (set it to
  open at login).
- **Run one copy only.** `./docker.sh up` refuses while port 8000 is busy, and `./start.sh` refuses while the
  Docker copy runs: two copies would send every alert twice. If you use the launchd agent
  (`scripts/macos/`), unload it when switching to Docker.
- A sleeping Mac pauses Docker as well; for alerts with the Mac off, the same image runs on a cloud server.
- Back to the normal way at any time: `./docker.sh down`, then `./start.sh`.
- **🤖 Local AI**: `docker-compose.yml` has a second service `ollama` (the local model; `./docker.sh update` pulls its
  image). Nothing is exposed: the app reaches it on the compose network only (`OLLAMA_URL=http://ollama:11434`, set in
  the compose file; the `.env.example` line is optional, not a secret). Models are downloaded from **System › AI**
  into `data/ai` and survive rebuilds; the service is capped at 2.5 cores / 12 GB with a low CPU priority.
- Files: `Dockerfile` (Node stage builds the dashboard, Python 3.12 slim runs the app as a non-root user,
  IST time zone, `/health` check), `docker-compose.yml` (restart policy, `.env`, the three folders, log
  rotation), `.dockerignore` (keeps `.env`, `data/`, `logs/`, `node_modules`, `.venv` out of the image),
  `docker.sh`. `BP_HOST=0.0.0.0` inside the container; `./start.sh` keeps `127.0.0.1`. The container runs as
  your user (`docker.sh` passes `BP_UID` / `BP_GID`), so it can always write `data/` and `logs/`; only
  `update` rebuilds, so a plain `up` needs no internet.

## Auto-deploy (the server pulls main)

The server sits behind Tailscale with no inbound port, so nothing from GitHub can reach it. Instead it **pulls**: a
systemd timer runs `deploy/auto_update.sh` every 2 minutes. The script:

1. asks the running app `GET /api/deploy/control` whether it may deploy now (if the app does not answer, it does
   nothing, unless the previous run stopped in the middle of a deploy, which it then finishes);
2. runs `git fetch origin main`; when `origin/main` is level with the server it only notes the check;
3. when main is ahead and deploying is allowed, runs `git checkout main` + `./docker.sh update`, then waits up to
   120 s for `/health`;
4. if the update fails or health never comes back, **rolls back**: `git checkout <previous commit>` +
   `./docker.sh rebuild`. That commit is not tried again; the next new commit on main deploys normally. If even the
   rollback is not healthy, the state is `down` and Telegram says to check the server.

Install it once on the server (from the repo folder, as your own user with sudo):

```bash
sudo ./deploy/install_auto_update.sh     # writes bananapatterns-update.service + .timer, starts the timer
systemctl list-timers bananapatterns-update.timer
journalctl -u bananapatterns-update.service -n 50
tail -f logs/auto_update.log
```

- **Hold window**: on trading days (not weekends, not NSE holidays) nothing deploys from 9:00 AM to 3:45 PM IST; a
  merge during the market waits and goes out at 3:45 PM. The window is set on **System › Connections › 🚀 Auto-deploy**.
- **Force marker**: put `[deploy now]` in the newest commit message on main (e.g. the merge commit) to deploy inside
  the hold window.
- **Pause**: the **auto-deploy** switch on the same card (the script asks the app every time). **Telegram lines**
  turns off the 🚀 deployed / ⛔ rolled back / 🔴 down / ⏸ held messages.
- **Where things are**: the state in `data/auto_update.json` (the card reads it; its last 20 events are on the card's
  events fold), everything the script and `docker.sh` print in `logs/auto_update.log`. The app shows the commit it runs
  (`docker.sh` builds it into the image as `BP_GIT_SHA`).
- **Remove**: `sudo ./deploy/uninstall_auto_update.sh` (the app keeps running; deploy by hand with `./docker.sh update`).
- A change to `.env`, `docker-compose.yml` or the Ollama service **still needs a manual `./docker.sh update`** on the
  server: `.env` is not in git, and a compose or Ollama change is best watched by hand.

## Daily workflow

| When (IST) | What |
|---|---|
| Any time after 6:00 AM | Log in to Kite (tokens die at **6:00 AM IST** every day) |
| After ~3:45 PM | **Sync candles**. Before 3:45 PM today's bar is still forming, so the sync stops at yesterday. |
| Weekly / on index rebalances | **Refresh universe** (stored as a dated snapshot) |

Phase 4 automates the evening sync and alerts you if the day's login is missing.

---

## Architecture

```
 Browser (React 19 + Vite, :3000 dev / served by FastAPI in prod)
     │  /api/*
     ▼
 FastAPI (backend/main.py, :8000) ── api/routes.py
     │                    │
     │                    ├── ingest/universe.py ── NSE constituents CSV (httpx)
     │                    ├── ingest/candles.py  ── background worker thread (resumable)
     │                    │
     │                    └── kite_api/client.py ── token bucket (3 req/s) → pykiteconnect → Kite API
     ▼
 SQLite WAL  data/bananapatterns.db  (instruments, universe snapshots, candles, ingest status/runs, settings, logs)
```

**Stack:** Python 3.12+, FastAPI, SQLite (WAL), pandas/numpy (Phase 2), `kiteconnect` 5.2.2,
httpx, pytest; React 19, Vite 6, lightweight-charts 5.

Banana Patterns is standalone: it reads market data only and places no orders. Kite tokens die at 6:00 AM IST,
whenever they were issued.

---

## Project layout (code guide)

```
bananapatterns/
├─ run.py                     uvicorn entry (BP_DEV=1 → auto-reload)
├─ setup.sh / start.sh        one-time setup / launcher (dev, --prod, --backend)
├─ Dockerfile, docker-compose.yml, .dockerignore, docker.sh   run in Docker (see "Run with Docker")
├─ requirements.txt  .env.example  pytest.ini  .vscode/tasks.json
├─ backend/
│  ├─ main.py                 FastAPI app, lifespan restores today's token, serves frontend/build
│  ├─ config.py               dataclass config sections; IST tz; db_path(); save/load to app_settings
│  ├─ api/routes.py           all REST endpoints + AppState (config, client, job, token source)
│  ├─ kite_api/
│  │  ├─ client.py            KiteClient: login, profile, instruments, historical_daily; retry/classify
│  │  ├─ throttle.py          thread-safe token bucket
│  │  └─ auth.py              06:00 IST expiry rule, store/load token
│  ├─ ingest/
│  │  ├─ holidays.py          NSE trading calendar (config/nse_holidays.json, weekly refresh from NSE)
│  │  ├─ universe.py          NSE CSV fetch/parse, Kite instrument filter, symbol→token join, snapshots
│  │  └─ candles.py           sync_symbol (backfill/incremental/adjustment refetch), run_sync, JobState
│  ├─ database/models.py      schema + data-access helpers
│  ├─ logging_config/logger.py file+console (all) and SQLite (WARNING+) logging
│  ├─ alerts/
│  │  ├─ telegram.py          Telegram Bot API client (send text/photo, detect chat), 1 msg/s, retries
│  │  ├─ charts.py            optional matplotlib loader + simple chart PNG
│  │  ├─ decision.py          decision chart: numbered markers + verdict/checklist/levels panel, message lines
│  │  ├─ messages.py          alert / digest text (HTML, escaped, chunked)
│  │  ├─ dispatch.py          scan -> alerts, sent once (sent_alerts)
│  │  ├─ priority.py          A/B gate, market line + caution on alerts, market-aware size
│  │  ├─ intraday.py          NSE volume curve, volume / close verdicts, per-day intraday flags
│  │  ├─ login.py             Kite login-link alert, session check (profile), login confirmation
│  │  ├─ commands.py          Telegram /login and /status (long-poll getUpdates, own chat only)
│  │  └─ jobs.py              scheduler: login reminder, evening job, intraday heads-up, weekly refresh
│  ├─ options/          🧩 NIFTY weekly options book (paper): instruments, chain, greeks, bias, book, data
│  └─ engine/
│     ├─ indicators.py        causal SMA, trailing stats
│     ├─ bases.py             base (consolidation box) detector + breakout metrics
│     ├─ stages.py            stage of a stock: forming / fresh / climbing / played_out
│     ├─ market.py            market health signals + status, A/B tier
│     ├─ rs.py                RS score/rating 1-99, industry ranks
│     ├─ trend_template.py    Minervini Trend Template (8 checks)
│     ├─ scan.py              universe scan, RS/trend metrics, what-changed feed, stores results
│     ├─ vcp.py               VCP metrics (tightening, dry-up, U/D, ZigZag contractions, stop) + rules
│     └─ scoring.py           0-100 sort score for the VCP screen
├─ scripts/sync.py            CLI over the same pipeline code
├─ tests/                     offline pytest suite with a fake Kite SDK
├─ frontend/
│  ├─ vite.config.js          :3000, proxies /api → :8000, builds to frontend/build
│  └─ src/App.jsx, App.css, services/api.js,
│     chart/basesPrimitive.js (canvas plugin drawing base boxes),
│     components/AlertsPanel (Telegram + jobs), ScreensHome (stage board), StageList, TrendPanel, VcpPanel, KiteBar, UniverseTable, StockChart, BaseCard,
│     DataPanel, SettingsPanel, LogsPanel
├─ config/                    nse_holidays.json (official 2026 list), optional fallback Nifty 500 CSV
├─ scripts/macos/             optional launchd agent to start the app at login
└─ data/  logs/               gitignored: SQLite DB, rotating log file
```

### Key modules in more detail

**`kite_api/client.py`**. Every call goes through `_call()`, which waits on a token bucket,
calls the SDK, and classifies failures using pykiteconnect's own exception types
(checked against the 5.2.2 source):

| SDK error | Handling |
|---|---|
| `TokenException` | `KiteAuthError`, never retried. The whole sync run aborts with "log in again". |
| `PermissionException` | `KitePermissionError`. Fatal (e.g. no historical data on the Personal plan). |
| `NetworkException`, HTTP 429, `DataException`, `GeneralException` ≥500, requests connection/timeout | Retried `max_retries` times with backoff `base·2^n` + 0–25% jitter, then `KiteRequestError` |
| `InputException` and anything else | `KiteRequestError` immediately. The run records it against the symbol and continues. |

`historical_daily()` splits ranges into ≤`chunk_days` (2,000) windows. 8 years means 2 calls per symbol.
It normalises dates to IST `YYYY-MM-DD` and de-duplicates. An empty list means "no bars", not an error.

**`kite_api/auth.py`**. `last_expiry_boundary(now)` is the most recent 6:00 AM IST, and a token is fresh
if it was issued after it. A token issued at 1:00 AM dies at 6:00 AM the same morning. One issued at 7:00 PM lives until 6:00 AM next day.

**`ingest/candles.py`**. See [Data pipeline](#data-pipeline).

**`api/routes.py`**. `AppState.token_source` is `db` (browser login or pasted token, expiry known),
`env` (`KITE_ACCESS_TOKEN`, expiry unknown) or `None`. `token_valid()` drops a DB token as soon as
6:00 AM passes, even if the server has been running all night.

---

## Database schema

SQLite in WAL mode at `data/bananapatterns.db` (override with `BP_DB_PATH`).

| Table | Purpose / key columns |
|---|---|
| `candles_daily` | **PK (instrument_token, date)**, open, high, low, close, volume. Adjusted daily OHLCV, `WITHOUT ROWID`. ~500 × 2,000 ≈ 1M rows. |
| `instruments` | Kite NSE dump filtered to `segment=NSE, instrument_type=EQ` and `segment=INDICES`. Replaced on each universe refresh. |
| `universe_snapshots` | **PK (snapshot_date, index_name, symbol)**, company, industry, series, isin. Dated membership history (survivorship-bias protection). |
| `ingest_status` | Per instrument: first/last date, bars, last full fetch, last incremental, last error |
| `ingest_runs` | Per sync run: kind, status (`running/ok/partial/failed/aborted`), counts, message |
| `scan_results` | **PK (as_of, screen, symbol)**, stage, payload JSON (base, pivot, breakout, gains, RS, trend, VCP metrics, score) |
| `scan_changes` | per as-of date and screen: symbol, kind (breakout / below_pivot / played_out / forming / left / climbing), sentence |
| `stock_metrics` | **PK (as_of, symbol)**, rs, rs_score, industry, industry rank/of, Trend Template passed/of, payload (all 8 checks) |
| `scan_runs` | per scan: as_of, ran_at, scanned, stale, counts per stage, dials used |
| `sent_alerts` | **PK key** (dedup), sent_at, kind, symbol, text, ok, error: every alert sent or attempted |
| `job_runs` | per automatic job run: job, run_date, started/finished, status (`ok/partial/failed/no_session/waiting/retry`), message |
| `app_settings` | key/value: `config.<section>` JSON, `kite_access_token`, `kite_token_issued_at` |
| `system_logs` | WARNING+ log lines for the Logs tab |

---

## Kite Connect integration

- **Plan:** historical candles need the paid **Kite Connect** plan (₹500/month per app). The free
  Personal plan has no market data. A `PermissionException` is surfaced if historical data isn't enabled.
- **Login flow:** `/api/kite/login-url` → Kite → `/api/kite/callback?request_token=…` →
  `generate_session(request_token, api_secret)` → token stored with its issue time → redirect to the dashboard.
  Manual alternative: paste a token in the top bar (`POST /api/kite/token`). TOTP or credential login is
  deliberately **not automated**.
- **One token per Kite app:** a new login replaces the previous token, so don't run another program on the
  same API key at the same time.
- **Login from Telegram:** see [Kite login link](#kite-login-link).
- **Rate limits:** historical API 3 req/s (shared bucket; capacity 1, so calls are spaced evenly);
  other endpoints are limited to 5 req/s here (Kite allows 10). Kite allows 2,000 days per `day` call.
- **Static IP** (SEBI retail-algo framework, Apr 2026) applies only to order endpoints, so this
  screen-only app runs fine from a home Mac.
- **Verified in SDK 5.2.2 source** (for later phases): `place_order/modify_order` take `market_protection`
  (`-1` auto or 1–100%), and `place_gtt` exists. Not used before the gated automation phase.

---

## Data pipeline

### Universe (`ingest/universe.py`)
1. Download `ind_nifty500list.csv` (columns: Company Name, Industry, Symbol, Series, ISIN Code) from
   `nsearchives.nseindia.com`, falling back to `niftyindices.com`, then to `config/ind_nifty500list.csv`.
   Both URLs were checked working on 23 Oct 2026, but NSE URLs change, so they are config dials.
2. Store it as a dated snapshot in `universe_snapshots`.
3. Fetch `kite.instruments("NSE")` and keep EQ cash equities and indices.
4. Filter by `include_series` (default `EQ`, `BE`). The live list (23 Oct 2026) has **501** rows: 496 EQ,
   2 BE (HFCL, STLTECH: trade-for-trade) and 3 RR (REITs: Bagmane, Brookfield, Embassy). REITs are
   excluded as non-equities but stay in the snapshot.
5. Join on **tradingsymbol**: `SYMBOL` for EQ, `SYMBOL-SERIES` (e.g. `HFCL-BE`, Kite's convention) for other series.
   The Kite dump has no ISIN, which comes from the NSE CSV only. Unmatched symbols (renames,
   suspensions) are reported in the UI and API.
6. Index tokens for `NIFTY 500` and `NIFTY 50` (config `index_symbols`) are resolved for RS and regime work in Phase 2.

### Candles (`ingest/candles.py`)
Backfill and incremental sync share **one code path**, `sync_symbol()`:

- **No bars stored** → full fetch of `history_years` (8) ending at the last complete session.
- **Bars stored** → re-fetch from the date of the last `overlap_bars` (5) stored bars:
  - If any overlapping close differs by more than `adjust_tolerance` (0.5%), Kite has **re-adjusted history**
    (split, bonus, …). The symbol is wiped and refetched in full (`refetched`). This keeps the whole
    store corporate-action-adjusted without a separate corporate-actions feed.
  - Otherwise the new bars are upserted (`incremental`, or `uptodate` if there was nothing new).
- **Never** replaces stored history with an empty response (guard raises instead).
- **End date** = today if the time is ≥ `eod_ready_time` (15:45 IST), else yesterday, so a mid-day
  sync never stores a half-formed daily bar. Weekends and holidays need no calendar: Kite returns no bar.

`run_sync()` walks indices first, then the stocks. Each symbol commits on its own, so a run is
**resumable** (re-run and finished symbols are just `uptodate`). Per-symbol failures go to
`ingest_status.last_error` and the run ends `partial`. Auth or permission failures abort the run
immediately. A cancel flag stops it between symbols.

**Cost:** about 500 stocks + 2 indices × 2 chunks ≈ 1,004 calls ≈ 6 minutes for the first backfill.
An evening incremental run is about 502 calls ≈ 3 minutes. (Phase 4 can cut this further: Kite's
`quote` endpoint returns the day's OHLC for many symbols per call.)

---

## Base detection (engine)

`backend/engine/bases.py` finds the **B1…Bn base boxes** drawn on the chart, modelled on the boxes on
bananapatterns.com's breakout cards. It is a pure function over daily candles: no DB, no Kite.

**Rules** (all of them are dials in **Settings → bases**):
- A **base** is a run of ≥ `min_base_bars` sessions (default 5 = 1 week) after a closing high, in which
  **no close goes above the pivot** and the drop from the pivot to the lowest low stays within
  `max_base_depth` (25%). It must follow an advance: the base high is ≥ `min_prior_advance` (20%) above the
  lowest low of the previous `prior_advance_bars` (63) sessions. Longer than `max_base_bars` (65 weeks) or
  deeper than allowed means a restart (deeper also restarts the count).
- **Pivot = highest close in the base** (`pivot_basis="close"`). Alternative: `"high"`, where wicks may lift
  the pivot at most `max_pivot_drift` (3%) above the base's first high; past that it is a slow grind up (a trend).
- **Breakout = the first close above the pivot.** It ends the base and is marked on the chart even on low
  volume (as the site does). `volume_ok` says whether volume ≥ `bo_vol_mult` (1.5×) × the baseline
  (`vol_baseline`: `sma50` per your brief, or `median20` as on the site's card). The screen's BREAKOUT stage
  (next step) requires `volume_ok`.
- **Numbering** B1, B2, … restarts at B1 after a close below the `reset_ma` (200) SMA, a base low that
  undercuts the previous base's low (`reset_on_undercut`), or a decline deeper than `max_base_depth`.
- **Weeks** = calendar days ÷ 7, rounded down (site convention: 24 days → "3w").
- **Causal:** the forward walk means a base and its breakout depend only on earlier bars, and a test checks that
  results don't change when later bars are added. The only outcome field is `squat` (closed back below the pivot
  within `squat_bars` sessions after the breakout). It is `null` ("pending") until those sessions exist.

**Breakout card metrics** (same definitions as the site's card): breakout date, breakout through %
(close ÷ pivot − 1), breakout volume vs the 50-day average **and** vs the 20-day median, close-in-range
((close − low) ÷ (high − low), NA when high = low), 1-day gain, breakout-day turnover (₹ cr), base depth,
and base volume vs the prior pace (mean volume in the base ÷ the `dryup_lookback` sessions before it). A forming base
shows the pivot, distance under the pivot, length, depth, dry-up and the base low.

**Checked against the site (23 Oct 2026, manual spot-check from screenshots; public daily prices used locally,
nothing scraped or committed):**

| | bananapatterns.com | this engine |
|---|---|---|
| ORIENTHOT latest base | 12w, pivot ₹146.54, BO 16/10/2026, through 3.59%, vol 8.12× (20-d median), CIR 0.82 | **identical** |
| NRL latest base | 3w, pivot ₹166.26, BO 16/10/2026, through 1.56%, vol 0.44×, CIR NA | **identical** |
| ORIENTHOT earlier boxes | B2 (Apr), B3 5w (May–Jun), B4 (Jun–Jul) | same boxes, same dates and pivots |
| Base number | ORIENTHOT **B6**, NRL **B5** | ours B3 and B6: the site's counting origin isn't published; no simple rule reproduced both |
| "squat" pill | shown (hollow) on both cards, though ORIENTHOT never closed back under its pivot | ours: closed under the pivot within 5 sessions (dial); the site's meaning is unclear |

Two findings from this check changed the defaults: the site's **pivot is the highest close**, not the
highest high, and its boxes are **tight** (≤ ~20% deep, from 1 week long).

## Stage board (Screens home)

The **Screens** tab is the home page, modelled on the site's VCP screen header. A headline ("N fresh breakouts in
the last 5 sessions") sits above four **stage cards** with counts. Tap a card to list its stocks, and tap a stock
to open its chart with the base boxes. The **What changed since last close** feed sits on the right.

**Grid view** (default; **▦ Grid / ☰ Table** toggle, remembered per browser): each stock is a card with a
~6-month mini chart: candles, the base box (shaded), pivot line, 50-day line, ▲ breakout (amber when below the
volume rule), ✕ the day a run ended. Under the chart: price and change, then stage facts (forming: distance under
the pivot and depth; fresh: breakout date, % over the pivot, volume; climbing: sessions, gain, peak; played out: end
date, reason, result), RS, trend and, on the VCP screen, score, pullbacks, dry-up and stop. Forming names within 3%
of the pivot get a highlighted border. Click a card for the full chart. Mini charts are SVG
(`components/StageGrid.jsx`) fed by `GET /api/screens/{screen}/sparks?stage=…&bars=120`. The base box needs the
`base_start` / `base_end` / `base_low` fields saved by the scan: press **Rescan** once after updating.

**Stages** (`backend/engine/stages.py`, every threshold in **Settings → screen**). Each stock is classified on its
last bar using only past bars:

| Card | Rule |
|---|---|
| **Forming** | latest base still active, ≥ `min_forming_weeks` (3) weeks, close within `max_dist_to_pivot` (5%) under the pivot |
| **Fresh breakouts** | closed above a base pivot within the last `fresh_sessions` (5) sessions, still above it, run not ended, breakout volume-confirmed (`require_volume`; ≥ 1.5× the baseline) |
| **Climbing** | broke out earlier, still above the pivot, run not ended, volume-confirmed |
| **Played out** | the last breakout's run ended within `played_out_window` (20) sessions: a close below the `played_out_ma` (50) SMA or `played_out_drop` (8%) below the pivot |

- **Precedence:** Fresh > Forming > Climbing > Played out. A climber building its next base shows as Forming (e.g. B7).
- **Gates for every card:** close above the `trend_ma` (200) SMA, and median turnover over `turnover_window`
  (50) sessions ≥ `min_turnover_cr` (₹5 cr). Kite has no market cap, so this is turnover only.
- **Low-volume breakouts** (e.g. NRL at 0.44×) are not counted. They are listed under Fresh breakouts as
  "low-volume breakouts" so nothing is hidden. The site counts them, so our Fresh number can be lower.
- **Back under the pivot** without being played out is a `below_pivot` state: no card, but it appears in the feed.

**Scan** (`backend/engine/scan.py`): classifies every universe stock on its full history (**today**) and on the same
candles minus the last bar (**yesterday**). The feed is the difference, written as sentences:
"X broke out of B4: closed ₹…, +2.3% over the ₹… pivot on 2.1x volume", "X closed ₹…, back below the ₹… pivot it
broke out of", "X played out. Closed ₹…, closed below its 50-day line, +23.0% from the ₹… pivot (peak +31%)",
"X is newly forming B3: 2.4% under the ₹… pivot", "X left Forming: below its 200-day line".
Because yesterday is recomputed from candles, the feed never depends on an earlier scan having run.
Results are stored per as-of date (`scan_results`, `scan_changes`, `scan_runs`).

**When it runs:** automatically after every candle sync, at backend startup when the board is older than the data,
via **Rescan** (after changing dials), or with `python -m scripts.sync scan`.

## RS rating and Trend Template

Computed for **every** stock on each scan (`backend/engine/rs.py`, `backend/engine/trend_template.py`) and stored
in `stock_metrics`. All dials are in **Settings → trend**.

- **RS score** = 0.4·ROC(63) + 0.2·ROC(126) + 0.2·ROC(189) + 0.2·ROC(252), i.e. 3/6/9/12-month returns. This is the
  community approximation of IBD's RS, not IBD's formula. Young listings with ≥ 63 bars use the periods they have,
  with the weights renormalised.
- **RS rating** = the score's percentile among all scored stocks that day, 1–99 (ties share a rating).
  We rank against the Nifty 500, the site against ~5,000 stocks, so values differ (PNB: ours 76, site 71).
- **Industry RS**: NSE industries (20) ranked by the median RS of their stocks, e.g. "Healthcare: 2nd of 20".
  The site uses a finer industry map.
- **Trend Template**: eight checks, each shown with its value: price above the 150- and 200-day; 150-day above 200-day;
  200-day rising over `slow_rising_bars` (21); 50-day above 150 and 200; price above the 50-day; ≥ 30% above the
  52-week low; within 25% of the 52-week high; RS ≥ `min_rs` (70). Too little history fails a check rather than
  passing it.
- **In the UI:** RS and Trend (x/8) columns in Universe and the stage lists (sortable by RS); the chart shows an RS pill,
  industry rank, 52-week distances and the 8-check list.
- On 23 Oct 2026 (2 years of public prices, local QA) 16 of 497 stocks passed all eight checks.

## VCP screen

The default screen in the **Screens** dropdown (**VCP** / **Bases (all)**): the same four cards and feed, but only for
bases that pass the VCP rules. Defaults follow the classic Minervini VCP from the project brief, and every rule is a
dial in **Settings → vcp**.

**Metrics** (`backend/engine/vcp.py`; our own definitions, because the site's formulas are unpublished and ~60 candidates
failed to reproduce them):

| Metric | Definition |
|---|---|
| Pullbacks (contractions) | Inside the base, causal ZigZag swings: a swing is confirmed only after price reverses by max(5%, 2 × ATR%). Each pullback's depth = (swing high − swing low) ÷ swing high. The current, still-open pullback counts once it is that deep. |
| Tightening (ATR ratio) | ATR over the last 10 sessions ÷ the base's mean true range (< 1 = narrowing) |
| Volume dry-up | mean volume of the last 10 sessions ÷ mean volume of the 50 sessions before the base |
| Up/down volume ratio | volume on up days ÷ volume on down days over 50 sessions (shown, not a rule) |
| Stop | last pullback's low − 1%, never more than 8% under the pivot |
| Score (0–100) | RS 30, tightening 20, dry-up 15, pivot proximity 15, 52-week-high proximity 10, industry RS 10 (weights are dials, untuned until the backtester) |

**Rules (all must pass):** base ≥ 3 weeks and ≤ 30% deep; 2–6 pullbacks; last pullback ≤ 12% and ≤ 0.8× the largest
earlier one; tightening ≤ 1.0; dry-up ≤ 0.85; RS ≥ 70; at least 5 of the 8 Trend Template checks. Plus the board's gates
(above the 200-day, turnover ≥ ₹5 cr).

**Stages on the VCP screen:** Forming = the active base is a VCP and the close is within 25% under the pivot (the
site's VCP names sit 9–21% under theirs). Fresh / Climbing / Played out = the last breakout came out of a base that was a
VCP **on the bar before the breakout**, so the judgement is causal. Lists sort by score; the Bases screen tags VCP names.
The breakout volume rule (≥ 1.5×) is kept; low-volume breakouts stay listed separately.

**Why stricter than the site:** five of the six site VCP names checked aren't classic VCPs. Their latest pullback is the
deepest (BHAGERIA, SYNCOMF ~20%), or the base has one contraction (TGVSL). With the classic rules, PREMEXPLN (pullbacks
7.7 → 16 → 14 → 5.7%) passes and the others don't. To approximate the site, relax `min_contractions`,
`require_shrinking` and `max_final_contraction`. On 23 Oct 2026 (Nifty 500, 2 years of public prices, local QA) the VCP
screen finds 7 forming (CUB, PAYTM, CRAFTSMAN, STARHEALTH, ATHERENERG, DLF, SOLARINDS), 0 fresh, 0 climbing and 1 played out.

On every chart, **VCP check** shows the verdict, any failed rules ("last pullback 14.0% > 12%"), the pullback
sequence, tightening, dry-up, U/D ratio and stop.

## Index ticker bar

A strip under the top menu on every page: **Nifty 50 · Nifty 500 · Bank Nifty · India VIX · Sensex** with the
price, today's change (points and %), a small line of today's 5-minute moves against the previous close (dashed),
and a **▲ / ▼ 50D** tag for above / below the 50-day average. India VIX is amber with **fear ↑** when it rises (a
rising VIX is a warning, not good news). The corner shows **● Live · NSE open** and the update time, or
Pre-open / Closed / Holiday. Click an index to open its chart, like a stock. On a phone the indices are small chips (about three in view, % change
only) that scroll sideways, with the status line under them.

How (`backend/ingest/indices.py`, `GET /api/indices`): one Kite quote call for all five, cached ~25 s; the
dashboard polls every 30 s while the market is open (5 min otherwise), so nothing runs when it isn't open in a
browser. Sparklines come from today's 5-minute candles (refreshed every 5 min while open). Daily candles for each
index are kept in `candles_daily` and topped up once a day (three years the first time), which gives the 50-day
average and the chart; Sensex (BSE) gets its own instruments row. Without a Kite login the bar shows the last
stored closes ("log in for live"). Charts hide the volume pane for indices (they have none).

## Bull flag screen

`backend/engine/flags.py` finds bull flags and high-tight flags, looking only at past bars: a sharp **pole**, then a
short, quiet **flag**. Pick **Bull flag** in the screen dropdown; it uses the same stage cards, feed, grid, alerts,
decision charts, A/B tiers, daily plan, position guard and News tab as VCP. Rules in
**Settings → flag**:

| Part | Default rule |
|---|---|
| Pole | ≥ 20% rise in ≤ 30 sessions (from where the sharp move starts), on ≥ 1.2× the 50-day volume |
| Flag | 5–25 sessions, ≤ 25% under the pole top and giving back ≤ 38% of the pole, drifting sideways / down |
| Volume | flag volume ≤ 0.8× the pole's |
| Pivot / stop | pivot = the flag's high (the pole top); stop = flag low − 1%, never more than 10% under the pivot |
| Screen | Forming = in the flag within 6% of the pivot; RS ≥ 80 and Trend Template ≥ 5/8 |
| Tags | **tight** (≤ 25% of the pole given back) · **HTF** high-tight flag (pole ≥ +90% within 8 weeks) · **post-results** (results came out during the pole, so the event risk is behind it) |

Score (0–100): flag tightness 30, volume dry-up 20, pole strength 20, RS 20, flag length 10. The decision chart draws
the pole as a glowing arrow from **P** to **T** and the flag as a shaded channel between two parallel lines, with
pole and flag volume shaded underneath; grid cards draw the same in miniature. Flags are fast: the chart says to act
within 1–3 sessions of the breakout. Bases cards get a **Flag** tag. Bull flag is an alert screen by default (saved
settings get it once, after VCP). Calibrated on the demo history: 107 flag breakouts across the Nifty 500 in
~300 sessions (median pole +32% in 18 sessions, flag 8 sessions and 7% deep on 0.5× volume).

## Results calendar

`backend/ingest/events.py` keeps NSE's board-meeting calendar (`/api/event-calendar`: the exchange's own public
data; results, dividends, fund raising) in the `corp_events` table. The evening job refreshes it before the alerts
(10 days back to 45 days ahead); **Data → Refresh results calendar** does it by hand. A failed fetch keeps the stored
calendar and never blocks the scan or alerts. Holding a swing trade through results risks a gap past the stop either
way, so the next results date shows up where you decide:

| Where | What |
|---|---|
| Grid cards, stage tables, positions, plan card | 📅 **Results 28 Oct** chip for results within 15 sessions; amber within `results_warn_sessions` (5) |
| Stock alerts (breakout, near-pivot, forming, intraday, 3:15 PM check) | ⚠️ **Results Wed 28 Oct (in 3 sessions)**: a results gap can jump past the stop either way |
| Decision chart | "R  Results Wed 28 Oct (in 3 sessions): gap risk" under Levels |
| Top setups / morning plan | ⚠️ results line under the setup |
| Position guard | 📅 once per results date, `results_guard_sessions` (1) before: decide whether to hold, trim or sell; the daily summary flags results within 5 sessions |

Sessions count NSE trading days (Friday → Monday is the next session). Settings → alerts: `results_calendar`,
`results_warn_sessions`, `results_guard_sessions`. API: `GET /api/events` (status), `GET /api/events?symbol=X`,
`POST /api/events/refresh`.

## Exchange filings (news)

`backend/ingest/filings.py` keeps NSE's corporate announcements (`/api/corporate-announcements`: what each company
has told the exchange) in the `filings` table for 120 days. The `filings` job fetches new ones every
`filings_interval_min` (15) from 7:00 AM to 11:00 PM on weekdays and holidays, and on the weekend only from Sunday
`filings_weekend_from` (6:00 PM) on, so the Monday plan sees the weekend's results but nobody is pinged on a Saturday
when nothing can be acted on; **Data → Refresh filings** does it by hand. A failed fetch keeps what is stored. Each filing gets a kind
from NSE's category and text:

| Kind | From | Pushed? |
|---|---|---|
| 📊 Results | board-meeting outcome / press release with the financial results | yes |
| 📦 Order win | orders / contracts received | yes |
| 🤝 Deal | acquisition, merger, agreement, buyback, fund raising, capacity / production start | yes |
| ⚖️ Regulatory / legal | actions or orders passed, insolvency, litigation, default, penalty | yes |
| 🏷️ Credit rating | new / revised rating | yes |
| ❓ Exchange query | NSE asked about a news item, a volume spurt or a price move | yes |
| 👔 Management change | management, director / KMP or auditor change or resignation | yes |
| Update | press release, investor presentation, other updates | shown only |
| (noise) | newspaper copies, analyst-meet schedules, trading window, ESOPs, certificates | hidden |

What you get:
- **News line on stock alerts** (breakout, near-pivot, forming, intraday, 3:15 PM check): "📰 Results 24 Oct · Order win
  22 Oct" from the last `news_days` (3), with the most telling filing's text. A breakout with none says
  "📰 No exchange filings in 3 days: a move on no news."
- **Filing alerts** (`filings_alerts`): every important filing (last 24 h) on a stock you **hold** (position guard),
  **watch** (📌 button / `/watch`) or have in tonight's **plan**, once per filing, with a link to the filing PDF.
- **📰 chips** on grid cards, stage tables and positions (newest important filing in `news_days`; red for legal), and
  an **Exchange filings (30 days)** list in the stock chart window.

API: `GET /api/filings` (status), `GET /api/filings?symbol=X&days=30`, `POST /api/filings/refresh`.

## Red flags and fund buying

`backend/ingest/holders.py` adds who is buying and selling, fetched with the filings job: NSE's daily **bulk / block
deals** (`bulk.csv`, `block.csv`) and **big-holder disclosures** (SEBI SAST Reg 29: a holder crossing 5% or moving 2%+),
stored in the `deals` table. **Data → Refresh deals** fetches them by hand. NSE's pledge and insider-trading feeds
return empty data to scripts, so pledges are not covered.

| Signal | Rule (Settings → alerts) | Effect |
|---|---|---|
| 🚩 Promoter sold X% | promoter sale ≥ `stake_change_min_pct` (1%) in `red_flag_days` (30) | **tier B**, alert line, chip |
| 🚩 Regulatory / legal | a legal filing (orders passed, insolvency, litigation …), not one "in favour" of the company | tier B … |
| 🚩 Auditor resigned / Rating downgrade | from the filings | tier B … |
| 🏦 Fund bought ₹X Cr | a fund / institution net-bought ≥ `deal_min_cr` (₹5 Cr) in bulk / block deals in `deal_days` (10) | +4 plan rank, alert line, green chip |
| 🏦 Fund stake up to X% | SAST: a fund raised its stake by ≥ 1% | as above |
| 🏦 Fund sold … / stake down | the same, selling | caution chip and alert line |

Funds are told apart from prop traders by name (mutual fund, insurance, pension, FPI houses …); a client who buys
and sells the same stock on the same day nets out. A red flag keeps a stock at **tier B** (so it only appears in the
digest unless watched) until it ages out. Stock alerts carry the 🚩 / 🏦 lines; held, watched and plan stocks get a
message for each new one ("🚩 DDD · Promoter sold 2.4% (you hold it)"); chips show on cards, tables, positions and
the plan card; the stock window's **Filings & deals** list shows every deal and disclosure.

**News tab.** The "What changed" box on the Screens page has three tabs: **Moves** (today's stage moves), **News** and
**Results**. News lists the last `news_days` (3) of exchange news on the *board stocks*: every stock in the latest
scan on any screen (VCP, Bull flag, Bases) at any stage, plus held and watched stocks. 📊 results, 📦 orders /
🤝 deals, 🚩 red flags, 🏦 fund moves and other filings (ratings, management, exchange queries), newest first, with
filter chips; a results filing and its press release show once; a red-flag filing shows once, as 🚩. Each line says
why the stock is in scope ("VCP forming", "held" …) and links to the filing; clicking it opens the chart. Results lists
board stocks reporting within `results_warn_sessions`, nearest first (held, watched and live setups ahead of the rest).
Built from stored data (`backend/ingest/news.py`, `GET /api/news`), no extra NSE calls. `red_flags` and `deals`
switch them off. API: `GET /api/deals` (status), `GET /api/deals?symbol=X`, `POST /api/deals/refresh`.

## Telegram alerts and automatic jobs

**Setup (once)**
1. In Telegram, message **@BotFather** → `/newbot` → copy the bot token.
2. Add `TELEGRAM_BOT_TOKEN=…` to `.env` and restart (`./start.sh`). The token is never stored in the database or shown in the UI.
3. Send your bot any message, then **Alerts → Detect chat ID → Send test message**.

**Testing the bot any time:** **Check bot** asks Telegram who the bot is (shows `@your_bot ✓`, or the error, such as
"Unauthorized" for a wrong token) without sending anything. **Sample alert → Send sample** sends one or all alert types,
each starting with "🧪 TEST —", built from your latest scan (or a built-in example when there's no data) with chart
images where the real alert has them. Samples work on weekends and holidays without a Kite login, can be repeated freely,
never block a real alert, and show in the Sent-alerts log as `test`. A wrong token stops after the first failure.

**Alerts** (each a switch in the **Alerts** tab; sent for the screens chosen there, VCP by default)

| Alert | When | Default |
|---|---|---|
| 🚀 Fresh breakout (+ chart image) | a VCP base closed above its pivot on ≥ 1.5× volume; includes close-in-range, stop and risk % from the close | on |
| 🔻 Back below pivot | a breakout closed back under its pivot (and "reclaimed the pivot" when it recovers) | on |
| 🏁 Played out | the run ended: close below the 50-day line or 8% under the pivot | on |
| 🔵 Newly forming | a base became a VCP Forming setup; includes the pullback sequence and stop | on |
| 🎯 Near pivot (+ chart image) | Forming and within `near_pivot_pct` (3%) under the pivot, once per base | on |
| 📋 Daily digest | the four counts + the whole "what changed since last close" list | on |
| ⚡ Intraday heads-up | during market hours the price trades above a Forming name's pivot; **unconfirmed** until the close. Says 🟢 strong / 🟡 average / 🟡 weak volume (day's projected volume vs `intraday_volume_mult`) or ⛔ extended (above the buy zone: don't chase) | on |
| ⚠️ Failed breakout | a name that crossed its pivot today falls `failed_buffer_pct` (1%) back under it: don't buy / honour the stop | on (with intraday) |
| 🕒 Act-before-close check | at 3:15 PM, for every Forming name above its pivot: ✅ **holding** (volume on pace ≥ 1.5× and price in the upper half of the day's range), 🟡 weak, or ⛔ extended, with the decision chart and buy zone, so you can act before 3:30 PM. Up to 3 names get their own message; more go in one summary. At 6:30 PM the breakout alert says "✓ flagged at 3:15 PM", and a 3:15 PM "holding" name that didn't confirm gets "✗ didn't confirm on the close" | on |
| ⚙️ System | Kite login missing (3:30 PM), evening job waiting / failed / partial, no bar from Kite, Nifty 500 additions/removals | on |
| 🌙 Day summary | at `day_summary_time` (3:40 PM) on trading days, ONE message across the books (below) | on |
| ⚠️ Low-volume breakout · ▫️ Left a card | below the volume rule · dropped off a card (noisy) | off |

Every alert is sent **once** (`sent_alerts` key), so rescans and restarts don't repeat it. A failed send is retried on
the next run.

**🌙 Day summary** (`backend/alerts/daysum.py` gathers, `messages.day_summary` writes, the scheduler job `day_summary`
sends; key `{day}|day-summary`, kind `summary`, never held, recorded in `job_runs`). One message at
`alerts.day_summary_time` (3:40 PM, after the options book's 3:35 PM row) on trading days, one line per book that had
anything today, the value and the day's P&L always in the same place; a book with nothing is left out:

```
🌙 Day summary · Mon 16 Nov
💰 Real · ₹3,08,793 · today −₹1,702 · 1 stop hit (LAURUSLABS) · 0 orders failed · tomorrow 3 BUYs 1 EXIT
📝 Paper E+ · ₹3,11,153 · today −₹1,751 · 1 stop hit
🧩 Options · paper · ₹2,99,417 · today −₹583 · 1 trade · VWAP stop
🤖 AI · tonight after 6:30 PM: notes, why, suggestions, ratings
```

Real: the value at the stop watch's last price, today = value − the previous close's equity (money added today left
out), the stops sent today, the failed orders, and tomorrow's BUYs / EXITs once the evening has planned them. Paper is
marked by the evening job: with `alerts.day_summary_final` on (default) the 3:40 PM message has no unmarked paper line,
one "📝 paper marked at 6:30 PM · full summary then" line instead, and the job `day_summary_final` sends the full summary
("🌙 Day summary · Mon 16 Nov · full", key `{day}|day-summary-final`) at 6:35 PM (`job_time` + 5 min) once every paper
book is marked (it waits 10 min at a time, until 10:30 PM); off: the old "today at the 6:30 PM mark" line. Options: the `options_days` row of
the day. AI: what runs tonight, or "n notes · n suggestions · n rated" once the night has run. The options book's own
3:35 PM summary line is **no longer sent** on its own: its data stays on the pages, in the API's alert list and in `options_days`. Settings: `alerts.day_summary` (on),
`alerts.day_summary_time` (15:40). Tests: `tests/test_day_summary.py`.

**Decision charts** (`backend/alerts/decision.py`). Each stock alert carries an annotated image plus matching text lines,
so you can decide at a glance:

| Marker | Meaning |
|---|---|
| ① pivot line + shaded **buy zone** | the trigger level, and pivot → +`buy_zone_pct` (5%): above it the stock is extended |
| ② ③ ④ … | the base's pullbacks with depths (they should shrink) |
| **S** stop line | last pullback low minus a buffer, capped at `vcp.max_stop` under the pivot |
| volume dry-up band | the base's volume vs the 50-day average |
| breakout callout | date, % through the pivot, volume ratio |
| **E** exit day | played-out alerts: the day and the reason the run ended |
| now / **LIVE** | the latest close, or today's still-forming candle for intraday heads-ups (unconfirmed) |

The right-hand panel shows a **verdict** (e.g. "VCP breakout ✓", "Breakout ✓ · not a VCP", "Failed breakout so far"),
a ✓/✗ checklist (Trend Template, RS, shrinking pullbacks, dry-up, tightening, breakout volume, close-in-range,
not extended), the levels, and what to watch. The caption repeats it as `Verdict / Why / Caution / Levels / Watch`
lines. With `capital` > 0 it also shows a position size: `capital × risk_pct ÷ (entry − stop)` shares. The size is
off by default. Choose which alert kinds get images in **Alerts → Decision charts**. Without matplotlib the text lines
still go out. On any stock chart, **Preview alert chart** shows the exact image (auto-picks the kind from the stock's
current stage, or choose one). These are the screen's rules, not advice.

### Kite login link

Kite sessions end at **6:00 AM IST** whatever time you log in, so a session that lasts the day can only
start after 6:00 AM. The bot sends a **🔑 Log in to Kite** button. Tap it on the Mac or phone, log in on Zerodha's
page, and the token is saved. You get a "✅ Kite connected" page and a Telegram
confirmation.

| When (IST, trading days) | Sent if |
|---|---|
| 5:45 AM heads-up "session ends at 6:00 AM" *(off by default)* | a token is active |
| 6:01 AM link: "new Kite day" | Kite doesn't accept a session |
| 8:45 AM link: "still not logged in" | the 6:01 AM link wasn't used |
| 3:30 PM reminder and the 6:30 PM evening job | still no login (now with the link) |
| any time 6:00 AM–11:00 PM (checked every 30 min) | Kite rejects the held session (logged out / revoked) |
| `/login` to the bot, or **Send login link now** | on demand (`/status` shows the session) |

- **Checked, not assumed:** before each link the app asks Kite (`profile`) whether the session works. A
  network error doesn't count as logged out.
- **Mac asleep:** missed times catch up as **one** link when the app wakes.
- **Safe links:** each works once, for 15 minutes; a newer link cancels older ones (a stale button shows
  "link expired"). It's the normal Kite URL plus `redirect_params=n=<one-time code>`, checked on the way back.
  Only your chat's `/login` is answered.
- **From a phone:** Kite returns to the redirect URL registered on the Kite developer console, so that
  address must be reachable from the phone. On the Mac alone it is `http://127.0.0.1:8000/…` (links work on
  the Mac only). With Tailscale or the cloud deployment, set `PUBLIC_BASE_URL`, then copy the URL shown in
  **Alerts → Kite login link** into the Kite console. Set `BP_DASHBOARD_PASSWORD` whenever the app is
  reachable from outside: the dashboard then asks for it, while Telegram links prove themselves with
  their one-time code.
- Settings: `login_links`, `login_times`, `login_heads_up`, `login_heads_up_time`, `login_every_day`,
  `login_check_min`.

### Market health and A/B priority

Each scan computes one **market status** (`backend/engine/market.py`, thresholds in **Settings → market**):

| Signal | Healthy when |
|---|---|
| Nifty 500 vs its 50- and 200-day averages, 50-day rising | above both, rising |
| Breadth: % of the 500 above their own 50-day line | ≥ 50% |
| Distribution days: index down ≥ 0.2% on higher volume, last 25 sessions (volume = total of the 500 stocks, since Kite index candles have no volume) | ≤ 4 |
| Breakouts working: of breakouts in the last 20 sessions, the share still above the pivot | ≥ 50% |

- **🟢 Uptrend**: all of the above healthy.
- **🔴 Correction**: index below its 200-day, or breadth under 35% while the index is below its 50-day (or the
  index is unknown), or 7+ distribution days.
- **🟡 Under pressure**: everything in between.

The status shows on the Screens home (market card with each signal and a 60-day strip). Every alert starts with a
market line, e.g. "Market 🟢 Uptrend · breadth 64% · 3 dist. days · breakouts working 7/10". Intraday alerts add
today's Nifty 500 move, and the digest has a fuller block.

**A/B priority** (`backend/alerts/priority.py`):
- A setup: VCP qualifies, RS ≥ 85, Trend Template ≥ 7/8, industry in the top third, market not in correction.
- A setups alert at once, tagged 🅰️. B setups go to the digest only (or send, tagged 🅱️, or off).
- Tiered alerts: breakout, near pivot, forming, intraday heads-up, 3:15 PM check (B names appear in its summary).
- Sell-side alerts (below pivot, played out, failed breakout, didn't confirm) are always sent.
- In a correction, buy alerts carry a caution (or are muted with `correction_mode: mute_buys`).
- With `capital` set, sizes follow the market: ×1 uptrend, ×½ under pressure, ×¼ in correction.
- A/B badges appear on the stage cards and table rows.
- Long photo captions are now split at a line break: the rest follows as a message, instead of being cut (which
  could break the HTML).

### Daily plan: Top setups, morning plan, opening check

`backend/alerts/plan.py`. After the evening scan, the Forming setups are ranked:
rank = VCP score (or 0.6 × RS) − 2 per % under the pivot + 10 for an A setup + 8 when **coiled**. Coiled means the
last bar is an NR7 (narrowest range of the last 7) or an inside day, on volume ≤ 0.5× average, within 3% of the pivot.

| When (trading days) | Message |
|---|---|
| 7:00 PM (waits for the evening scan) | 🎯 Top 5 for the next session: trigger, buy zone, stop, size, tier, coiled; then a decision chart each. The list is saved (`daily_plan`) |
| 8:50 AM | ☀️ Today's plan: market line and the saved triggers |
| 9:10 AM | 🔔 Opening check for the plan names: ⛔ gapping above the buy zone (don't chase), 🟢 opening above the pivot, 🔻 below the stop (skip) |

The Screens home shows the plan; Alerts → Daily plan has the switches and times, plus **Top setups now**.

### Position guard

`backend/alerts/guard.py`. After each evening scan, the app reads your **Kite holdings and today's CNC buys
(read-only, no order code)**. It follows each one with the setup's pivot and stop (VCP stop, else pivot −8%; or
average −8% when there's no setup); you can change a stop on the Screens home. Rules:

| Alert | When | Repeats |
|---|---|---|
| 🛑 Stop | close below your stop | every day while true |
| 📉 50-day | close below the 50-day line | once |
| 💰 Profit zone | +20% from your average (`profit_zone_pct`): consider selling part | once |
| 🎈 Extended | close 25% above the 50-day line (`extended_pct`): consider tightening | once |
| ⚠️ Failed | back under the pivot within 3 sessions of buying (`failed_days`) | once |

Plus one evening line per position: price, gain %, R multiple, days held, stop. Sold positions drop off.
**Run guard now** (Alerts tab) syncs and checks on demand.

### Market hours: live guard, entry checklist, Today page

`backend/alerts/live.py`, run from the 5-minute intraday job, the 9:10 AM opening check and the 3:15 PM close check
(read-only Kite quotes and history, never orders).

**Live position guard** (`live_guard`; each alert once per stock per day, kept across restarts in `intraday_flags`):

| Alert | When |
|---|---|
| 🔻 Under stop | the price trades below your stop. Unconfirmed until the close (the 3:15 PM check says whether it recovered); with `hard_stop` on it says "exit now" |
| ⚠️ Heavy selling | down `live_drop_pct` (4%) or more today on `live_drop_volume` (2×) normal volume for the time of day, still above the stop |
| 🌅 Opened under stop | at the 9:10 AM opening check: a gap the stop can't protect against |
| 🕒 Positions at 3:15 PM | names that were under the stop or sold off today: still under → "your rule says exit, act before 3:30 PM"; back above → ✅. Sent only when something needs you |
| 🆕 Now following | Kite holdings are re-read every `holdings_refresh_min` (30) in market hours, so today's buy is guarded within the half hour |

The live alerts carry **📈 Chart** and **🔕 Quiet today** (no more live alerts on that stock today; the evening guard
still runs). One extra Kite quote call per 5-minute tick covers every position.

**Entry checklist** (`entry_checklist`) on every intraday heads-up and the 3:15 PM check:

| Check | Passes when |
|---|---|
| Buy zone | within pivot … +`buy_zone_pct` (5%) |
| VWAP | above Kite's average traded price for the day |
| Volume | on pace for ≥ `intraday_volume_mult` (1.5×) the 50-day average (NSE volume curve) |
| Leader | up more than the Nifty 500 today |
| Opening range | over the high of the first `opening_range_min` (30) minutes (one 5-minute history call per stock per day) |

🟢 **Valid entry** = all five · 🔴 **Skip** = beyond the buy zone, or under VWAP on weak volume (pace < 1×) ·
🟡 **Wait** = the rest (a check without data yet counts as not passed). A valid entry adds **🎯 Buy up to** (top of
the zone), the stop (the setup's, else pivot −8%) and, with `capital` set, the **quantity** and ₹ at risk
(capital × `risk_pct` × the market size factor: ½ under pressure, ¼ in a correction). A 🟡 that turns 🟢 later
the same day gets one **⬆️ now a valid entry** note. Breakouts still count only on a close above the pivot.

**Today page** (⚡ Today tab; on a phone it takes the Data slot in the bottom bar, Data moves to More):
market strip (status, Nifty 500 and VIX today, size note), your positions (live price, day %, R, stop distance,
under stop / recovered / heavy selling) and the plan plus Forming names within `today_near_pct` (3%) of their pivot
(live price, % vs pivot, VWAP ▲/▼, volume pace, vs Nifty, the verdict and quantity; tap a setup for its checklist).
Today's 5-minute line next to each name, with the stop or pivot dashed. It refreshes every 30 s while NSE is open
(`GET /api/today`: one Kite quote call, cached 25 s; sparklines `GET /api/today/sparks`, cached 5 min) and shows the
names without prices when there is no Kite login. The Screens positions card shows the same live price, chip and a
stop-distance bar while the market is open.

### Trend Breakout (swing backtest + evening scan)

`backend/engine/trend_breakout.py` and the **📈 Trend Breakout** tab (on a phone: More → Trend Breakout). A long-only
swing strategy on Zerodha delivery, from the stored daily candles only (no 5-minute data, no extra Kite requests).
It is a port of the "breakout" strategy in `randan96mk/Backtest` `swing.py` (baseline settings); on the same candles
the two give identical trades and equity, including all 14 robustness variants. **Signals only: never orders.** It
replaced the ORB + VWAP intraday backtest (2 years: 986 trades, net −₹82.9k after ₹1.05L costs, profit factor 0.71).

| Step | Rule (`breakout.*` settings) |
|---|---|
| Data | NIFTY 50 sessions over `test_years` (6) + `warmup_years` (1.2) to the latest candle; the first `warmup_sessions` (260) only warm up the indicators. Today's Nifty 500 list (survivorship bias) |
| Decided | on a day's close, filled at the **next day's open** (no look-ahead) |
| Market filter | the **half filter** (`regime`, `regime_mode` = `half`): all 10 slots while NIFTY 50 closes over its 200-day SMA, 5 while it is over its 50-day but not its 200-day, no new buys under the 50-day; positions keep their exits |
| Universe | each day the `top` (300) by 20-day average turnover, close ≥ ₹`min_price` (100) |
| Entry | close > SMA50 > SMA150 > SMA200; SMA200 over its value 20 sessions earlier; close ≥ 0.75 × 52-week high and ≥ 1.30 × 52-week low; close > the previous `hi_window` (20)-day high; volume ≥ `vol_mult` (1.5) × the 50-day average; not held |
| Ranking | more signals than free slots: the highest 6-month return first |
| Size | up to `max_pos` (10), equal weight: qty = ⌊min(equity / 10, cash) / (fill × 1.0012)⌋, skipped under 1 share |
| Stop | max(close − `atr_mult` (2) × ATR14, close × (1 − `stop_pct` 8%)), fixed at the signal; a low at or under it exits at min(open, stop), from the entry day |
| Exit | a close under SMA`exit_sma` (50): out at the next open. No target. The end of the test closes at the last close |
| Costs | delivery: STT 0.1% both sides, NSE 0.00297%, SEBI ₹10/crore, GST 18% on those two, stamp 0.015% on buys, DP ₹15.93 a sale; `slippage_pct` 0.10% a fill, stressed `stress_slippage_pct` 0.25% |

The tab: the funnel (sessions → stock-days → signals → trades), the verdict (✅ only if net is positive after costs in
development, validation and out-of-sample, stressed too, and the CAGR beats NIFTY 50) with the survivorship and
"past results" caveats, KPIs (net = gross − costs, CAGR vs NIFTY 50, won %, profit factor, worst drawdown, average
hold, costs a trade), the curve (normal, stressed, NIFTY 50 on the same ₹2L), the three periods (before costs, costs,
after costs, stressed, NIFTY 50), year by year vs NIFTY 50, how trades ended (stop / trend exit / end) and signals
not taken (no free slot / market filter off / too small), **robustness** (each of 14 settings moved one step: volume
×1.3 / ×2, stop 6% / 10%, ATR ×1.5 / ×3, breakout 10 / 55 days, exit SMA 20, 5 / 15 positions, top 100 / 300, no
market filter: "N of 14 pass"), tonight's scan, and every trade (gross, costs, net apart).

**Running it.** **Run the backtest** / **Re-run** (`POST /api/breakout/run`) runs it in the background from the
stored candles (a few minutes: 30 simulations with the robustness block) and refreshes the scan. Missing history comes
from the normal daily backfill (`ingest.history_years` 8). The run is stored in `breakout_runs`.

**Evening scan** (the evening job, after the sync; Kite holdings are never read): the market filter state and the
day's breakout buys ranked (close, stop, stop %, quantity at capital / 10, value, ₹ at risk). In the summary alert style it
is a "📈 Trend Breakout" section of the 7 PM evening report; otherwise its own silent message. Every line says
"signals only, no orders".

**One variant: E+ · half filter, top 300, late trail** (since 2026-11-06; the old **A · 200-day filter, top 200**
was removed and its paper history deleted on upgrade, see the development log). The rules above with the half market
filter (`regime_mode` = `half`, from swing.py `filter_day`): all `max_pos` (10) slots while NIFTY 50 closes over its
200-day SMA, `max_pos // 2` (5) while it is over its 50-day but not its 200-day SMA, no new buys below the 50-day;
size stays equity / 10 and the filter never sells. The universe is the **300** most traded stocks (`breakout.top`; one
universe function `liquid(day, top)`), its robustness neighbours 150 / 450. A stock that later drops out of the
universe is never sold for that. A run made with another universe or trail setting is flagged stale on the tab (and
re-runs every evening). The late trail (`late_at` 100%, `late_pct` 25%): once a position's best close is +100% over
the entry, the stop follows 25% under the best close, only ever raised. Real orders show the universe and turnover
rank; paper notes a universe change in its log. Stocks without enough daily candles are logged by name and listed on
the tab. `./docker.sh verify-e300` and `./docker.sh verify-eplus` print read-only checks: a sample day's universe and
ranks 201–300, the E / E+ backtest next to the expected numbers, the trail's trades and dry runs of the paper and
real evening plans. On the same candles the engine gives identical trades to swing.py (defaults + 14 neighbours at
both slippages; 18 neighbours with the trail). The tab shows E+ │ NIFTY 50 for the results, the curve (normal /
stressed), the three periods, years, robustness ("N of 18 pass"), exits and skipped signals, and the trades; the
evening scan shows the filter (FULL / HALF / OFF). A "How it works" box explains the rules in plain words from the
live settings. The saved run keeps the shape `run.variants.E` and the scan `filters.E`, so the API did not change
shape.

**Blinking signals** (`GET /api/attention`): a dot on the 📈 and 📝 tab names and a strip at the top of each tab —
⚠️ something to fix (no Kite login, no scan, paper drifting from the backtest), 🔴 a holding to SELL at open or a paper
stop / exit today, 🟡 a market filter changed at the last close, 🟢 buys waiting for the next open, 🔵 a run in
progress. The dot stops blinking once the tab is opened, until the reasons change (and never blinks with "reduce
motion" on).

**Every evening** the job also re-runs this backtest in the background (once it has been run), so its results reach
the latest session without a click.

### 💰 Real trading (orders to Tradetron by webhook)

`backend/engine/real.py`, `backend/broker/tradetron.py` and the **💰 Real trading** tab. The Trend Breakout orders
are sent to **Tradetron** by webhook (`BUY` with a quantity, `EXIT` without one so Tradetron closes the whole
position; the payload is the key/value format with `sig_action` last). **No order ever goes to Kite**: Kite is only
read for prices. Whether Tradetron routes them to the broker or keeps them in its offline mode is set in Tradetron.

- **Token**: `TRADETRON_TOKEN` in `.env` only (never in git, the logs, the order log or the screen).
- **Evening** (after the scan): the account is marked at the close (morning fills corrected to the day's open from
  the daily candle) and tomorrow's orders are planned with the E+ rules (`real.variant` is `E`, the only value since A
  was removed): EXIT on a close under SMA50; BUY the ranked breakouts into the free slots under the half filter at
  account value ÷ 10, within `max_order_pct` (15%) of the account value and `max_buys_per_day` (5).
- **`send_gap_s`** (10 s): the pause between two order webhooks; two inside one Tradetron evaluation overwrite each other and one is lost.
- **`send_time`–`send_until`** (9:16–9:30 AM): EXITs, then BUYs, **each sent once** (one key per day, stock and
  action); a failure is logged and alerted, never retried.
- **Stops**: no stop-loss orders. Every `stop_check_min` (5) minutes in market hours the app reads live prices and
  each position's **day low**, and sends EXIT once either is at or under its stop, so a stop touched between checks,
  or while there was no Kite login, still exits at the first check after the login (a morning buy only counts lows
  after its fill). Positions open and no Kite login: a loud 🚨 "STOPS NOT WATCHED" Telegram alarm every
  `nologin_alarm_min` (30) minutes until the login. Optional `real.send_stop` (off): each BUY also carries its stop as
  `sig_stop` so Tradetron can exit on its own (turn on once the Tradetron strategy reads it).
- **Switches**: `real.enabled` (ON by default) and the ⛔ kill switch on the tab; both must allow sending.
- **Morning dry run** (`real.preview_time`, 9:00 AM, until `send_until`): the Real page's "This morning · orders at
  9:16 AM" panel (`GET /api/real/morning`, live on the stream topic `real_morning` every 30 s) shows the plan as it
  will go out, with a countdown, the facts (capital · cash, slots, filter, gap and the estimated total, the guard),
  and a **Send switch per BUY**: off = skipped for today only (`POST /api/real/skip {symbol, on, note}`; EXITs
  cannot be skipped, 400); **Hold all today…** skips every BUY (`POST /api/real/hold`); **Send now…** runs the send
  at once (`POST /api/real/send-now`; refused when off / killed, before 9:15 AM, after `send_until`). A skipped BUY
  is logged in the order log as `skipped` with the reason, never sent and not retried that day; the evening plan
  clears the skips. The kill switch and the enable switch are never touched by a skip. The 9:00 Telegram reminder
  lists the same orders, the skips and the facts, and takes the replies `skip SYMBOL`, `unskip SYMBOL` and `hold`
  (refused after `send_until`). **Results guard**: `real.results_guard_sessions` (3; 0 = off): when the plan is
  written (evening and ↻ Re-evaluate) and again at the 9:00 reminder, a BUY whose next results date (the stored NSE
  calendar) is within that many sessions is pre-skipped "by the results guard" (⚠ tag with the weekday); switch it
  back on from the page or with `unskip`, and the guard leaves it alone for the day. After the send the panel is the
  day's order log (n sent · n failed · n skipped, the send times).
- **Capital** (`POST /api/real/capital`, the box on the tab): before the start it is simply the starting amount;
  afterwards a change counts as money added or withdrawn (cash moves, the profit so far and the curve stay, a
  withdrawal can't exceed the cash), and tomorrow's unsent BUYs are re-sized at once. The tab shows what it means
  now: size per stock = account value ÷ 10, largest order = 15% of the value; quantity = size ÷ price, whole shares,
  within the cash left.
- **Tracking**: capital `real.capital` (₹3,00,000), before costs · charges · after costs, realised / unrealised,
  positions, the trade log and the **order log** (every webhook with Tradetron's reply, never deleted). The broker's
  own fills are not visible; prices are the ones seen when sending, corrected to the day's open in the evening.
- **Telegram**: always loud and labelled **💰 REAL**: tomorrow's orders (evening), orders sent (morning), stop hit ·
  exit sent, failures and "stops not watched". The 🔴 dot on the tab and a strip at its top flag what needs a look.
- **↻ Re-evaluate** (the button on the "Orders for the next open" panel, `POST /api/real/replan`; also run by itself
  after a capital change): the next open's plan is rebuilt from the evening's data (the stored candles, no Kite call)
  and the account as it is **now** (capital, cash, positions, `max_pos`, the daily limit). Orders already sent or
  failed today stay as they are and are never planned again. The panel lists every breakout with its quantity and
  capital, or why it waits (no free slot, cash, daily limit, filter OFF, under 1 share), the idle cash, and the
  smallest `max_pos` that would put that cash to work (size = value ÷ N); "Raise to N · plan" saves `breakout.max_pos`
  through the settings (`{max_pos: N}` in the body) and re-plans. Nothing is sent by the panel: the orders still go
  out at `send_time` with the enable switch, the kill switch and the daily limit as today, and the evening job keeps
  overwriting the plan. The backtest ran with `max_pos` 10 (the default): re-run it after a change.
- API: `GET /api/real`, `POST /api/real/settings` `{enabled, variant}` (`variant` only accepts `E`), `POST /api/real/kill?on=`,
  `POST /api/real/reset`, `POST /api/real/replan` `{max_pos?}`, `POST /api/real/capital` `{capital}` (returns the
  re-plan under `replan`). Corrections: `POST /api/real/position/{symbol}` `{qty?, entry?, stop?, note}` (`?dry=1` for the
  effects only), `DELETE /api/real/position/{symbol}` `{note}`, `POST /api/real/position` `{symbol, qty, entry, day,
  stop?, note}`, `POST /api/real/trade/{id}` `{exit?, qty?}` (`?dry=1`).
- **Correcting a position** (✎ on a row of Open positions, "+ Add a position", ✎ on a trade): the broker's fills are
  not visible, so a webhook BUY is booked at an estimated entry ("est. entry") and a trade placed by hand is not
  known at all. Edit the quantity, entry or stop (Save… first shows the effects: P&L before and after, the cash,
  the EXIT quantity, the stop distance): cash and charges move exactly like the evening's correction, `est` is
  cleared (the evening no longer touches it), the first entry is kept, and every rule follows the new values (the
  EXIT sends the new quantity, the 5-minute check uses the new stop, the E+ trail arms at +100% from the new entry
  and only ever raises an edited stop). "Remove from tracking…" drops a position whose order never filled (cash and
  charges back, as if never bought). "+ Add a position" tracks a hand-placed trade (stock in the universe, a free
  slot and the cash; the stop defaults to the strategy's rule: ATR × atr_mult or stop_pct under the entry). Trade
  log ✎ corrects a closed trade's exit price / quantity (net and cash follow). Every correction is a line in the
  order log ("edited X: entry 2,435.10 → 2,441.50 · by you") and in the row's "edited" tag; nothing is sent to the
  broker and the switches are untouched. Paper has no edits.

#### Real · fill confirmation (after the 18 Nov incident)

**Why**: the app books a position as soon as the webhook is accepted (HTTP 200), but an accepted webhook is not a
fill. Twice (GLENMARK 3 Nov, HEGAM 6 Nov) the webhook side accepted a BUY and never placed it, so the app held phantom
positions. On 18 Nov the phantom HEGAM's stop fired, the app sent `EXIT HEGAM`, and the Tradetron strategy (its exit
rule does not check the symbol) sold MOTILALOFS instead. The answer is a switch, `real.exit_needs_confirm`, **off by
default**: buys and exits run on their own as they always did and nothing is asked of the owner (no ⏳ rows, no Home
item, no Telegram line). With the switch **on**, every BUY must be confirmed by hand and nothing in the app ever sends
an EXIT for a position whose fill was not confirmed: the 9:16 AM "ORDERS SENT" message ends with "Once you see the fill,
reply `filled SYMBOL`", at `confirm_time` without an API key a once-a-day nudge "⏳ REAL · 2 fills not confirmed yet ·
reply filled S1 · filled S2 · no EXIT goes out until you do" lists what is still open, and the rest of this section
applies.

- **Confirmation state**: every Real position has `confirmed` (+ `confirmed_at`, `confirmed_by` manual | api | owner |
  migration) and `unconfirmed_since`. A BUY booked from a webhook starts **unconfirmed**; the evening est-fill correction
  (to the day's open) does not confirm it; "+ Add a position" is confirmed (by "owner"). A position with no flag counts
  as unconfirmed (the gate fails closed). Migration (`_migrate_real_confirm`, once, key `real.confirm.migrated`): the
  positions open before the update were reconciled by hand that day and are marked confirmed, by "migration".
- **The EXIT gate** (`real.exit_needs_confirm` = true): the stop watch (and the E+ trail's raised stop), the morning
  plan's EXITs, Send now and ↻ Retry never send an EXIT for an unconfirmed position (`real._assert_exit_ok` raises
  `UnconfirmedExit` right before every EXIT webhook, and the tests check no sender call happens; with no config given
  it fails closed). Instead: one Telegram alert a day per stock (kind `real`,
  never held) "⚠️ REAL · SYMBOL stop hit but the buy was never confirmed · no EXIT sent · confirm it (reply `filled
  SYMBOL`) or remove it (`unfilled SYMBOL`)", a red item on Home "Needs a look" and the Real tab, and the row shows
  "stop held". Nothing is written to the order log for a held EXIT (it was never sent), so once confirmed the next
  stop check sends it normally.
- **Confirming by hand**: the Real page's row line "⏳ fill not confirmed" with **✓ filled** (confirm: "You saw this
  BUY filled on the broker's side? The app then watches its stop and may send an EXIT.") → `POST
  /api/real/position/{symbol}/confirm` `{note}`, and **✗ never filled** → the existing remove-from-tracking. Telegram:
  `filled SYMBOL` confirms at once; `unfilled SYMBOL` asks first and removes it on `yes` within 10 minutes (a bare
  `yes`; `yes N` stays the AI suggestions' reply).
- **The fill check (read-only API)**: `backend/broker/tradetron_api.py` reads the webhook side's Developer API with
  `TRADETRON_API_KEY` (`.env` only, never logged; `Authorization: Bearer <key>`) at `TRADETRON_API_URL` (default
  `https://api.tradetron.tech/api/v1`), at most 12 calls a minute (one call per check). `confirm_from_api` reads the
  open positions of deployment `real.tt_sid`; an unconfirmed position held there with at least its quantity is
  confirmed (by "api"), one not there stays unconfirmed. It runs at `real.confirm_time` (10:00 AM) on trading days,
  in the evening job, and from the Real page's **Check fills now** (`POST /api/real/confirm`). No key: skipped
  quietly (status "no key"), the page says "fill checks: manual (no API key)". **It never sends an order of any
  kind.** The endpoint paths are not confirmed yet: `DEPLOYMENTS_PATH = "/deployments"` and `POSITIONS_PATH =
  "/deployments/{sid}/positions"` at the top of the file; the parser is tolerant (any object with a symbol-like key
  instrument | symbol | tradingsymbol | underlying and a quantity key quantity | qty | net_qty | open_qty; a symbol
  seen twice keeps its largest quantity, never a sum).
- **Evening line** (Telegram, when the key is set): "🔎 Real vs webhook side: 11 of 11 positions confirmed · extra on
  the webhook side: none" — a symbol open there but not in the app is listed. A flag only: never an order.
- **Health row** `real_fills`: ok when no unconfirmed position is older than one session, warn otherwise.
- **Hand tools** (✎ menus on the Real page; none sends anything; each is a line in the order log "… · by you ·
  <note>" and a Telegram activity line):
  - **Sold outside the app** (✎ on a position): `POST /api/real/position/{symbol}/close` `{price, qty?, at?, note}`
    closes it (or `qty` of it; the rest stays) at that price with the usual charges; trade `why` "hand", `by_hand: true`.
  - **Add a closed trade** ("+ Add a closed trade" on the Trade log): `POST /api/real/trade` `{symbol, qty, entry,
    entry_day, exit, exit_day, note}`: a trade the app never saw, costs computed, `by_hand: true`; cash and realised move
    by its net.
  - **Mark as never filled** (✎ on a trade): `POST /api/real/trade/{id}/void` `{note}`: the row stays (never deleted),
    tagged `void: true` ("never filled"), and is left out of the P&L, the win rate, the curves (the stored curve from
    its exit day loses its net) and the day summary; cash and realised are reversed.

**Settings** (`real.*`):

| key | default | what |
|---|---|---|
| `tt_sid` | 0 | the webhook side's deployment id for the fill check (0 = not set: fills confirmed by hand only) |
| `confirm_time` | 10:00 | the fill check on trading days (24-hour in Settings, shown 10:00 AM; "" = off); again in the evening |
| `confirm_alert` | true | Telegram: the buys the fill check confirmed and the evening "Real vs webhook side" line (the gate's alert always goes) |

### 🧩 NIFTY options — book, page, alerts

The options module (`backend/options/`, `frontend/src/components/OptionsPage.jsx` under Strategies › 🧩 Options, shortcut
g+o): one **paper** book (`options.capital`, ₹3,00,000, deposits like the other books) that sells **one NIFTY weekly credit
spread a day** (three trades at most with the re-entries and the afternoon pair: see "Options · more entries") on the
opening-range bias, confirmed by the option chain, and is flat by 15:10. NIFTY weekly
options only; no backtest (Kite keeps no history for expired options). The **Real switch exists but cannot be turned on**:
"no webhook yet · stays off" (`PUT /api/options/settings {real: true}` and `PUT /api/config/options {real: true}` answer
400 "not wired"; there is no sender and no token). Kite is used for quotes and 1-minute candles only; nothing reads broker
positions, and a chain fetch for ±12 strikes is one quote call.

**Contracts** (`instruments.py`): the NIFTY option rows of the NFO dump once a day (`options_contracts`, near and next
weekly expiry, the lot size from the dump, never hard-coded); the nearest expiry is the day's; sessions to expiry are shown
everywhere; expiry day is traded with the tighter stop.

**Bias** (`bias.py`, 9:45–11:00 on 5-minute closes): opening range = the NIFTY 50 index 9:15–9:30 high / low (1-minute
candles, token 256265); **BULLISH** when a 5-minute close is above the range high AND above VWAP AND at or over the previous
day's high; **BEARISH** is the mirror (below the range low, below VWAP, at or under the previous low). VWAP comes from the
near-month NIFTY futures' 1-minute candles (the index has no volume), labelled "VWAP (futures)". No break by `window_end`
(11:00) → "no trade today".

**Chain score** (`chain.py`, 0–3 at the moment of the bias): (1) **walls**: the biggest put OI strike below spot =
support, the biggest call OI strike above = resistance; +1 when a bullish bias has spot over the nearest call wall or
≥ 0.5% over the put wall (mirror); (2) **OI change** since the 9:30 snapshot (else the previous close snapshot) on strikes
within ±2% of spot: +1 when put OI builds and call OI does not for a bullish bias (mirror); (3) **PCR** by OI over
±10 strikes: +1 over `pcr_bull` (1.1) for bullish / under `pcr_bear` (0.9) for bearish; PCR > 1.5 or < 0.6 is "crowded"
and halves the size. Score 2–3 → full size; 1 → half (so no trade when only one lot was allowed); 0 → no trade ("bias
found · chain disagrees"). The chain line (e.g. `support 24,800 · resistance 25,300 · put OI building · PCR 1.24 → 3/3`)
is step 4 of "How the bias was found" and goes out with the alert. IV (put side vs call side) is displayed, not a rule.
Delta / IV come from Black-Scholes on the mid (`greeks.py`, r = 6.5%, time = sessions / 252 with the intraday fraction).

**Strikes**: the sold leg = the **farther** of (1% OTM on the 50-point grid) and (the first strike with |delta| ≤
`max_delta` 0.30); for a bullish bias at or below the put wall when it is within 1.5% (mirror: at or above the call wall);
the sold premium must be ≥ `min_premium` ₹20, else one strike nearer up to delta 0.35, else no trade. The hedge = sold ∓
`hedge_points` (250); 200 when its premium is under ₹2. **Size**: 1 lot per `capital_per_lot` (₹1,50,000), `max_lots` 2;
India VIX > `vix_half` (20) halves (1 lot at least).

**Exits** (checked every minute while open): the sold premium ≥ entry × (1 + `stop_pct`/100) (100% = 2×; `stop_pct_expiry`
70% on expiry day), or — while `vwap_exit` is on — `vwap_stop_closes` (2) 5-minute closes in a row back through VWAP
against the bias, or one close through it by at least `vwap_stop_margin_pts` (10 NIFTY points; 0 = off; closes 1 +
margin 0 = the first close through, the old rule); once the sold premium has decayed `be_after_pct`
(40%) the stop becomes **breakeven** (exit when the spread's value is back at the entry credit); **target** when the
spread's value ≤ (1 − `target_pct`/100 = 40%) of the credit; **time exit** at `time_exit` (15:10); a **hard exit** at
15:20 at the last known mids if the 15:10 one found no quote; the kill switch closes at once; **nothing is ever held
overnight**. One re-entry a day, only when the bias flips before 11:00 (`max_trades_day` 2).

**Guards** (no new entry; an open spread keeps its exits): kill switch (`options.killed`), enable switch off, hold-today
(the page's Hold button, `POST /api/options/hold`, Telegram `opt hold`), an **event day** (`options.event_days`, ISO dates,
shown on the page), a gap at the open over `max_gap_pct` (1%) from the previous close, the **daily loss limit**
(`daily_loss_pct` 1.5% of capital on realised + open loss), 2 trades done, outside the window, no Kite login ("no data ·
Kite login missing", recorded and alerted once). Margin is an estimate, `margin_per_lot` (₹52,000) × lots; worst case =
spread width × quantity − credit.

**Paper fills and charges**: sell at the mid − ₹1, buy at the mid + ₹1 (never the last price); MTM every minute from the
quotes' mids; per order brokerage ₹20, STT 0.1% of the premium on the sell side, exchange 0.0495%, SEBI ₹10 a crore, GST
18% on brokerage + exchange, stamp 0.003% on the buy side (four orders a round trip).

| Table | Rows |
|---|---|
| `options_contracts` | the NIFTY weekly option rows per dump day (as_of, expiry, strike, type, token, tradingsymbol, lot_size) |
| `options_chain_snap` | chain snapshots (ts, kind open / bias / live / close, expiry, strike, type, ltp, bid, ask, oi, iv, delta): 9:30, every 5 min 9:45–11:00, every minute while a spread is open (the legs ±3 strikes), 15:30 (the next day's OI baseline) |
| `options_days` | one row a trading day: status, why, range, gap, previous day, VWAP, VIX, bias and time, score, chain line, strikes, credit, lots, result, P&L, charges, equity, the timeline |
| `options_trades` | closed spreads (legs with fills, credit, cost, charges, net, why, breakeven armed at, spot in / out) |
| `options_state` | the JSON book state (capital, cash, charges, deposits, today, the open spread, notes, the alerts) |
| `options_equity` | equity per day (gross before charges, NIFTY spot) |

Nothing is deleted: a day summarised again rewrites its row.

**Jobs**: one scheduler job, `options_tick`, every minute 9:15–15:40 on trading days while the book is active
(`book.due`, like Real; on the ⏱ Next up list). The minute's steps (`book.steps`, pure): first tick → contracts; 9:30
→ range, gap, previous-day levels, the 9:30 chain snapshot (OI baseline); 9:45–11:00 → the bias on each 5-minute close
with a chain fetch and snapshot; every minute while open → MTM, the stops, the target, the live snapshot; 15:10 time exit;
15:20 hard exit; 15:30 close snapshot; 15:35 day summary (→ `options_days`, `options_equity`). Health rows `opt_contracts`
(the dump's age) and `opt_chain` (the last snapshot).

**API**: `GET /api/options` (the summary: `{started, capital, cash, equity, net, return, mtm_today, realised_today,
open_pnl, charges, switches: {paper, real, enabled, killed, real_allowed, real_note}, settings, today: {status, why,
timeline, range, prev, gap_pct, vwap, vix, trades, realised, hold, no_data, size_note, closed, schedule}, guards: {kill,
enabled, paper, hold, event_day, event_days, gap, daily_loss: {used, limit, hit}, window, trades, no_data, trading_day,
vix}, margin: {per_lot, lots, est, worst_case, expiry, sessions_to_expiry, expiry_day, lot_size}, cards, open (the spread
with its legs, value, pnl, stops, `near_stop`, footer), bias: {state, at, score, line, steps, checks, window}, chain:
{strikes: [{strike, ce, pe}], walls, pcr, score, line, oi_chg, iv, baseline}, rules, days, trades, alerts, deposits, curve,
contracts}`; opening the page starts the book), `PUT /api/options/settings {paper, enabled}` (real → 400),
`POST /api/options/kill?on=`, `POST /api/options/close` (close the open spread now; the page confirms),
`POST /api/options/hold`, `POST /api/options/capital` (the days, trades and chain are in `GET /api/options`).
Stream topic `options`.

**Page** (per the approved mock): Switches (Paper, Enabled, Kill; Real disabled with its note) / Today timeline / Guards /
Margin · risk panels; six cards (capital, equity, today, win rate, days, charges); the Open spread table (legs) with its
footer line; How the bias was found (4 steps, step 4 carries the chain line); the Option chain panel (OI bars ±5 strikes,
OI change as colour, walls and PCR labelled); Rules; Recent days; Alerts. Home card "Options" and the spread's legs as
positions ("Options · paper"); Settings section `options` (Real hidden). Phone: panels stack, tables fold.

**Alerts** (Telegram, tagged "paper"; `backend/alerts/messages.py` `options_*`, sent by `run_options_tick` right after
the tick from the alerts the book recorded, each once — the key `day|opt-kind-key` in `sent_alerts`, so a restart never
repeats one; no extra Kite call): 🧭 the bias found in three lines: the SELL / BUY legs with lots and credit · stop /
target / worst case · margin · sessions · VIX (the price line and the chain scoring are on the Options page); 🎯 target / 🛑 premium,
VWAP or breakeven stop / ⏱ time or hard exit / ✋ closed by you with the P&L, the time held and "breakeven stop was armed
at …"; 🧭 "no trade today" at 11:00 with the range, where VWAP sat and the next look; the 3:35 PM day summary (trades,
P&L, book value and return since the start, days traded of days, win rate) is recorded for the API but no longer sent:
the book's line is in the one 🌙 day summary at 3:40 PM; one-liners for "bias found · chain
disagrees", the daily loss limit, an event day skipped, VIX half size, no sold strike with enough premium, and "no data ·
Kite login missing". Rupees use the Indian grouping (₹3,06,800), times are 12-hour IST. **Commands**: `opt` (today's
status, the open spread with its P&L, the book), `opt close` (close the open spread now, the exit line replies), `opt
hold` (no new entries today). **Attention** (the 🧩 dot): the kill switch, an open spread within 20% of the way to its
premium stop, the daily loss limit hit, no data on a trading day, no login with a spread open.

**Settings** (`options.*`, section "Options"; `real` is not shown and cannot be set):

| Key | Default | Meaning |
|---|---|---|
| `capital` / `capital_per_lot` / `max_lots` | 300000 / 150000 / 2 | the book's capital; 1 lot per this much; lots at most |
| `hedge_points` / `max_delta` / `min_premium` / `otm_pct` | 250 / 0.30 / 20 / 1.0 | the hedge distance; the sold strike's delta cap, premium floor and OTM floor |
| `stop_pct` / `stop_pct_expiry` / `be_after_pct` / `target_pct` | 100 / 70 / 40 / 60 | the premium stop (2×; 1.7× on expiry day), the breakeven switch, the target |
| `vwap_exit` | on | the VWAP exit (a switch on the Options page too) |
| `vwap_stop_closes` / `vwap_stop_margin_pts` | 2 / 10 | the VWAP stop: this many 5-minute closes through VWAP in a row, or one this many points through (paper) |
| `time_exit` / `window_start` / `window_end` | 15:10 / 09:45 / 11:00 | the time exit; the bias window |
| `max_trades_day` / `daily_loss_pct` / `max_gap_pct` | 3 / 1.5 / 1.0 | trades a day (re-entries count, the afternoon pair = 1; a saved 2 is raised to 3 once); the daily loss limit (% of capital); the gap filter |
| `reentry_same_bias` | on | after a premium / VWAP / breakeven stop, the same bias once more (once per bias) on a close back over the range and VWAP (a switch on the Options page) |
| `reentry_late` / `reentry_until` | on / 13:00 | re-entries (same or flipped bias) until this time instead of `window_end`; first entries keep `window_end` (a switch on the Options page) |
| `afternoon_sell` / `afternoon_time` / `afternoon_max_range_pct` | on / 13:30 / 0.6 | the afternoon pair: at this time, flat, the day's range ≤ this % of spot (a switch on the Options page) |
| `vix_half` / `pcr_bull` / `pcr_bear` | 20 / 1.1 / 0.9 | VIX half size; the PCR thresholds of the chain score |
| `margin_per_lot` / `event_days` | 52000 / "" | the margin estimate per lot; no-entry dates (ISO, comma-separated) |
| `paper` / `enabled` / `real` | on / on / off | the switches (`real` stays off: not wired) |

#### Options · more entries

Three entry modes, **all on by default (paper)**, each its own `OptionsConfig` key, a Settings help line and a switch in
the Options page's Switches panel (`PUT /api/options/settings {"reentry_same_bias" | "reentry_late" | "afternoon_sell":
bool}`, like `vwap_exit`). `max_trades_day` is 3 (every entry below counts; the afternoon pair counts as one).

1. **Same bias again** (`reentry_same_bias`): after a directional spread stopped out (premium, VWAP or breakeven stop —
   not a target, the time exit, the kill switch or "closed by you"), the book may re-enter on the **same** bias, once
   per bias a day, when a later 5-minute close is back on the right side of the opening range and the futures VWAP
   (bullish: close > range high and > VWAP; bearish: the mirror; the previous day's level is not needed), the chain
   score still confirms (≥ 1; 0 = "chain disagrees") and the daily loss guard allows. Timeline "re-entry · same bias ·
   after the VWAP stop at 9:55 AM: close 25,300 back over the range high 25,100 and VWAP 25,131 · sold …"; Telegram
   "<i>re-entry (2 of 3) · same bias · …</i>". The flipped-bias re-entry stays as it was ("re-entry · flipped bias ·
   sold …", Telegram "re-entry (2 of 3) · the bias flipped").
2. **Re-entries until 1:00 PM** (`reentry_late`, `reentry_until` "13:00"): re-entries (same or flipped bias) are looked
   for on 5-minute closes until `reentry_until` instead of `window_end`; **first entries keep `window_end`** (no first
   spread at 11:30). A day with a closed trade stays "closed" (open for a re-entry) until `reentry_until`, then "done";
   the bias step runs after 11:00 only while flat with a trade done. Expiry day keeps its own stop rules.
3. **Afternoon sell** (`afternoon_sell`, `afternoon_time` "13:30", `afternoon_max_range_pct` 0.6): once a day, the first
   tick at / after `afternoon_time` (before the time exit): when no spread is open, the day's range so far (high − low of
   the index's complete 5-minute bars since 9:15) is ≤ 0.6% of spot and spot is inside the opening range's band (range
   low − 0.25% … range high + 0.25%), the book sells **two** credit spreads: a call spread above and a put spread below
   (the usual strike selector per side: delta / premium / OTM / wall rules, `hedge_points`), half the directional size
   each side (1 lot each at ₹3,00,000; VIX halving as today, 1 lot at least). Exits per side: the premium stop
   (`stop_pct`; `stop_pct_expiry` on expiry day), breakeven after `be_after_pct`, the target (on that side's own
   credit), the time / hard exit; **no VWAP exit** (non-directional). Guards: kill switch, enabled / paper, hold-today,
   event day, the gap filter, the daily loss limit, `max_trades_day`. Telegram "🧩 Options · paper · afternoon sell ·
   1:30 PM · 25,350 CE / 24,750 PE · credit ₹6,038 · range 0.4% · exits: premium 2× · time 3:10 PM" with the legs and
   stops under it; a skipped look is a timeline line ("afternoon sell · no entry · day range 0.76% > 0.6%").

**The pair's shape**: `st.open = {kind: "afternoon", pair, sides: [CE spread, PE spread], …}` while open; in
`options_trades` **two rows, one per side**, each a normal spread row (sold / hedge / credit / qty / net …) plus `kind:
"afternoon"`, `pair: "<day>|<n>"` (the same on both), `side: "CE" | "PE"`, `bias: "NEUTRAL"`. Directional rows carry
`kind` first / flip / same and `entry_why`. The `options_days` row counts the pair as **one** trade (`trades`; `rows`
= rows written, `kinds` = ["first", "same", "afternoon", …]), `strikes` "25,350 CE / 24,750 PE", `result` "afternoon CE
time exit / PE target"; the 🌙 day summary line says "1 trade (incl. the afternoon pair)". Report as if replays each
side's row as its own spread with VWAP off under every rule.

**On the page**: the Switches panel (Same bias again · Re-entry to 1:00 PM · Afternoon sell), the Guards' "Entry window"
(… · re-entry to 1:00 PM) and "More entries" rows, the status lines with what can still open ("re-entry possible until
1:00 PM · bullish again on a close back over the range and VWAP · or a bearish flip · afternoon sell looks at 1:30 PM"),
the open panel with four legs for the pair, the bias panel's "Afternoon sell" step (why it did or did not sell), and
`GET /api/options` → `entries` ("entries: re-entry same bias · until 1:00 PM · afternoon sell 1:30 PM"),
`today.hint`, `today.afternoon`, `guards.entries`. All three off = the old flow (one re-entry, on a flipped bias,
inside the window; with `max_trades_day` 2).

#### Options · exit rules and Report as if

The premium stop defaults to **2×** (`stop_pct` 100: sold at ₹60 → stop at ₹120; `stop_pct_expiry` 70 = 1.7× on expiry
day; it was 1.5× / 35%), and the VWAP exit has its own switch, `vwap_exit` (default on; the "VWAP exit" switch next to
"Enabled" on the Options page, `PUT /api/options/settings {"vwap_exit": false}`, paper only). **Saved settings on the
server override these defaults**: a server that saved `stop_pct` 50 keeps 1.5× until it is changed in Settings → NIFTY
options. The entry message, the timeline's entry line and the open spread's footer say which rules are live, e.g.
"exits: premium 2× · VWAP on" (n× = 1 + `stop_pct`/100).

**Report as if · exit rules** (`backend/options/asif.py`, `GET /api/options/asif?days=60`, the panel on the Options page
with 30 / 60 / 90 days and a "per trade" fold) replays every closed spread of the window on its day's chain snapshots
(`options_chain_snap` kinds live / bias / close, the trade's expiry, the two legs; mid = (bid + ask) / 2, else the last
price) from its real entry, under four rules: **as is** (the saved settings), **2× only** (100 / 70, VWAP off), **2× +
VWAP** (100 / 70, VWAP on), **1.5× only** (50 / 35, VWAP off). Each snapshot before `time_exit` is tested as the book
does (breakeven armed after `be_after_pct`, the premium stop, the breakeven stop, the target); the first snapshot at or
after the time exit closes it (the 15:30 close snapshot when the 15:10 one is missing). Exit fills mid ± ₹1 a leg, the
book's `charges()`. The snapshots carry no VWAP path, so **a VWAP exit is never invented**: a rule with VWAP on keeps a
real VWAP exit at its real time and fills; a rule with VWAP off ignores it and keeps stepping. After a real price stop
the book stopped snapping every minute, so such a replay runs on the bias snapshots to 11:00 AM and the close snapshot
("thin", counted in the note). A trade whose day has no snapshots (or an old row without legs) is counted in `trades`,
marked `skipped` and left out of the sums.

Shape: `{from, to, days, trades, replayed, skipped, snapshots_ok, thin, rules: [{key, label, stop_pct, stop_pct_expiry,
vwap, actual, trades, won, net, avg, worst, exits: {premium, breakeven, target, vwap, time}}], per_trade: [{id, day, bias,
strikes, actual: {why, label, net}, by_rule: {key: {why, net, exit_t}}, skipped, thin}], note, time_exit}` (rupees
rounded to 2; `exit_t` 12-hour).

Tests: `tests/test_options_rules.py`, `tests/test_options_book.py`, `tests/test_options_api.py`, `tests/test_options_alerts.py`,
`tests/test_options_asif.py`.

### 🤖 Local AI (PR 1 · infrastructure)

`backend/ai/` (`client.py`, `guard.py`, `queue.py`, `control.py`) and `frontend/src/components/AiPage.jsx` under
**System › 🤖 AI** (route `system/ai`; a "🤖 AI · idle · 0 queued" chip sits next to the Real chip on every page). A
**local language model that reads and explains and never trades**: later PRs make it write night notes on filings and
trades, a morning brief and answers to questions from the app's own data. It **never** places, changes or cancels an
order, never touches a setting, a switch, a stop or a capital figure, never sends anything off the server and never
deletes data; every job and every note stays in the database. PR 1 is the plumbing only: the service, the switches,
the guard, the breaker, the queue, the downloads and a test prompt. No Queue / Notes / Ask panels yet.

- **The service**: a second compose service `ollama` (`ollama/ollama:0.40.16`, arm64 build; `container_name:
  bananapatterns-ai`), reachable **only from the app on the compose network** (no port published), capped at
  **2.5 cores / 12 GB** with a low CPU priority next to the app (`cpu_shares: 256`), one model loaded at a time, three
  threads, `OLLAMA_KEEP_ALIVE=10m`. The app gets `OLLAMA_URL=http://ollama:11434` (`.env.example` lists it commented
  out: it is optional and not a secret; `./start.sh` on a Mac would use `http://127.0.0.1:11434`).
- **Install**: `./docker.sh update` pulls the image and starts the service; then **System › AI › Download models**
  (`POST /api/ai/pull`) fetches the night model `qwen2.5:7b-instruct` (~4.7 GB) and the day model `qwen2.5:3b-instruct`
  (~1.9 GB) in the background with a progress bar. Models live in **`data/ai`** (`/root/.ollama` in the container), so
  they survive rebuilds; the names are `ai.night_model` / `ai.day_model`.
- **Switches** (`ai.*`, the page or `PUT /api/ai/settings`): **AI enabled** (off by default; it may go on **only once both
  models are on disk**: the page keeps the switch disabled with the reason, the API answers 400 "download both models
  first", `PUT /api/config/ai` obeys the same rule), **Night batch** (the night model from the evening job's end until
  `night_end`, 6:00 AM) and **Day answers** (the day model only, 9:00 AM–3:40 PM, never on the trading path).
- **Full stop** (the red switch, the "⏹ Full stop now…" button, Telegram `ai stop`; `POST /api/ai/stop`): `ai.stopped=1`,
  every loaded model unloaded and every queued job marked skipped — the RAM and CPU are free at once. The container
  itself keeps idling at ~50 MB (the app has no docker socket, so it cannot stop it; the page says so). `ai start` /
  `POST /api/ai/start` clears it; the switches decide what runs from there.
- **Guard** (`guard.py`): a job runs only when the AI is enabled, not stopped, the breaker is closed, free RAM is at least
  `min_free_ram_gb` (4 GB), the scheduler's last tick took at most `slow_tick_s` (2 s; `jobs.Scheduler.tick` records its
  own duration), the kind's window and switch allow it (night / day) and both models are present. The page's Server
  panel shows the box (RAM app vs AI out of the total, CPU, load, the app tick) and the verdict right now.
- **Breaker**: `breaker_failures` (3) failures in a row open it for `breaker_minutes` (60); one success closes it. State
  in `app_settings` `ai.breaker`; a health row `ai_breaker` and an attention item while it is open (and when a download failed).
- **Queue** (`queue.py`): one worker thread, FIFO, table `ai_jobs` (created, started, finished, kind, key, model, status
  queued / running / done / failed / skipped, ms, tokens, error, note; never deleted), deduped on (kind, key) while
  queued or running, each job under the guard with `timeout_s`; `max_queue` (200) waiting at most. Table `ai_notes` is
  created now (empty; PR 2 fills it).
- **Retries and the model's own time**: a Tips AI job (`tips_ai_review` / `_weekly` / `_grade` / `_preflight`) the guard
  refuses for a passing reason (busy tick, low RAM, breaker) stays queued and is looked at again every 10 minutes, 3
  times at most (`ai_jobs.tries`; the note says "waiting · <why> · retry 2 of 3 at 4:00 PM"), then is skipped "after 3
  retries · <why>"; the night batch (`Scheduler.run_ai_tips_review`, after the evening job and on "Re-run tonight")
  queues again any review of the day still missing, and the last one written sends the day's Telegram once. Every queue
  job and every model call (`client.generate` / `warm`) is marked busy, and the tick gauge takes that time off:
  `server()` has `app_tick_ms` (what the guard uses), `app_tick_raw_ms` and `app_tick_text` ("tick 0.4 s (2.3 s raw,
  model busy)").
- **Test prompt** (the page's "Send a test prompt", `POST /api/ai/test`): the day model answers
  `{"ok": true, "word": "banana"}` through the queue; the reply, the time it took and ok / failed are kept as the last
  test.
- **API**: `GET /api/ai` (`{switches: {enabled, night_batch, day_answers, stopped}, server: {ram_total_gb, ram_free_gb,
  load1, cpu_pct, ai_ram_mb, app_tick_ms}, models: {night, day: {name, present, size_gb}, loaded, pull: {running, model,
  pct, done, error, at}, error}, breaker: {open, until, failures, text}, queue: {queued, running, done_today,
  failed_today, job}, jobs (20 recent), last_test, settings, limits: {cpus, mem_gb}, url_ok, version, url, notes_count,
  now, can_enable, enable_note, allowed, allowed_note, never, container_note}`), `PUT /api/ai/settings`,
  `POST /api/ai/stop`, `POST /api/ai/start`, `POST /api/ai/pull` (502 when the service does not answer),
  `POST /api/ai/test`, `GET /api/ai/jobs?limit=`. Stream topic `ai` (every 5 s while a download or a job runs, else
  60 s). Health rows `ai_service`, `ai_models`, `ai_breaker` (all ok with a note while the AI is off).
- **Telegram**: `ai` (one status line: enabled / stopped, models, RAM in use, queue, breaker), `ai stop`, `ai start`, `ai rerun` (queue tonight's batch again after a fix or a deploy; what is done is not repeated);
  `/help` lists them.
- **Page** (per the approved mock, the infrastructure panels only): Switches (AI enabled, Night batch, Day answers, Full
  stop with its confirm and the Telegram commands) / Server (RAM gauge app vs AI, CPU, app tick, the guard thresholds,
  the verdict) / Models (night and day rows, loaded models with their RAM, Download models with progress, the service
  error) panels; four cards (jobs today, failures today, model RAM in use, models on disk); Recent jobs (`FixedTable`:
  time, kind, key, model, took, status, error); Test prompt; "What it never does". Without the service the page shows
  "service unreachable" everywhere and nothing else breaks. Times 12-hour IST.

**Settings** (`ai.*`, section "Local AI"; `enabled` is set on the page):

| Key | Default | Meaning |
|---|---|---|
| `enabled` / `night_batch` / `day_answers` | off / on / on | the master switch (needs both models); night work; day answers |
| `night_model` / `day_model` | qwen2.5:7b-instruct / qwen2.5:3b-instruct | the Ollama tags (~4.7 GB / ~1.9 GB) |
| `timeout_s` / `keep_alive` | 90 / 10m | one call at most; how long a model stays loaded after a call |
| `min_free_ram_gb` / `slow_tick_s` | 4.0 / 2.0 | the guard: free RAM floor; the scheduler's tick ceiling |

**A passing refusal never costs the night (17 Nov 2026).** A slow tick counts against the AI only for 120 s after it ended (the evening job's own long tick must not block the batch that follows it). A job the guard refuses for a passing reason (busy app, low RAM, the breaker, a window not open yet) stays queued as "waiting · …" and is looked at again every 60 s; only a switch, a full stop or a job older than 24 h ("stale") is skipped. After a deploy at night the app queues the day's skipped night jobs again by itself; the AI page's **Re-run tonight** button, `POST /api/ai/rerun` and Telegram `ai rerun` do the same by hand. The candle sync no longer refetches a stock's whole history when only the newest bar's close was revised by the exchange: the overlap upsert takes the revised bar (a full refetch across every stock once took the evening job 15 minutes).
| `breaker_failures` / `breaker_minutes` | 3 / 60 | failures in a row that open the breaker; for how long |
| `night_end` / `max_queue` | 06:00 / 200 | night work stops here; waiting jobs at most |

Tests: `tests/test_ai_infra.py` (a fake Ollama by monkeypatching the client's HTTP call: health, tags, ps, the pull
stream, generate; the config defaults and the enable rule; the guard's decisions; the queue; the full stop; the pull
progress; the test prompt; the API routes with their 400s; the commands; the health rows; the scheduler tick), plus the
routes in `tests/test_api.py`.

#### Step 2 · filing and deal notes (PR 2)

`backend/ai/notes.py`, `backend/ai/quality.py`, `config/ai_testset.json`. At night the model reads one exchange filing, or
one day's deals on one stock, and writes a short note for the stock's owner. **Code decides everything that matters**: what
is read, which numbers may be quoted, the severity shown and what is pushed; the model writes words and picks categories.

- **What is read**: the `filings` table (every important kind plus updates, plus any filing about a pledge whatever its
  kind: NSE files those as updates) and the `deals` table (bulk / block deals and SAST stake disclosures, one note per
  stock and day) for the stocks **in scope**: held in any book (the cash books via the position guard;
  options spreads are index legs and are skipped), in the plan, or on the watchlist (`notes.scope()`, shared
  with the filing alerts). `ai.note_days` (3) days back. One night job per source through the queue (kind `night`, key
  `note:filing:<seq_id>` / `note:deal:<symbol>|<date>`), **held names first, then the plan, then the watchlist**, newest
  first, `ai.notes_per_night` (80) a night. Queued by the evening job once its record is in (`run_eod` → `run_ai_notes`)
  and by the 15-minute filings job for the filings it just stored, so an evening results filing gets its note the same
  night. The guard decides at run time; what it refuses is queued again by the next call; a job older than 24 h is
  skipped "stale"; a source whose job failed is left alone that night.
- **The prompt contract** (`PROMPT_V = notes-v1`, stored on every note): system = the role ("you summarise one filing for
  the stock's owner; reply with JSON only"), the schema, the categories, the severity rules; user = symbol, the
  exchange's category, the time, the scope reason, the text (1,500 chars at most) and, for results, the **numbers found
  by code** (revenue / PAT / EBITDA / loss in ₹ and the YoY %, by regex). Answer: `{category: results | order | deal |
  pledge | legal | rating | management | exchange | fund_raise | dividend | other, severity: high | medium | low | info,
  direction: positive | negative | neutral, title ≤ 60, line ≤ 180, acts: [≤ 3 short phrases], confidence 0–1}`.
- **The validator** (code): the three enums (anything else is invalid), the lengths (clipped), the acts, the confidence;
  **no broker or platform name anywhere** (invalid); **no figure in the line or the title that is not in the source text
  or the numbers found by code**: such figures are stripped and the note carries `numbers_checked: false`. An invalid
  answer gets one retry ("JSON only"); a second invalid answer fails the job (the breaker counts it).
- **Severity by code** (`severity`; the model's own is kept as `severity_model`, so a model mistake cannot hide a pledge):
  **high** = a pledge increase or invocation, results with a negative direction on a held name, legal (not in the
  company's favour), a rating downgrade, an auditor resignation, a promoter selling, a block deal of ≥ 1% at ≥ 3% under
  the close on a held or planned name; **medium** = results otherwise, orders, fund raise, management changes, a stake
  disclosure of ≥ 1%; **low** = deals, dividends, a pledge released, a rating upgrade; **info** = exchange queries and
  the rest. The discount of a block deal is computed from `candles_daily` (price vs the day's close).
- **Table** `ai_notes`: `created, day` (the night's day: before `night_end` it is still the previous day's night), `kind`
  (filing | deal), `symbol, book` (held | plan | watch), `severity, title, text` (the line), `data` JSON (`category,
  direction, acts, confidence, severity_model, numbers, numbers_checked, source: {seq_id | symbol + date, url, dt,
  category}, scope, alerted`), `model, prompt_version, ms, source_key`; a UNIQUE guard on (kind, source_key,
  prompt_version) notes a source once per prompt version. Nothing is deleted.
- **Alerts** (Telegram, channel `filing`): the filing and deal alerts gain a last line `🤖 AI · {severity} · {line}` when a
  note exists at send time. A **high** note the alert did not carry (the note usually arrives later) is sent once on its
  own: "📰 GLENMARK · pledge / 🤖 AI · high · … / in tomorrow's plan at #3 · reply skip GLENMARK before 9:16 AM to leave it
  out · 14 Nov, 6:10 PM · filing" — the "held in Real (+x%) / in tomorrow's plan at #n / on your watchlist" part and the
  skip hint come from code (the hint only for a plan name while real trading is on). Key `{day}|ai-note-{id}`. Medium
  and low notes are not pushed; they are on the page. Home's attention list gets last night's high notes ("🤖 SYMBOL ·
  title"; `sell` on a held name, `warn` otherwise), and every position row of the overview carries `ai_note: {title,
  severity, at}` for a note of the last 7 days (the ⓘ tooltip and the dot on the position tables).
- **The test set** (`quality.py`, `config/ai_testset.json`): 30 hand-written filings in the style of NSE texts (8 results
  positive / negative, 5 pledges, 4 orders, 3 legal, 3 ratings, 3 management, 2 deals, 2 noise), each with the category,
  severity and direction a careful reader expects. **Run test set** on the page (`POST /api/ai/testset/run`; 409 while a
  run is going) sends them through the queue as kind `test` on the **night** model (allowed any time; the score reflects
  the night work), scores category / severity / direction accuracy and keeps `ai.testset.last` and the best run so far in
  `ai.testset.best` (`{at, model, prompt_version, n, category_ok, severity_ok, direction_ok, ms_avg, failed, rows}`); the
  page shows last vs best. No note is written by a test.
- **API**: `GET /api/ai` gains `notes: {today, high, last_night: {day, n, by_kind, ms_total, at, high}}`, `testset: {last,
  best, running, progress}` and `queue.tonight: [{kind, label, n, queued, est_s}]` (the estimate from the average ms of
  that kind's done jobs, 12 s by default) with `queue.night_allowed` / `queue.night_note` (the guard's verdict for night
  work right now); `GET /api/ai/notes?symbol=&kind=&severity=&limit=&offset=` → `{rows, total}` newest first (a row is the
  table row flattened with its data JSON, plus `url`, `source_at`, `alerted`); `POST /api/ai/notes/run` (queue tonight's notes now; 409 while note jobs are queued or running);
  `POST /api/ai/testset/run`. Stream topic `ai` carries it all.

| Key | Default | Meaning |
|---|---|---|
| `notes_per_night` | 80 | filing / deal notes a night at most (held names first, then the plan, then the watchlist) |
| `note_days` | 3 | how many days back the notes job reads filings and deals (the first run too) |

Tests: `tests/test_ai_notes.py` (the prompt and the numbers found by code, the validator, the severity by code, the deal
grouping and discount math, the scope ordering and the cap, the hooks in the evening and filings jobs, stale jobs, the
alert lines and the high-note message, attention, the overview's `ai_note`, the test set scorer, the routes).

**Prompt v2 (`notes-v2`)**: the model's synonyms are mapped before the check (acquisition → deal, bullish → positive, critical → high, …), a retry names the fault and lists the allowed values, the direction rules are spelled out (neutral only when the owner's position is unaffected), and the answers are capped (temperature 0.1, 320 tokens, 2,048 context) for shorter, steadier replies on the CPU. The Quality panel's **Show rows** lists every test item with expected versus got.

#### Step 3 · suggestions and trade "why" notes (PR 3 · A, B)

`backend/ai/suggest.py` (table `ai_suggestions`) and `backend/ai/why.py` (rows of kind `why` in `ai_notes`). The model
**proposes and explains; it never acts**: a suggestion runs only when you accept it, and the accept calls the very function
the page's own button calls (never HTTP, never an order, a setting, a switch or a stop).

- **🤖 Suggestions** are born by the night batch after the notes (one job `suggest:<day>`, kind `night`, FIFO behind the
  notes the evening job queued). **Code decides the kind, the evidence lines, the action, the confidence and the expiry;
  the model writes only the one-line `why`** (≤ 180 chars, one call per suggestion), validated like a note: no figure that
  is not in the evidence (stripped, `numbers_checked` false), no broker name (invalid); an unusable answer twice leaves the
  first evidence line in its place (`why_source: code`). At most `ai.max_suggestions_open` (6) open, one per symbol a night
  (the first kind in this order wins), UNIQUE (kind, symbol, day); kinds in `ai.suggest_muted` are never born.
  1. `skip` — a planned name (a Real BUY not sent, or an E+ plan item) with a **high** negative note tonight (pledge,
     promoter selling, negative results, legal, downgrade) or a deal note ≥ 3% under the close. Action `POST /api/real/skip`
     (`real.skip_order`, the morning skip; Paper-only plans get a note-only suggestion). Expires at `real.send_time`
     (9:16 AM). Confidence high for pledge / legal / promoter selling, medium otherwise.
  2. `exit` — a held name (Real / Paper) with a high negative note. There is no exit API that is not an order,
     so the action is `{path: "ui", route: "portfolio/<book>", hint: "Exit… on the row"}`: the accept only navigates;
     nothing lowers a stop. Expires at `real.send_time`. Confidence medium.
  3. `flag` — a planned name with a deal ≥ 3% under the close or results within 3 sessions: no action; the 9:00 dry run
     gains `ai_flags: {symbol: text}` (`real.morning`) and the preview message prints "🤖 …" under the BUY. Expires 9:00 AM.
     Confidence high.
  4. `hold_options` — an event day tomorrow (a calendar entry or filing naming RBI policy / the Union Budget) or a VIX
     close over `options.vix_half`: action `POST /api/options/hold` (`options.book.hold_today`). Expires at
     `options.window_end`. Confidence medium. Only while the options book exists.
  (The futures kinds `roll_or_exit` and `backtest` went with the Futures book on 20 Nov 2026: an old row stays as
  history, is never listed as open and is not in the scorecard.)
- **Row** (`GET /api/ai/suggestions` → `{rows, open, by_kind}`): `id, created, day, for_day` (the session it is about),
  `kind, icon, symbol, book, title, why, evidence [{icon, text, url?}], action {label, path, args, confirm_text} | {path:
  "ui", route, hint, prefill?} | null, confidence low | medium | high, expires_at, status open | accepted | dismissed |
  expired, decided_at, reason wrong | knew | later | none, outcome {at, pct_move, helped, rs, note} | null, note_id, model,
  prompt_version "sugg-v1", value, why_source, numbers_checked, later, result`. Never deleted.
- **Decisions**: `POST /api/ai/suggestions/{id}/accept` (the row goes to accepted first, so the action can never run twice;
  then the action runs; 404 missing, 409 already decided or expired, 400 when the action itself was refused — the row
  stays accepted with `result.error`), `…/dismiss {reason}`, `…/later` (expires_at + 4 h, once; 409 the second time),
  `POST /api/ai/suggestions/mute {kind, muted}`. **Every scheduler tick** expires the open rows past `expires_at` (no tap).
- **Outcomes** (code, nightly, 5 sessions after `day`): `pct_move` = close(day + 5 sessions) / close(day) − 1; `helped`:
  skip / exit / flag when the stock fell ≥ 1%, `hold_options` when NIFTY's range on the target day was > 1.5%,
  `roll_or_exit` when the underlying moved against the lot, `backtest` null; `rs` = the move × the planned / held value,
  signed so a positive figure means the suggestion would have saved money.
- **Scorecard** `GET /api/ai/suggestions/scorecard?month=YYYY-MM` → `{month, kinds: {kind: {made, open, accepted,
  dismissed, expired, helped_when_accepted, would_have_helped, scored, muted}}, totals: {month, made, accepted, dismissed,
  expired, accepted_outcome_rs, dismissed_outcome_rs, best_kind}}`. `GET /api/ai` gains `suggestions: {open, by_kind,
  scorecard_month, muted, max_open}`; `PUT /api/ai/settings` also takes `suggest_muted` (comma list), `max_suggestions_open`
  (1–50) and `why`. The monthly line "🤖 Suggestions · October 2026 · n made · …" goes out once on the first night batch of
  the next month (key `{YYYY-MM}|ai-scorecard`).
- **Telegram** (channel `ai`): the evening list "🤖 N suggestions for Wednesday" (key `{day}|ai-sugg`; `#id`, kind icon,
  title, confidence, the why, until when), then `sugg` (the open list), `accept N` (a `skip` and the note-only kinds go
  straight through — a skip is reversible; `exit` / `hold_options` answer with the confirm text and need **`yes N` within
  10 minutes**), `dismiss N [wrong|knew|later]`, `why N` (the evidence and the path the accept takes). Attention ("ai"
  tab): every open high-confidence suggestion as a `warn` line.
- **🧾 Trade "why" notes** (`why.py`, `ai.why` true): one job `why:<day>` per night (kind `night`, after the notes) for
  every trade closed today in the three books (`real_trades`, `paper_trades`, `options_trades`) and every
  held name that gapped > 1% at the open or hit a stop today. Code assembles the evidence — the trade row (entry, exit,
  stop, how it ended, net), the stock's gap and close vs the previous session, the industry's average move (the
  `industry` column of `universe_snapshots`, when known), NIFTY's move, the filings and deals of the last 3 days (the AI's
  note title when one exists); for options the bias, the score, the strikes, the credit, the exit time and the spot —
  and the model writes ONE line "likely cause: …" (≤ 180 chars, numbers only from the evidence, no broker; the prefix is
  added when missing). Row: `ai_notes` kind `why`, severity info, `title "SYMBOL · how it ended"`, `text` the line,
  `source_key` `real:<trade id>` / `paper:…` / `options:…` / `held:SYMBOL:day` (noted once per prompt
  version `why-v1`), `data {trade, extra, evidence, numbers_checked}`. The Real / Paper / Options summaries'
  trade rows carry `ai_why: {id, text, at} | null` (paper trade rows now carry their `id`). One evening message
  "🧾 Today's exits, explained · Tue 17 Nov" lists each closed trade (book icon, name, how it ended, net) with its line
  (key `{day}|ai-why`; only when ≥ 1 trade closed; a held name that merely gapped gets a row, not a message line).
  **One entry per stock across books**: a stock closed the same day in several books (Real and Paper E+ on the same
  stop) is one evidence block (each book's trade line, then the stock's lines once), one model call and one row with
  `source_key multi:<SYMBOL>:<day>`, `book` the first book's, `data.trades` / `data.keys` / `data.books` the books'
  trades; `attach()` finds the line for every trade row through `data.keys`. The evening message lists the stock once:
  "💰📝 LAURUSLABS · stop hit · Real −₹1,702 · Paper −₹1,751" then the one cause line. Options spreads stay apart.
  The evening job queues it; the lines are in `GET /api/ai/notes?kind=why`.

**Settings** (`ai.*`):

| Key | Default | Meaning |
|---|---|---|
| `max_suggestions_open` | 6 | open suggestions at most (older ones expire on their own time) |
| `suggest_muted` | "" | comma list of kinds never born: skip, exit, flag, hold_options, roll_or_exit, backtest |
| `why` | true | the nightly "likely cause" line under every trade closed today, and the evening message |

Tests: `tests/test_ai_suggest.py` (each kind's birth rule on seeded data, the why validator, the birth through the fake
Ollama with the cap and the code fallback, the evening list once, the scorecard line, expiry on the tick, accept through the
real skip once and never twice, the refused action, the options hold, dismiss reasons, later once, the outcome math, the
scorecard and the mute, the Telegram two-step, the morning flags and the preview line, attention, the eod hooks, the
routes) and `tests/test_ai_why.py` (the four books normalised, gaps and stops, the evidence lines, the line validator, the
night job with the UNIQUE guard and the message once, the skipped item, the switch, `ai_why` on the trade tables, the hook
and the route).

#### Step 3 · morning brief and ask the app (PR 3 · C, D)

`backend/ai/brief.py` and `backend/ai/ask.py`. Both read; neither acts (no order, setting, switch or stop is ever touched).

- **☀️ Morning brief** (`brief.py`): at `ai.brief_time` (9:00 AM) on a trading day the scheduler queues one job (kind
  `brief`, key `brief:<day>`, recorded as `ai_brief` so it is queued once) and the **night model** writes at most 5 lines
  (each ≤ 160 chars) from the facts code gathered: the Real morning plan (EXITs, BUYs, cash after, free slots, the skips
  with their reason), the options book (the open spread, the last
  chain line: PCR, put / call walls, VIX against `options.vix_half`, an event day), the night's high notes, results due
  within 3 sessions on held names. The guard's window for kind `brief` is the night window extended to 9:15 AM
  (`guard.brief_window`). The answer is validated like a note: a JSON list, clipped, **no broker name** (invalid, one
  retry), **no figure that is not in the facts** (stripped, `numbers_checked: false`). Stored as an `ai_notes` row of kind
  `brief` (`source_key brief:<day>`, severity info, `data.lines`, `data.facts`), sent once on Telegram (channel `system`,
  key `{day}|ai-brief`): "☀️ Morning brief · Mon 17 Nov · 6:30 AM" + the lines + "written from the plans and filings · no
  action taken". Shown on System › Alerts (as sent) and in the AI page's Notes feed (kind `brief`). Nothing to brief (no
  book, no notes) → the job ends skipped. `GET /api/ai` gains `brief: {last_at, lines, day, id}`.
- **💬 Ask the app** (`ask.py`): a question → the **day model** picks ONE tool from a fixed list (JSON `{tool, args}`) →
  code runs that read-only function with the arguments **coerced by type and defaulted by code** (days 1–90, limit 1–30,
  pct 0.1–20, book one of real / paper / options, dates ISO) → the model writes the answer (≤ 400 chars) from the
  tool's result only. The tools (Python functions, no HTTP): `real_morning(day)`, `real_summary()`, `paper_summary()`,
  `options_summary()`, `options_days(limit)`, `trades(book, days)`, `filings(symbol, days)`,
  `notes(symbol, days)`, `suggestions(status)`, `plan(day)`, `why_skipped(symbol, day)` (the plan's skips / waiting /
  results guard for that stock), `positions_near_stop(pct)`. Anything else → "I can only answer from the
  app's own data: plans, positions, trades, filings, notes, backtests." The answer check: no broker name, **every figure
  must appear in the tool's result** (or the question); one retry names the fault, a second bad answer is **rejected**
  (the row keeps `ok 0` and the reason; the reply says so). Kind `ask` is allowed at **any time** (not only 9:00–15:40) but
  only on the day model; the 7B is never used. Every ask is a row in `ai_asks` (`created, who (page | telegram),
  question, tool, args, answer, ms, model, ok, error`), never deleted. Telegram: `ask <question>` replies "thinking…" at
  once, then "💬 ask … / AI · the answer (why_skipped(symbol=NMDC, day=…) · 6 s · read-only)"; 60 s timeout. A question
  that got no answer today is an `info` item in Home's attention list.
- **API**: `POST /api/ai/ask {question}` → `{id, question, tool, args, answer, ms, ok, status, read, error}` (400 on an
  empty question, while ask is off or the AI is off); `GET /api/ai/asks?limit=` → `{rows}` newest first; `GET /api/ai`
  gains `asks: {today, last}`.

| Key | Default | Meaning |
|---|---|---|
| `brief` | true | the morning brief on trading days (one night-model call, one Telegram message) |
| `brief_time` | 09:00 | when the brief is written (its window runs to 9:15 AM, before the 9:16 send) |
| `quiet_from` / `quiet_to` | 23:00 / 09:00 | AI quiet hours on Telegram (below); equal times switch them off |
| `ask` | true | ask the app: the day model answers from one whitelisted read-only tool, any time |

**🤖 AI on Telegram: the marker and the quiet hours.** Every model-written line starts "<i>AI ·</i> " (the 🤖 stays where
it was); a message the model wrote entirely opens "[AI] " in its bold header (the brief, today's exits explained, the
suggestions list, a note alert, the ask answer). Code-written lines carry nothing (the counts, the levels, the day
summary, a suggestion whose why fell back to the evidence). **Quiet hours** (`ai.quiet_from` 11:00 PM → `ai.quiet_to`
9:00 AM, IST): a message of kind `ai` (why, suggestions, ratings, the scorecard) or one sent with `quiet=True` (the
separate note alerts, channel `filing`) is stored in `alert_outbox` (batch `ai-quiet:<day>`, `sent_alerts` "held for the
AI quiet hours") instead of being sent; at `quiet_to` (the scheduler's tick) or right after the morning brief, whichever
comes first, `Notifier.flush_quiet()` sends one line "🤖 held overnight · n messages" and then each held message on its
own, in order. Never held: the morning brief (kind `system`), the Kite login lines, stops, orders, the day summary, the
flow and options lines, a filing / deal alert carrying an AI line. Tests: `tests/test_ai_quiet.py`.

Tests: `tests/test_ai_brief.py` (the settings and the guard windows, the facts from the books, the validator, the run with
its retry and once-a-day guard, the due rule and the scheduler job, the routes) and `tests/test_ai_ask.py` (the whitelist
and the typed arguments, the tool pick and the refusal, the tools on seeded data, the answer check, the flow through the
queue incl. the rejection, the timeout and the night-time ask, Telegram, attention, the routes).

### 🤖 AI view · a rating beside every system-suggested stock

The night batch rates every name the system suggests for the next session (and every held name) 0–100, with a verdict,
up to three short reasons and the levels that matter. **The model rates and explains; it never acts**: no order, no size,
no skip, no stop, no setting. Every number in a rating comes from code.

- **What it gets** (`backend/ai/view.py: features`): the plan or scan payload (stage, base, pivot, distance, breakout
  date and sessions since, volume ratio, depth, RS, industry rank, trend template, 52-week distance, VCP, score); from the
  daily bars the SMA 20/50/200 stack and the distance to the 50 / 200, ATR(14) %, the 20-day volume average, the last 5
  sessions' volume ratio and the dry-up (10-day avg / 50-day avg − 1); the market filter; the industry and its 5-session
  average move; the next results date and the sessions to it; the last 3 AI filing / deal notes; "no chain" (the stored
  chain is NIFTY's only); for held names the entry, stop, distance to the stop, days held and whether the trail armed.
- **Candidate levels** (`levels`): the 5-bar swing lows / highs of the last 120 sessions, the base floor and the pivot,
  the 50 / 200-day averages, the nearest round number (step 5 / 10 / 50 / 100 by price) and the breakout day's VWAP (the
  1-minute store, else the day's typical price): up to 10 `{price, kind, label}`. The model picks `support_1`,
  `support_2`, `resistance` and `fails_below` from these prices only (matched within 0.2%).
- **The contract** (prompt `view-v1`): `{score 0–100, verdict, confidence 0–1, reasons ≤ 3 × ≤ 60 chars, change ≤ 100 |
  null, levels {support_1, support_2|null, resistance|null, fails_below}, would_change ≤ 120}`. Code checks the enums,
  the lengths, that every figure is in the facts, that each level is a candidate and that `fails_below` is under the
  close. One retry names the fault; a second failure is saved with status `failed` (no rating shown; the record counts it).
- **Verdict by code**: candidates `buy` at `view_score_buy` (60) and over, `avoid` under `view_score_avoid` (40), else
  `wait`; held names `hold` / `trim` / `exit-watch` on the same lines, and `exit-watch` whenever the close is under
  `fails_below`. The model's own verdict is kept as `verdict_model`.
- **Memory and calibration**: the stock's previous view (score, verdict, reasons, day) and what happened since (close
  change, whether support 1 held, the volume ratio now vs then, new notes) follow the facts in the prompt, as context and
  not an anchor; `change` says why the score moved. A calibration note built nightly from the record (hit rates by
  verdict, in results weeks, by volume-ratio band) closes the prompt.
- **The night** (job `view:<day>`, kind `night`, queued by `run_eod` after the suggestions): tomorrow's plan (the evening
  plan, the Real BUYs, the Paper BUYs), held names (Real, Paper; `view_rate_held`), the day's
  Follow breakouts, the Screens' breakout / ready names (top 5 by score per screen), one model call per name, at most
  `view_max_per_night` (40). Then the outcomes, the calibration note and the shuffle test.
- **Outcomes and the record**: 5 / 10 / 20 sessions on, `pct` = close(day + h) / close(day) − 1; a candidate hits at +3%
  (or when the trail armed before a close under its stop), a held name hits when it did not close under `fails_below`.
  `GET /api/ai/view/record` gives per verdict {votes, hit5, hit20, avg20} against the plan baseline (every plan name), by
  week, the shuffle result, the feature it leans on most (dry-up / RS / volume ratio by verdict), where it is wrong (the
  worst bucket, e.g. results-week buys) and the unlock state.
- **The shuffle test**: ~1 in 5 views is rated again with ANOTHER stock's facts swapped in; a model that rates the facts
  scores them differently, a model that rates the name does not. The record compares the buy hit rate by the real score
  with the one by the shuffled score.
- **The locked switches and the unlock rule**: `view_rank_by_score` (plan ties, the same breakout rank, ordered by score),
  `view_size_by_score` (BUY qty = rule qty × clip(0.5 + 0.5 × (score − 40) / 40, `view_size_floor`, 1.0), whole shares,
  at least one; the dry run shows "32 (0.8× · was 40)"; Telegram `full SYMBOL` restores the rule size that morning) and
  `view_exit_watch_alert` (an alert when a held name closes under `fails_below`; a flag only). They are built and off;
  turning one on is refused (400) until the record shows **4 weeks in a row** with buy hit@20 over the plan baseline and
  avoid hit@20 under it. Even then a score never sizes above 1.0×, never skips a name and never moves a stop (asserted
  in code and tests).
- **API**: `GET /api/ai/view?symbols=A,B` → `{views: {SYM: row + previous}}`; `GET /api/ai/view/record?weeks=`;
  `POST /api/ai/view/run` (409 while running); `GET /api/ai` → `view: {on, last_night, record_summary, switches}`;
  `PUT /api/ai/settings` and `PUT /api/config/ai` take the `view_` keys. `GET /api/plan`, `GET /api/breakout` (scan
  buys), `GET /api/follow`, `GET /api/screens/{screen}/results` and the position rows of the Real,
  Paper and Home summaries carry `ai_view: {score, verdict, reasons, change, levels, at, day, source,
  prev_score} | null`; the Real morning's BUYs carry `ai_view`, `qty_rule`, `qty_ai`, `size_x`, `full`.
- **Telegram** (channel `ai`): the morning dry run shows "· 🤖 AI 82 buy · reason" under each BUY; "🌙 AI view · tonight ·
  n rated" after the night batch; "🤖 SYM · exit-watch" (only with `view_exit_watch_alert`); once a week "📊 AI view ·
  week n" with the unlock notice; `ask levels SYM` answers through the ask tool `levels(symbol)`.

| Setting (`ai.*`) | Default | Meaning |
|---|---|---|
| `view_enabled` | true | the nightly rating |
| `view_rate_held` | true | held names re-rated nightly |
| `view_rank_by_score` | false (locked) | plan ties ordered by score |
| `view_size_by_score` | false (locked) | BUY size by score, 0.5–1.0× |
| `view_size_floor` | 0.5 | the smallest multiplier (0.5–1.0) |
| `view_exit_watch_alert` | false (locked) | alert when a held name closes under fails_below |
| `view_score_buy` | 60 | buy / hold at or over |
| `view_score_avoid` | 40 | avoid / exit-watch under |
| `view_max_per_night` | 40 | names rated a night at most |

Tests: `tests/test_ai_view.py` (fake Ollama, no network).

### ✨ Today card, Overnight, live heat and the Week story

Three Home / Research / Portfolio views built from what the app already knows. **The model never acts and writes only
two things here**: the morning brief's lines (already written by the brief) and, once a week, up to three observations
about the closed week. Every other word and every number is code's; model text always carries the AI tag (`ai: true`
on the API, "<i>AI ·</i>" on Telegram).

- **Today card** (`backend/ai/today.py`, no model call): the phase by the IST clock on a trading day: `morning` (until
  `real.send_time`, 9:16 AM), `session` (until 3:40 PM), `close` (until the evening job has ended), `evening` (after it,
  and all day on a weekend or a holiday). The headline by code: "3 orders go out at 9:16 AM" / "2 of 3 orders filled · 1
  stop hit" / the day summary's first line / "tonight: notes, why, suggestions, ratings after 6:30 PM". **The one thing**
  (priority): an open high-confidence suggestion before its expiry ("decide on GLENMARK before 9:16 AM"), else a held
  name in exit-watch ("ITC closed under its support"), else the biggest pending order, else nothing (the line hides).
  Columns: **orders** (morning: the dry run's EXIT / BUY with qty and the AI score; session: the day's order log, sent →
  filled, failed, skipped, stops; close / evening: none), **watch** (open suggestions with their time, exit-watch held
  names, results within 2 sessions on held names, the last session's deal notes), **books** (the day summary's Real /
  Paper / Options value and today's P&L). **Actions** are labels only: "Skip SYM" opens the Real page's confirm
  and calls the existing `POST /api/real/skip`; "Open the dry run"; "Suggestions (n)". Nothing fires by itself.
- **Today · the phase-aware tiles** (`backend/ai/today_tiles.py`, the `panel` of the same payload; no model, quote or
  broker call, nothing waits on or touches an order): **evening** after the 3:40 PM summary until 6:00 AM (weekends /
  holidays all day, chip "holiday · next session Wed"), **pre-market** 6:00 AM → the 9:16 AM send, **market hours** the
  send → 3:40 PM. The timeline dots and the one-line stay. Evening: *Tomorrow · 9:16 AM* (the queued plan: name · side ·
  E+ · ₹ · shares, the stop and the reason; the Tips channel row with the median first-call time over 30 days, the caps,
  the lots max and the risk per trade; the candle model's held-name odds with its shadow tag, "no read yet" before a read),
  *Tonight* (the night batch step by step from the evening job's row and the AI jobs table: candles, scan, notes, why,
  ratings + suggestions, the candle-model scorecard; ✓ / running / queued / skipped with the time, then up to 2 [AI] lines
  the model already wrote tonight; before the batch "tonight: … after 6:30 PM" and the steps queued), *Books · today*
  (Real day ₹ · value, worst / best name, slots, unconfirmed fills; Paper; Tips · Kite day ₹ with each hint's ₹ and the
  newest review's "one thing" [AI]; Options; all books with the high / low from the open). Pre-market: *Orders · 9:16 AM*
  (each queued order tagged **will send** or **held (reason)** by `real.presend`, a read-only copy of the send's rules:
  the switches, an EXIT with no position, the EXIT gate, a BUY skipped for the day, the cash after the EXITs; the Kite row:
  logged in · valid till, webhook token present / missing, confirm before sending), *Watch · before the open* (the 9:00
  AM brief's lines [AI] or "brief at 9:00 AM", the stored VIX, the candle model's top 3 held names, the filings since the
  last close, the Tips channel; no index-futures row: the app has no source for it), *Books · yesterday close* (value and
  last-day ₹, held count and how many sit within 3 % of the stop, open risk at the stops, Tips yesterday + caps, the
  options book's next look) and the "Confirm the 9:16 send…" button (the Real page's confirm). Market hours: *Orders ·
  today* (sent / filled at the logged price with the slippage tag against the plan: ≤ 0.5 % ok, over it warn; every Tips
  hint armed / open with its live P&L from the Home rows; next: the stop-check cadence, the time stop, the day check),
  *Watch · live* (held names within 3 % of a stop in red, with a target in green, nearest first; Tips targets / stops by
  distance; Market now · NIFTY from the stored candles with the model's tag; the latest stored backdrop line [AI]),
  *Books · live* (Real with a sparkline from Home's one-point-a-minute series, Tips, Options, all books with the day's
  high / low and their times). A tile whose live list is empty shows the last session's rows greyed with "last session ·
  Mon 23 Nov" in its header; only a fresh install keeps "no orders now · the next send is…" / "nothing to watch right
  now". Rows are one fixed-height line (+ one sub line) with an ellipsis; at 390 px the tiles stack. A test clock
  (`?at=` on `GET /api/today-card`, or `BP_TODAY_AT`) is honoured only with `BP_NO_SCHEDULER=1` (tests, a scratch run).
- **Overnight** (`view.overnight(day)`): every ok AI view of the day that has a previous view: yesterday's and today's
  score and verdict, the delta, the model's `change` text (tagged), and the level by code ("support 1 1,261 held |
  broken", "pivot 65 reclaimed" when the close is back at or over the pivot after a close under it, or "—"). A row
  *moved* when |delta| ≥ 5, the verdict changed or the previous `fails_below` broke; a worsened verdict sorts first, then
  |delta|; `unchanged` counts the rest.
- **Live heat on the Plan** (`backend/engine/heat.py`, no model call, display only): one tile per name of the latest
  plan. The price is a live quote from the market-data client the breakout opening check uses (only while the market is
  open; never holdings, positions or orders), else the last close from the daily candles (`live: false`). Levels: the
  latest AI view's `fails_below` / `support_1` / `resistance` and the plan's pivot / stop / zone top. State by code:
  `skipped` (in this morning's skips) · `broken` (under `fails_below` or the stop) · `above` (at or over the pivot) ·
  `testing` (within 0.5% of the pivot or support 1) · `quiet`; `pos` = where the price sits between the stop and the zone
  top (clipped 0–1). Sorted broken → testing → above → quiet → skipped.
- **The Week page** (`backend/engine/week.py`): one ISO week, Mon–Fri, by code from the trade tables (Real, Paper E+,
  Options) and the equity tables: the headline ("+₹6,900 · 9 trades · 5 won ·
  beat NIFTY by 1.2 pts"), totals, by day, the curve (the books' equity summed and normalised to the week's start against
  NIFTY 50; NIFTY from the daily candles, else the close the equity rows keep), by book, best / worst with the AI score
  at entry, the suggestions made / accepted / helped, the AI view's buy hit vs the plan baseline that week, the
  `backtest` suggestion's prefill when one was born, and the observations.
- **The week's story** (`backend/ai/week_story.py`, job `ai_week`, queue kind `night`, key `week:<iso>`, prompt
  `week-v1`): facts = the page as text + one line per closed trade (symbol, book, entry, exit, net, the day it ended,
  days held, results within 3 sessions of the entry, the AI score at entry); at most **3 observations of ≤ 160 chars**,
  each anchored to a day Mon–Fri or "week". Validated like the brief: a figure not in the facts is stripped, a line with
  no claim left is dropped, a broker name is refused; one retry. Stored as ONE `ai_notes` row of kind `week` (UNIQUE on
  `week:<iso>`). Queued on **Sunday from 8:00 PM** (the night window opens on Sunday evening for it) or, when Sunday was
  missed, by the next evening batch after the ratings; older weeks are never back-filled ("Write now" on the page queues
  one week; 409 while it runs or once written).
- **API**: `GET /api/today-card` (stream topic `today_card`, every 60 s) → `{phase, day, at, at_label, headline,
  the_one_thing, columns {orders, watch, books}, brief_lines [{text, ai}], actions [{label, kind: go|skip|open, arg}],
  counts, steps, panel {phase, chip, step, one, tiles [{key, title, meta, last, rows, empty}], buttons, footer}}`; `GET /api/ai/overnight?day=` → `{day, rows [{symbol, source, book, prev {score, verdict, day}, now
  {score, verdict}, delta, change {text, ai} | null, level, moved}], unchanged, total}`; `GET /api/plan/heat` (stream
  topic `plan_heat`, 60 s while the market is open, else 10 min) → `{at, at_label, live, market_open, as_of, items
  [{symbol, rank, price, change_pct, state, pos, stop, fails_below, pivot, zone_top, support_1, resistance, score,
  verdict, reasons [{text, ai}], skipped, live}], counts {above, testing, broken, quiet, skipped}}`; `GET
  /api/week?week=2026-W46` (default the current week; 400 on a bad week); `POST /api/week/write?week=` (409 while
  running or written, 400 for a week not over yet).
- **Telegram** (kind `ai`, held in the quiet hours): "📖 <b>[AI] Week 46 · the story</b>", the observations each with
  "<i>AI ·</i>", then "checked against n trade rows · written 8:10 PM · no action taken".

| Setting (`ai.*`) | Default | Meaning |
|---|---|---|
| `week` | true | the Sunday observations about the closed week (one night-model call a week) |

Tests: `tests/test_today_card.py`, `tests/test_plan_heat.py`, `tests/test_week.py` (fake Ollama, no network).

### 📝 Paper trading (simulated: never orders)

`backend/engine/paper.py` and the **📝 Paper trading** tab. One virtual account, **E+** (`paper.variants` = `["E"]`;
a saved config still listing `"A"` is read as E only), starts with `paper.capital` and follows the rules forward, one
session at a time, exactly as the backtest (tests check the same fills, trades and account over the same days). It
keeps its own positions, cash, trade log and curve; the tab shows the filter state, before / after costs, realised /
unrealised, won, profit factor, max drawdown, positions with stop and SMA50, tomorrow's orders with quantity, stop and
₹ at risk. (Paper A, the second account until 2026-11-06, was deleted on upgrade.) Re-running the evening
job on a day already processed changes nothing. Nothing is ever sent to Kite.

- **Capital**: the `paper.capital` setting (default ₹3,00,000), or the amount typed next to Start. Everything follows
  from it: position size = account value (cash + positions at the last close) ÷ `max_pos`, quantity =
  ⌊min(size, cash) / (open × (1 + slippage) × 1.0012)⌋, skipped under one share. The capital box on the tab
  (`POST /api/paper/capital`) works like Real's: before the start it is the setting; afterwards a change counts as
  money added / withdrawn on every paper account (cash moves, the profit so far and the curve stay, recorded in the
  account's `deposits`, never counted as return).
- **Each evening** (after the sync, every new session): yesterday's SELL orders, then BUY orders (best 6-month return
  first, while slots are free) fill at the day's open from the daily candle with slippage and delivery charges; a low
  at or under a stop sells at min(open, stop); a close under SMA50 queues a SELL and the day's breakouts (market filter
  on) queue BUYs for the next open. Stops are checked on the daily low after the close, as in the backtest.
- **Costs apart everywhere**: before costs, costs (charges and slippage split) and after costs on the KPIs, the curve
  (two lines + NIFTY 50), every open position (net if sold now) and closed trade, and paper vs backtest.
- **Never rewritten**: fills, trades and the daily account are appended (`paper_fills`, `paper_trades`,
  `paper_equity`; the live state in `paper_state`). A big overnight jump on a holding is flagged (split or bonus?).
- **Telegram**: a block that always starts **📝 PAPER TRADING · simulated, no real orders** (fills, closed trades with
  gross · costs · net, the next open's orders, the account before / after costs vs NIFTY 50), in the 7 PM report
  (summary style) or as its own silent message. The real-account scan stays a separate block and never says PAPER.
- **↻ Re-evaluate** (`POST /api/paper/replan`, the button on the orders panel; run by itself after a capital change):
  the next open's orders decided again from the same evening data and the account as it is now; the panel shows which
  breakouts fit the free slots and the cash and which wait (and why), the idle cash and the `max_pos` that would use
  it (`{max_pos: N}` saves `breakout.max_pos` first, the same setting Real uses). Simulated as ever: nothing is sent.
- API: `GET /api/paper`, `POST /api/paper/start` `{capital}`, `POST /api/paper/capital` `{capital}` (returns the re-plan
  under `replan`), `POST /api/paper/replan` `{max_pos?}`, `POST /api/paper/reset`.

### Evening report (alert style)

**Alerts → What to send → Alert style** (`alert_style`):

| Style | What arrives in the evening |
|---|---|
| **Summary** (default) | **one silent message** after the evening scan, when the top setups are ranked (7:00 PM): market line, 🚀 breakouts (one line each: change, price, pattern, tier, stop distance), 👀 near the pivot, 🔻 back under the pivot / 🏁 played out / ↩️ back over / 🟡 new bases / 🚪 left, 💼 your positions (the evening guard), ⚠️ not confirmed at the close, 🎯 the top setups and the 📈 Trend Breakout scan. Buttons: **📈 Breakouts (n)** and **📈 Top N** send those charts as one album, then one message of 📌 Watch / ✅ I bought buttons; **🧾 Details** sends the full alerts as text |
| **Every alert** | each stage move, near-pivot name, guard result, digest and top setup as its own message with its chart (as before) |

How it works: during the evening job the alerts are held in `alert_outbox` (batch = the scan date) instead of being
sent (`Notifier.hold`); `backend/alerts/report.py` builds the report from them in the top-setups job and answers the
buttons (`r:b:<date>`, `r:t:<date>`, `r:d:<date>`); charts are re-drawn on tap. System messages are never held.
Held alerts are kept 30 days. Market-hours alerts are unchanged (they come in the next steps). Alerts → Send sample
→ 🌙 Evening report shows the format in your chat.

### Buttons and bot commands

Stock alerts carry four buttons (`alert_buttons`), answered by the bot poller (`backend/alerts/commands.py`, your
chat only):

| Button | Effect |
|---|---|
| 📌 Watch | always alert on this stock, even as a B setup |
| 🔕 Mute | no buy-side alerts for `mute_days` (30); sell-side alerts still come |
| 📈 Chart | sends the decision chart for its current stage |
| ✅ I bought | the position guard follows it from the last close (stop from the setup); it becomes Kite-backed once your holdings show it |
| 🔕 Quiet today | (live guard alerts) no more live alerts on that stock today |

Commands: `/login`, `/status`, `/top` (next session's plan), `/watch [SYM]` (list or add), `/unwatch SYM`,
`/mute SYM`, `/chart SYM`, `/help`; `skip SYM` / `unskip SYM` / `hold` / `full SYM` (today's real BUYs; `full` restores the rule size when the locked AI view size-by-score is on),
`opt` / `opt close` / `opt hold` (the options book), `ai` / `ai stop` / `ai start` / `ai rerun` (the local AI).

**Automatic jobs** (`backend/alerts/jobs.py`, a background thread; times are IST and editable in Alerts → Timing)

| Job | When | What |
|---|---|---|
| Login reminder | trading days 3:30 PM → 6:30 PM | alerts once if today's Kite token is missing |
| Evening job | trading days from 6:30 PM | sync candles → scan → alerts. Without a login it alerts once and retries every 15 min until 11:00 PM; if Kite has no bar for today yet it retries every 30 min until 10:30 PM ("no session" after). Catches up if the app is opened later that evening. |
| Intraday heads-up | trading days 9:20 AM–3:25 PM, every 5 min | one Kite quote call for the Forming names (quote API 1 req/s); heads-up and failed-breakout alerts |
| Close check | trading days 3:15 PM | one quote call; holding / weak / extended verdicts (see the alerts table) |
| Weekly refresh | Sundays from 10:00 AM | NSE holiday list + Nifty 500 refresh, index-change alert |
| Kite login links | 6:01 AM / 8:45 AM, session check every 30 min | see [Kite login link](#kite-login-link) |

Trading days = weekdays minus NSE equity holidays (`config/nse_holidays.json`, the official NSE holiday-master list,
refreshed weekly; special sessions such as Diwali Muhurat are handled by checking that Kite returned a bar).
**Run evening job now / Intraday check now / Weekly refresh now** buttons and the job history are in the Alerts tab.

**Keeping the Mac ready** (jobs run only while the app is open and the Mac is awake)
- `./start.sh` keeps the Mac from idle-sleeping while the backend runs (`caffeinate -i -w <pid>`, macOS only).
  Closing the lid on battery still sleeps it.
- Start the app at login: `scripts/macos/com.bananapatterns.app.plist` (edit the path, copy to
  `~/Library/LaunchAgents/`, `launchctl load …`; instructions inside the file).
- Wake the Mac before market open on weekdays: `sudo pmset repeat wakeorpoweron MTWRF 09:10:00`
  (check with `pmset -g sched`, remove with `sudo pmset repeat cancel`).

Personal use only: send alerts to your own chat. Broadcasting signals to others may count as investment advice (SEBI).

## 💡 Tips · a Telegram channel's calls, decoded, tracked and scored

A standalone module (`backend/tips/`): it reads a Telegram channel's posts, decodes the trade calls ("hints"), plans
each one, lets you take it into a **Tips paper book** of its own, and scores every hint (taken or not) from stored
quotes. It is **not connected** to E+, VCP, the AI view, the options book or any other rule; nothing else
reads its tables. Every number comes from code (quotes); the channel's "target done" words never set a price or a P&L.

**Setup (once)**
1. On **my.telegram.org** → *API development tools* create an app; copy `api_id` and `api_hash` into `.env` as
   `TIPS_TG_API_ID` and `TIPS_TG_API_HASH` (only there; never in git, chat or logs). Restart the app.
2. Research › Tips → the login panel: your phone (with +91) → Telegram sends a code to your Telegram app → the code
   (and your 2-step password if you set one) → done. The session string is written once to `.env` as `TIPS_TG_SESSION`
   (`data/.tips_session` when `.env` is not writable) and never shown or logged. API: `POST /api/tips/login {phone}` →
   `POST /api/tips/login/code {code, password?}`.
3. Settings › tips: `enabled` on (the reader starts only when it is on **and** a session exists). Channels: the
   **Channels…** dialog (one per line) or `tips.channels` (entries separated by `;` or new lines; a comma separates
   too but only between plain usernames, so a title keeps its commas; default `Index Options Buying with Aakanksha`).
   An entry is a public channel's username, or for a private channel (no `t.me/` link) its title (whole, the start, or
   a part of it, any case, punctuation ignored) or numeric id: the reader finds it among the chats your account is in. A private channel
   has no public preview page, so the preview fallback skips it.
4. **↗ Relay** (Settings › tips: `relay` on, `relay_to` one per line: `@username`, a phone in your contacts, a numeric id, or `group: <name>` for a group or chat you are in): every new channel post (not edits, the catch-up or imports) is forwarded as-is to each person or group, text and media, with Telegram's own "Forwarded from".
   It acts as **your own Telegram account** (the reader's session): the forwards go out as you, the moment the post arrives; the Tips header shows "↗ relay on · n people · k sent today".
   An entry is an `@username`, a numeric id, or a phone in international form (`+91…`), and a phone resolves only when it is in your contacts.
   A channel that restricts forwarding (protected content) refuses every forward; a failure is logged and you get one Telegram line per person per day.

**How a post flows**
- **Catch** (`reader.py`): Telethon on your own account in its own thread and asyncio loop; new posts in ~1 s, edits and
  deletions too (rows are never deleted: `deleted_at` / `edited_at`). Any failure → reader `down` with the reason (the
  app never crashes) and, with `preview_fallback`, the public page `t.me/s/<channel>` every 30 s (state `preview`);
  the reader is retried every 5 min. **Import export** takes the Telegram Desktop HTML export (messages.html,
  messages2.html, …) so the history starts on day one (code only, never pushes; old hints are `expired`, "history · no
  quotes").
- **Filter** (`filter.py`): code first — no text + media = `image`; links-only / Guidelines / disclaimer / quotes / ads =
  `promo`; no 3+ digit number and no trade word = `chatter` (never shown to the model). Code decodes calls itself; the
  rest goes to the local 3B model (`model_classify`, when the AI is on) which only says hint / follow_up / chatter and
  picks one of the open hints' ids; code checks the symbol / strike. Without the model: follow-up words + an open hint
  → follow_up (linked by symbol / strike, the figures near a hint's levels, or the trade in progress), else chatter.
  A **reply** (Telegram's quote, `tips_posts.reply_to`) to a hint's post is that hint's follow-up straight away, unless
  it is a new call itself. A follow-up carrying the stop / targets the call lacked ("BUY SENSEX 82000 CE NEAR 460" then
  "SL 410 / TGT 520/550/600+" as a reply) completes the hint: the plan is rebuilt and the record run restarts (`complete_plan`),
  the line says "plan completed: stop 410 · targets 520/550/600+".
  **Edits** (3 Dec): a call-post edit keeps the SL / targets / size / adds that later posts supplied unless the edited
  text states them; an edited follow-up (or chatter) post is re-read for its plan pieces only (never a result / exit
  twice); a typo target ("Tgt 635/690/73" on a 572 entry: under 0.2× or over 5× the entry) is dropped alone and noted.
  **Strong follow-ups by code** (before the model): avoid / not active / don't take / cancel, active / "cmp N", a result
  (tgt N done, targets done, SL hit, century, all tgt done), a booking (book / exit / trail / TSL / NPNL) and a bare
  "wait" / "wait for next level" (logged, no action). Results and bookings go to the newest hint filled / armed / with
  its level reached, else the newest open one; avoid / active / wait to the newest hint not taken. Bare "Sl 530" / "Tgt
  …" / "2 lots" posts go to the newest open call that **lacks** that piece (never a paused / avoided / closed one); a bare
  list "625/660/700/750/800" within 15 min of a call without targets (all above a BUY's entry) is its targets. The same
  call posted again within 15 min (symbol, strike, type, entry ± 0.5 %) is that hint's follow-up ("the call again · stop
  470 · targets 625/…"), never a second hint. "2 lots / Add 2 lots near 700 …" in one post sets the size and logs the
  add. An avoid pauses the record run in every not-taken state (waiting, allowed, level reached), never an open paper
  position.
- **Decode** (`decode.py`): side, symbol (BNF / BN / bank nifty → BANKNIFTY, FN → FINNIFTY, MIDCP → MIDCPNIFTY, SENSEX,
  NIFTY, CRUDE → MCX CRUDEOIL, stocks), strike + CE/PE, entry (at / zone "250-270" / "near 267 and 263" / above / below /
  cmp, "when comes"), stop (premium, or a spot level on 15-minute closes: "stop: spot 43,450 (15-min close)"; none = "no
  usable stop", no plan), targets ("320-350-400++", "120/130/140/150++", "60 80 100 PLUS", "Target 0"), lots / qty when
  stated, the expiry ("For 8th November, 2023 expiry", "Sensex 22nd April") else the nearest listed (weekly for indices
  that have one, monthly for stocks and CRUDE), else computed with `tradingsymbol` empty and untracked "no instrument".
  The model may fill a missing field only with a figure that is in the text (`decoded[field] = "ai"`, an AI tag).
- **Plan** (`plan.py`): "when comes" → wait for the zone (skipped at the time stop if it never comes, unless the channel
  later says active / cmp / enter); above / below → a trigger; otherwise at the market. Half at T1, the stop to cost,
  the rest at T2 (or riding target to target with the stop one behind once "trail" is on); option buys close at the
  time stop (3:14 PM; MCX 11:20 PM); "Target 0" sells are held to expiry. After-hours / holiday hints are planned for
  the next open.
- **Track** (`track.py`): the option contracts from the instruments dumps (NFO, BFO for SENSEX, **MCX for CRUDE**), once
  a day per exchange into `tips_instruments`; quotes every 5 s while a hint is open or waiting (60 s otherwise) into
  `tips_quotes` (thinned to one a minute after the hint closes), in its own thread. Without the market-data login the
  hints show `tracked: false · untracked_why: "log in"`.
- **Level corrections and typos** (27 Nov: "BUY NIFTY 26000 PE ABOVE 27" with the premium at 276, then "ABOVE 272" as
  its own line 20 s later). A bare level line ("ABOVE 272", "abv 272", "272 above", "near 520/30", "below 410": five
  words at most, no SL / target words, no strike) within 10 minutes of an open call is the channel's **correction**, by
  code (`filter.level_post`, before the model): the newest open, not-taken call's entry becomes the new level (the mode
  follows the word), the old one is kept (`entry.corrected_from`), the plan is rebuilt (a provisional stop recomputed
  from the new level), the record run restarts and the card / Telegram say "entry 27 → 272 (the channel's correction)";
  an armed Kite entry is cancelled and auto re-arms it by its own rules. After a fill it is logged only ("level 272
  noted (already filled)"). The "entry reached" line is keyed by the level, so a reach on the wrong level never blocks
  the new one. **A level that cannot be right waits** (`tips.kite_level_check`, on by default): a premium level under a
  quarter of, or over four times, the live premium (the quote at the post when the post names no SL / targets, else the
  first quote the tracker sees; with no quote, under a quarter of the channel's SL or first target) gets "no plan: level
  looks truncated · waiting for a correction": nothing arms, no provisional stop, no "entry reached", the card reads
  WAITING FOR A CORRECTION and the new call's message adds "⚠ level 27 looks truncated · waiting for the channel's
  correction". The channel's SL / targets are still stored; the correction clears it.
- **Match the channel's size after the fill** (`tips.kite_match_size`, **off by default**: adding after the fill is
  averaging). Off, a size posted after our Kite entry filled is logged only ("size 2 lots logged (already filled)").
  On, a size post ("2 lots") within `kite_match_size_min` minutes (default 2) of the fill buys the missing lots (the
  channel's lots × `kite_lot_multiplier` − the lots filled) ONCE at MARKET, only while the price is within
  `kite_match_size_band` % (default 1) of the fill, inside `kite_max_lots`, `kite_risk_per_trade` at the stop for the
  combined position and the day's guards (login, market, mode, kill switch, loss cap); it is the hint's one "add" leg
  (tag, order row, ledger), so on its fill the entry becomes the average and the resting SL's quantity goes up to the
  total. The line: "size matched: +1 lot at 274.5 (channel 2 lots)" or "size not matched: price 2.3 % from the fill" /
  "… over kite_max_lots" / "… 3 min after the fill (limit 2)". A dry run uses the simulator. No model call anywhere.
- **"Cmp N, wait" is not an activation; "active" respects an above / below level; opt-in exit on "not active"** (30 Nov,
  hint #43). A follow-up that quotes the price together with a wait phrase ("Cmp near 550  Wait for level to cross";
  `plan.WAIT_WORDS`: wait / to cross / if it sustains / above … only|then / not yet / hold on) is a **wait**, never an
  activation: the card and Telegram say "the channel says wait · cmp 550 · no action", the record run is not allowed and a
  resting Kite order stays as it is (an explicit "active" / "enter now" / "take it" still wins; a bare "cmp 550" stays
  an activation). The channel's "active" fills at once only a market / at / zone entry (and an index level): an **above /
  below** premium entry still waits for its trigger, on the record ("entry reached" only at 578) and on Kite — a resting
  SL-M / LIMIT the LTP has not crossed keeps resting ("channel active · level 578 not crossed (now 550) · waiting at the
  trigger"); once the LTP is past the level, "active" cancels it and sends at market as before. **Exit on "not active"**
  (`tips.kite_exit_on_not_active`, **off by default**; `kite_exit_on_not_active_min`, default 10, 1 … 30): on, a "not
  active" / "avoid" / "cancel" / "don't take" within that many minutes of a Kite fill that came from the channel's
  activation (sent at MARKET by "active", never a fill at the level) exits it once at market (the stop cancelled, the
  ledger, "exited at market on 'not active' (activation fill 4 min ago) · −₹120"); refusals are logged ("not exited: 12
  min after the fill (limit 10)", "not exited: the fill came from the level, not an activation"); never with the kill
  switch on; a dry run uses the simulator. Off, the text is today's. No model call anywhere.

**What is automatic, what is not**
- Automatic: storing and sorting posts, decoding, planning, the record, and — **only for hints you took** — the paper
  book following the plan (fills at quotes, stop, half at T1 + stop to cost, T2 / trail, time stop, expiry) and the
  channel's own exit / SL hit / SL change / trail / partial booking (`auto_follow_channel_exit`; you get one Telegram
  line each, "auto, as you set"). Once you override a position (your trail / exit) the channel is no longer followed
  for it.
- Never automatic: taking a hint (Take / `take N`). Real orders only by your click (below, **Tips → Kite orders**).

**Telegram, tidy** (`tips.push_level`: `normal`, the default, or `all` = every line as before)
- The new call: one message — the call (a provisional stop reads "stop 562 (provisional −25 %) · the channel's SL
  replaces it"), one `plan:` line ("no plan: …" once), the replies `take 27 · take 27 2 · skip 27 · stop 27 N`, and the
  auto state last ("auto: armed 1 lot · SL trigger 750 · resting on Kite" | "auto: waits for the plan" | "auto: off");
  no separate "🤖 Kite AUTO · not armed" message for it (a later change of the arm state still sends its own line). A
  completed plan that auto then arms is one line: "#27 · stop 640 · targets 820/860/900 · armed 2 lots · SL trigger 750".
- Card log only (normal): price / note / wait follow-ups and the channel's "Defensive Style …" summaries; "no target
  reached on our quotes yet" is pushed once per hint and only for a hint you hold or armed; the channel's SL replacing
  a provisional stop is pushed only when the hint is armed or filled.
- The add line ends "· reply add 27"; **`add N`** on Telegram does what the card's Place add… does (the same guards).
- The evening review's grades line lists the taken calls, then "N skipped (grades B×6 · D×3)".

**📋 The day's transcript** (`backend/tips/transcript.py`): the day's channel posts as plain text, the channel's words
exactly as posted (no decoding, no rewording), one block per post in posted order with its 12-hour IST time; replies show
the quoted post's first line (`↩ "…"`), edits / deletions / photos are marked, and "with the app's actions" interleaves
every hint's own log lines (`APP #44 · …`) in time order, for pasting into an AI to judge the logic. Research › Tips ›
Channel feed: a day picker, the switch, **Copy** and **Download .txt**. Telegram: `transcript` · `transcript yesterday` ·
`transcript 30 nov app` sends it as a file `tips_<day>.txt`. API: `GET /api/tips/transcript?day=YYYY-MM-DD&app=0|1`
(`&download=1`: an attachment) and `GET /api/tips/transcript/days` (the days with posts, newest first, up to 60).

**🏠 Home · Tips · Kite** (`backend/tips/home.py`, `GET /api/home/tips`, stream topic `home_tips`; `HomeTips.jsx`)

Home shows two more cards next to "Tips · paper · separate": **Tips · Kite · today** (today's realised + open Kite P&L,
"1 open · 1 armed · 1 of 4 entries", DRY in a dry run, "off · paper book only" when off) and **Channel · 30 d** (hints, T1
first, stop first, average R). Under them, in the left column, the **💡 Tips · Kite** block: the mode (Off / Dry run / By
my click / Auto), the kill switch, the caps and the window, the reader's state and last post, Open Tips; one row per
working Kite hint (open: P&L, the stop and target distance, Trail SL… / Exit now…; armed: the distance to the level,
Send now… / Cancel), today's calls as chips with their outcome (open, armed, closed +₹x · T1, no entry · cancelled 2:30 PM,
skipped · why, paper only, waiting), the order-check lines (all clear, or each red / amber item with the hint and the
hand), and the channel's 30-day record with you against all and the day check. Every button asks the Tips page's own
confirm (`tipsKite.js`) before the same API call. Next up gets the entry window's close, the time stop and the 3:35 PM day
check on trading days while Kite mode is on. The endpoint reads the stored hints and orders only (no quote, no Kite
call); Home polls it every 5 s while anything is armed or open, else every 30 s. With mode off only the strip shows.

**⚡ Tips → Kite orders** (`backend/tips/kite_orders.py`; `tips.kite_mode`, default `off`)

The paper book stays exactly as it is. On top, with `kite_mode = click`, a hint's legs can be sent to Kite (the app's
own Kite Connect session; real money) **by your click**, each button through a confirm that names the contract, the
quantity, the order type, the premium, the caps after it and the warning *"Real money on your Kite account. The app
never averages, never re-enters after a stop, and stops for the day at the loss cap."*
- **Legs**: entry `MARKET` (the hint's side) · stop `SL` (trigger + a limit `kite_sl_buffer_pct` past it; options allow no SL-M) at the plan's premium stop for the full open quantity — **the
  only order that rests on Kite** · T1 / T2 are **watched by the app**, never resting orders. Why: Kite nets only the
  first pending sell against a long option; a second one counts as a naked short and is refused for margin (20 Nov,
  #11 NIFTY 25600 CE: SL-M 175 and LIMIT 270 sent together, the LIMIT REJECTED "Insufficient funds. Margin required:
  195887.12"). The card shows "🎯 Target 1 · SELL 32 at ≥ 270 · watched by the app · now 217 · target 270 is +24 %",
  badge *watched* (amber) → *hit · sold 270.4* (green). **Targets past the second stay in the paper record only.** A
  spot-based stop cannot go on Kite: "spot stop: watched by the app, exit by hand".
- **The target watch** (every Syncer tick, 5 s while a Kite position is open; click, auto and the dry run alike, on the
  hint's last LTP from the Tips quote poll, one quote read when it is older than 6 s): LTP ≥ the target (≤ for a sell
  hint) → T1 with more than one lot open: cancel the resting stop → `MARKET` exit of half (whole lots, as the split
  does) → on the fill a **new** `SL` for the rest at cost (never below the previous stop for a buy) → T2 watched for
  the rest ("⚡ Kite AUTO · #11 T1 hit 270.4 · sold 65 of 130 at market · stop → cost 230 for the rest · watching T2
  310"). One lot, or the last target: cancel the stop → `MARKET` exit of all → closed "… +₹x total". **Safety**: the
  stop is cancelled only in the tick the market exit is sent; a refused / rejected market exit re-places the `SL` at
  once (same trigger, same quantity): "⚠️ Kite · #11 target exit refused: <Kite's words> · stop re-placed · exit by
  hand" (the watch stops for that hint). If the re-place fails too: a red line and the Home item "no stop on Kite: exit
  by hand NOW". A target passed while the app was down is acted on at the next tick (no "missed" state).
- **Migration**: a real hint with a resting T1 / T2 `LIMIT` from before has it cancelled on the first sync after the
  update (the margin trap), the leg marked watched, one log + Telegram line; a rejected target leg becomes watched
  silently.
- **Place all** = the entry now; the confirm says "entry now · the stop rests on Kite the moment it fills · targets are
  watched by the app (a resting target would be rejected for margin on a long option) · half at T1 then stop to cost ·
  the rest at T2". When the stop or the last target fills the leftovers are cancelled. These are the consequences of
  your click. **Place rest** = the stop when it is missing, and the watch. Each leg also has its own button (Place
  entry… / Place SL… / Modify → cost / Cancel), plus **Exit on Kite now…** (cancels the working stop, then a `MARKET`
  exit) and **Re-sync with Kite**. The order check adds a red item "a target resting on Kite" (it should never happen
  now); the 3:35 PM day check counts the targets watched / hit.
- **Guards** (each blocks with its text, HTTP 409): Kite logged in · market hours · entries only `kite_entry_from` –
  `kite_entry_until` · mode not off · kill switch off · entries today under `kite_max_entries_day` · lots ≤
  `kite_max_lots` · today's realised loss short of `kite_loss_cap` · a complete plan (stop + target), a contract and a
  lot size · one Kite position per hint (never averaged, never re-entered after a fill) · the hint still open. Exits and
  cancels need only the login (getting out is never blocked by a cap).
- **Kill switch** (the red toggle; `app_settings` `tips.kite.kill`): on = every working Tips order on Kite cancelled and
  every open quantity exited at market, no new order until it is off.
- **Only ours**: every order carries the tag `bptips`; the sync reads the order book once and keeps the app's own order
  ids. Holdings and other positions are never read; nothing on the broker side is deleted. Order calls are sent once
  (never retried).
- **Sync**: its own thread, every 10 s while the market is open and an order of ours is working, 5 s while a Kite position is open (the target watch; else a cheap check
  every 30 s); never on the request path. Telegram (kind `tips`): "⚡ Kite · #41 entry filled 462.10 ×40 · SL 410 placed · T1
  520 watched by the app", "⚡ Kite · #41 T1 hit 520 · sold 20 of 40 at market · stop → cost 462.10 for the rest ·
  watching T2 550", "⚡ Kite · #41 stop filled 410 ×40 · −₹2,084", "⚠️ Kite · #41 entry REJECTED · <Kite's message>". Realised P&L per hint from
  the fills (the loss cap reads it).
- **Entry levels (PR C)**: every entry level is the option's own **premium** or the **index** (`entry.level_kind`): the
  words spot / index / the index name right before the number ("sensex above 82400", "above 82400 spot", "nifty crosses
  25300") → index; a level within ±6 % of the strike → index; else premium. A bare range or price right after the
  strike ("BUY nifty 25400 ce 191-198", "buy 82000 ce 460") is a zone / an at-price entry. The card shows "above 370
  (premium)" / "SENSEX above 82,400 (index)".
- **The level is the trigger.** An entry with a level is never sent at market at once: a premium "above X" buy (a
  "below X" sell) rests on Kite as an `SL` with trigger X (and a limit past it); "at X" / a zone rests as a `LIMIT` (the zone's top for a
  buy, its bottom for a sell); an index level cannot rest on Kite, so the app arms it (`armed_watch`) and buys at
  `MARKET` when the index quote (the tracker's spot) crosses it. A premium level already passed by up to
  `kite_chase_pct` (3 %) goes at market; further than that it is not chased. **Activation words never gate an entry that has a level** ("ONLY ABOVE
  370 … WAIT FOR ACTIVATION" rests an SL at 370; the words are logged). Wait words with no level (an at / zone /
  market entry) arm it (`armed_wait`): nothing is sent until the channel says active / activated / enter now, or you
  press **Send now…**. "activated" before a resting level order fills cancels it and sends `MARKET`; after the fill it
  changes nothing.
- **Unfilled entries** are cancelled at the end of the entry window, at the plan's time stop, the next day, on the
  channel's avoid / cancel / not now / SL hit (any mode) or by your **Cancel**; the caps count an entry when it fills
  (a resting one is counted by the guard only, so fills can never pass the cap). An edited post re-checks an armed
  entry (strike / level changed → cancelled and logged; auto re-arms it). A stop revised before the entry ("210 revise
  sl 193") updates the plan's stop, and the stop placed on the fill uses it. "add more near 440" / "add 5 lots at 560"
  is never an order in any mode ("add-on ignored (never averaged)").
- **Time stop**: a Kite position (click or auto) still open at the plan's time stop (`intraday_time_stop`, 3:14 PM) is
  exited at market by the sync, its resting stop / targets cancelled first; a hold-to-expiry sell (target 0) is not.
- **Mode `auto`** (`backend/tips/kite_auto.py`): a hint that becomes placeable (a complete plan, a contract, a lot
  size; the post's lots else `tips.lots`, capped by `kite_max_lots`) is armed by the app with the same guards, plus
  `kite_auto_max_open` (Kite hints open at once; a second one waits and is armed when the first closes) and "already
  traded on Kite" (the same contract the same day). A failing guard is logged on the card ("● auto · not armed: <why>")
  and pushed once per hint per cause. Telegram: "🤖 Kite AUTO · #6 armed · BUY 20 SENSEX 82300 CE · SL trigger 370 ·
  resting on Kite". On its own open position auto follows the channel: exit / SL hit / book full → resting orders
  cancelled + `MARKET` exit; trail / TSL at cost → the stop to cost (never lower for a buy); "modify SL to N", "REST
  STOPLOSS 530", "REVISE SL 298", "sl now 298" → the stop's trigger; book part → half the open lots at market (one lot
  open: `kite_auto_book_part`). One Telegram line each. In click mode these stay informational. Never averages.
  A premium above / below entry is planned on a fresh Kite quote, and an SL trigger Kite refuses because the premium
  already trades past it ("…higher than the last traded price (670.30)") is re-planned once at Kite's price: within
  `kite_chase_pct` (3 %) it goes at `MARKET` in the same step (the failed row kept), past it the usual "not chased" refusal
  (click and auto alike). A refusal is not final in auto: an order Kite never accepted does not count as the hint's one
  entry, so the next pass at least 20 s later (or the channel's "active") arms it again, Telegram saying "refused" once.
- **A fresh call on a contract traded earlier today** (`kite_reenter`, default `new call`): once the earlier position is
  closed, auto arms the new call like any other; a contract still armed or open under another hint is never entered
  twice. `never` keeps one entry per contract per day (the second call waits for your click). Added 23 Nov after the
  channel re-called a strike it had booked and the app waited.
- **Follow-up precedence** (`plan.followup_action`, one post, the first that applies wins):

  | # | The post says | Action |
  |---|---|---|
  | 1 | "SL hit" / "tsl gone" · "exit", "book full", "book all", "book everything", "book profits fully", "square off" | `sl_hit` / `exit` |
  | 2 | "book part", "book half", "partly book", or **"book" alone** ("defensive traders book", "book it", "book now") | `partial` (+ `cost` when it says cost, + `rest_stop` N when it also names a stop) |
  | 3 | "rest sl N", "rest stoploss N", "sl for rest N", "balance sl N", "remaining sl N", "modify SL to N", "sl now N" | `stop` N |
  | 4 | "trail", "TSL at cost" | `trail` |
  | 5 | "2 targets done" | `targets` |
  | 6 | avoid / cancel / not now · active / cmp · a bare price · anything else | `avoid` · `active` · `price` · `note` |

  20 Nov (#12 BANKNIFTY 64300 CE, 1 lot, entry 440, price 495): "book part qty and keep TSL at cost for rest qty … if
  you are trading with 1 lot only, you can book now … rest sl 440" is `{partial, cost, rest_stop 440}` (it was a stop
  move to 440, and the price fell through it). Auto: one lot open with `kite_auto_book_part` `channel` → the lot is
  booked at market ("one lot open: booked at market"); `hold` → kept, the stop to the rest stop (else cost). 2+ lots →
  the stop cut to the rest first, the part sold at market, then on the fill the rest's stop → N (never lowered for a
  buy, never past the price; an explicit N wins over "cost"): "booked part: SELL 30 of 60 MARKET · stop cut to 30
  first · rest stop → 440". The paper book does the same (half booked, then the remainder's stop). "keep trailing sl
  and part booking" (booking named beside a trail, no figure) stays a trail.
- **Day closed by the channel**: "temporarily close the day", "close the day", "done for the day", "no more trades
  today", "that's it for today" set the per-day flag `tips.day_closed` (app_settings: the post id and the time). Auto
  arms nothing new for the rest of the day (the card: "auto: not armed · the channel closed the day at 1:07 PM"; the
  Guards panel shows it), open positions and resting stops are untouched; a new call from the channel the same day
  re-opens it ("day re-opened by a new call"). One Telegram line each way (📕 closed · 📗 re-opened); the Kite bar
  shows "day closed 1:07 PM". "trade slow only" is not a close (logged only).
- **AI second opinion on follow-ups** (`kite_check.followup_read`, kind `tips_followup`, prompt `followup-v1`, the day
  model, plain text): after a follow-up linked to a hint with an open or armed Kite position (any mode but off), the
  model gets the post, the hint's one-line state (qty open, lots, entry, stop, targets, live price) and what the app
  did, and writes ONE line: "reads as: book now | book part | move stop to N | exit | trail | nothing · agrees |
  differs: why". A figure not in the input drops the line. Agrees → "[AI] agrees" on the card, no push. Differs → ONE
  Telegram line `[AI] #12 reads "…" as book now · the app moved the stop to 440 · your call` (kind tips) and an amber
  item on the card and Home. At most one read per follow-up; none for a bare price ("476"), chatter or an add-on; the
  AI guard / quiet hours hold it like any job. It never places, modifies or cancels anything.
- **Order check** (`backend/tips/kite_check.py`), after every Kite event: code compares the post and the plan with the
  order rows (contract, side, qty = lots × lot size, the fill against the level, the stop and target prices, one
  entry, a stop resting within 60 s of the fill, nothing open after the time stop). A red item: "⚠️ Kite check · #6 ·
  <text> · your call" once, a red line on the card and a Home "Needs a look" item naming the hand action. The check
  never places, modifies or cancels anything. Then the day model writes 3 **[AI]** lines (what the app did, does it
  match the channel, what to look at; prompt `kite-check-v1`, kind `tips_kite`); a line with a figure not in the input
  is dropped; "AI read pending" while the model is unreachable; kept in `ai_notes`.
- **Kite day check** at 3:35 PM on trading days: every order of today against the hints (a fill with no hint, a fill
  with no stop ever resting, an open quantity after the time stop, a resting order still open, the caps) → "🔎 Kite day
  · 3 orders · 1 position · 0 open · checks: all clear" and the "Kite day check" panel by the orders table (Check now).
  Health row `tips_kite`: "last check 3:35 PM · n red".
- **Live price on the legs**: every open card's legs show the option's last quote (the 5 s Tips poll) against the plan:
  "now 196.1 · in the zone 191–198", "now 337 · level 370 is 9.8 % away", "stop 130 is −33.7 %", "target 230 is +17.3 %".
- **Page**: the Kite bar under the title (Off / Dry run / By my click / Auto, the kill switch, today's caps, "Test
  connection…", "Clear dry run…" in a dry run, "Orders today"),
  the legs on each open card, the **Guards** panel (right column; stacked on a phone) and **Kite orders today** (time,
  hint, leg, side, qty, type, price, status, order id, by; a phone keeps time / hint / leg / side / qty / status).
- **API**: `GET /api/tips/kite` (`mode, kill, caps {entries, max_entries, max_lots, loss_cap, used_loss}, orders,
  guards, open, net, last_sync, window, warning`) · `POST /api/tips/kite/kill {on}` · `POST /api/tips/kite/resync` ·
  `POST /api/tips/hints/{id}/kite/{entry|all|rest|stop|targets|exit|cancel|modify_stop}` (`{lots?}`, `{leg}`,
  `{to: price | "cost"}`). `GET /api/tips` adds `kite` (mode, kill, caps, open) and each hint view its `kite` (state,
  legs, actions, log). Health row `tips_kite` (mode, open orders, last sync, kill switch). Table `tips_orders` (one row
  per order, never deleted) and the hint's `kite` JSON.
- **Dry run** (`kite_mode = dry`, the second choice on the bar): a rehearsal with the same buttons, the same legs and
  the same follow-on orders, through a simulator (`backend/tips/kite_sim.py`) that fills from live quotes: a `MARKET`
  order at once at the hint's last price (also outside market hours, so you can rehearse in the evening — the bar says
  so), a `LIMIT` sell when the price reaches it (a buy when it falls to it), an `SL` sell at its trigger when the
  price falls to it (a buy when it rises to it). Nothing reaches Kite and no login is needed ("dry run · no login
  needed"); the market-hours and entry-window guards do not block, the caps do. The simulator's book lives in
  `app_settings` `tips.kite.sim` (it survives a restart); order ids are `DRY-n`, entry rows carry `by = dry` and the
  hint's `kite` `dry: true`. Every leg badge and order status says **DRY**, the confirms say "DRY RUN · nothing
  reaches Kite" in place of the real-money warning, and the Telegram lines read "⚡ Kite DRY · #41 entry filled 462.10
  ×40". The caps count the dry rows only while the mode is dry; switching to By my click resets the view (real caps,
  real rows). Never mixed: a hint traded dry is not traded real the same day ("already traded on Kite (dry)"; use a
  fresh hint), and a real position keeps going to Kite (exit / cancel) even in a dry run. **Clear dry run…** voids
  today's dry rows (status `voided`, never deleted), empties the simulator and resets the dry hints' legs.
- **Test connection…** (on the bar, any mode but off; `POST /api/tips/kite/test`): on the real account, the session
  (`profile`), a far out-of-the-money NIFTY put (nearest expiry, the strike ~8 % under the spot; with no spot the lowest
  strike), one `LIMIT` buy of 1 lot at half its last price (at least 0.05: it cannot fill), tag `bptest`, cancelled 5 s
  later and read back from the order book (it must be cancelled or rejected with nothing filled; a fill is reported
  loudly: exit it by hand). Kite's refusal is put plainly: "static IP not whitelisted" (IP / whitelist wording), "order
  permission missing on the app key" (permission wording), otherwise Kite's own words; "market closed: run the test
  between 9:15 AM and 3:30 PM" is a neutral outcome, not a failure. The result (passed / failed / market closed, each
  step) shows in a panel under the bar, goes to Telegram and is kept in `app_settings` `tips.kite.test`; its order is a
  row in `tips_orders` (hint 0, leg `test`, by `test`). At most one test per 5 minutes; never in mode off; needs a
  login. Market protection is not probed with a second order: the step says it is sent with real orders (5 %).
- **Public IP**: the Guards panel shows "server public IP: … · whitelist this one in Kite Connect" (or "unknown"),
  looked up by the sync thread every 10 minutes (api.ipify.org, then ifconfig.me, 3 s each; `app_settings`
  `tips.kite.ip`), never on a request; also `public_ip` in `GET /api/tips/kite`, with `dry`, `market_open` and `test`
  (the last connection test). `POST /api/tips/kite/dry/clear` clears the dry run.

**The record** (`record` in `GET /api/tips`): every hint with quotes, taken or not: entry reached, the first of T1 / stop /
time / expiry, minutes to it, best / worst move, P&L per lot at the plan, R (risk = entry to the premium stop); per
channel by instrument (index options buy / sell, stock options, CRUDE, …) and by posting hour; untracked hints counted
with the reason; your takes' book P&L vs "took every hint"; how often your skips were right.

**API**: `GET /api/tips` (summary: `enabled, reader {state live|preview|down|logged_out, reason, account_masked,
last_post_at, lag_ms, via, since, channels}, channels, cards {open, book, channel30, you_vs_all}, hints, feed, record,
book {positions, trades, curve, equity, capital, …}, settings, quotes_at, any_open, at`) · `GET /api/tips/hints?status=&days=&channel=`
· `GET /api/tips/hints/{id}` (+ quotes, posts) · `POST /api/tips/hints/{id}/take {lots?|rupees?, half?}` · `…/skip` ·
`…/exit` · `…/trail {to}` · `…/pause` · `…/resume` (404 no hint · 409 taken / over / not trackable / nothing open · 400
no plan / bad size / stop on the wrong side) · `PUT /api/tips/settings` (TipsConfig keys; 422) · `POST /api/tips/import` (multipart HTML export) ·
`POST /api/tips/test-post {text}` (a dry sort + decode + plan for the "try a post" box; nothing saved) ·
`POST /api/tips/login`, `POST /api/tips/login/code`. Stream topic `tips` (5 s while a hint is open or waiting, else
60 s). Health rows `tips_reader`, `tips_quotes`.

**Telegram** (kind `tips`: never held by the AI quiet hours or the evening batch): every new hint at once ("💡 Tip #12 ·
channel · 9:43 AM", the call, the plan, the replies), each follow-up as one line, every step the paper book takes.
Commands: `tips` (status line) · `tips channels` · `tip N` (the card) · `take N` · `take N 2` (lots) · `take N half` ·
`skip N` (still scored) · `exit N` · `trail N <px>` · `pause N` · `resume N`. `skip` with a number is Tips; `skip SYM`
stays the morning dry-run skip.

**Settings** (`tips`, persisted; Settings › tips):

| Key | Default | What it does |
|---|---|---|
| `enabled` | off | The reader runs (it starts only when this is on and you have logged the reader in). |
| `channels` | Index Options Buying with Aakanksha | One per line / `;`: a channel username, or a private channel's title / id your account is in. |
| `capital` | 1,00,000 | The Tips paper book's own capital (separate from every other book). |
| `lots` | 1 | Lots per taken hint when neither the post nor you name a size (`take N 2` overrides). |
| `size_mode` | lots | `lots` = `lots` per take · `rupees` = as many lots as `rupees` buys at the fill (1 at least). |
| `rupees` | 20,000 | The premium per taken hint in rupees mode. |
| `push_hints` | on | Every new hint pushed to Telegram at once (and "entry reached" for hints you have not taken). |
| `push_followups` | on | Each channel follow-up pushed as one line. |
| `auto_follow_channel_exit` | on | The paper book follows the channel's exit / SL hit / SL change / trail / partial booking for hints you took (you are told; not after you override). |
| `intraday_time_stop` | 15:14 | Option buys still open are closed here (HH:MM; shown 12-hour); waiting hints that never filled are "no fill". |
| `partial_at_t1` | on | Half the position is booked at target 1 (the rest at target 2 or the trail). |
| `trail_to_cost_after_t1` | on | After target 1 the stop moves to the entry price. |
| `model_classify` | on | The local 3B model sorts the posts code could not place (hint / follow-up / chatter); it never sets a number. |
| `preview_fallback` | on | While the reader is down, the channel's public page is read every 30 s (no login). |
| `kite_mode` | off | ⚡ `off` (paper only) · `dry` (a rehearsal: same buttons, a simulator fills from live quotes, nothing reaches Kite) · `click` (each Kite leg by your click, through a confirm) · `auto` (next update; works as click for now). Real money except `dry`. |
| `kite_product` | NRML | The Kite product of these orders: `NRML` or `MIS`. |
| `kite_sl_buffer_pct` | 1.5 | Stops go as SL orders (trigger + limit); the limit sits this % past the trigger. Options allow no SL-M: a trigger-only modify was refused on 20 Nov. |
| `kite_market_protection` | 5 | Market protection in % on MARKET and SL-M orders (0.5 … 20). API orders at market must carry one; the exchange rejects 0. |
| `kite_max_entries_day` | 4 | Kite entry orders a day at most (a rejected one does not count). |
| `kite_max_lots` | 2 | Lots per Kite entry order at most. |
| `kite_loss_cap` | 6,000 | Realised ₹ loss a day from these orders; at or past it no new entry that day. |
| `kite_entry_from` / `kite_entry_until` | 09:20 / 14:30 | Kite entries only in this window (HH:MM; shown 12-hour). Exits are never blocked. |
| `kite_auto_max_open` | 1 | Auto: Kite hints open (armed or entered) at once; a second qualifying hint waits and is armed when the first closes. |
| `kite_auto_book_part` | hold | Auto, "book part" with ONE lot open: `hold` = keep it for the target, the stop to cost (default since 3 Dec) · `channel` = book it at market (the channel's "you can book now"). A "book part" on a position that already had a part booked never sells again ("part already booked · rest trails at cost"). |
| `vision` | off | 📷 Read the channel's screenshots on this server with RapidOCR (nothing leaves the server). Off = no download, no read. |
| `vision_mode` | report | 📷 `report`: a strike mismatch is shown on the card, pushed and on Home · `check`: also, auto does not arm the hint and an armed Kite entry is cancelled until you pick the strike. |

**📷 Screenshots** (`backend/tips/vision.py`, `tips.vision`): a post's photo / image document (jpg, png, webp, 2 MB at
most) is downloaded by the reader AFTER the post is stored, to `data/tips_media/<channel>/<post_id>.<ext>`
(`tips_posts.media_path`), and read once by RapidOCR (`rapidocr-onnxruntime`, models inside the wheel; a 5 s budget in a
worker thread, the engine loaded once and dropped on a timeout). Rules turn the lines into facts (`symbol`, `expiry`,
`strike`, `opt_type`, `price`, `conf`): "SENSEX 19-Nov-26 82000 CE · BSE FO", "SENSEX 19th NOV 82300 CE BFO", a big
"₹535.10" (a % change line is never the price); no strike pattern = nothing happens. The read is kept on the post
(`tips_posts.ocr`, forever). The screenshot is linked like a follow-up (its own post, the quoted post, the open hint of
the same minute, else the newest open hint); `tips_hints.shot` holds its facts. Agrees → a quiet "✓ screenshot agrees ·
535.10 shown" and a green tag. Differs (strike / CE-PE / index) → a red line "strike mismatch: text 82300 CE, screenshot
82200 CE · the channel says the screenshot wins" with **Use screenshot 82200 CE** (`POST /api/tips/hints/{id}/strike`
`{strike, opt_type?, symbol?}`: re-resolved, plan rebuilt, logged) and **Keep 82300 CE** (`{keep: true}`), one Telegram
line and a Home "Needs a look" item; in `check` mode auto holds the hint ("strike mismatch: pick the strike") and an armed
entry is cancelled, re-armed after the choice. A post that named no index takes the screenshot's (`decoded.symbol`
"shot"). P&L / order-book screenshots are read and stored only (feed: "📷 read: <first line>"). Code decides; the OCR
only gives text.

**The one deletion of downloaded data (the owner's rule):** screenshot FILES under `data/tips_media` are deleted after
48 h (the daily `tips_media` job, the weekly archive run and the reader's start); the OCR text stays on the post
forever. A post older than 2 days is never read (catch-up, the export import: "older than 2 days"). `scripts/backup.sh`
does not back up the folder (a 2-day scratch).

**Tables** (never deleted; 📷 only the screenshot files under `data/tips_media` go after 2 days): `tips_posts`, `tips_hints`, `tips_quotes`, `tips_trades`, `tips_equity`, `tips_instruments`, `tips_orders`, `tips_ticks`, `tips_day_facts` (and the JSON column `tips_hints.facts`).

**The Tips card · Kite blocks** (`backend/tips/card.py`, `backend/tips/facts.py`; computed on the server, the page only
renders them; read-only: nothing here places, modifies or cancels an order, and no AI call is made). Only when Kite
has / had a position on the hint; a paper-only hint keeps its old look.
- **P&L strip** under the card header: open "open P&L · 1 lot · 65 qty" + the signed ₹ and the % from the fill
  ((ltp − fill) × open qty + the booked parts; a sell hint mirrored), "≈ net" after the estimated charges (Zerodha F&O
  option rates in `facts.RATES`: brokerage the lower of ₹20 and 0.03 % per executed order, STT 0.1 % on the sell side,
  exchange 0.03503 % NSE / 0.0325 % BSE, SEBI 0.0001 %, stamp 0.003 % on the buy side, GST 18 % on brokerage +
  exchange + SEBI), "in trade 46 min · 4 h 30 min to 3:14 PM", "best · worst +18.4 % 10:44 AM · −1.7 % 10:01 AM";
  closed "closed · your exit 10:51 AM" (realised), "held 53 min · fill 9:58 → exit 10:51", and the channel's own call
  against your exit ("T1 at 271.05 · left ₹1,528" when the record closed better, "beat the channel by ₹x" when you did).
  The right side / second line: "today across Tips +₹x · loss cap room ₹y · entries n of 4" ("DRY · " in a dry run).
- **NOW tile** (two cells wide, fixed height): a 24 px price, green / red against the fill, "▲ +0.35 · +17.8 % from
  fill" (the change since the previous poll), a pulsing dot while open on Kite (still under prefers-reduced-motion);
  "NOW · AT EXIT 247.55 · now 271.05" once closed; grey while armed ("level 370 is 9.8 % away").
- **Distance bar** stop ◀──●──▶ target: the dot is the price (the exit once closed) mapped linearly from the stop to the
  LAST target (clamped), red zone 0–16 %, green 84–100 %, a marker at the fill, ticks at the earlier targets. Labels
  "stop 175 · −35.4 % away" | "fill 230" | "target 270 · −0.4 % · almost there" (≤ 1 %); "close to the stop" in red
  within 3 %; closed: "hit at 11:57 AM after your exit" / "not reached". On a phone the labels stack.
- **Leg lines**: a target's "now" line green within 3 % of it, the stop's red within 3 %; a closed position's stop says
  "never within x % of the stop" and has no Place SL; a target the record reached after your exit says so.
- **"channel said next"** chips: every linked follow-up (time · text → what the app did), post edits, your exit, the
  record ("T1 271.05 · record"), the AI second opinions already read ("[AI] 10:49 AM · reads as book part · agrees",
  blue); the newest 7 and "+n" when there are more than 8.
- **Trade facts** row: post → fill · slippage at entry (fill − the quote at order time) · spread at entry (ask − bid
  when the quote carried depth) · index move in the trade · stop nearest ("never near" past 10 %) · exit by.
- The footer says **"taken by auto on Kite"** (the taken flag follows the Kite fill: `kite.taken` {by, at, dry}; a dry
  run's fill says "DRY · taken by … in the dry run"; the paper book's own take is untouched).
- **Stored for later AI features** (no UI beyond the facts row): `tips_ticks(hint_id, at, ltp, spot, bid, ask, dry)`
  from the Tips quote poll while a hint is armed / open on Kite (any mode but off; dry rows flagged) and for 10 min
  after it closes, unique on (hint_id, at), moved to `data/archive.db` after 180 days, never deleted;
  `tips_hints.facts` (`facts.build(h, ticks, now)`: entry / exit, exit by, size, MFE / MAE in ₹ / % / time, time to T1 /
  to the stop, slippage, spread, the index at the fill and at the exit, post → fill, the nearest the stop came, the
  follow-ups, the AI opinions, the channel's result, charges and net; live while open, final at the close);
  `tips_day_facts(day, json)` written by the 3:35 PM Kite day check (calls, taken, won, lost, realised, net, cap used,
  slowest fill, reader down minutes, AI disagreements, closed by auto / you / time stop / target / stop). The order
  check's AI input carries one "Trade facts:" line (best / worst move, the nearest the stop came).
- `GET /api/tips` hints carry `pnl_strip`, `now_tile`, `dist`, `said_next`, `facts` (the six cells) and `trade_facts`;
  `GET /api/home/tips` rows reuse the strip's open ₹ and the bar's % labels. Tests: `tests/test_tips_card.py`.
- **₹ Today** chip in the top status bar (`backend/engine/today_pnl.py`, stream topic `today_pnl`, `GET /api/today-pnl`):
  "₹ Today +₹840 · Kite +₹540 · paper +₹186 · real +₹300"; the total is Kite (live: realised today + open at the stored
  quote) + real (value now against the last equity before today); paper and a dry run ("dry +₹x") are shown, never
  counted; mode off leaves Kite out; click → Home; hidden before 9:00 AM and when nothing happened; phone: the total only.
  Tests: `tests/test_today_pnl.py`.

**Tests**: `tests/test_tips_decode.py` (32: the 15 real calls of `tests/fixtures/tips_posts.json`, aliases, shapes),
`test_tips_filter.py` (14), `test_tips_plan.py` (12), `test_tips_book.py` (8), `test_tips_track.py` (6),
`test_tips_reader.py` (9: fake Telethon client, preview, import, login), `test_tips_api.py` (5),
`test_tips_telegram.py` (12), `test_tips_kite.py` (10: a fake broker, the whole Kite flow, rejection, kill switch, guards, caps, routes), `test_tips_vision.py` (18: OCR facts on hand-written line sets, a fake engine, mismatch / report vs check / the 2-day rule; one real-engine test when installed). The fixture is 30 real posts (links replaced by example.com); no secrets in any fixture.


### 💡 Tips card v2 · the state badge, the story row, the fold, the page groups

`backend/tips/card2.py` (pure, by code; no quote, Kite or model call) adds four keys to every hint of `GET /api/tips`:
**`state`** `{kind live|wait|won|lost|off, word, why, group}` — the badge word from the hint, its Kite state, the paper
position and the status: `LIVE`, `ARMED · RESTING`, `WAITING · STOP MISSING` / `LEVEL` / `CHANNEL'S WORD`, `PAUSED · AVOID`,
`CLOSED · TARGET 2` / `STOP` / `CHANNEL'S EXIT` / `TIME STOP` / `YOUR EXIT` (won when the realised ₹ ≥ 0, else lost),
`CANCELLED · AVOID` / `WINDOW END` / `KILL SWITCH`, `NO FILL · TIME STOP`, `SKIPPED BY YOU`, `EXPIRED`, and `PAPER · OPEN` /
`PAPER · CLOSED` for a paper-only take (`DRY · ` in front in a dry run); **`story`** — always five steps (post · entry ·
stop · targets · result once closed or not taken, now while open or waiting), each `{step, t, head, sub, tone, done}`
with a 12-hour time ("2:04" today, "Thu 2:04 PM" before) and "—" for a missing figure; the stop step carries the stop
tile (`settable`, `rev`) so "Set stop…" lives there; **`fold_counts`** `{legs, said_next, log, ai}` for the fold line
(post text, legs, channel said next, log, AI · review · grade · market read: every block still there, folded); **`foot`**
— the footer line in one place. `summary()` adds **`groups`** `{live, waiting, closed, not_taken}` of hint ids (live
newest first, waiting by posted time, closed newest close first, not taken newest first) for the page's Live / Waiting /
Closed today / Not taken groups. The same word shows on Home (`GET /api/home/tips` `today[].state`, `rows[].state_word`)
and in Telegram (`tip N`, the new-hint line's "now …", the Kite "unfilled entry cancelled" line). Tests:
`tests/test_tips_card2.py`.


### ⚡ Tips · the Kite ledger and the 🎯 T3 runner

- **The Kite ledger** (`backend/tips/kite_book.py`, table `tips_kite_trades`): one row per closed Kite hint, written when
  the position closes (book `kite` = real fills of the app's own tagged orders, `dry` = the dry run's simulator; Kite
  holdings / positions are never read). Gross = the realised ₹ from the fills, charges = the paper book's per-order model
  over the entry fill(s) and every exit fill, net = gross − charges, plus each exit fill (stop / T1 / T2 / T3 / exit),
  why and by. Append-only: `INSERT OR IGNORE` on (hint, book), a resync never duplicates, nothing is updated or deleted.
  Backfilled once at startup (and `POST /api/tips/kite/book/backfill`) from closed hints + their order rows;
  `GET /api/tips/kite/book`. The Tips page: with Kite orders on, the second tile is **Tips · Kite** (net since the first
  row · today · lots open · trades; the paper book in the fact line) or **Tips · dry run** (never summed as real); off =
  the paper tile as before. **Tips · Kite book** sits beside the paper book (its table scrolls sideways at phone width);
  "Your takes vs all" counts a real Kite close at its net (its paper position not again) with "on Kite N · paper N";
  Track lists **Kite trades by day**.
- **`kite_t2_part`** (Settings › tips; default `all` = T2 closes everything, today's rule): `half` / `one` — when the post
  names a 3rd target and 2+ lots are open at T2, T2 sells floor(open ÷ 2) lots / one lot, the stop for the rest moves to
  T1's price, and **T3** (the runner, watched like T1 / T2, never a resting order) sells the rest ("target 3"). Two
  targets or one open lot: unchanged. The channel's exit / SL hit / "closed", the time stop, the kill switch and Exit now
  close the runner like any open quantity; targets past T3 stay paper-only.


### 📡 Tips · the Kite WebSocket quote stream (`tips.quote_stream`, ON by default)

`backend/tips/stream.py`; Settings › tips `quote_stream` (default **true**) and `stream_max` (default 200 instruments,
1 … 3000). Off: the Stream object is never created and the open hints are quoted by the 5 s poll only, exactly as before.
On: one Kite WebSocket for the app feeds the open hints' premiums (and their index, which covers an `armed_watch` cross)
into the poll's own plan step (`track.step_hint`) within about ¼ s.

- **When it runs.** A supervisor thread (`tips-stream`, every 5 s or when a Kite login / logout / Settings save pokes it)
  opens `KiteTicker(reconnect=True, reconnect_max_delay=60)` while the setting is on, the Kite token is valid and the
  session of a tracked hint's exchange is open; it closes it at the 6 AM token expiry, a logout, the close or the setting
  off, and reopens it on a new token. When Kite gives up reconnecting the stream is "poll" and retries after 5 s,
  doubling to 5 min. `KiteTicker.stop()` is never called (it would stop Twisted's reactor for the whole process).
- **What it subscribes.** The poll's own selectors (hints with a plan whose record or paper position still runs, hints
  on Kite and 10 min after their close) and each hint's index, mapped to tokens via `tips_instruments` / `instruments`
  (else the last REST quote's token). `full` mode for the Kite tick-store hints (bid / ask), `ltp` for the rest. Over
  `stream_max` a hint simply stays on the poll (Kite hints are subscribed first).
- **What a tick does.** The reactor thread only keeps the latest price per token; a worker (`tips-stream-eval`) evaluates
  each touched hint at most every 250 ms, reloading it under `track._STEP_LOCK` in one transaction per drain, writing
  at most one `tips_quotes` / `tips_ticks` row per hint per second. It never takes the Kite order lock; nothing in the
  order path waits on it (the Syncer's target watch and `armed_watch` just read fresher quotes).
- **The fallback.** The poll skips a hint the stream evaluated in the last 5 s and quotes it again within one pass when
  its ticks stop, so a dropped socket costs at most one poll cycle.
- **Where it shows.** The Tips bar chip ("quotes: stream · N instruments · last tick 0.3 s ago" / "quotes: poll every 5 s
  · why"), each open card ("quotes: stream · 0.3 s"), System › Health `tips_stream`; `GET /api/tips` `quote_stream`.
- **Limits.** Kite allows 3 WebSockets per API key (3000 instruments each). This uses one per app; a second app process
  (another uvicorn worker, a second copy) sees the lease (`tips.stream.lease`) and stays on the poll.
- **Rollout.** Deploy with it off (identical behaviour), switch it on for one market day and compare `tips_quotes` gaps,
  how often the poll takes over, `fresh_ltp` REST calls and fill / stop times; switch it off if anything looks wrong.
  Tests: `tests/test_tips_stream.py`.


### 📏 Tips sizing · post / fixed / risk, the per-trade risk guard, the book part size, the channel's adds (opt-in)

`backend/tips/sizing.py`; Settings › tips. The defaults reproduce the earlier behaviour exactly: `kite_size_mode` post,
`lots` 1 as the fallback, `kite_max_lots` 2, `kite_book_part` half, `kite_follow_adds` off.

| `kite_size_mode` | lots | the card's size cell (line 3) |
|---|---|---|
| `post` (default) | the post's size ("2 lots", "qty 60"; a follow-up "2-2 lots" before the fill), else `lots` | `post wins · fallback 1` |
| `fixed` | always `lots`; the post's size is shown and ignored | `fixed 1 lot · cap 2` |
| `risk` | floor(`kite_risk_per_trade` ÷ ((entry − stop) × lot size)), 1 at least, capped by `kite_max_lots` | `by risk · cap 2` |

- **The entry price** the risk is measured from: the plan's entry level (a zone's top for a buy, its bottom for a sell;
  the level for above / below / at), the last price for a market entry. A sell hint mirrors it (stop − entry).
- **The guard** (`kite_risk_per_trade`, ₹6,000 by default) holds in every mode: an entry whose (entry − stop) × qty is
  over it is never armed or placed. Auto logs "not armed · size held: 2 lots × 55 points × 65 = ₹7,150 at the stop, above
  kite_risk_per_trade ₹6,000 · lower the lots in Settings or take 1 lot by hand" (one Telegram line); click turns the
  Place buttons off with that reason and shows a red box with **Take 1 lot…** (the largest size under the guard, through
  its confirm). The card's size cell: "2 lots · 130 qty" (red when held), the reasoning ("risk ₹6,000 ÷ (230 − 175) ×
  65 = 1.67 → 1 lot · premium ₹14,950 · at the stop −₹3,575"), the rule.
- **The settings check** (`check_tips`, both the generic Settings save and the Tips save; with Kite on): `lots` × the lot
  size × the median stop distance of the last 30 days' calls per index (else NIFTY 50 pts / 65, BANKNIFTY 40 / 30,
  SENSEX 60 / 20) over `kite_risk_per_trade` or `kite_loss_cap` refuses the save, with the arithmetic in a red box.
- **`kite_book_part`**: half = floor(lots ÷ 2) lots at "book part" and at T1 (the earlier rule) · one = one lot. With 1
  lot the whole lot is booked (the channel's rule, unchanged). The P&L strip then shows "booked so far +₹1,800 · 1 lot at
  500" and "rest 2 lots · 60 qty · stop 440".
- **The paper book** sizes with the same mode; the Place / Send confirms repeat the lots, qty, premium and the loss at
  the stop; the Telegram arm and fill lines say the lots and the qty.
- **Lots ×N** (`kite_lot_multiplier`, 1–5, default 1; the "lots ×N" dropdown beside the kill switch, through a confirm):
  every size the app decides — the post's lots, the fallback, fixed, the channel's "2-2 lots" and its add — is
  multiplied; in risk mode the rupee limit scales instead, and lots you type are literal. `kite_max_lots` and `kite_risk_per_trade`
  are set for 1× and scale with it (cap 6 ×2 = 12 lots, risk ₹20,000 ×2 = ₹40,000; the strip shows both); the daily loss
  cap does not. The size cell says "the post says 2 lots × 2 (lots ×2)", the arm line "BUY 4 lots (2 × 2)".
- **Provisional stop** (`kite_default_stop`, 0 = off or 10–60 %, default 25; the "no-SL stop" dropdown): a call with no
  SL and a premium entry level gets a stop that far under the level (over it for a sell, on the 0.05 tick), marked
  provisional (amber tile, header chip) so the plan is complete and auto can arm it. An index level or a market entry
  still waits ("stop missing"). The channel's SL replaces it the moment it comes, with no click: before the fill the
  plan and the armed entry's stop, after the fill the Kite SL order is modified once; a trade already closed at the
  provisional stop only logs it. The call's grade still counts "no stop in the post". An "sl N" in any later post
  revises the stop, even one the channel set itself, alongside whatever else the post says ("near 540 active.. you can
  add sl 480": the add's activation and "channel SL 500 → 480", one Telegram line).
- **Set stop…** (the stop tile; `POST /api/tips/hints/{id}/stop {value, rev?}`; Telegram `stop N 510`): your stop, through
  one confirm. Before the fill it rewrites the plan and the SL placed on the fill; after the fill it modifies the SL
  order on Kite (modify_stop's guards, the right side of the price, skipped when already there). The channel's SL, when
  it comes later, replaces it ("your 510 → 530 (the channel's)"). Both paths take the one Kite lock; the later change
  wins and the log shows the order; a stale set (the stop changed since the page loaded) is refused with the new value.
- **✎ Editable card fields** (`backend/tips/edit.py`; `GET /api/tips/hints/{id}/edit` → `{rev, locked, resting,
  expiries, channel_level}`, `PUT /api/tips/hints/{id}/edit {field, value, rev, confirm?}` → `{ok, hint, rev}` or 409
  `{why}`): a pencil per value on the card's tiles while the hint is open. Before the fill: the entry (above / below /
  at / zone / market + level), the stop, the targets (1–6, sorted in the trade's direction), the size (1–20 lots), the
  expiry (a listed one) and the strike + CE / PE. After the fill the entry, the contract, the expiry and the size are
  locked ("🔒 filled · cannot change"); the stop (Set stop's path: the SL order on Kite) and the targets stay editable.
  Every edit is logged src "owner" ("owner: entry 690 → 672"), the value carries an "owner" chip with the post's value
  struck through, and the plan is rebuilt (the record run restarted while it waits). With an entry armed, an edit of the
  entry / contract / expiry / size needs the page's confirm: the resting order is cancelled and auto re-arms it by its
  rules (click mode: place it again). The channel's SL still replaces an owner stop; a later bare-level correction of an
  owner entry is kept aside ("the channel corrected to 680 · your entry 672 kept · tap to apply" — the card's apply) once
  the reader calls `edit.correct_level_guarded`. A stale `rev` (the card changed since the pencil opened) is refused.
- **The channel's adds** ("ADD MORE NEAR 125", "Add 2 lots near 660 if comes after activation", "we will add 2 more
  near 125") are decoded (`h["adds"]` on a call, `{action: add, lots, level}` in a follow-up) and ALWAYS logged on the
  card ("channel adds 2 lots near 660 · the app never adds unless kite_follow_adds is on") with one Telegram line. With
  `kite_follow_adds` on: after the FIRST entry fills and while the stop is still the plan's (no trail, no move to cost,
  nothing booked), ONE LIMIT add at the level for the post's lots (or `lots`), refused when the total lots pass
  `kite_max_lots` or (blended average − stop) × total qty passes `kite_risk_per_trade` (the card says why). On its fill
  the resting stop's quantity goes UP to the total (same trigger / limit), the entry price becomes the quantity-weighted
  average ("avg 687.5 · 4 lots"), and the targets / book part work on the total. The add is cancelled with the window
  end, the time stop, any exit, a target exit and a stop hit; never armed after a stop hit, on a day the channel closed,
  with the kill switch on, or twice; a gap that fills the stop and the add in one read sells the add at market at once.
  Click mode: **Place add…** with a confirm. **Warning: averaging doubles a bad day** — it stays off unless you turn it on.
- **23 Nov decoder fixes**: "NOV SERIES" / "monthly" / "monthly expiry" / "<MON> series" = the LAST listed expiry of that
  month for the symbol (the card: "Tue 25 Nov · monthly"); a follow-up "buy 2 lots here" / "2 lots here" = active with
  the size, "2-2 lots" = the size (re-plans an armed entry in post mode; after the fill: logged only); "book 156 full",
  "book full at 156", "Der can book 156 full" = exit (full); "book part at 500" stays a part.
- **1–2 Dec replay fixes**: an exit / result post ("sl hit", "this trade is closed", "exit near cmp 70", "book all qty
  near 579", "we exited") on a call we never filled closes it ("closed by the channel · not taken · nothing arms"; an
  armed Kite entry is cancelled; a later "cmp N" / "active" on it is "noted (closed)"). "Take whichever activates first"
  pairs the two newest open calls (within 10 min): the first to fill (paper or Kite) closes the other ("the other call
  activated first"); "Ce got activated, so PE trade is cancelled" / "pe cancelled" avoids the newest open call of that
  type. An add posted before the fill is kept on the call (`h["adds"]`, armed at its level on the fill with
  `kite_follow_adds`); "550 active" / "550 add" at a kept add's level (± 2 %) after the fill is that add's activation. An
  SL on the wrong side of the entry (a buy: at or above the level, a zone's top; after the fill: at or above the fill
  while the price is not past it) is a typo: not applied, "SL 540 looks wrong (above the entry 525) · provisional stop
  kept · waiting for the correction". A stop Kite refuses on the fill is replaced at once by the provisional one
  (`kite_default_stop` %, 25 when off) under the fill, which the channel's SL then replaces. Tests: `tests/test_tips_seven.py`.
- **3 Dec replay fixes**: a bare range add post ("ADD MORE NEAR 620-625 , AFTER ACTIVATION\n3 LOTS"; also "620–625",
  "620/625", "620 to 625", the lots on the next line) links by code, within 10 min, to the newest open call with no add
  yet and is kept on it at the range's top for a buy (its bottom for a sell): "channel adds 3 lots near 620–625 (after
  activation)". Targets posted out of order ("TGT 695/640/690" on a buy) are sorted in the trade's direction, the posted
  order kept in `h["targets_posted"]` and noted ("targets re-ordered (posted 695/640/690)"). Tests:
  `tests/test_tips_rangeadd.py`.
- **Six execution rules (1–3 Dec review)**: the chase cap is a setting, `kite_chase_pct` (default 3 %, 0.5 … 20; was a
  fixed 10 %): a premium level already passed by more is refused ("already 3.7 % past the level 575 (now 596) · not
  chased"), and the channel's "active" at market obeys the same cap (`CHASE_MAX` stays the fallback without a config).
  A numeric trailing stop ("tsl at 569", "All keep tsl at 569", "trail sl to 569", "tsl now 569") is a stop through
  the usual path (the Kite SL modified when filled, the plan's stop when not) and never loosens it ("tsl 569 under the
  stop 580 · kept"); "tsl at cost" is unchanged. "buy now" / "buy kiya .. if not, buy now" / "enter now" / "take it now"
  / "go long now" is an explicit activation (a question alone is not). `kite_follow_style` (default `part_trail`) picks
  the branch of a "DEFENSIVE TRADERS: … AGGRESSIVE TRADERS: …" / "book part … rest trail" post: `defensive` (as read
  before), `aggressive` (book part, the rest trails at NPNL / cost), `part_trail` (book part by `kite_book_part`, the rest
  trails at cost); a plain "book full" / "exit" always exits, and the card log says "followed the <style> branch". When
  auto cuts the channel's lots to the cap, the card log, the hint push and the armed line say "channel 6 lots · taken 2
  (cap kite_max_lots 2)". After the sort, a target on the wrong side of the entry is dropped alone ("T1 640 under the
  entry 652 · dropped"); none left = no targets (a manual take is still allowed). Tests: `tests/test_tips_rules.py`.
- **7 Dec fixes**: a call names a strike + CE/PE or an explicit index-sized level ("BUY SENSEX ABOVE 84000"); a rules post (Buffer Rule, guidelines, disclaimer, "Note-", "how we trade") with no strike is chatter, never a hint or a follow-up · "abb" / "abv" / "ab" before a number read as above · "ABOVE 700 / 2 LOTS" corrects the level (owner edits kept) and the size · "ADD MORE NEAR 675/650\n2-2 LOTS" makes two adds, one per level, armed in turn (the next after the one before fills, inside `kite_max_lots` and the risk per trade). Tests: `tests/test_tips_dec7.py`.

**Tests**: `tests/test_tips_sizing.py` (the modes, the guard and Take 1 lot, the settings check, half vs one with 2/3/4
lots, the paper book, the size cell, the Telegram lines, the adds off / on / refused / filled / one only / cancelled /
after a stop / a gap, the three decoder fixes with the 23 Nov texts).

### 🤖 AI on Tips · evening review, call grade, pre-flight read, weekly channel profile

`backend/tips/ai4.py`, table `tips_ai`. The rules: **every number comes from code**; the local model (the queue in
`backend/ai/queue.py`) writes sentences only and every sentence it wrote carries the **[AI]** tag (on the card, Home and
Telegram); nothing leaves the server; model output is never deleted (the archive job MOVES `tips_ai` rows older than
180 days to `data/archive.db`, like `tips_ticks`); and **nothing here places, modifies, cancels, holds or blocks an order**
(auto ignores the grade; the pre-flight read never delays the arm).

| Switch (Settings › tips) | Default | What |
|---|---|---|
| `ai_review` | on | **Evening review** of each closed Kite hint of the day |
| `ai_grade` | on | **Call grade** A–D by code + one [AI] "read" line |
| `ai_preflight` | **off** | **Pre-flight read** of the post vs the decoded plan as a hint is armed |
| `ai_weekly` | on | **Weekly channel profile**, Sunday 7:05 PM |

Each switch off = nothing queued, no block on the card, no Telegram line. Every read goes through the AI queue (kind
`tips_ai_<kind>`, json_mode off; the AI guard and the quiet hours apply as for the order read): the reply is split into
lines, each must start with its label and pass the figure check against the input (typed tokens: a % stays a %, a ₹ a
₹); a failing line is dropped; zero good lines → "[AI] no usable read" (the raw reply stays in `lines_json`). The
night model writes the review and the weekly profile, the day model the grade's read and the pre-flight read. Cost:
one review per closed hint a day, one grade per hint (re-graded once when the plan changes before the entry), one
pre-flight read per arm, one weekly profile per channel a week (plus "Write now", one per hour).

- **Evening review** (kind `review`): queued by the 3:35 PM Kite day check for every hint that had a Kite position today
  and is closed (a dry run is labelled DRY; paper-only hints are skipped), and by the 6:35 PM evening run
  (`tips_ai_evening`) for a hint closed after that. The input (code): the trade facts, the ticks (best / worst with
  times, the nearest the stop came, the low / high after each follow-up), every order row, every follow-up with the
  action taken and the AI second opinion, the channel's own result, the plan. 5 lines: entry / management / exit /
  channel / one thing (≤ 30 words). The card's "Evening review" block sits under the P&L strip with a dim "numbers"
  line (from code). Telegram (kind tips, once a day, after the last review of the day; hidden when nothing was taken):
  `💡 Tips · evening review · Fri 20 Nov`, per hint `#11 NIFTY 25600 CE · +₹1,141 · your exit` + `[AI] <one thing>`,
  `day: 2 taken · +₹1,133 · all calls 1 lot +₹1,805`, `grades today: #11 B · #12 C · #13 skipped (D)`.
- **Call grade** (kind `grade`): at ingest of a new call (after the plan, before any arming). The **grade is code**
  (`ai4.GRADE`, one dict): the channel's record for calls like this (same symbol + side + hour band 9:15–10:30 /
  10:30–12 / 12–2 PM / after 2 PM over 60 days, falling back to the symbol, then all, and it says which; fewer than 3
  calls → "–" "too few calls like this"), the shape (reward / risk = (target − entry) / (entry − stop)) and the wording
  (Btst / carry, "if comes", stop missing). A = win ≥ 60 % and R/R ≥ 1.5; B = win ≥ 50 % or R/R ≥ 1.2; C = otherwise
  with ≥ 3 calls; D = the record negative (avg R < 0) or the stop missing. The model writes ONE "read:" line. Card:
  the header chip "grade B" (green A/B, amber C, red D, grey –) and a block with record (code), shape (code), read
  ([AI]), subtitle "never changes the plan". Home Tips rows and today's calls carry the chip.
- **Pre-flight read** (kind `preflight`, `ai_preflight` off by default): in `kite_orders.place_entry` (any mode but
  off, click or auto) once every guard passed and BEFORE the order, the raw post, the decoded plan (symbol, strike,
  type, expiry, entry, stop, targets, lots / qty, time stop) and the contract are queued; the arm goes on at once (told,
  never blocked). 2 lines: "plan vs post: … agrees | differs: <why>" and "flag: … | none". "differs" → one Telegram
  line `[AI] #14 pre-flight: plan differs from the post · <why> · armed anyway · check` and an amber Home item; a flag →
  an amber line on the card only.
- **Weekly channel profile** (kind `weekly`): Sunday 7:05 PM (`tips_ai_weekly`) per channel with ≥ 1 call in the Mon–Fri
  just ended, and the Track tab's **Write now** (one per hour, else 429). Code numbers (stored in `input_json`): this
  week (calls, T1 first, stop first, no fill, avg R, you took, yours ₹, all calls 1 lot ₹, the 4-week line), by index
  and by hour band (calls, won; the bars' CSS widths from the numbers), how calls end (target, booked early, stop, time
  stop, median minutes to T1 / to the stop), your hand exits vs what the watch would have given, follow-ups (count, AI
  second opinions and how many agreed). 4 [AI] lines: works / fails / your exits / follow-ups (≤ 35 words). Panel on
  Research › Tips › **Track** (`#/research/tips/track`) with a week picker (the last 8 weeks). Telegram:
  `📊 Tips · channel profile · week 47`, the headline numbers, the 4 [AI] lines, `you: n of m · ₹x · all: ₹y`,
  `full profile: Research › Tips › Track`.
- **API**: `GET /api/tips` hints carry `ai4 {grade, review, preflight}`; `GET /api/tips/ai/weekly?week=&channel=` (the
  picker + one panel per channel); `POST /api/tips/ai/weekly/write {week?}` (429 within the hour, 409 when off).
  Tests: `tests/test_tips_ai4.py` (fake model).

## 📈 Market read · code chart facts + the Kronos candle model + the local model's words

On Research › Tips (Calls) a **Market now** panel sits at the top (NIFTY / BANKNIFTY / SENSEX picker) and every NIFTY /
BANKNIFTY / SENSEX hint card gets a **Market read** block (and, for a zone / level entry not filled yet, an **Entry
timing** block). Settings › market and Settings › ai show the candle model's **scorecard**. Code: `backend/market/`.
System › AI shows the candle model's state and scorecard (under Local AI: the worker, the last read, today's reads, the mode and the gate, a "Read now" for NIFTY; `GET /api/market/status`, `POST /api/market/read`).

**What is code** (`backend/market/chart.py`, pure functions over 1-minute candles; these tiles ALWAYS show):
trend (above / below VWAP — an index has no volume, so equal weights —, the 20 vs 50 average on 5-minute closes built
from the 1-minute ones, higher highs / lower lows over 12 five-minute bars, the opening range 9:15–9:30 AM and the time
it broke), levels (previous session high / low / close, today's high / low, swing support / resistance from the last
2 sessions' 5-minute pivots, round numbers), patterns on 5 minutes (engulfing, pin bar, inside bar, 3 soldiers / crows,
doji at a level, flag = 3+ small inside bars after a breakout bar) each with the time it formed, ATR(14) on 5 minutes
and the expected range = ATR × sqrt(horizon / 5). VIX from the index quote. The verdict ("supports the call" /
"against the call" / "mixed") is decided by code: the trend with the call and — only when the model is shown — its
p_up ≥ 55 % / ≤ 45 %.

**Data.** Index 1-minute candles from Kite historical (minute): the day in progress + the last 2 sessions at the first
fetch, then the day in progress every `market.interval_s` (one call per index), stored in `candles_intraday` (one
compressed row per index per day; a fetch merges, rows are never deleted). Logged out of Kite: nothing is fetched and
the panel says "candles need the Kite login". An option's premium candles are built from `tips_ticks` (the 5 s poll).

**What is the model.** Kronos-mini (4.1 M parameters, MIT, github.com/shiyu-coder/Kronos; its `model/` package is
vendored under `backend/market/kronos/` with the licence) runs in its **own process**,
`python -m backend.market.kronos_worker --port 8765`, listening on 127.0.0.1 only, started by the app, at nice 10 with
2 torch threads. `POST /read` takes the last 120 one-minute candles and returns `p_up`, `exp_range`, the q10 / q50 /
q90 path per step, `touch` (for each level, the share of sampled paths where it is the first level crossed) and
`version` "kronos-mini-v1". Index reads: every `interval_s` 9:15 AM–3:30 PM on trading days, horizons 15 and 30 (one
call; the 15 is the same paths cut earlier). Hint reads: at ingest (after the plan and after any arm), on the entry fill
and every interval while armed / open on Kite — the premium's candles when ≥ 60 bars, else the index; horizons 10 and
15; the stop and T1 as touch levels ("stop touched first" / "T1 first"). Every read is a `market_reads` row with its
version (never deleted; the archive moves rows older than 180 days). **6:40 PM** (`market_score`): each read whose
horizon passed is scored from the stored candles / ticks (close side, range, level touched first); the scorecard per
index / option premium × horizon: reads, direction %, first-level calls %, average confidence, since.

**The shadow gate.** `market.kronos_show` = `shadow` (default): the reads are stored and scored, and the cards / panel
show only the chip "candle model · shadow · hit rate x % over n reads"; the model's numbers are not even in the text
model's input. `cards`: the model tile, the paths fan, the stop-first / T1-first odds and the pullback % show only while
NIFTY **and** BANKNIFTY 30-minute direction are each ≥ 55 % over ≥ 100 scored reads (otherwise the reason shows). The
grade (A–D) takes "with / against the market" as one more code input: one step up / down at most, only in `cards`; in
shadow it is stored and the grade is unchanged. The evening review gets the market at the entry; the weekly profile's
numbers line gets the model's hit rate on that channel's calls.

**The words.** The local text model (AI queue kind `market`, prompt `market-v1`, `json_mode` False, the figure check)
writes sentences only, each with the **[AI]** tag: the card's 4 lines trend / levels / stop / verdict (≤ 30 words; at
ingest and once more on the fill; the verdict's ending is replaced by the code verdict), the entry-timing line, the
panel's read / for calls (the numbers line is code), the scorecard's read. Stored in `tips_ai` kind `market`.

**The speed guarantee.** The arm / order path never calls the worker or waits on a read: ingest and the fill only put
the hint on the market read's own queue after the order row exists; reads run on background threads with a 6 s
timeout; a worker that is down or slow → no `market_reads` row, the card / panel say "no model read", nothing else
changes; the index loop skips a tick while the previous pass still runs. Nothing here places, modifies, cancels, holds
or blocks an order, and nothing leaves the server (`tests/test_market_read.py` proves it with a 5 s stub worker).

**Real positions** (`backend/market/real_reads.py`). The held names are the Real book's own records in the app DB
(never the broker's holdings or positions); a closed position is not read. **Nightly**, after the evening update
(and once at app start for a name whose latest daily candle has no read yet), each open name is read on its last 120
**daily** candles: horizons 1, 3 and 5 sessions, `market.samples` paths, the book's stop (and target, where the book
has one) as touch levels → p_up per horizon, the expected range, stop-first / target-first over 3 sessions. At **9:20 AM**
(only while Kite is logged in) the held names' 1-minute candles are fetched (one call each, `candles_intraday`) and
read up to 9:20 AM toward 3:30 PM (on 5-minute bars built from them), with the gap facts by code (gap % vs the previous
close, filled or held by 9:20 AM). Rows are `market_reads` with `book` = "real" (interval "1d" / "1m", hint_id NULL).
The 6:40 PM job scores the 9:20 rows from the day's 1-minute candles and the nightly step scores the daily rows whose
sessions are stored; the scorecard gets **Real · daily · 1 d / 3 d / 5 d** and **Real · 9:20 AM**. Portfolio › Real's
open positions table shows **stop first · 3 d** and **up · 3 d** only when Real · daily 3 d direction is ≥ 55 % over
≥ 100 scored reads, or `market.kronos_show = cards` (else the amber "shadow" chip), sorted by stop-first while they
show; the **code read · daily** column (trend vs the 20-day average, higher lows / lower highs over 10 sessions, the
10-day range, the gap, volume vs its 20-day average and one verdict from the thresholds in `chart.DAILY`) always shows
(not on phones). Home "Needs a look" names a held stock whose stop-first is ≥ 50 % (cards only; informational: the stop
check decides as always). Telegram: the 9:00 AM brief gets "candle model (shadow|cards): k of n lean down over 3 d ·
worst stop-first · best up" and the 3:40 PM summary "candle model: 9:20 AM read was right on a of b · scorecard x % (n)"
— numbers only, no model sentence. The 9:16 AM orders and the stop check never import or wait on any of this; nothing
here changes a stop or sends an order. `GET /api/real/kronos`.

**Settings › market:** `kronos` (on), `kronos_show` (shadow | cards), `interval_s` (60, at least 30), `horizon_min`
(30: the headline horizon; 15 and 30 are both computed), `samples` (10 paths), `port` (8765).

**Install / ARM note.** The worker needs torch (CPU), einops, safetensors and huggingface_hub; the app runs without them
(the cards then say "no model read"). The Dockerfile installs torch from the CPU index
(`pip install torch --index-url https://download.pytorch.org/whl/cpu`, which publishes linux/aarch64 CPU wheels for
torch 2.x) and pre-downloads the Kronos-mini weights (~31 MB with the tokenizer) to `/app/models/kronos`, so the
container starts offline; at first run they are vendored to `data/ai/kronos/` (git-ignored, kept forever). Measured
here (x86, 2 threads, 10 paths): load 1.4–1.6 s, an index read (30 min, 10 paths, 120 candles) 1.7–2.1 s, a hint read (15 min) 0.5–0.9 s; the server is ARM (aarch64), expect 2–3× slower.
Kronos-small was too slow for live reads.

## ₿ BTC pivot patterns · alerts only

**Strategies › ₿ BTC patterns** watches Bitcoin (BTCUSD, Delta Exchange India's public candles, no key) for 16 candle
patterns that form on the day's pivot levels, and sends a Telegram line with a chart snapshot. **It never trades:**
nothing in `backend/crypto/` places, sizes or books an order (no broker, no paper book; `tests/test_crypto_api.py`
asserts it; the 1-minute scalper below simulates its fills in its own tables, PAPER only). Since the scalper became the
page's default sub-tab ("1-min scalper"; this strategy is the "levels & sweeps" sub-tab, unchanged), its Telegram lines
(the alerts, the digest, the heads-up) go out only with **`crypto.sweep_alerts`** on (default **off**): detections are
still stored, graded and charted, with why `Telegram off (crypto.sweep_alerts)`. Every number in a line and on the chart comes from code; the `[AI]` line comes only from the existing AI
queue and never gates or delays an alert.

**What it watches.** The feed (`backend/crypto/feed.py`) backfills `crypto.history_days` (400) of the chosen timeframe
  After the backfill, and on the tab's "Scan history", the patterns of the last `crypto.scan_days` (14) are marked on the chart and listed as "history scan": nothing is sent for them; patterns the filters rejected are stored too, as "history scan · <why>". Live alerts come only from candles that close after the feed started.
  On the chart every formed pattern has a marker: sent and confirm-wait in full colour, quiet and mark-only faded, filtered ones grey; clicking a detection older than the chosen range loads the candles around it and jumps there. The chart takes the whole row and grows with the window (never under 520 px); "⚙ Inputs" in the page header opens the inputs beside it (Esc or ✕ closes; remembered in the browser). "⛶ Full screen" on the chart panel fills the window (the browser's own fullscreen where allowed) with the timeframe and range pickers in the header; Esc or "✕ Exit full screen" returns.
(`crypto.tf`: 1m · 5m (default) · 15m · 1h) at the first start, paged at ≤ 2 requests a second, then wakes on each
candle's close + 3 s (24×7, its own thread, off until `crypto.enabled`). Candles live in `crypto_candles`, detections in
`crypto_signals`; neither is ever deleted (the weekly archive MOVES rows older than `crypto.archive_days` = 365 to
`data/archive.db`, the snapshot PNGs to `data/crypto/snaps/archive/`). The daily candles for the pivots refresh once a
day at 5:30 AM IST (Delta's day starts 00:00 UTC; `crypto.day_boundary` utc (default, as TradingView) or ist). A Home
"Needs a look" item appears when the feed is more than 3 candles behind.

**v2 · levels that matter, sweep · reclaim, sessions, Delta OI / funding** (all on by default, as the mock).
*Levels* (`backend/crypto/levels.py`, from our own stored candles, each from the candles before the signal candle):
PDH / PDL / PDC (the previous day, `crypto.day_boundary`), the session highs / lows (the running one and the last
finished Asia / London / New York), the day's VWAP ±1σ, the 24 h volume profile (20-point bins: POC, VAH / VAL = 70 %
value area) and the pivots; each family switches (`levels_pd` · `levels_sessions` · `levels_vwap` · `levels_profile` ·
`levels_pivots`). *Sessions* (IST): Asia 5:30 AM–1:30 PM · London 1:30–6:30 PM · New York 6:30 PM–3:30 AM (the 3:30–5:30
AM gap counts as New York). *Trigger* (`backend/crypto/trigger.py`, `crypto.trigger` sweep | touch): a long sweep ·
reclaim = the candle before closed above the level, the low goes through it (0.02 % tolerance), the close is back
above; it counts when the price was ≥ `approach_atr` (1.0) × ATR(14) away within `approach_candles` (12), ATR ≥
`atr_floor` (40), it is one of the first `touches_per_session` (2) of that level and direction in the session, and the
session weight (`session_asia` marks · `session_london` / `session_ny` alerts) is "alerts". Not counted → state "mark",
`counted` 0, why ("drift · Asia", "no approach", "ATR 32 < 40", "touch 3 of the session (first 2)"); every row is still
scored. Levels within 0.05 % merge ("PDL 59,760 + S1 59,755"); the 16 patterns are a `shape` tag. In sweep mode the old
rule's patterns are stored as not-counted marks (trigger "touch") unless a sweep took that candle. "touch" keeps the old
rule (then only the session weight decides `counted`). The EMA / volume / trend filters do not drop a sweep (EMA and
volume stay grade context; the weekday filter still applies). *Stop* (`stop_mode`): wick = the sweep wick ∓
`stop_wick_pad` (10), at most `stop_cap_atr` (1) × ATR from the entry (the signal candle's close); fixed = `stop_pad` /
`max_stop`. *Derivatives* (`backend/crypto/derivs.py`, `crypto.derivs`): one GET of Delta's
`/v2/tickers/BTCUSD` per closed candle right after the candle poll (3 s timeout; a failure is logged and skipped,
nothing retries), stored in `crypto_ticks` (never deleted): OI change 30 min / 24 h, funding (8 h, stretched at
|0.03 %|), oi_state flushed (≤ −0.3 % in 30 min) / building (≥ +0.3 %) / flat. *Grade*: a sweep's record is the counted
sweeps of the same level family, direction and session; OI flushed +1 step, building −1, funding stretched against the
trade +1. An alert sends only when counted, the session alerts and the grade ≥ `min_alert_grade`; the Telegram card:
head · approach / wick / close / shape / volume · entry / stop / 1R / the 3 next levels · derivatives · record · [AI] ·
candle model (shadow). Old rows were backfilled once: trigger "touch", counted 1, the session from t. API: `GET
/api/crypto` adds `levels_now`, `sessions`, `derivs_now`, scores `by_level_kind` / `by_session` / `counted`; rows add
trigger, shape, levels, levels_text, session, approach {atr, n, text, from_t, from_px}, derivs, counted; `GET
/api/crypto/candles` adds `levels` (with `span` {start, end}, unix: `levels_time`), `vwap` [{t, vwap, up, dn}] and
`sessions` [{name, label, start, end}].

**Pivots** (`backend/crypto/pivots.py`): TradingView's `ta.pivot_point_levels` from the previous closed period:
Traditional (default), Fibonacci, Woodie, Classic, Camarilla, DM. Pivot timeframe Auto (daily for ≤ 15 min, weekly
above), Daily, Weekly or Monthly. Bullish patterns count only at S1–S3, bearish at R1–R3 (P optional, off).

**The 16 patterns** (`backend/crypto/patterns.py`; every threshold is an input). A level *touches* when it lies inside the
pattern's low–high or within `touch_points` (20). Each pattern is off | mark | alert (alert by default: hammer, shooting
star, both engulfings, morning and evening star; the rest mark only).

| Bullish (S1–S3) | Rule | Bearish (R1–R3) | Rule |
|---|---|---|---|
| Hammer | lower wick ≥ 2× body and ≥ 50 % of range · upper wick ≤ 30 % · body in the top 60 % | Shooting star | upper wick ≥ 2× body and ≥ 50 % · lower wick ≤ 30 % · body in the bottom 40 % |
| Bullish engulfing | green body covers the whole prior red body · close above the prior open | Bearish engulfing | red body covers the whole prior green body |
| Piercing line | opens below the prior low · closes above the prior body's midpoint | Dark cloud cover | opens above the prior high · closes below the prior body's midpoint |
| Morning star | red · small body (≤ 30 % of the first) at or under it · green closing into the first body · level at the middle candle | Evening star | green · small body higher · red closing into the first body |
| Bullish harami | small green body inside the prior red body · prior low on S · confirmation: a close above the harami high | Bearish harami | small red body inside the prior green body · confirmation: a close below the harami low |
| Dragonfly doji | body ≤ 10 % of range · lower wick ≥ 70 % | Gravestone doji | body ≤ 10 % · upper wick ≥ 70 % |
| Tweezer bottom | equal lows within 0.1 % · the second green | Tweezer top | equal highs · the second red |
| Inverted hammer | upper wick ≥ 2× body after a decline · body at the bottom · needs a green next candle | Hanging man | hammer shape after a rise · needs a red next candle |

The weak ones (both haramis, the dojis, the inverted hammer, the hanging man) wait for the next candle to close in the
direction (a switch each). Filters (each switchable, the Pine script's defaults): close above / below the 20 EMA (on),
volume ≥ 1.0× its 50-candle average (off), a prior 3-candle trend (off), weekdays (all). A failing filter stores the row
"dropped: why". Suggested stop / 1R (information only): bullish stop = pattern low − 10 points, at most 50 points from
the entry level (the pattern high); 1R = entry + (entry − stop); bearish mirrored. One alert per level and direction
per 6 candles (30 min on 5m).

**Alert hours.** Alerts go out 8:00 AM – 11:00 PM IST (`crypto.alert_from` / `alert_until`, weekday switches); outside
them, or while paused (`btc quiet 2h` on Telegram or **Quiet 2 h…** on the page; `btc quiet off` / **Resume**), a
detection is stored "quiet", drawn muted on the chart and listed in one digest at `alert_from`. The line, within
seconds of the close: `₿ hammer on S1 60,010 · 5 min · 2:10 AM · long bias · stop under 59,980 · 1R 60,320 · EMA 20
above ✓ · volume 1.3×` with the chart PNG (`crypto.snapshot`), the `[AI]` line appended when ready within 3 s, else sent
as a second message. An optional heads-up (`crypto.forming`, off) at 80 % of the candle says "forming · not confirmed";
the close confirms or cancels it.

**The page.** Top bar (state · pivots · alert hours, timeframe and range segments, Quiet / Resume, Refresh), the chart
(lightweight-charts: candles, pivot lines with labels, EMA, markers, the selected detection's entry / stop / 1R), cards
(feed, today's detections, today's pivots, AI), the market read, the detections table (newest first, every row stays;
click a row to jump the chart, **Snapshot** opens the PNG) and the inputs panel (saved to the config section `crypto`,
the same keys as Settings › ₿ BTC patterns). API: `GET /api/crypto`, `GET /api/crypto/candles?tf=&from=&to=`,
`GET /api/crypto/signals`, `GET /api/crypto/snap/{id}.png`, `POST /api/crypto/quiet`, `POST /api/crypto/refresh`; stream
topic `crypto`.

**Outcomes** (`backend/crypto/outcomes.py`). Every signal (any state, any kind) is scored once, `crypto.score_after_min`
(60; 30 | 60 | 120) minutes after its candle closed, from the stored 5-minute candles after it: the stop touched first →
lost −1 R, 1R first → won +1 R, both inside one candle → lost (conservative), neither → "neither" with the R at the last
close. Stored in `crypto_signals.outcome_json`, never rescored; at start the older rows are backfilled from the stored
candles. The table shows `✓ 1R hit · 20 min · +1.0 R`, `✗ stop · 10 min · −1.0 R`, `neither · +0.3 R at 60 min` or
`open · 7 min to score`. R and points only, no money.

**Grade** (`backend/crypto/grade.py`, code from the record, stored at insert). The last 30 days of scored rows of the
same pattern family (hammer / inverted hammer / dragonfly · engulfing / tweezer / piercing / dark cloud · stars · harami ·
forecast), level kind (R, S, P), direction and IST session (00–08, 08–16, 16–24), plus the live context (EMA side,
volume ≥ 1.2×, room to the next pivot ≥ 0.6 × ATR): A ≥ 60 % won, avg R > 0 and 3/3 · B ≥ 50 % and 2/3 · C ≥ 40 % or 1/3 ·
D else; under 10 like it → no letter ("too few like this"). The candle model moves it one step (touch 1R − touch stop
≥ ±0.15) only once its BTC scorecard passes (≥ 40 scored reads, direction ≥ 55 %), else the why says "shadow +1".
`crypto.min_alert_grade` (all | C | B | A): a pattern alert graded below it is stored "quiet" with why `grade C < min B`
(on the chart, not sent, not in the digest). An alert with a grade carries `grade C` in its head and the line
`record: … → grade C`.

**The candle model on BTC** (`backend/crypto/forecast.py`, shadow). After the alerts of a candle (never before, its own
thread) the model reads every new pattern signal (touch levels = its stop and 1R) into `fc_json` (odds, expected price
± range in 30 min, stop first, 1R first, the paths); its direction is scored by code against the close 30 minutes later
(the BTC scorecard, `scores.model_chip`). **Forecast alerts**: in the service thread after the pattern step, one read
with the pivots near the close; a row kind `forecast` ("forecast 66 % down") when the odds one way ≥ `crypto.forecast_p`
(62; 58 | 62 | 66), the expected move ≥ `crypto.forecast_move_atr` × ATR (0.6 | 1.0), the close within 0.6 × ATR of a
pivot, the EMA side agrees, inside the alert hours and no forecast on that level within the cooldown; entry = the close,
stop beyond the pivot or 1 × ATR (the nearer), 1R mirrored. Stored "quiet" (shadow) unless `crypto.forecast_alerts` is
`send` AND the forecast gate passes (≥ 40 scored forecast rows, ≥ 55 % won); then sent through the same alert path.
The worker down: skipped silently. Nothing in the alert path waits on the model (`tests/test_crypto_scores.py`, a 5 s
stub worker: the alert goes within 1 s).

**The cone** (`crypto.forecast_cone`, on). The snapshot draws the model's median (dashed) and the p25–p75 / p10–p90
bands forward from the signal candle, with the entry / stop / 1R lines across it, and the alert adds `📈 candle model
(shadow): 64 % down · 61,180 ± 160 in 30 min · stop first 28 % · 1R first 47 %` — when the read is already made (a
forecast row). Otherwise the plain snapshot goes and, when the read lands, the PNG is re-rendered once under the same
name, so the cone shows on the card. API: `GET /api/crypto/scores?days=1|7|30` (direction, by grade, the forecast rows
with their buckets and gate, by pattern and level, the model chip; also `scores` in `GET /api/crypto`); the candles route
carries each signal's forecast paths with their chart times.

**Forecast now** (chart header toggle, off by default, remembered; 30 | 60 min): the same per-candle read asks the worker for 30 and 60 minutes in one call and keeps it in memory; the chart draws it as a live cone from the last closed candle (no entry / stop / 1R) with the next pivot above / below, shadow, never an alert; a selected detection's cone takes over.
API: `GET /api/crypto/forecast_now?horizon=30|60` (cache only, the worker is never called from a request; `stale` after 2 candles, `worker: down`, `empty`); also `forecast_now` (30 min) in `GET /api/crypto`.

## ₿ BTC scalper v2 · two paper accounts · PAPER only

**Strategies › ₿ BTC › scalper** runs two PAPER accounts side by side on the same live feed (BTCUSD perpetual, Delta
Exchange India), each with its own timeframe, settings, book, daily limits and logs: account **A** (5m) and **B** (15m).
Both ship **off** (`crypto_scalp_accounts.enabled` 0): deploying changes nothing until the owner switches an account on.
No key is read and nothing reaches Delta's private API. Code: `backend/crypto/scalp2.py` (the Book state machine, the
service, Telegram), `scalp2_config.py` (every default, the per-timeframe table, validation, the config hash),
`scalp2_candles.py`, `scalp2_costs.py`, `scalp2_report.py` (report, compare, the pure replay), `scalp2_view.py`. v1's
1-minute scalper (below) is no longer started; its tables stay readable as "legacy 1m" and its functions are reused.

**Today's rules (kept, logged at startup).** SHORT: EMA9 < EMA21 · close < VWAP · 25 ≤ RSI7 ≤ 55 · trigger A EMA9
rejection (H ≥ EMA9 − 0.15·ATR14, C < EMA9, C < O; first) else B 5-bar breakdown (C < LO5). LONG mirrored (45–75, EMA9
bounce, 5-bar breakout). ATR14 / RSI7 Wilder, HI5 / LO5 = the 5 candles before the latest, SWING3 = the last 3.

**One timeframe drives everything** (1m 3m 5m 15m 30m 1h 2h 4h 1d): its candles are built from the stored 1m candles,
aligned to UTC; signals only on CLOSED candles (decided from a fetch made ≥ 2 s after the close); every indicator and
lookback in candles of the timeframe; every time limit in candles, per-timeframe defaults (overridable):

| tf | 1m | 3m | 5m | 15m | 30m | 1h | 2h | 4h | 1d |
|---|---|---|---|---|---|---|---|---|---|
| limit_valid_bars | 2 | 2 | 2 | 2 | 2 | 2 | 1 | 1 | 1 |
| max_hold_bars | 60 | 40 | 36 | 24 | 16 | 12 | 12 | 12 | 10 |
| cooldown_bars | 3 | 2 | 2 | 1 | 1 | 1 | 1 | 1 | 1 |
| vwap_anchor | day | day | day | day | day | day | week | week | week |

**Orders and exits.** Entry = a LIMIT at the signal candle's close (maker), valid `limit_valid_bars`, never chased (paper:
filled when a later trade crosses it; `entry_order` market = the next trade, taker). Stop `atr` = 1.5 × ATR14 (or `today`:
min(swing3 ± buffer, ATR14) clamped, buffer / clamps as ATR multiples or points); every price rounded to Delta's tick in
the safe direction. Breakeven at +1.2R (ticks) → entry ± `breakeven_offset_pct` (default = the round-trip cost %), once.
`single_with_runner`: 50 % at 1.5R with a resting limit (maker), the rest trails 2 × ATR14 from the best CLOSE (after the
partial, on each closed candle, only in favour); everything out at `max_hold_bars` (market). Exit reasons: stop ·
breakeven · partial · runner_trail · max_hold · owner. `two_lots` = v1's phase 1 / phase 2.

**Costs** (per fill): fee = value × fee % (maker 0.02 % for resting limits, taker 0.05 % for market / stop) + 18 % GST on
the fee; slippage 0.01 % on market / stop fills (a stop fills at the worse of its level and the next trade); Delta
funding every 8 h (00:00 / 08:00 / 16:00 UTC, the rate from `crypto_ticks.funding`; longs pay a positive rate). Cost check:
expected cost % (entry fee + exit taker fee + GST + slippage + expected funding when max_hold spans a funding time) ÷
`max_cost_r` 0.15 = min 1R %; a signal whose 1R % is below it is skipped (the stop is never widened). R before costs is
measured at the order / stop prices; slippage sits in the costs.

**Size and limits.** `fixed_qty` 1,000 contracts (= 1 BTC; contract size and tick from `GET /v2/products/BTCUSD`, fallback
0.001 / 0.5 logged) or `risk` (₹ risk ÷ 1R); value capped at 3 × equity (₹20,00,000 paper per account, USD/INR 85); one
position per account; 6 trades and −3R (realised, after costs) per UTC day; margin check (isolated margin = value / 3,
liquidation ≥ 1R beyond the stop) else skip `margin`. Data safety: a candle with a missing 1m candle never signals (skip
`data_gap`); after a feed gap the history is paged again before trading; exchange time from the ticker's `timestamp`.
Gate diagnostics: a candle that met the trend gate or a trigger but failed logs `gate:<trend|vwap|rsi|trigger>`.

**Settings** are validated at startup and on save (unknown timeframe, target_r ≤ breakeven_trigger_r, partial_pct ∉ (0,100],
max_cost_r ≤ 0, qty / risk ≤ 0 → rejected with the reason); `config_hash` (short sha1 of the effective settings) is
stored on every trade and skip; open trades keep the settings they started with; a timeframe change waits until the account
has nothing open. **Telegram** (`crypto.scalp_telegram`, per account `alerts`: all · signal · day · off), prefixed `₿ 5m` /
`₿ 15m`. **Report** per account and period (1d / 7d / all) with splits by side and trigger; **compare** A vs B vs "old
settings" (v1's engine as v2 settings, replayed over the stored 1m candles of the last 7 days).

**API.** `GET /api/crypto/scalp2` (stream topic `crypto_scalp2`), `GET /api/crypto/scalp2/report?account=A&period=7d`,
`GET /api/crypto/scalp2/compare?period=7d`, `GET /api/crypto/scalp2/candles?account=A&n=200[&id=]`,
`PUT /api/crypto/scalp2/settings {account, values | reset}`, `PUT /api/crypto/scalp2/account {account, enabled}`,
`POST /api/crypto/scalp2/flat {account}`, `GET /api/crypto/scalp2/export.csv?account=&days=`. Tables (never deleted):
`crypto_scalp_accounts`, `crypto_scalp_trades`, `crypto_scalp_skips`. Tests: `tests/test_crypto_scalp2.py`.

## ₿ 1-minute scalper · PAPER only

**Strategies › ₿ BTC › 1-min scalper** (the default sub-tab; "levels & sweeps" holds the pivot strategy above) runs the
owner's trend-pullback scalper on BTCUSD perpetual (Delta Exchange India). **PAPER only:** no key is read and nothing
reaches Delta's private API; every fill goes through `backend/crypto/scalp_broker.py` — `Paper` (the only working mode)
or `Delta` (every call raises "real orders not enabled yet"; its docstring maps each call to Delta's REST for later).
The models never touch this strategy; every number is code (`backend/crypto/scalper.py`, pure functions per section).

**Data.** Its own thread (`ScalperService`, idle while `crypto.scalper` is off and nothing is open; it never blocks the
sweep loop): the 1-minute candles (the last 200 on start, then the last 3 every ~5 s, upserted into `crypto_candles` tf
`1m`) and Delta's public ticker (`/v2/tickers/BTCUSD`, the last traded price) every second. Decisions on CLOSED candles
only (a candle is decided from a fetch made ≥ 2 s after its close), exits on every tick. The ticks are stored in
`crypto_scalp_ticks` while a signal is open (plus the 60 s before its entry).

**The rules** (the owner's text). *Indicators* on ~180 closed 1m candles: EMA9, EMA21 (SMA seed), RSI7 and ATR14
(Wilder), VWAP rolling over 120 candles (typical price × volume), HI5 / LO5 (the 5 candles before the latest),
SWING_HI3 / SWING_LO3 (the last 3). *Gate* (once per closed candle): no open position, ≥ 60 s since the last signal fully
closed, signals < 10 and losing signals < 4 this session, more than 4 minutes left. *SHORT*: EMA9 < EMA21, C < VWAP,
25 ≤ RSI7 ≤ 55, and trigger A (EMA9 rejection: H ≥ EMA9 − 0.15·ATR14, C < EMA9, C < O; checked first) or B (C < LO5).
*LONG* mirrored (45 ≤ RSI7 ≤ 75, EMA9 bounce or C > HI5). Entry = the last traded price. *Stop / target*: 1R =
min(SWING_HI3 + 5 − entry, ATR14) (long: entry − (SWING_LO3 − 5)), clamped to 30 … 150 points; SL = entry ± 1R,
TARGET = entry ∓ 1.5 R. *Phase 1* (both lots, one stop): +0.8 R unrealised → SL to entry; SL hit → both close (stop /
breakeven); TARGET hit → Lot A closes, Lot B closes too with the trail off, else Lot B goes to phase 2; 6 minutes without
the target → both close (time stop). *Phase 2* (the runner): floor = entry ∓ 0.5 R, trail = best ± 1.0 × ATR14, the
runner SL = the tighter, only ever tightens; Lot B closes on the runner SL (trail stop), a NEW 1m candle (not the one
Lot A hit in) closing on the wrong side of EMA9 (EMA9 break), or 20 minutes from entry (runner max). *Optional filters*
(off): skip when 1.5 R < `scalp_filter_min_target` points; skip a short after a new 30-minute low in the last 3 candles
(mirror for longs).

**Sessions.** 60 minutes back to back while the switch is on, 24 hours (the first when switched on, each next when the
previous ends); the counters reset per session; the session end closes any open lot at market. Switching off: no new
entries, the open signal runs to its exit, then the session ends. **Close now…** closes the open signal at the price
seen (reason `owner`).

**Fills and accounting.** The official fill of a stop / target / trail stop is its LEVEL (a resting order would fill
there), with the price SEEN on the ticker and the slip stored beside it; market closes (time stop, EMA9 break, runner
max, session end, owner) fill at the price seen. Points per lot (per contract), the signal total = A + B (at 2 lots),
fixed-only = 2 × A, runner edge = B − A, LOSS when A + B < 0 (counts toward the 4), R = total ÷ (lots × 1R). Fees in their
own column: 0.05 % taker per side per contract (1 contract = 0.001 BTC, 1 point = $0.001 per contract), in points at the
entry price (≈ 60 points per contract round trip at 60,000). Lots: `scalp_qty` 2 (1 … 2000: 1,000 contracts = 1 BTC; Lot A half, +1 when odd).
Tables (never deleted): `crypto_scalp_sessions`, `crypto_scalp_signals` (mode `paper` | `real` per row, both prices,
the gate at entry, the events), `crypto_scalp_ticks`.

**Telegram** (kind `crypto`, `crypto.scalp_telegram` on): per entry `₿ scalp #17 · SHORT · entry 59,842 · SL 59,912 ·
target 59,737 · 1R 70 · 2 lots (A 1 · B 1)`, per lot exit (reason and points, the seen price when it differs), the
breakeven move, and the session end summary. `crypto.scalp_alerts` sets the level: `all` (every event, the default),
`signal` (one four-line message when a signal is fully closed: entry, Lot A, Lot B or "no Lot B", the result with fees,
net, R and the runner edge; plus the session end) or `session` (only the session end summary, one line per signal).
At every level (with `scalp_telegram` on) the switch on / off, "max losing signals reached" and a feed error (candles
or ticker stale > 90 s, once per outage) are sent.

**Settings** (config section `crypto`, also `PUT /api/crypto/scalp/settings`): `scalper` (off) · `scalp_trail` (on) ·
`scalp_qty` 2 · `scalp_session_min` 60 · `scalp_max_signals` 10 · `scalp_max_losses` 4 · `scalp_cooldown_s` 60 ·
`scalp_no_entry_last_min` 4 · `scalp_rr` 1.5 · `scalp_be_r` 0.8 · `scalp_time_stop_min` 6 · `scalp_floor_r` 0.5 ·
`scalp_trail_atr` 1.0 · `scalp_runner_max_min` 20 · `scalp_sl_min` 30 · `scalp_sl_max` 150 · `scalp_fee_pct` 0.05 ·
`scalp_filter_min_target` 0 (off) · `scalp_filter_extension` (off) · `scalp_telegram` (on) · `scalp_alerts` all · `sweep_alerts` (off: the
levels & sweeps strategy's Telegram).

**API.** `GET /api/crypto/scalp` (on, trail, qty, mode, the session, the live signal, this session's signals, the last 30
sessions, params, health; also the stream topic `crypto_scalp`), `GET /api/crypto/scalp/sessions?days=7`,
`GET /api/crypto/scalp/candles?n=180[&id=]` (1m candles, EMA9 / EMA21 / VWAP, the marks: entry, exits, SL / BE / target,
the stepped trail), `PUT /api/crypto/scalp/settings`, `POST /api/crypto/scalp/flat`. Tests: `tests/test_crypto_scalper.py`.

## REST API

Interactive docs: http://localhost:8000/docs

| Method | Path | Description |
|---|---|---|
| GET | `/health` | liveness |
| GET | `/api/maintenance` | 🧹 archive: last run, rows moved per table, live / archive MB, next run, settings |
| POST | `/api/maintenance/archive` | 🧹 run the archive now (409 while one is running) |
| GET | `/api/kite/login-url` | Kite login URL (400 if keys missing) |
| GET | `/api/kite/callback` | OAuth redirect target; stores the token, confirms in Telegram. With `n` (Telegram link) the one-time code must be valid and a phone page is shown; without it, redirects to the dashboard |
| POST | `/api/kite/token` | `{access_token}`: store a token obtained elsewhere |
| GET | `/api/kite/status?verify=true` | token state, `expires_at`, `needs_login`; `verify` calls `profile()` |
| GET/PUT | `/api/config/{section}` | read / update a config section (`ingest` now, `vcp` in Phase 2) |
| POST | `/api/universe/refresh` | download Nifty 500 + Kite instruments; returns mapping summary |
| GET | `/api/universe` | latest snapshot with per-symbol coverage, last close, change %, last error |
| GET | `/api/stock/{symbol}/candles?limit=750` | daily candles (stocks or indices, e.g. `NIFTY 500`) |
| GET | `/api/screens/{screen}/summary` | as-of date, counts per stage, number of changes, stale flag |
| GET | `/api/screens/{screen}/sparks?stage=&bars=120` | last N candles + 50-day line per stock in a stage (grid view) |
| GET | `/api/screens/{screen}/results?stage=` | stocks in `forming`, `fresh`, `fresh_low_volume`, `climbing` or `played_out` |
| POST | `/api/screens/scan` | rescan now (409 while a candle sync runs; the sync scans when it finishes) |
| GET | `/api/market/health?days=60` | latest market status + signals, the previous day, daily history, thresholds |
| GET | `/api/today` · `/api/today/sparks` | the Today page: market strip, live positions, plan and near-pivot names with the entry checklist; today's 5-minute closes |
| GET | `/api/breakout` · `/api/breakout/trades?scenario=normal\|stress&limit=&offset=` · POST `/api/breakout/run` | Trend Breakout: the latest run (splits, years, robustness, curves, the evening scan), its trades; re-run |
| GET | `/api/plan` | the newest saved plan (ranked setups) |
| GET | `/api/changes?screen=vcp` | what changed since the last close for a screen (`bases` default) |
| GET | `/api/alerts/status` | bot token set?, chat ID, ready, today's trading status, upcoming holidays |
| POST | `/api/alerts/detect-chat` | read the bot's recent chats; saves the chat ID when there is exactly one |
| POST | `/api/alerts/test` | send a test message |
| GET | `/api/alerts/bot` | check the bot token with Telegram (getMe), no message sent |
| POST | `/api/alerts/sample` | `{kind: all \| breakout \| near_pivot \| forming \| below_pivot \| played_out \| intraday \| digest \| system}`: send TEST samples |
| POST | `/api/alerts/login-link` | send a one-time Kite login link to Telegram now |
| GET | `/api/alerts/log` | sent / failed alerts |
| GET | `/api/jobs` | automatic job history and schedule |
| POST | `/api/jobs/{eod,intraday,weekly,reminder}/run` | run a job now (evening job forced even on a non-trading day) |
| GET | `/api/stock/{symbol}/alert-chart.png?kind=auto` | the decision chart an alert would carry (`auto` = from the latest scan stage; or breakout, near_pivot, forming, below_pivot, played_out, climbing) |
| GET | `/api/stock/{symbol}/vcp` | VCP check of the latest base (breakouts judged on the bar before) |
| GET | `/api/stock/{symbol}/metrics` | latest RS rating, industry rank, Trend Template checks |
| GET | `/api/stock/{symbol}/bases?since=YYYY-MM-DD` | bases over full history (correct numbering), latest base, dials used |
| POST | `/api/ingest/sync` | `{force_full?, symbols?}`: start background sync (409 if running, 401 if no token) |
| POST | `/api/ingest/cancel` | stop after the current symbol |
| GET | `/api/ingest/status` | live job progress + last 10 runs |
| GET | `/api/logs?level=` | WARNING/ERROR log lines |

---

## CLI

The same pipeline without the UI (log in via the dashboard first, or store a token):

```bash
.venv/bin/python -m scripts.sync status                 # token validity + data summary + last runs
.venv/bin/python -m scripts.sync token <ACCESS_TOKEN>   # store a token
.venv/bin/python -m scripts.sync universe               # refresh Nifty 500 + instruments
.venv/bin/python -m scripts.sync candles [--full] [SYMBOL ...]   # sync all or some symbols, then scan
.venv/bin/python -m scripts.sync scan                   # recompute the stage board from stored candles
```

---

## Configuration

**`.env`** (never committed): `KITE_API_KEY`, `KITE_API_SECRET`, optional `KITE_ACCESS_TOKEN`,
`TELEGRAM_BOT_TOKEN` (alerts), optional `TELEGRAM_CHAT_ID`, `BP_NO_SCHEDULER=1` (disable automatic jobs),
`KITE_REDIRECT_URL` (default `http://localhost:8000/api/kite/callback`), optional `BP_DB_PATH`,
`BP_DEV=1` (reload), `BP_FRONTEND_URL` (post-login redirect target),
`PUBLIC_BASE_URL` (address Kite redirects to: Tailscale or cloud; default from `KITE_REDIRECT_URL`),
`BP_DASHBOARD_PASSWORD` (password for the dashboard; set it before exposing the app beyond the Mac).

**Runtime dials:** edited in **Settings**, saved in `app_settings`, applied without a restart.

| `ingest.*` | Default | Meaning |
|---|---|---|
| `history_years` | 8 | backfill depth |
| `hist_rate_per_sec` | 3.0 | historical API rate |
| `max_retries` / `backoff_base_sec` | 5 / 1.0 | retry policy |
| `chunk_days` | 2000 | days per historical call |
| `overlap_bars` / `adjust_tolerance` | 5 / 0.005 | re-adjustment detection |
| `min_bars_warn` | 260 | flag young listings (future IPO-base screen) |
| `eod_ready_time` | 15:45 | IST time after which today's bar is final |
| `universe_urls` | NSE, niftyindices | constituents CSV sources (tried in order) |
| `include_series` | EQ, BE | constituent series to ingest (REITs = RR excluded) |
| `index_symbols` | NIFTY 500, NIFTY 50 | indices to ingest |

| `bases.*` | Default | Meaning |
|---|---|---|
| `pivot_basis` | close | pivot = highest close (matches site) or highest high |
| `min_base_bars` / `max_base_bars` | 5 / 325 | base length limits in sessions |
| `max_base_depth` | 0.30 | max drop from pivot to base low |
| `max_pivot_drift` | 0.03 | high basis only: wick drift allowed before it counts as a trend |
| `prior_advance_bars` / `min_prior_advance` | 63 / 0.10 | required advance into the base |
| `reset_ma` / `reset_on_undercut` | 200 / true | base-count restart rules |
| `vol_baseline` / `bo_vol_mult` | sma50 / 1.5 | breakout volume rule |
| `weak_close_cir` | 0.5 | close-in-range below this = weak close |
| `squat_bars` | 5 | close back under the pivot within N sessions = squat |
| `dryup_lookback` | 50 | sessions before the base for "volume vs prior pace" |

| `screen.*` | Default | Meaning |
|---|---|---|
| `min_forming_weeks` / `max_dist_to_pivot` | 3 / 0.05 | Forming card |
| `fresh_sessions` | 5 | Fresh breakouts window |
| `require_volume` | true | Fresh/Climbing need a volume-confirmed breakout |
| `played_out_ma` / `played_out_drop` / `played_out_window` | 50 / 0.08 / 20 | when a run ends, and how long it stays on the card |
| `trend_ma` | 200 | all cards: close above this SMA |
| `min_turnover_cr` / `turnover_window` | 5.0 / 50 | all cards: median turnover floor |

| `trend.*` | Default | Meaning |
|---|---|---|
| `rs_weights` / `rs_periods` | 0.4, 0.2, 0.2, 0.2 / 63, 126, 189, 252 | RS score weights and periods (sessions) |
| `rs_min_bars` | 63 | minimum history for an RS rating |
| `ma_fast` / `ma_mid` / `ma_slow` | 50 / 150 / 200 | Trend Template SMAs |
| `slow_rising_bars` | 21 | slow SMA rising over this many sessions (63 is stricter) |
| `min_above_low52` / `max_below_high52` | 0.30 / 0.25 | 52-week low/high checks |
| `min_rs` | 70 | RS check |

| `vcp.*` | Default | Meaning |
|---|---|---|
| `max_depth` / `min_weeks` | 0.30 / 3 | base depth and length |
| `min_contractions` / `max_contractions` | 2 / 6 | number of pullbacks |
| `require_shrinking` / `shrink` | true / 0.8 | last pullback ≤ shrink × largest earlier |
| `max_final_contraction` | 0.12 | last pullback depth |
| `max_tightening` / `max_dryup` | 1.0 / 0.85 | ATR ratio and volume ratio limits |
| `min_rs` / `min_trend_checks` | 70 / 5 | strength and trend |
| `max_dist_to_pivot` | 0.25 | Forming card distance on the VCP screen |
| `zz_min_pct` / `zz_atr_mult` | 0.05 / 2.0 | swing confirmation threshold |
| `atr_recent` / `dryup_recent` / `dryup_lookback` / `ud_window` | 10 / 10 / 50 / 50 | metric windows |
| `stop_buffer` / `max_stop` | 0.01 / 0.08 | stop placement |
| `score_weights` | 30, 20, 15, 15, 10, 10 | RS, tightening, dry-up, pivot, 52w high, industry RS |

| `alerts.*` | Default | Meaning |
|---|---|---|
| `enabled` / `chat_id` / `screens` | true / "" / vcp | master switch, Telegram chat, screens to alert on |
| `breakout`, `below_pivot`, `played_out`, `forming`, `near_pivot`, `digest`, `system`, `intraday` | true | alert types on |
| `low_volume_breakout`, `left` | false | alert types off |
| `near_pivot_pct` | 0.03 | near-pivot distance |
| `chart_images` | true | attach decision-chart images |
| `chart_kinds` | all stock alert kinds | which kinds get an image (breakout, breakout_low_volume, near_pivot, forming, below_pivot, played_out, climbing, intraday) |
| `buy_zone_pct` | 0.05 | buy zone above the pivot; above it = extended |
| `capital` / `risk_pct` | 0 / 0.01 | position size on the chart and in the message (0 = off) |
| `job_enabled` / `job_time` / `reminder_time` | true / 18:30 / 15:30 | evening job and login reminder (IST) |
| `intraday_start` / `intraday_end` / `intraday_interval_min` | 09:20 / 15:25 / 5 | intraday heads-up window |
| `intraday_volume_mult` | 1.5 | projected day volume (× 50-day average) for "strong" and "holding" |
| `failed_buffer_pct` | 0.01 | a crossed name this far under the pivot = failed breakout |
| `close_check` / `close_check_time` / `close_min_range` | true / 15:15 / 0.5 | act-before-close check; price must sit in the upper half of the day's range |
| `universe_refresh_weekday` | 6 (Sunday) | weekly refresh day |
| `tiering` / `b_alerts` / `correction_mode` | true / digest / caution | A/B priority; B: digest, push or off; correction: caution or mute_buys |
| `alert_style` | summary | summary: the evening's alerts in one 7 PM report (charts on tap); every: each alert its own message |
| `a_min_rs` / `a_min_trend` / `a_top_industry_frac` | 85 / 7 / 0.33 | what makes an A setup |
| `market_line` / `market_sizing` | true / true | market line on alerts; size by market status |
| `breakout.*`: `test_years` / `warmup_years` / `warmup_sessions` / `capital` / `max_pos` / `top` / `min_price` / `vol_mult` / `stop_pct` / `atr_mult` / `hi_window` / `exit_sma` / `regime` / `slippage_pct` / `stress_slippage_pct` | 6 / 1.2 / 260 / 3,00,000 / 10 / 200 / 100 / 1.5 / 8 / 2 / 20 / 50 / on / 0.10 / 0.25 | Trend Breakout backtest and evening scan |
| `top_setups` / `top_setups_time` / `plan_top_n` | true / 19:00 / 5 | ranked setups after the evening scan |
| `morning_plan` / `morning_plan_time` · `gap_check` / `gap_check_time` | true / 08:50 · true / 09:10 | morning plan and opening check |
| `day_summary` / `day_summary_time` | true / 15:40 | 🌙 one close-of-day Telegram message across the books |
| `coiled_volume` / `coiled_within_pct` | 0.5 / 3.0 | coiled: volume ≤ 0.5× average, within 3% of the pivot |
| `position_guard` / `profit_zone_pct` / `extended_pct` / `failed_days` | true / 20 / 25 / 3 | position guard rules |
| `live_guard` / `live_drop_pct` / `live_drop_volume` / `holdings_refresh_min` / `hard_stop` | true / 4 / 2 / 30 / false | live position guard in market hours |
| `entry_checklist` / `opening_range_min` / `today_near_pct` | true / 30 / 3 | entry checklist on heads-ups; Today page near-pivot range |
| `alert_buttons` / `mute_days` | true / 30 | buttons under stock alerts; how long Mute lasts |
| `login_links` / `login_times` | true / 06:01, 08:45 | Kite login link when no session (times must be ≥ 06:00) |
| `login_heads_up` / `login_heads_up_time` | false / 05:45 | "session ends at 06:00" note |
| `login_every_day` / `login_check_min` | false / 30 | weekends + holidays too / session check interval |

---

## Frontend

React 19 + Vite + lightweight-charts 5, with a dark theme. Vite replaces create-react-app (deprecated)
The dev server is on :3000 with `/api` proxied to :8000.
`npm run build` writes `frontend/build`, which FastAPI serves at :8000.

Tabs: **Screens** (home: stage board, see above), **Alerts** (Telegram setup, switches, timing, job buttons and
history, sent-alerts log), **Universe** (sortable/filterable table + chart), **Data** (refresh, sync, full refetch, progress,
errors, run history), **Settings** (config sections `vcp`, `screen`, `bases`, `trend` and `ingest`), **Logs**.

**Light / dark mode**: the header switch ◐ Auto / ☀ Light / ☾ Dark (remembered per browser; Auto follows the
system setting). Colours are CSS variables in `App.css` (`:root` dark, `:root[data-theme="light"]` light, tints via
`color-mix`), all text colours pass WCAG AA contrast in both. `src/theme.js` applies the mode; `index.html` sets it
before the first paint (no flash). The candle chart reads the theme colours and is rebuilt when you switch. Telegram
chart images stay dark.

**On a phone** (under 600 px wide) the app switches to a mobile layout:
- A bottom tab bar (Screens · ⚡ Today · Alerts · More). More opens a sheet with Universe, Data, Settings, Logs and the
  theme.
- The Kite bar shrinks to a status pill and Login, with the rest behind "⋯".
- The Screens page is reordered for a phone: index ticker → screen pills (VCP · Flag · Bases) and ↻ rescan →
  the market on one line (status, breadth, 52-week highs / lows; tap for the signals) → the four stage cards as a
  compact 2×2 grid → the first 3 names in the selected stage right under them ("Show all" opens the full grid /
  table) → Moves / News / Results → the plan and the positions as one row per stock (stop still editable). It opens
  on the first stage that has names. Tablets and desktops keep the original order.
- The feed shows 3 items and the grid one card per row.
- Tables keep the symbol column pinned while the rest scrolls sideways.
- The stock chart opens full-screen, with the Trend / VCP / Base panels folded.
- Touch targets are at least 44 px, inputs use 16 px text (no iOS zoom), time fields use the phone's time picker and
  number fields its keypad, and the layout leaves room for the notch and home bar.
- Checked at 390 px: no page scrolls sideways.

The **chart** shows daily candles, volume, SMA 50/150/200 and the **base overlay**:
- base boxes drawn by a canvas plugin (`chart/basesPrimitive.js`, lightweight-charts v5 series primitive):
  the latest base is green-shaded, earlier ones grey, each labelled "B6 · 12w"
- a dashed **pivot line** for the latest base ("pivot ₹146.54")
- **▲ breakout markers**: green when volume-confirmed, amber when below the volume rule
- a **"bases" checkbox** to hide or show the overlay, and under the chart the **breakout card** ("Broke out of B6" or "Forming B3")
  with the metrics above and tags (below volume rule, weak close, squat / squat pending). The top bar shows Kite status and token expiry, and re-checks every minute.

## Testing

```bash
.venv/bin/python -m pytest          # 85 tests, offline, ~20 s
```

A `FakeKite` (tests/conftest.py) mimics the SDK, and each test gets its own temporary SQLite DB.
Base detector tests (tests/test_bases.py) use synthetic series with known answers: a staircase of two bases,
too-short pauses, deep declines, no prior advance, a slow grind (high basis), a forming base, squat and pending,
the MA reset, the high-basis pivot, JSON-serialisable output and **causality** (prefix-stable results).
Alert tests (tests/test_alerts.py): Telegram client against a fake server (429 retry, 401 not retried, chat detection),
HTML escaping and digest splitting, chart PNG, the schedule (fake clock), volume pace, holiday refresh merge, dispatch
(sent once, toggles, failed send retried), the evening job (waits for login, retries without today's bar) and the intraday
heads-up (once per day). VCP tests (tests/test_vcp.py): a textbook 20 → 10 → 5% VCP qualifies, an expanding pattern fails, each rule can fail,
swings are causal, the VCP classifier judges breakouts on the bar before, scoring order, and the scan-table migration.
Stage tests (tests/test_stages.py) cover each card's rule, low-volume breakouts, both played-out triggers and the
window expiring, below-pivot, the climber-forming-next-base precedence, the liquidity/history gates, feed sentences,
and a scan that stores results and changes. Other coverage: throttle spacing, the 6:00 AM IST rule, date chunking, retry/abort classification,
universe parsing/fallback/joining, full → incremental → up-to-date sync, split → full refetch, the
empty-response guard, per-symbol failure recording, auth abort, and the API end to end
(login callback → universe → background sync → universe/candles endpoints → token expiry while running).

## Troubleshooting

| Symptom | Fix |
|---|---|
| `setup.sh`: "Python 3.12+ not found" | macOS's `python3` is 3.9. `brew install python@3.12`, or `BP_PYTHON=/path/to/python3.12 ./setup.sh` |
| "Kite login required" after a night | Expected: tokens die at 6:00 AM IST. Log in again. |
| Run `aborted`: permission denied | Historical data needs the Kite Connect plan on this API key. |
| Kite logged out during the day | Another program logged in with the same API key (one token per app). Log in again. |
| Universe refresh fails (NSE 403) | Save the CSV to `config/ind_nifty500list.csv` (see config/README.md). |
| Symbols listed as *excluded* | Their series isn't in `include_series` (REITs by default). Edit in Settings. |
| Symbols listed as *unmatched* | Usually a rename or suspension. Check the NSE symbol vs Kite's tradingsymbol. |
| Backend won't start: `ModuleNotFoundError` (e.g. matplotlib) after `git pull` | A new dependency: `./start.sh` now installs it automatically when `requirements.txt` changes; or run `.venv/bin/pip install -r requirements.txt`. Without matplotlib the app still runs and alerts go out as text. |
| No Telegram alerts | Alerts tab: token set? chat set? "Ready"? Then Send test message; check the Sent alerts log for errors. |
| Evening job didn't run | The app must be open and the Mac awake at 6:30 PM (see "Keeping the Mac ready"); it catches up when opened later that evening. Check Alerts → Automatic jobs. |
| Port 8000 busy | `start.sh` frees 8000/3000. Otherwise `lsof -ti tcp:8000 \| xargs kill`. |
| Details of a failure | Logs tab (WARNING+), full log in `logs/bananapatterns.log` |
| Anything on the cloud server (blank page, can't reach the site, Kite redirect, backups, out of capacity) | [docs/CLOUD.md → Troubleshooting](docs/CLOUD.md#part-6-troubleshooting) |

---

## Roadmap

Each phase is explained first, built after approval, and shown before the next one starts.

### Phase 2: VCP engine *(in progress)*
- ✅ PR #3: RS rating, industry RS, Trend Template, base dials recalibrated against the site.
- ✅ PR #4: VCP screen (tightening, dry-up, U/D ratio, contractions, classic VCP rules, scoring, VCP check on charts).
- Next, PR #5: card view with mini charts, a cards/list toggle, contraction swings drawn on the chart, copy as CSV.
- ✅ `engine/bases.py` + chart overlay + breakout card (base boxes, pivot, breakout markers): see
  [Base detection](#base-detection-engine).
- `engine/indicators.py`: SMA 50/150/200, ATR%, 52-week high/low, volume SMA 50, median turnover.
- `engine/rs.py`: RS score = 0.4·ROC63 + 0.2·ROC126 + 0.2·ROC189 + 0.2·ROC252, percentile-ranked 1–99
  across the ingested universe (community approximation, not IBD's formula); industry RS from the NSE industry column.
- `engine/trend_template.py`: the Minervini Trend Template (all conditions as dials; 200-DMA slope lookback 21–63).
- `engine/swings.py`: **pluggable, causal** swing detection (ZigZag with threshold max(zz_pct, k·ATR%),
  plus fractal pivots), with no look-ahead (a pivot is confirmed only after the reversal).
- `engine/vcp.py`: inside each base, 2–N contractions, each ≤ shrink × previous, max depth, final tightness,
  volume dry-up, pivot = high of the last contraction, stop = last contraction low − buffer (capped at 8%).
- `engine/scoring.py`: weighted sort (RS 30, tightness 20, dry-up 15, pivot proximity 15, 52-week-high proximity 10, industry RS 10).
- A `vcp` config section with every threshold as a dial. A liquidity gate on median turnover ≥ ₹5 cr
  (Kite has no market cap, so the MVP is turnover-only).
- Unit tests on synthetic VCP / non-VCP series; visual QA by drawing detected contractions on real charts
  (toggle inside the base boxes).
- ✅ Stage board: `engine/stages.py`, `engine/scan.py`, Screens home with four cards and the what-changed feed.
- VCP screen in the screen selector: the same four cards, restricted to bases that pass the VCP checks.

### Phase 3: React UI
Pipeline board (forming → breakout → climbing); stock drawer with annotated chart (contractions, pivot
line, breakout marker, stop) and a plain-English summary (base length, depth, distance to pivot, RS rank,
contraction ratio, volume vs prior pace); dial sliders with named presets; what-changed-since-yesterday
feed; watchlist ("waiting well").

### Phase 4: daily EOD job and alerts *(core done: Telegram alerts, evening job, reminders, intraday heads-up, holiday calendar)*
Scheduler (APScheduler in-process, or launchd so it survives restarts) around 6:00 PM–7:00 PM IST on trading
days: sync → scan → persist results and diffs. NSE holiday calendar. Alert when the day's Kite login is
missing. Optional NSE CM-UDiFF bhavcopy cross-check later in the evening (unadjusted, so compare
only on days without corporate actions). Note: a sleeping Mac will not run jobs (`pmset` wake schedule or keep awake).

### Cloud deployment *(done)*
Runs on Oracle Cloud Always Free with Tailscale HTTPS, nightly backups and a runbook: see
[Cloud (Oracle + Tailscale)](#cloud-oracle--tailscale) and [docs/CLOUD.md](docs/CLOUD.md).

### Later (only after approval)
- **Market context:** breadth, sector rotation, industry map, all breakouts today, regime filter
  (Nifty 500 vs its 50-DMA, breakout counts).
- **More screens:** Blue sky (ATH bases), Multi-year breakout, IPO base (young listings with < 260 bars).
  VCP ∩ Blue sky as the top-quality subset. X-ray of every base a stock ever built.
- **Backtester:** next-day entry, 8% stop or 50-DMA trail, Indian costs (STT, stamp duty, DP, slippage),
  walk-forward, survivorship-aware using `universe_snapshots`. Score weights tuned only here.
- **Paper trading:** qty = floor(equity·risk% / (entry − stop)), risk 0.5–1.5%, ≤ 5 positions, ≤ 2 new per day,
  no entry > 5% above pivot, regime filter.
- **Gated GTT automation:** static IP, CONFIRM mode before AUTO, idempotency keys, kill switch, audit log,
  LIMIT orders with `market_protection`.
- **Scale:** all liquid NSE stocks; DuckDB/Parquet for analytics; bulk EOD via quotes.

---

## Decisions log

| Date | Decision |
|---|---|
| 2026-10-23 | Repo `randan96mk/bananapatterns`; universe = Nifty 500 (NSE EQ); React frontend; phases 1–4 first |
| 2026-10-23 | Breakout = **daily close** above pivot with volume ≥ 1.5× 50-day average volume (not intraday) |
| 2026-10-23 | No order/GTT code in phases 1–4; default mode screen-only; secrets only in `.env` |
| 2026-10-23 | Reuse the **same Kite app** as AlgoTrade-v3 → same port 8000 and callback; run one at a time |
| 2026-10-23 | Backfill depth **8 years** (2 calls/symbol), so the later backtester has history |
| 2026-10-23 | Phase 1 ships a minimal React UI (login, data pipeline, universe table, chart) |
| 2026-10-23 | Vite instead of create-react-app (CRA deprecated); still React 19 + lightweight-charts |
| 2026-10-23 | Token validity = issued after the last **6:00 AM IST** (fixes AlgoTrade's calendar-day check) |
| 2026-10-23 | Corporate actions handled by overlap re-check → full refetch, not a separate CA feed |
| 2026-10-23 | Ingest series EQ + BE (trade-for-trade equities); exclude REITs (RR) from the stock universe (dial) |
| 2026-10-23 | Mark every close above the pivot as a breakout (tag weak/low-volume ones); the BREAKOUT stage and the screen keep the ≥ 1.5× volume rule |
| 2026-10-23 | Phase 2 starts with base detection + chart overlay so later detections can be checked by eye |
| 2026-10-23 | Pivot = highest **close** in the base and tight boxes (≤ 25%, from 1 week), following the spot-check against the site |
| 2026-10-23 | Base numbering kept as our own documented rule; the site's numbering origin is unpublished |
| 2026-10-24 | Home page = stage board (Forming / Fresh / Climbing / Played out + what-changed feed) for the base screen; VCP screen joins the selector next |
| 2026-10-24 | Played out = close below the 50-day SMA or 8% under the pivot, shown for 20 sessions; low-volume breakouts listed but not counted |
| 2026-10-24 | NSE `DUMMY*` placeholder rows in the index file are excluded from the universe |
| 2026-10-24 | Remaining Phase 2 split into three PRs: #3 RS + Trend Template, #4 VCP screen, #5 card view |
| 2026-10-24 | Base dials recalibrated to the site's VCP Forming bases: `max_base_depth` 0.30, `min_prior_advance` 0.10 |
| 2026-10-24 | The site's Forming isn't "within 5% of pivot" (its names sit 9–21% under); the VCP screen will use a quality filter |
| 2026-10-24 | VCP screen keeps the ≥ 1.5× breakout-volume rule (Gagan: "as you feel correct"); low-volume breakouts stay listed separately |
| 2026-10-24 | VCP = classic Minervini rules from the brief (shrinking pullbacks, last ≤ 12%), stricter than the site's list; relaxing dials documented |
| 2026-10-24 | ZigZag threshold max(5%, 2 × ATR%) and max 6 contractions: median 3 pullbacks per base on the Nifty 500 |
| 2026-10-24 | Telegram alerts + automatic evening job before the card view; individual alerts **and** a digest; chart images and an intraday heads-up included |
| 2026-10-24 | Bot token only in `.env`; alerts to Gagan's own chat (personal use) |
| 2026-10-24 | Intraday heads-up via the Kite quote API every 5 min (one call for all Forming names), clearly "unconfirmed" since breakouts are closing-basis |
| 2026-10-23 | `main` started with an initial `.gitignore` commit so Phase 1 can be reviewed as a PR into it |

## Development log

### 2026-10-23: Phase 1: Foundation
- Read AlgoTrade-v3 and pykiteconnect 5.2.2 source. Confirmed: `historical_data(token, from, to, interval, continuous, oi)`,
  the typed exceptions, `market_protection` on orders, `place_gtt`. Corrected two brief assumptions:
  8 years needs 2 historical calls per symbol (2,000-day limit), and the Kite instruments dump has no ISIN.
- Checked that both NSE Nifty 500 CSV URLs respond. The live file has 501 rows including 2 BE and 3 REIT (RR)
  rows, which led to the `include_series` dial and the `SYMBOL-BE` join.
- Built: config sections persisted to SQLite; WAL schema; logger (WARNING+ to DB); Kite client with token
  bucket, retries and error classification; the 6:00 AM IST token rule; universe snapshots and symbol join;
  candle sync with adjustment detection, empty-response guard and EOD cutoff; REST API; CLI; React shell.
- Bugs found while testing and fixed: a token-bucket float-drift infinite loop (elapsed·rate landing at
  0.9999999 with a sub-ULP sleep); the run progress counter counting an aborted symbol as done.
- Visual QA with Playwright against a seeded demo DB (universe table, chart, data tab).
- First Mac run: `setup.sh` rejected the system Python 3.9 and didn't look in Homebrew paths. It now searches
  Homebrew (Apple silicon + Intel), pyenv and python.org locations for 3.12–3.14, accepts `BP_PYTHON`,
  and rebuilds a `.venv` made with an old Python.
- 29 offline tests passing. **Not yet run against live Kite**: the first real login and backfill happen on
  Gagan's Mac (see the checklist in the PR).

### 2026-10-23: Phase 2, step 1: base boxes on the chart
- Gagan shared two breakout cards from the site (ORIENTHOT "B6 · 12w", NRL "B5 · 3w") and asked for the same base
  boxes. Agreed plan: start Phase 2 with base detection + chart overlay; mark every close above the pivot as a breakout and
  tag low-volume ones, while the BREAKOUT stage keeps the 1.5× rule.
- Merged PR #1 into `main` (Phase 1); restarted the branch from `main`, carrying over the `setup.sh` Python-discovery fix.
- Built `engine/bases.py` (causal forward walk), a `bases` config section, `/api/stock/{symbol}/bases`, a lightweight-charts
  canvas plugin for the boxes, a pivot price line, breakout markers, the breakout card, and a section switch in Settings.
- Spot-checked against the site using public daily prices locally (not committed). First run used highest-high pivots
  and 15-session/40% bases: the breakout dates, the 20-day-median volume ratios (8.12, 0.44) and close-in-range (0.82, NA)
  matched exactly, but the pivots were higher than the site's. The site's pivots equal the **highest close** in the base,
  to the paisa. After switching to close basis, calendar weeks and tighter boxes (≤ 25%, ≥ 1 week), every number on both
  cards matches and the earlier ORIENTHOT boxes line up. Base numbering still differs (site's rule unpublished).
- Bugs caught: highest-high pivots let a slow grind look like a base (fixed with the drift rule, then close basis); numpy
  bools broke JSON serialisation of the bases endpoint (fixed + test); config bools parsed "false" as true (fixed + test).
- 41 offline tests passing.


### 2026-10-24: Phase 2, step 2: stage board home page
- Gagan's first live run on the Mac: 499/499 symbols synced through 23 Oct. Two findings: the chart had no boxes
  because the Mac was on `main` (PR #2 not merged yet), and `DUMMYHEG` (an NSE placeholder row) showed as unmatched.
  `DUMMY*` rows are now excluded.
- Asked for the site's home cards (Forming / Fresh breakouts / Climbing / Played out + "what changed since last
  close"). Agreed rules: Fresh needs the 1.5× volume rule (low-volume ones listed separately); a run plays out on a
  close below the 50-day SMA or 8% under the pivot and stays on the card for 20 sessions.
- Built `engine/stages.py`, `engine/scan.py`, the `screen` config section, scan tables, screens/changes endpoints,
  scan after sync, at startup and on Rescan, the CLI `scan`, and the Screens home tab.
- QA on 2 years of public daily prices for the Nifty 500, loaded locally only: 497 stocks scanned in 2.5 s
  (5 forming, 7 fresh + 1 low-volume, 2 climbing, 34 played out, 10 moves as of 23 Oct). The stage lists and feed
  read correctly. One feed line matches the site's exactly: "PTCIL closed ₹23,455.00, back below the ₹23,830.00
  pivot it broke out of" (site: "PTC Industries closed ₹23,455, back below the ₹23,830 pivot it broke out of").
  HFCL's pivot also matches the site's (₹251.47). The site lists HFCL as played out; we don't track that run
  because its breakout was 0.41× volume (`require_volume`). Setting it to false would follow the site.
- Bug caught by the screenshot: scan rows were stored without their symbol (empty column, rows not clickable).
  Fixed, with tests.
- 52 offline tests passing.

### 2026-10-24: Phase 2, step 3 (PR #3): RS rating and Trend Template
- PR #2 merged. Gagan shared the site's VCP screen (Forming list with base depth, tightening, dry-up, now vs pivot,
  U/D ratio, RS; Fresh list with NRL and ORIENTHOT). Agreed: build the rest of Phase 2 as three separate PRs.
- Calibration on six of the site's eight VCP Forming names (BHAGERIA, SYNCOMF, BPLPHARMA, PREMEXPLN, TGVSL, PNB;
  public prices, local only): with `max_base_depth` 0.30 and `min_prior_advance` 0.10 our latest base matches the site's
  **pivot, base depth and distance under the pivot exactly on all six** (e.g. PNB: ₹132.36 pivot, 25.58%, −9.1%, a 40-week
  base from 16 Jan). ORIENTHOT and NRL still match too. The site's tightening / dry-up / U-D formulas could not be
  reproduced from ~60 candidates, so the VCP screen will use our own documented definitions.
- Built `engine/rs.py`, `engine/trend_template.py`, a `trend` config section, the `stock_metrics` table,
  `/api/stock/{symbol}/metrics`, RS/Trend columns and RS sort, and the trend panel on the chart. Config list values sent
  as text from Settings are now coerced to numbers.
- QA on 497 stocks: scan 3.5 s; PNB RS 76 (site 71, different universe); 16 stocks pass all 8 trend checks.
- 58 offline tests passing.

### 2026-10-24: Phase 2, step 4 (PR #4): VCP screen
- Volume rule for the VCP screen left to me: kept ≥ 1.5× (brief's definition, risk first), low-volume breakouts listed.
- Built `engine/vcp.py` (metrics, ZigZag contractions, rules, stop), `engine/scoring.py`, `classify_vcp`, a `vcp` config
  section, per-screen scan storage (`screen` column; old derived tables dropped and rebuilt), `/api/screens/vcp/*`,
  `/api/changes?screen=`, `/api/stock/{symbol}/vcp`, the VCP option (default), VCP columns, a VCP tag on Bases lists,
  and the VCP check panel on charts.
- Calibration (Nifty 500 + the site's six names, public prices, local only):
  - With the gates from the plan alone (depth, tightening, dry-up, RS, trend) 66 of ~313 forming bases qualified,
    far looser than the site (8 of ~5,000). Selectivity has to come from contraction structure.
  - Five of the site's six names fail classic VCP structure; only PREMEXPLN passes. So VCP = the brief's classic rules.
  - ZigZag at 3% / 1.5×ATR gave up to 28 "contractions" per base; 5% / 2×ATR gives a median of 3. With max 6 contractions:
    7–8 VCPs forming on the Nifty 500.
- Wording fix: failed-rule text shows one decimal ("last pullback 12% > 12%" was 12.x%).
- 65 offline tests passing.

### 2026-10-24: Phase 4 core (PR #4): Telegram alerts and automatic jobs
- PR #3 (RS + Trend Template + VCP screen) merged. Gagan asked for Telegram alerts like the "what changed" feed.
  Choices: smart defaults, individual alerts **and** a digest, chart images and an intraday heads-up, alerts with the
  evening job before the card view.
- Built `backend/alerts/` (Telegram client, chart PNG, messages, dispatch with dedup, scheduler), the NSE holiday
  calendar (official 2026 equity list fetched from NSE's holiday-master API), the Kite quote call, the `alerts`
  config section, alerts/jobs endpoints, the Alerts tab, `caffeinate` in `start.sh`, and a launchd template.
- QA: the dispatcher ran on 497 stocks of real data against a fake Telegram server: 12 stage alerts, 3 near-pivot,
  2 digests; breakout alerts carry charts. Chart labels were moved so the pivot/stop text never covers the latest candles.
  A real Telegram send can't be done from the sandbox: the first live test is Gagan's (Alerts → Send test message).
- A README update first failed on a mismatched anchor and landed in a follow-up commit.
- 80 offline tests passing.

### 2026-10-24: Sample alerts and bot check
- Gagan asked for a button to test the Telegram bot any time. Added **Check bot** (getMe, no message) and
  **Send sample** (one or all alert types, marked "🧪 TEST", from the latest scan or a built-in example, charts included).
  Samples skip the send-once rule and are logged as `test`, so they never block real alerts.
- Checked against the real Telegram API with a fake token: both buttons show "Unauthorized", and a sample run stops
  after the first failure. The success path is covered by fake-server tests.
- 85 offline tests passing.

### 2026-10-24: Dependency hardening
- On the Mac, `git pull` brought in matplotlib (chart images) but it wasn't installed, so the backend failed to import and
  the dashboard showed proxy errors. Fixes: `start.sh` reinstalls Python / frontend dependencies whenever
  `requirements.txt` / `package.json` change (checksum stamps inside `.venv/` and `node_modules/`), and matplotlib is
  optional: without it the app starts, alerts go out as text, and the Alerts tab says how to enable charts.
- 88 offline tests passing (incl. starting the backend with matplotlib blocked).

### 2026-10-24: Decision charts for every alert
- New `backend/alerts/decision.py`. It computes one decision context per alert from the same engine as the screens:
  base, VCP metrics, stop, buy zone, checks, verdict, watch lines, and an optional size. It renders an annotated chart
  with numbered markers and a decision panel. Breakout-family kinds are judged on the broken base at its breakout bar;
  forming kinds use the open base at the last bar. Callouts are placed so they clear the markers, the legend and the
  candles.
- Every stock alert kind now gets the image and `Verdict / Why / Caution / Levels / Watch` lines. Intraday heads-ups
  draw today's partial candle from the Kite quote (`LIVE`). Samples use the same path.
- Settings `chart_kinds`, `buy_zone_pct`, `capital`, `risk_pct`. Dashboard **Preview alert chart** button +
  `/api/stock/{symbol}/alert-chart.png`.
- 105 offline tests passing.

### 2026-10-24: Kite login link in Telegram
- One-time login links (`backend/kite_api/login_link.py`, table `login_links`): Kite's `redirect_params`
  carries a nonce; links work once for 15 minutes and a newer link supersedes older ones.
- Schedule: 6:01 AM and 8:45 AM links when Kite doesn't accept a session (missed slots catch up as one), an optional
  5:45 AM heads-up, a session check every 30 min, and links in the 3:30 PM reminder and the evening job.
- The token is handed to AlgoTrade-v3 (`ALGOTRADE_URL`, its existing `POST /api/kite/token`), since both share one
  Kite app. Telegram confirms the login and the handover.
- Bot commands `/login`, `/status`. `PUBLIC_BASE_URL` for phone / cloud use, `BP_DASHBOARD_PASSWORD` (HTTP Basic).
  Alerts → Kite login link panel.
- 126 offline tests passing.

### 2026-10-24: Catch breakouts the same day (act-before-close)
- Volume projection now follows a typical NSE intraday volume curve (heavy open and close), so morning
  projections are no longer inflated (`backend/alerts/intraday.py`).
- The intraday heads-up says strong / average / weak volume, or extended (don't chase).
- New failed-breakout alert (crossed, then 1% back under the pivot) and the 3:15 PM close check (holding / weak /
  extended, decision chart with the live candle, summary when more than 3 names). Day flags in `intraday_flags`,
  so restarts don't repeat alerts.
- 6:30 PM breakout alerts refer back to the 3:15 PM verdict; "didn't confirm" when a 3:15 PM "holding" name fails on
  the close.
- 145 offline tests passing.

### 2026-10-25: Grid view with mini charts
- Stage lists can be shown as a grid of cards, like the site: SVG mini chart (base box, pivot, 50-day line, breakout
  ▲, exit ✕) with the stage's key facts. Table view is still one click away.
- The scan now saves each base's start, end and low; new `/api/screens/{screen}/sparks` endpoint.
- 145 offline tests passing.

### 2026-10-25: Market health and A/B priority
- `backend/engine/market.py`: Nifty 500 trend, breadth, distribution days (total stock volume as the volume),
  breakout success rate, 52-week highs / lows. One status per scan in `market_health` (new `market` settings section).
- `backend/alerts/priority.py`: A/B tier, gate (B to the digest, mute in a correction, sell-side always sent),
  market line on every alert, Nifty 500 move on intraday alerts, market-aware size.
- Screens home market card, A/B badges, Alerts → Priority settings, `/api/market/health`.
- Photo captions over Telegram's limit are split at a line break, not cut.
- 177 offline tests passing.

### 2026-10-25: Daily plan
- `backend/alerts/plan.py`: ranking with the A bonus and "coiled" (NR7 / inside day on dried-up volume near the
  pivot), saved per scan in `daily_plan`. Jobs: Top N at 7:00 PM (after the evening scan), 8:50 AM morning plan,
  9:10 AM opening (gap) check. Screens home plan panel, `/api/plan`, Alerts settings.
- 190 offline tests passing.

### 2026-10-25: Position guard
- `backend/alerts/guard.py`: read-only Kite holdings + CNC positions, matched to the setup's pivot / stop
  (`guard_positions`), sell-rule alerts after the evening scan (stop, 50-day, profit zone, extended, failed) and an
  evening summary with gain % and R. Screens home positions panel with editable stops, `/api/positions`.
- 195 offline tests passing.

### 2026-10-25: Alert buttons and bot commands
- Watch / Mute / Chart / I bought buttons under stock alerts (`watchlist`, `muted` tables; watched names always
  alert, muted names get no buy-side alerts). "I bought" adds a manual guard position that survives holdings syncs.
- Bot commands `/top`, `/watch`, `/unwatch`, `/mute`, `/chart`. The chart preview moved to `backend/alerts/preview.py`
  (shared by the dashboard and the bot).
- 200 offline tests passing.

### 2026-10-25: Light and dark mode
- Header theme switch (Auto / Light / Dark); light palette, remaining hard-coded colours moved to CSS variables;
  the candle chart and base boxes follow the theme. WCAG AA contrast checked for every text colour.

### 2026-10-25: Mobile layout
- Bottom tab bar + More sheet, compact Kite bar and market card, full-screen chart with folded panels, position
  cards, pinned first column in tables, touch-size controls, phone keyboards for times and numbers, safe areas.
- Fixed tables without a scroll container that made the whole page scroll sideways on phones.

### 2026-10-25: Cup & handle screen
- `backend/engine/cups.py`: causal cup-with-handle detector returning bases (kind "cup") with the lips, bottom, handle
  and stop; `classify_cup` stages; a third scan screen `cup`; `cup` settings section. Breakout maths shared with box
  bases (`breakout_metrics`).
- Decision charts mark L / U / R and the handle; A/B tiers and the daily plan treat a cup like a VCP; grid cards draw
  the cup outline; Alerts → screens is now three checkboxes.
- Calibrated on the demo history: a "time in the bottom third" rule was added after spike bottoms showed up.
- 217 offline tests passing.

### 2026-10-25: Curved cup line and cup alerts
- Decision charts and grid cards draw the cup as a smooth U (`_cup_curve`, each side `bottom + depth·u^p` with p in
  1.7–4 fitted to the lows) and the handle as a curve (`_handle_curve`), replacing the dotted L-U-R line and handle
  box. Cup grid cards fetch enough history to show the left lip.
- Alerts: Cup & handle is an alert screen by default (one-time migration of saved settings); cup stop used in breakout
  lines, intraday "failed" alerts, the plan and the position guard; a "Cup … handle … stop" line on forming /
  near-pivot alerts; one alert per name and kind across screens (VCP > Cup > Bases).
- 222 offline tests passing.

### 2026-10-25: Results calendar
- `backend/ingest/events.py` + `corp_events`: NSE event calendar, refreshed in the evening job (failure-safe) and from
  the Data page; trading-session counts via the holiday calendar.
- Results warnings on stock alerts (added in `Notifier.send`), the decision chart panel, the plan lines, the guard
  (one alert per results date, plus the summary) and as 📅 chips on cards, tables, positions and the plan card.
- Tests never touch the network (conftest blocks the fetch). 232 offline tests passing.

### 2026-10-25: Exchange filings
- `backend/ingest/filings.py` + `filings` table: NSE corporate announcements sorted into kinds; a 15-minute `filings`
  job (7:00 AM-11:00 PM, every day).
- News lines on stock alerts (`news_note` in `Notifier.send`), filing alerts for held / watched / plan stocks
  (`Scheduler.alert_filings`), 📰 chips and a filings list in the chart window.
- 253 offline tests passing.

### 2026-10-25: Red flags and fund buying
- `backend/ingest/holders.py` + `deals` table: bulk / block deals and SAST Reg 29 disclosures, fetched with the
  filings job; `signals()` builds 🚩 red flags (promoter selling, legal, auditor exit, downgrade) and 🏦 fund moves.
- A red flag holds a stock at tier B (`market.tier`); alert lines (`flags_note`), held / watched / plan messages
  (`Scheduler.alert_deals`), plan rank +4 for fund buying, chips and a deals list in the stock window.
- 268 offline tests passing.

### 2026-10-25: News tab
- Moves / News / Results tabs in the What-changed box; `backend/ingest/news.py` + `GET /api/news` (board scope: all
  screens and stages + held / watched). 271 offline tests passing.

### 2026-10-25: Bull flag screen
- `backend/engine/flags.py`: causal bull-flag detector (pole, flag channel, tight / HTF tags) returning bases (kind
  "flag"); `classify_flag` (shared `_classify_shaped` with cups); a fourth scan screen `flag` with a post-results tag
  from the results calendar / filings; `flag` settings section.
- Decision chart (pole arrow, channel, volume shading, collision-free labels), grid cards, table columns, alerts
  (flag stop and line, "Bull flag" header), tiers, plan, guard (flag low), News scope, one SQL screen order
  (`SCREEN_ORDER_SQL`). 287 offline tests passing.

### 2026-10-25: Standalone (AlgoTrade link removed)
- Banana Patterns no longer hands Kite tokens to AlgoTrade-v3: `ALGOTRADE_URL`, `login_link.hand_over` and the
  handover status / Telegram line are gone. It keeps its own Kite login, Telegram login links and the paste-token
  box; the same API key can be used as long as no other program logs in with it at the same time.

### 2026-10-25: Docker
- `Dockerfile` (two stages), `docker-compose.yml`, `.dockerignore`, `docker.sh`; `ServerConfig.host` from
  `BP_HOST`; `start.sh` refuses while the Docker copy runs. Same port, database, settings and Kite redirect URL.

### 2026-10-26: Index ticker bar
- `backend/ingest/indices.py` (`IndexTicker`: quote cache, daily history top-up, 5-minute sparklines, market
  status), `KiteClient.historical_intraday`, `GET /api/indices`; `IndexTicker.jsx` under the header with
  click-to-chart. Stock chart hides an all-zero volume pane. 292 offline tests passing.

### 2026-10-26: Cloud (Oracle + Tailscale)
- Live on Oracle Cloud Always Free (Hyderabad, A1.Flex ARM, Ubuntu 24.04, Docker), private HTTPS via `tailscale
  serve`; Kite redirect and `PUBLIC_BASE_URL` on the tailnet address; reached from Mac, iPhone and Android.
- `docs/CLOUD.md` runbook; `scripts/server-setup.sh`, `scripts/backup.sh` (online SQLite backup, integrity check,
  14-day rotation, Telegram on failure, `--install-cron`), `scripts/pull-backups.sh`; `./docker.sh rebuild`.
- Fix (PR #28): `/api/positions` returned red-flag signals under the guard's `flags`, blanking the dashboard;
  they are now `signals`.

### 2026-10-27: Phone layout for the Screens page
- Phones (< 600 px): ticker chips first, screen pills, one-line market, compact stage cards with the top names of the
  chosen stage under them (`StagePeek`), then Moves / News / Results, plan and positions as one-line rows. Desktop
  unchanged. Checked with real renders at 390 px and 1280 px.

### 2026-10-27: Market hours: live guard, entry checklist, Today page
- `backend/alerts/live.py`: entry checklist and verdict (zone, VWAP, volume pace, vs Nifty 500, opening range), size,
  live guard rules, `LiveBoard` (cached quotes, opening ranges, sparklines). `KiteClient.historical_intraday` returns
  high / low / volume too.
- Scheduler: live position guard on the intraday tick (under stop, heavy selling, holdings re-read with "now
  following"), positions in the 9:10 AM opening check and the 3:15 PM check, checklist on heads-ups and the 3:15 PM check,
  one ⬆️ upgrade note, 🔕 Quiet today button.
- `GET /api/today`, `/api/today/sparks`, live fields on `/api/positions`; ⚡ Today page; live price, chip and stop bar
  on the positions card; new Alerts settings. 304 offline tests passing.

### 2026-10-27: 12-hour IST times
- Everything you read says 6:01 AM / 3:15 PM: Telegram alerts, chart images, the bot, the Kite callback page
  (`backend/timefmt.py`), and the dashboard (`frontend/src/timefmt.js`: ticker, Today page, Kite bar, Data, Alerts
  log, jobs, Logs; timestamps are read as IST whatever the device's time zone). Time settings stay 24-hour `HH:MM`
  inputs, each with its 12-hour value shown next to it. Alerts follow the configured check / scan / intraday times.

### 2026-10-27: Track record (engine, data, API)
- `backend/engine/track.py`: causal replay of the last year's breakouts gated as of each date, the swing trade rules,
  portfolio curve vs Nifty 500, stats; `track_signals` table built once and added to by the evening job;
  `/api/track`, `/api/track/trades`, `/api/track/rebuild`; track record line on alerts. 320 offline tests passing.

### 2026-10-27: Track record tab
- `TrackPage.jsx`: filters, status line, summary, curve vs Nifty 500, by pattern / market, trades grouped by stock with
  sparklines and exit timelines; phone layout; `StockChart` `trade` prop (entry / stop lines, trade markers).
  `/api/track/trades` returns each trade's sparkline closes; `/api/track` returns the rules.

### 2026-10-27: Sizing comparison
- `track.position_cap` (0.20): no position over 20% of the account; the curve now uses 1% risk + 20% cap.
- `portfolio()` replays the book via `_book()`; `/api/track` `portfolio.sizing` compares four options (`SIZING`):
  return, worst drawdown, return ÷ drawdown, skipped. Shown as **Sizing comparison** on the Track record tab.

### 2026-10-27: Intraday entry backtest (phase 1)
- `backend/engine/track_intraday.py`: the evening watchlist replayed causally (`detect_bases(states=)` records each
  evening's base; `find_cup` / `find_flag` at k-1), pivot crosses including failed ones, entry / stop / target /
  ATR trail on 5-minute candles, two rule sets (`i5m`, `iday`) in `track_intraday`.
- 5-minute candles fetched only where needed (`KiteClient.historical_bars`, `candles_5m`, `candles_5m_days`).
- `/api/track?rules=`, `rule_sets`; `/api/track/trades?rules=`; `POST /api/track/intraday/build`; evening update.
- `_book()` runs same-day events in time order and caps new entries a day. Track tab: Rules chips, **Rule sets
  compared**, the run button with progress, entry / booking / exit times, failed crosses folded per stock.

### 2026-10-27: Intraday backtest phase 1b: costs, stop minimums, two years
- Costs: `track.cost_pct` (0.25% round trip) and `slippage_pct` (0.05% a fill) in every portfolio replay
  (`_book(fill=)`) and as `net_avg_pct` per closed trade (`track.net_pct`); half sales store their `frac`.
- Rule sets `iday_s50` / `iday_s75`: the daily trail with the stop at least 0.5% / 0.75% under the entry.
- `track.history_days` (730) replaces `window_days`, so the new default applies over saved settings; a build for
  another history (or another intraday `VERSION`) is rebuilt (swing: at start-up / the evening job; intraday: the
  re-run button). 2Y period chip.
- Speed: one query for all closes (`_closes`, shared between rule sets), the per-rule-set results kept until the
  next build, and the trade list shows 60 stocks at a time.

### 2026-10-27: Nifty 500 filter on every rule set, same-day costs
- `track_intraday`: `index_ok()` (any / up / strong at the entry candle), `find_entry(mode=)`, `swing_entry()` and
  `_replay_swing()`; rule set keys `base@up` / `base@strong` (`key()`, `parse()`), 14 sets in `track_intraday`;
  `VERSION` 3 (the tab asks for a re-run).
- `track.simulate(entry=(price, time))` for a mid-session swing entry.
- Costs: `_costs()` charges each sale's round trip at intraday rates when sold on the entry day
  (`intraday_cost_pct` 0.06%), else delivery (`cost_pct`); `net_pct()` and `_book()` both.
- `/api/track?nifty=` and `/api/track/trades?nifty=`; `rule_sets[].return_any`. Track tab: Nifty 500 chips,
  **Return without the filter** column.

### 2026-10-27: Track record removed
- The Track record tab, the swing and intraday backtest engines (`track.py`, `track_intraday.py`), their tables
  (`track_signals`, `track_intraday`, dropped at start-up with their settings), the "📈 Track record" alert line,
  the start-up / evening builds, `/api/track*` and the `track` / `intraday` settings are gone.
- Kept for the next backtest: `backend/engine/backtest.py` (5-minute candles fetched once and stored in
  `candles_5m`, the portfolio replay with sizing / per-position cap / same-day vs overnight costs, drawdown,
  months up) and `KiteClient.historical_bars`.

### 2026-10-27: Momentum ORB (screen + 2-year backtest)
- `backend/engine/momentum_orb.py`: the evening screen (RSI, EMA, 52-week high, price, volume), the next-session
  15-minute range breakout with stop / 1.5x half / 5-minute ATR trail / 3:15 PM square-off, costs, build and
  daily update (`orb_trades`, 5-minute candles via `backtest.FiveMin`), stats, Year 1 / Year 2, range buckets,
  the account curve via `backtest.book`.
- `/api/orb`, `/api/orb/trades`, `POST /api/orb/build`; the evening job updates it once it has run; `orb` settings.
- 🚀 Momentum ORB tab.

### 2026-10-27: Evening report (summary alert style)
- `alert_style` summary (default) / every. The evening job holds its alerts in `alert_outbox`; the 7 PM top-setups
  job sends one silent report (`backend/alerts/report.py`) with 📈 album and 🧾 details buttons.
- Telegram client: `silent` sends, `send_album` (sendMediaGroup), multi-row keyboards. Alerts panel: Alert style
  switch; 🌙 Evening report sample.

### 2026-10-28: Momentum ORB: 30-minute range, long and short, 2% stop / 2% target
- A 52-week-low screen (RSI < 40, under the 50-day EMA) next to the momentum one; the first 5-minute close beyond the
  9:15-9:45 AM range decides long / short; fixed 2% stop, half at 2%, ATR trail both ways. `orb_trades` gains
  `list` / `side` (old results dropped); `/api/orb?set=` and `by_set`; the tab's set chips and Longs vs shorts table.

### 2026-10-29: ORB + VWAP + relative volume replaces the Momentum ORB
- `backend/engine/orb_vwap.py` (universe by 20-day median turnover, signals, trades, sizing, daily limits,
  dev / validation / out-of-sample at 0.05% and 0.10% slippage), `intraday_ind.py` (VWAP, opening range, VWAP slope,
  relative volume, data checks), `costs.py` (Zerodha intraday charges). `momentum_orb.py` removed.
- `orb_signals` replaces `orb_trades` (old results and `config.orb` dropped); new `orb` settings; `/api/orb` and
  `/api/orb/trades` reshaped; the 🚀 tab rebuilt; the evening report no longer lists Momentum ORB names.
- `scripts/backup.sh` leaves the 5-minute candles out of the backup.

### 2026-10-29: Trend Breakout (swing) replaces the ORB + VWAP
- `backend/engine/trend_breakout.py`: a port of `randan96mk/Backtest` `swing.py` "breakout" (identical trades on the
  same candles), the three periods, years, 14-setting robustness, the evening scan with Kite holdings (read-only).
- Removed: `orb_vwap.py`, `intraday_ind.py`, `costs.py`, `backtest.py` (5-minute fetching), their tests; the
  `orb_signals`, `candles_5m` and `candles_5m_days` tables and the `orb` settings are dropped (then VACUUM).
- `BreakoutConfig` (`breakout` settings), `breakout_runs`, `/api/breakout*`, the 📈 Trend Breakout tab, the scan in
  the evening report (or its own message).

### 2026-10-30: 📝 Paper trading; Trend Breakout re-runs every evening
- `backend/engine/paper.py`: the Trend Breakout rules forward from a start day (same fills as the backtest),
  capital-driven sizes, costs kept apart, append-only record; `paper` settings; `/api/paper*`; the 📝 tab; the PAPER
  TRADING block in the evening report (or its own message).
- The evening job re-runs the Trend Breakout backtest in the background.

### 2026-10-30: Trend Breakout A vs E (half filter), side by side; blinking signals
- `regime_mode` (`sma200` A / `half` E) with swing.py's `filter_day` and slot cap; the run, the tab, the scan, paper
  trading (one account per variant, `paper_*` tables gain `account`) and the Telegram block show both.
- "How it works" boxes, the attention dots and strips (`/api/attention`), right-aligned number headings.

### 2026-10-31: 💰 Real trading via Tradetron webhooks
- `backend/broker/tradetron.py` (BUY / EXIT webhook, token from `.env`), `backend/engine/real.py` (evening plan,
  9:16 send once, 5-minute stop watch, tracking), `real_*` tables, `real` settings, `/api/real*`, the 💰 tab,
  loud 💰 REAL Telegram messages, attention signals; `TRADETRON_TOKEN` in `.env.example`.

### 2026-10-31: Real trading: capital on the tab, sizes follow it
- The capital box on 💰 Real trading (`/api/real/capital`): a change is money added / withdrawn; BUYs re-sized.
- `real.max_order_value` (₹30,000) became `real.max_order_pct` (15% of the account value).

### 2026-10-31: Strategy E uses the top 300 universe
- `breakout.top_e` (300); `tb.rules()` / `liquid(day, top)` shared by the backtest, scan, paper and real; relative
  universe neighbours; stale-run flag; "A+E / E only" scan tags; paper note; real order tags; missing-data logging;
  `./docker.sh verify-e300`. A unchanged (identical results; parity with swing.py for A/200 and E/300).

### 2026-11-01: Real trading stop protection
- The stop watch also checks the day's low (catch-up after a missed login); a repeating loud alarm while stops are
  not watched; optional `sig_stop` on each BUY to Tradetron (`real.send_stop`, off by default).

### 2026-11-01: UI redesign: themes, status bar, ⏱ Next up, stop meter, sub-tabs
- **Themes** (🎨 in the status bar, remembered per browser): Fintech Light · Precision Dark · Consumer Black · Pro
  Workspace · Glass · Clay (claymorphism: soft pastel, puffy cards, pill buttons), plus Classic Light / Dark; **Auto** follows the device (Fintech Light by day, Precision Dark by
  night). A theme sets colours, fonts, corners and shadows on the same layout (`data-skin` in `theme.js`, `App.css`).
- **Status bar on every page**: Kite (the full Kite bar only when the login is missing or on a tap), NSE open/closed,
  the last evening run, 💰 real ON/OFF and strategy, ⏱ the next job with a countdown, "needs attention", the clock.
- **Grouped navigation**: Trade (Today · 📈 · 📝 · 💰) · Research (Screens · Universe) · ⚙️ System menu (Alerts, Data,
  Settings, Logs); phone: Trade · Screens · Alerts · More.
- **⏱ Next up** (`GET /api/schedule`, `backend/engine/schedule.py`): every scheduled job's next run (from the same
  settings and trading days the scheduler uses) and last run, live countdowns; on Today, 📈, 📝 and 💰.
- **Summary + sub-tabs**: 📈 (verdict, 4 key numbers; Results · Robustness · Tonight's scan · Trades · How it works),
  📝 (Accounts · Trade logs · How it works), 💰 (value, after costs, ₹ at risk, positions; Today · Trade log · Order log).
- **Stop meter** on paper and real positions (red under 3%, amber under 6%); **phone cards** instead of wide tables;
  ⓘ tooltips; keyboard focus rings, larger tap targets, higher contrast.

### 2026-11-01: ⚡ Intraday Flow (phase 1: signals only)
- New tab **🔀 Intraday Flow**: an n8n-style canvas of boxes (Trigger → Universe → Daily trend ∥ Intraday filters → AND →
  Setup: ORB → Dedup → Alert → Execute). Each box shows live status, count in → out, run time and why stocks were
  dropped; click a box to change its settings (applies from the next candle). Mode Off / Signals; ▶ Run now.
- **Live data**: Kite WebSocket ticks (quote mode) build 1-minute candles from 9:10 AM; the flow runs at each candle
  close (1 / 3 / 5 / 15 min) inside the trigger window. Daily trend uses the saved daily history.
- **Saved daily, fetched once** (`backend/intraday/store.py`, `candles_intraday`): one compressed row per stock per day
  (~2 MB a day for the Nifty 500). Warm-up before 9:15 reads saved sessions and fetches only missing stock-days; the
  3:35 PM day close saves today's bars and re-fetches only stocks with gaps; after `flow.retention_months` (12)
  1-minute days are shrunk to 5-minute bars. Left out of the nightly backup (re-fetchable).
- Extensible: modules register themselves (`backend/intraday/modules.py`: settings schema + run); templates wire them
  (`flow.TEMPLATES`); every run and signal is saved (`flow_runs`, `flow_signals`). Telegram: loud ⚡ INTRADAY SIGNAL,
  "signal only, no order placed". Phases 2–4: stop/size + paper, replay from saved data, real via Tradetron.

### 2026-11-01: ⚡ Intraday Flow (phase 2: paper trading, long & short)
- **Long and short**: ORB buys above the opening-range high and sells short below its low; Daily trend, Intraday
  filters and the new **Market context** box (NIFTY vs VWAP / 20-EMA, INDIA VIX range, breadth) are side-aware.
- **Score & rank** (RVOL, relative strength, RSI weights; top K). **Stop & target**: stop from ORB / ATR / signal bar /
  VWAP / %, min–max stop %, target in R, partial booking, trailing (off / breakeven / previous bar / ATR / %, after N·R),
  time stop, square-off time.
- **Size & risk** from the configured capital (default ₹3,00,000): risk % per trade (0.5% = ₹1,500), max position %,
  max open, max 6 trades a day, daily loss limit % (1.5% = ₹4,500). Change the capital and every limit follows.
- **📝 Paper mode**: fills at the next 1-minute open + 0.05% slippage, Zerodha intraday charges, positions managed at
  every 1-minute close (restart-safe, `flow_positions`). Telegram: entries, exits, loss-limit hit, day summary.
  Sub-tabs **Flow · Positions · Journal** (by side, setup, time of day; equity curve). No order is ever sent.
- **⛶ Full screen** canvas (Esc to exit) and **draggable boxes**; the layout is saved (`PUT /api/flow/layout`),
  **↺ Reset layout** restores the template.
- **⏹ Stop intraday / ▶ Start intraday** (the kill switch at the top of the tab): Stop squares off every open paper position
  at its last price, cancels pending ones, closes the live feed and stops all runs, signals and alerts; a red STOPPED
  banner shows, and the ⏱ status bar shows it as stopped. It stays stopped across restarts and days until ▶ Start.
  Today's bars are kept, and the gap is re-fetched from Kite at the day close (or by the next day's warm-up).
  Telegram: one message on stop, one on start.

### 2026-11-01: 🧪 Intraday Flow backtest (phase 3)
- New sub-tab **🧪 Backtest** on Intraday Flow: **💾 save the canvas as a named setup** (load it back on the canvas, delete),
  tick one or more setups and **▶ Run** over **6 months / 1 year / 2 years** in the background with a progress bar.
- **Replay** (`backend/intraday/backtest.py`): saved 1-minute candles day by day through the same boxes and the same
  paper-position code as live (next 1-minute open + 0.05% slippage, Zerodha intraday charges, stops / trails / time stop /
  square-off), every candle close in the trigger window; positions managed every minute. No look-ahead: daily averages and
  turnover from the days before, warm-up from the saved sessions before, only bars closed before the minute.
- **History**: stock-days not saved yet are fetched from Kite first (one request per stock per ~2 months, kept for next
  time); 1-minute bars are now kept 24 months (`flow.retention_months`) so a 2-year test runs on 1-minute data.
  Days with under half the stocks saved are left out (shown in the report).
- **Report**: net after costs, CAGR, stressed (+0.10% a fill), worst drawdown, trades / won, profit factor, average R, costs,
  curve vs NIFTY 50, development / validation / out-of-sample, by side, entry time and month, exits, every trade.
  **Several setups**: side by side with the best value highlighted and the curves overlaid; click one for its report.
- Runtime: about 10 s a session for the Nifty 500 at 5-minute candles (≈ 40 min for 1 year, per setup). Nothing is sent and
  the live paper positions are never touched. Saved per setup and period (`flow_backtests`).
- **📚 Presets** (read-only, load or test like any setup): **ORB 5m · stocks in play** (Zarattini & Aziz 2023: the ~20
  stocks with the most unusual first-5-minute turnover, trade in the first candle's direction, stop 10% of the daily
  ATR(14), no target, out at square-off) and **ORB 30m · with the trend** (30-minute range, daily trend + NIFTY VWAP +
  stock VWAP + RVOL 1.5, target 2R, breakeven after 1R, max 2 trades a day). New box options: Universe "only stocks in
  play", ORB "only in the opening range's direction", Stop "daily_atr".
- **💸 Before vs after charges** in every report: plain profit (exact signal prices) → slippage → charges → profit after
  costs, in total and per trade, with win rate, profit factor and CAGR before → after; the plain curve on the chart; the
  same rows in the side-by-side comparison.
- **⚙️ Report as if** (every report and the side-by-side view): **capital** (the quantities scale with it, whole shares),
  **brokerage % and / or ₹ per order** (both: the lower an order; 0 or empty: none), **slippage** and **govt charges**
  on / off. Every number, chart and trade is rebuilt from the saved trades as you type (no re-run); remembered per device.
- **📋 Trades, every column** (signal, entry, qty, value, stop, target, each exit with partials, held, plain, slippage,
  brokerage, govt, net, R; cards on a phone) and **⬇ CSV** of all trades: one row a trade with the partial exit(s), the
  quantity left after them, the final exit and each cost apart, under the costs and capital chosen on the page.
- Broker names removed from the screens (costs are described by what they are).
- **⏹ Stop backtest** and a responsive app during long runs: the replay runs in its **own process** at a lower priority
  (the Kite fetch stays in a background thread), so the app, the live flow and the phone keep answering; ⏹ ends the
  replay at once (nothing from that run is saved). The page polls a light progress call (`/api/flow/backtest/status`)
  and a missed check no longer shows "Load failed". A run cut by an app restart is shown as stopped.
- **Recommended defaults** (the basic flow runs without any setup): fewer, bigger trades so costs stay a small share:
  RVOL ≥ 2, top 2 a candle, 6 signals a day; stop skipped under 0.4% / over 2%, target 2.5R, ATR trail after 1.5R, no
  time stop, daily-ATR stop 0.3×; max 2 open, 3 trades a day, up to 50% of capital a position; stocks in play top 10.
  **↺ Default settings** on the canvas puts every box back (your own changes are cleared; save them as a setup first).
- **Live price and P&L on today's signals**: status (filling / open / closed with time and reason), now (last traded
  price from the live feed), P&L after costs (entry slippage plus the slippage and charges an exit now would cost), %, R,
  a stop meter and "↑ trailed"; every 5 s while the feed is live (`GET /api/flow/live`, no extra Kite calls); the tiles
  follow. Signals mode: the move since the signal. Phone: one card a stock.

### 2026-11-02: v2 layout, step 1 (the frame)
- **Five sections** in a sidebar (bottom bar on a phone): **Home** (Overview) · **Strategies** (Intraday Flow, Trend
  Breakout) · **Portfolio** (Real, Paper · swing) · **Research** (Screens, Universe) · **System** (Alerts & schedule, Data,
  Settings, Logs). Each section's pages are tabs under its title; the page is in the address (`#/strategies/flow`), so
  links and the back button work. The existing pages sit inside it until their redesign (Home, Portfolio, Strategies).
- **⌘K / Ctrl+K / "/"**: search any stock (opens its chart, filings, news) or page.
- **Themes**: Dark, Light or Auto (follows the device), the "terminal" design (Inter, tabular figures, one accent).
- **No Kite holdings or broker positions** anywhere: the Kite position guard (`alerts.position_guard`) is now
  `alerts.kite_holdings_guard`, off (an older saved "on" does not carry over); its settings, "Run guard now", the
  holdings cards (Screens, Today, the evening scan) are gone. Kite stays for login and market data.

### 2026-11-02: v2 step 2 — one live connection
- **`GET /api/stream?topics=…`** (server-sent events): schedule, attention, Kite, the flow, live prices and P&L, backtest
  progress. Each topic is checked on its own interval (faster while the live feed or a backtest runs) and **sent only when
  it changes**; a heartbeat keeps proxies open; a failing topic never closes the stream.
- **`frontend/src/services/live.js`**: one connection for the whole page and a shared store (`useLive(topic)`); the
  connection carries only the topics on screen, reconnects by itself, and an action pushes its fresh result into the
  store (`push`). Replaces the timers of the status bar, attention dots, Kite status, the Flow page (every 5 s), live
  prices and backtest progress; the clock still ticks locally.

### 2026-11-02: v2 steps 3–6 — Home, Portfolio, Strategies, System, stock panel
- **🏠 Home** (`/api/overview`, live on the connection): today across every account (intraday today; swing accounts'
  last session), one tile per account (Real, Paper A, Paper E+, Intraday), every open position (P&L after exit costs,
  stop meter), needs attention, next up, activity (orders, fills, signals).
- **💼 Portfolio › All accounts** (`/api/portfolio`): an account filter (All / Real / Paper A / Paper E+ / Intraday);
  positions, trade history (⬇ CSV), orders (Tradetron and paper fills), a daily P&L calendar and the curves. The Real
  and Paper pages stay next to it for their controls.
- **🧠 Strategies › All strategies**: a card per strategy (today, backtest CAGR and drawdown, open positions, curve)
  and every saved intraday setup with its latest backtest.
- **🔎 Research**: Screens, **Today's plan** (the former Today page), Universe; any stock (⌘K, the index ticker,
  Home, Portfolio) opens in a **side panel**.
- **⚙️ System › Connections**: Kite (login and market data only), Tradetron, Telegram, the evening job, the live feed,
  and the theme (Auto / Dark / Light, also on a phone).
- The attention list no longer mentions Kite holdings.

### 2026-11-03: 🧭 Strategy journey (why a trade, or not)
- **🧭 Journey** on the Intraday Flow toolbar opens a side panel:
  - **Latest candle**: one sentence on why there was (no) trade, each box's in → out with the drop reasons, and the
    stocks that reached the trigger with their distance to it.
  - **Rules**: the strategy in plain words (entry, size, exit), written from the boxes' settings.
  - **Check a stock**: one stock through every box (✓ passed, … waiting, ✗ dropped, with its values) and the facts
    behind the rules (VWAP, RSI, RVOL, 50/200-day, opening range, NIFTY, VIX).
  - **Open trades**: each paper trade's stop (trailed or not), target and P&L.
- **Click a box**: who came in, who **passed** (values and where each is now) and who **dropped or is waiting**, grouped
  by reason; a stock opens its check.
- `backend/intraday/journey.py`: each live run keeps every box's input and output in memory; a drop's reason is
  found when asked by running that box again for that one stock on the same candle (the alert and execute boxes are
  never re-run). Endpoints `/api/flow/journey`, `/journey/node/{id}`, `/journey/check?symbol=`; the summary is also
  a live topic.
- **↻ Re-run from this box** (in every box's panel): re-runs that box and every box after it on the latest candle's
  data with the current settings, so a changed setting shows its effect at once (counts, stock lists, journey). A dry
  run: no alert, no saved signal, no paper trade; the boxes show "dry run" until the next candle's live run.
- **⏭ Skip this box** (Daily trend, Intraday filters, Market context, Score & rank, Dedup): every stock passes straight
  on to the next box; the box shows "⏭ skipped" (faded, dashed), the Rules text says so, and backtests of a setup
  honour it. The other boxes add what later boxes need (price, entry, stop, quantity), so they can't be skipped.
- **🎯 Setup (entry triggers)**: tick one or more of five setups (at least one stays ticked); **"pass when at least N
  of the ticked setups fire"** (1 = any one); long and short on the same candle = conflict, skipped:
  **ORB** (as before), **previous day high / low** (yesterday's level ± a stop buffer), **VWAP reclaim** (a dip to
  within x% of VWAP that closes back on its side), **N-candle breakout** (the last N candles' high / low), **EMA cross**
  (9 over / under 21 on that candle). Each gives its own stop level: Stop & target "**setup**" (or "orb", which falls
  back to it) with **nearest / widest** when several fired. Signals, trades and backtests record which fired ("ORB+PDH/PDL")
  and the backtest report shows **By setup**. With only ORB ticked (the default) nothing changes.
- **Limit entry** (Stop & target › "Limit entry at the signal price", **off by default**, with "…valid for (minutes)"):
  instead of the next minute's open, the paper trade fills only when the price trades at the signal candle's close or
  better (long: at or below, short: at or above), with no slippage; a gap through fills at the better open. Not filled
  within N minutes → cancelled ("limit not filled"); opening beyond the stop → cancelled. Cancelled orders are not
  trades (they don't count toward the daily limit). Live paper trading and backtests use the same rule; Telegram says
  when one is cancelled; the box summary and the 🧭 Rules text show it.

### 2026-11-03: 💰 Tradetron "429 Too Many Requests" fix
- Webhooks are spaced **1.5 s** apart (`tradetron.PACE_S`), the morning orders and the stop EXITs alike.
- Only **HTTP 429** is retried, up to 3 times (2 / 4 / 8 s, or Tradetron's Retry-After if longer): Tradetron refuses
  those before taking the order, so a retry can't place it twice. Every other error (timeouts, 5xx, connection) is
  still never retried. Telegram says "accepted after 1 retry (Tradetron was busy)", or "still too many requests after
  3 retries" when it gives up.
- **↻ Retry now** (💰 Real page: a warning box for today's failed orders, and on the order-log row): sends a failed order
  of today's plan again, by hand, once per press, after a confirmation (for anything but a 429 it asks you to check
  Tradetron first, since the order may have gone in). Only while real trading is on and not killed, 9:15 AM – 3:30 PM,
  only today's orders still marked failed; on success it's booked like any sent order, the log says "sent by manual
  retry", and Telegram confirms (`POST /api/real/retry`).

### 2026-11-03: ⚠️ Intraday fix: no fill inside the signal candle
- With candles longer than 1 minute, a paper entry was filled at the first 1-minute bar after the signal candle's
  **start** (e.g. 10:06 for the 10:05–10:09 candle), a price from before the signal existed. Live paper trading and
  backtests now record the signal at the candle's **last minute** (`flow.candle_last_minute`), so the earliest fill is
  the bar after the candle closes (10:10). The limit entry also waits from then. **Backtests from before this fix were
  too optimistic on 5- and 15-minute candles: re-run them.** 1-minute candles were not affected.
- **📜 Strategy tab (Intraday Flow)**: the strategy running now in plain words, one text to 📋 Copy or ⬇ save:
  the boxes in run order, the entry / size / exit rules, every setting box by box, the mode. Written from the canvas
  each time it is opened, so it changes the moment a box changes, a setup is loaded or the boxes are reset. Below it a
  change log (the last 50: when, which box, what went from what to what; `app_settings` flow.changes). API
  `GET /api/flow/strategy`.
- **Home cards: a fact next to the corner chart**: each card is a 4-row grid (label · value · sub-line · fact |
  chart). The bottom-left fact per card (`overview.facts`): today's high / low with times, Real's capital in use and
  slots (bar), each paper book vs NIFTY in points and its filter state, the intraday loss limit used and signals
  used today (bar), Follow's open book and the breakouts it buys at the next open. The small chart sits bottom-right
  in its own column, so nothing can overlap; the visual check asserts it.
- **Home visual check** (`frontend/scripts/home_visual_check.cjs`): renders the built Home against a running backend
  with a faked live stream (15 positions, a busy timeline, every panel filled) at any width and fails on any overlap
  or spill (card text vs sparkline, map tiles vs their box, the stop meter vs its cell, timeline dots, horizontal
  page overflow). Run at 1600 / 1920 / 390 before pushing a Home change. Cards are now a stacked layout (label,
  value, sub-line, sparkline strip), so nothing can overlap whatever the values.
- **🏠 Home redesign + heartbeat (PR 1 of the redesign)**: an icon rail instead of the sidebar (sub-pages stay in the
  row under the title); a **day timeline** (9:15–15:30, what happened and what is next, a moving "now"); account
  cards with 30-session **sparklines**; a **stats strip** (win streak, best / worst day in 30 d, days since a loss,
  signals today + 30-day hit rate, real orders this week); **Today, live** (today's P&L sampled once a minute in
  market hours, in memory); a **positions map** (size = value, colour = P&L); **Market pulse** (regime, breadth,
  distribution days, breakouts working; advancing / declining, % above VWAP and NIFTY vs VWAP while the feed runs);
  positions **grouped by book** with subtotals and "near stop" tags; **Needs a look** as actions with a button to the
  page; a **Risk now** panel (money in use vs capital, worst case to the stops, biggest position, today's orders, the
  intraday loss limit); a **hover card** on a position (60 sessions, entry / stop lines). **Heartbeat**
  (`frontend/src/heartbeat.js`): a card rings and its number flashes when it changes (delta chip for 10 s), changed
  rows and cells flash, a new row slides in blue, a live block with no update for 3 min dims as stale, new
  "needs a look" items glow amber and put a ● in the tab title, timeline dots ping once, toasts for money events;
  reduced motion respected. `GET /api/overview` adds `stats`, `risk`, `timeline`, `pulse`, `today_curve` and
  per-account `spark`.
- **Old Kite-sourced guard rows removed on start**: positions the guard had copied from Kite holdings in earlier
  versions (source `kite`) are deleted when the app starts, so the 9:10 "Opening check · your positions", the live
  under-stop checks and the 3:15 check no longer mention them; `guard.sync` now marks what it sets as `sync`, and
  ✅ I bought rows (`manual`) stay.
- **💰 Real: a morning reminder** (`real.preview_time`, default 09:00, "" = off): one Telegram line listing the day's
  queued orders before they go out at `send_time`, with the kill-switch hint; says "kill switch ON" / "OFF" when
  nothing will go out. Job `real_preview`, once a trading day.
- **Kite holdings are never read, anywhere**: the holdings guard (`kite_holdings_guard`, `holdings_refresh_min`,
  `guard.kite_holdings`, the market-hours holdings re-read and "Now following" alert) and the Trend Breakout evening
  scan's HOLD / SELL-at-open block on your holdings are gone; the report lists only the market filter and the buys.
  What remains of the guard follows only positions you add yourself with ✅ I bought. Kite stays for login and
  market data.
- **Site-wide batch (one PR)**:
  **Splits / bonuses adjusted at the source** — `backend/ingest/corp_actions.py` finds a close that jumps 40 %+ on
  in-line turnover after every candle sync (`corp_actions` table: date, ratio); `get_candles(adjusted=True)`, the
  default, scales every earlier bar, so screens, backtests, Paper and Follow see a continuous series
  (`GET /api/corp-actions`). **🩺 Health strip** on Home and System › Data (`GET /api/health`: Kite, daily candles,
  scan, Nifty 500 list, filings, 1-minute candles, splits on file, errors in 24 h, disk, Follow book).
  **Stock chart › Everywhere** — the stage on each screen with a live "why not" (`scan.explain`), open positions and
  past trades in every book, Follow rows, alerts sent; click a row to draw its entry / stop
  (`GET /api/stock/{symbol}/everywhere`). **📨 Sent alerts** page (System) over every alert the app sent, with search,
  kind, days and failed-only filters (`GET /api/alerts/log` takes `kind, symbol, q, days, failed`).
  **Follow**: NIFTY-above-50-day entry filter, a "where the result came from" tile row by exit, a Compare grid of every
  stop × time stop (click a cell to set it), an evening Telegram line (buys / sells at the next open), a card on Home.
  **Real › Order log › Paper vs Real** (`GET /api/real/reconcile`): each paper fill against the order sent that day
  (sent / failed / missing, price difference, retries). **Settings › Recent changes** (`GET /api/config-changes`).
  **💾 Backups** — a copy of the database after the evening job and from System › Data, the last 7 kept
  (`backend/engine/backup.py`, `GET /api/backups`, `POST /api/backups/run`). **Intraday backtest › By quarter**
  (walk-forward). **Portfolio › By month** heatmap of every book and **⬇ CSV of every trade of every book**
  (`GET /api/export/trades.csv`). **Keyboard**: `g` then h / s / p / r / y (sections), f / b / o / c / a / d (pages),
  `?` for the list.
- **📈 Follow: stop from 1 %, under entry or under pivot, split guard, exit details**: the stop runs 1–8 % and is
  measured **under the entry price** (default) or under the pivot (a gap-up entry can sit 5–9 % over the pivot, so a
  pivot stop risks far more than it says). A position whose close jumps 40 %+ in a day (`follow.CORP_JUMP`: a split or
  bonus; the daily candles are not adjusted) is marked `corp_action` and left out of every number, named above the
  tiles. When a tighter rule fires on the same day as the stored exit, the row says the tighter rule. Each exited
  row shows the day and close that fired it and the gap to the next open.
- **📈 Follow: a fixed capital**: "try it as" Capital (All / 5 L / 10 L / 20 L / a custom ₹ box): a breakout is
  taken only if the money already in open positions plus its value (qty × entry) fits in the capital; a sale gives
  its money back; closed profit / loss does not change it. Works together with Max open at once. Skipped rows say
  "no cash left in the capital" or "no free slot"; the peak-money tile shows "now ₹x of ₹capital".
- **📈 Follow: stop %, time stop, VCP + Flag**: two more "try it as" selectors, Stop under the pivot (5 / 6 / 7 /
  8 %) and Time stop (off / 5–10 sessions: sold at the next open if not in profit by then). The page re-runs every
  position's exits on its daily path (`path` = [[date, open, close]] from the entry day to the stored exit day;
  both rules can only sell earlier, the 50-day-line exit stays), then every tile, the chart, the drawdown and the
  table follow. Screens gains "VCP + Flag" (flagged by either; a stock is still one position, a second screen adds
  its tag, never a second trade). `charges_in` per position in the API.
- **📈 Follow: growth chart, "try it as", drawdown details**: every number on the page follows two selectors,
  Screens (All / VCP / Bases / Flag / VCP + Bases / Flag + Bases / Bases only / VCP only / Flag only) and Max open at
  once (All / 3 / 5 / 10: breakouts taken in entry order, one with no free slot is skipped, greyed in the table).
  A growth chart (the shown positions' P&L day by day, from each position's `path`) against the same peak money held
  in NIFTY 50; a drawdown panel (worst fall, peak → low → back at the peak, sessions, longest losing streak, worst
  trade, worst month); "net on the peak money" vs NIFTY over the same dates. `GET /api/follow` adds `path` per
  position and `nifty`.
- **Cup & handle screen removed**: `backend/engine/cups.py`, `CupConfig` / Settings → cup, the `cup` scan screen,
  its stage classifier, grid / list columns, decision-chart drawing, alert lines, the C&H tag on Bases and the Follow
  tag are gone; `cup` is dropped from saved Alerts → screens on start. Saved `scan_results` rows for the old screen
  stay in the database (never read). VCP, Bull flag and Bases (all) remain.
- **📈 Follow (Research › Screens)**: what if every fresh breakout on the screens were bought blindly? One
  simulated book (`screen_follow`): the first day a stock is a fresh breakout on any screen → bought at the next
  session's open with ₹ per position (setting `follow.per_position`, default ₹1,00,000, nothing skipped); sold at
  the next open after the run ends as the stage board defines it (close under the played_out_ma line or
  played_out_drop under the pivot); delivery charges both ways. One stock is one position at a time, tagged with
  every screen that flagged it (BASES / VCP / CUP / FLAG). Tiles (net, open P&L, closed · won, avg win / loss, peak
  money in use, drawdown), a by-screen table, filters (screen / status / result) with a total line, CSV. ↻ Rebuild
  backfills 12 months from the saved daily candles, causal (each breakout judged on the candles up to its day);
  after that the evening scan steps it (`follow.update` after `run_scan`). API `GET /api/follow`,
  `POST /api/follow/rebuild`, `PUT /api/follow/settings`. Read-only: never orders.
- **Intraday backtest ~5× faster, lighter page**: the Intraday filters box computes each indicator only when a
  stock gets that far (RVOL drops most stocks first); in the replay RSI and VWAP are continued from the candle
  before (the same numbers, tested against the full computation) and the warm-up days are resampled once; positions
  are advanced with a bisect. A synthetic 300-stock day went from 6.0 s to ~1 s. The page fetches only the shown
  period's results (the saved periods come as a small list), a report keeps 300 trades (the CSV has all), the trades
  table shows 100 with a "show 300" button. New: a **stressed net** tile, entry-time buckets 9:15–9:35 · 9:35–10:00 ·
  10:00–10:30 · 10:30–12:00 · after 12:00 in time order. Removed the unused `/api/flow/backtest/status` endpoint
  (the live connection carries progress). Saved candles, the fetch-once rule and retention are untouched.
- **Tuned defaults from the 1-year EMA-cross backtest** (each a setting in its box):
  🎯 Setup "No signals from candles starting before" **09:35** (the 9:25 and 9:30 candles lost money);
  🌍 Market context "Longs also need NIFTY above its 20-EMA" **on** (longs made ~₹15 a trade, shorts ~₹120);
  🛡 Stop & target "Skip if stop over %" **1.0** (stops over 1% lost money). A box saved before keeps its own
  saved value for the stop % (set it to 1 by hand); the two new settings apply as soon as you update.
- **Signals mode now tracks each signal like a paper trade**: the same fill (after the candle closes), stop, target,
  trailing, time stop and square-off, every minute, with Telegram alerts headed "⚡ SIGNAL TRACK (not traded)", the
  daily loss limit and a day summary. Positions are marked `kind: signal` (Paper mode: `paper`); Home and Portfolio
  show them as "Intraday · signals (tracked)". Mode Off: nothing is traded or tracked.

### 2026-11-06: Trend Breakout A removed: E+ is the only swing variant; Paper A history deleted on upgrade
- **Trend Breakout A removed: E+ is the only swing variant; Paper A history deleted on upgrade.** The owner trades
  E+ everywhere, so the side-by-side A (200-day filter, top 200, no trail) is gone from the engine, the backtest, the
  scan, paper, real, Home / Portfolio, the Telegram texts and the tools. `tb.MODES` is `{"E": "half"}`; `tb.rules(config)`
  is the settings with the half filter; `variant_name("A", …)` no longer exists.
- **Settings**: `breakout.top` (300) is the one universe, `late_at` (100) / `late_pct` (25) the one late trail,
  `regime_mode` defaults to `half`; `top_e`, `late_at_e`, `late_pct_e` are gone. A saved config from before is read
  once: its `top_e` / `late_at_e` / `late_pct_e` become `top` / `late_at` / `late_pct` (E's own values win over A's),
  `paper.variants` keeps only `E` (unknown entries are ignored, an empty list means `E`), `real.variant` is forced to
  `E`; the section is saved again without the old keys. `PUT /api/config/breakout` rejects `top_e` as an unknown key.
- **One-time migration on start** (`models._migrate_drop_paper_a`, idempotent, printed to the log when it did
  something): `account = 'A'` rows are deleted from `paper_state`, `paper_trades`, `paper_fills` and `paper_equity`,
  and the `A` variant is dropped from the saved `breakout_runs` payload. E's rows, the candles and every other table
  are untouched; a second start finds nothing to do. A single-account paper state from before Oct 2026 (it ran A's
  rules) is dropped the same way: paper trading then shows "not started".
- **API shapes**: `GET /api/breakout` → `run.variants` is `{"E": …}` only, `rules` has `top` / `late_at` / `late_pct`
  (no `top_e`), `scan.filters` is `{"E": …}` and `scan.buys[]` lost the `for` tag; `GET /api/breakout/trades` defaults
  to `variant=E` (`A` is read as `E`, anything else 422). `GET /api/paper` → `variants: ["E"]`, `accounts: {"E": …}`.
  `GET /api/overview` → `accounts` has `real`, `paper_E`, `intraday`, `follow` (no `paper_A`); `facts` likewise;
  `/api/portfolio` `names` / `curves` / `daily` without `paper_A`. `GET /api/real` → `variant: "E"`, `tops: {"E": 300}`;
  `POST /api/real/settings` with any `variant` but `E` is 422.
- **Telegram**: the evening report has one 🟣 E+ paper block (the 🔵 A block is gone); breakout lines carry no
  "A+E" / "E only" tag; the "market filter changed" attention and alert follow E's FULL / HALF / OFF only.
- **Real**: the E+ late trail now applies to every open real position (there is no other variant); the E check on a
  position's `variant` tag is gone. `verify_eplus` / `verify_e300` print E / E+ only (the top-200 ranks are still
  marked as "not in the old top 200").
- Tests: `tests/test_paper.py` covers the migration (A rows deleted, E rows and candles kept, second run silent) and a
  saved config still listing `["A", "E"]` / `top_e` / `real.variant = "A"`; the rule tests pin swing.py's plain rules
  (`regime_mode="sma200"`, top 200, no trail) explicitly, since those are no longer the defaults.

### 2026-11-13: 🧩 NIFTY options, step 3: alerts, commands, attention, README
- **Telegram** (`messages.py` `options_*`, tagged "paper"): the four shapes of the approved mock — 🧭 the bias found
  with the spread (price line, SELL / BUY legs with lots and credit, stop / target / worst case, margin · sessions · VIX,
  the chain line), 🎯 / 🛑 / ⏱ / ✋ the exit with the P&L, the time held and the breakeven stop's time, 🧭 "no trade
  today" at 11:00 with the range, VWAP's place and the next look, 🌙 the day summary (trades, P&L, book and return since
  the start, days traded, win rate) — plus one-liners for chain disagrees, the daily loss limit, an event day, VIX half
  size, no strike, no data. `inr()` groups rupees the Indian way (₹3,06,800). `run_options_tick` sends what the book
  recorded, each once (`day|opt-kind-key` in `sent_alerts`; a restart never repeats one; no extra Kite call); the
  book's alerts now carry `key` and a `data` payload (the API's list leaves the payload out), a trade records `be_t`.
- **Commands** `opt` (status), `opt close` (closes the spread now and answers with the exit line), `opt hold`.
- **Attention** for the 🧩 dot: kill switch, a spread within 20% of the way to its premium stop, the daily loss limit,
  no data on a trading day, no login with a spread open. README section "NIFTY options — book, page, alerts".
- Tests: `tests/test_options_alerts.py`.

### 2026-11-15: 🤖 Local AI, step 1: infrastructure (service, switches, guard, queue, page)
- **Service**: a second compose service `ollama` (`ollama/ollama:0.40.16`, `bananapatterns-ai`, no port published,
  `./data/ai` for the models, 2.5 cores / 12 GB, low CPU priority); the app gets `OLLAMA_URL` (optional in `.env`, not a
  secret). `backend/ai/`: `client.py` (health, tags, ps, streaming pull, generate, unload), `guard.py` (the box: RAM, CPU,
  load, the scheduler's tick; allowed / why not; the breaker), `queue.py` (one worker, `ai_jobs`, dedupe, never deleted),
  `control.py` (switches with the both-models rule, the full stop, the downloads, the test prompt, the page summary).
  `AIConfig` (`ai.*`), tables `ai_jobs` and `ai_notes`, health rows, `GET /api/ai` and the `/api/ai/*` routes, stream topic
  `ai`, commands `ai` / `ai stop` / `ai start`.
- **Page** System › 🤖 AI (`AiPage.jsx`, per the approved mock's infrastructure panels): Switches with the Full stop,
  Server, Models with Download, four cards, Recent jobs, Test prompt, "What it never does"; a "🤖 AI · state · n queued"
  chip in the top bar; Settings section "Local AI". README section "Local AI (PR 1 · infrastructure)".
- Tests: `tests/test_ai_infra.py`.

### 2026-11-15: 🤖 Local AI · PR 2 · filing and deal notes (backend)
- `backend/ai/notes.py`: the scope (every book, the plan, the watchlist), the prompt with the numbers found by code, the
  JSON contract and its validator (enums, lengths, figures not in the source stripped, broker names rejected), the
  severity by code, the deal grouping with the discount to the close, the nightly queue (held first, then plan, then
  watch; `notes_per_night`; stale jobs skipped), the high-note alert, the readers. `backend/ai/quality.py` and
  `config/ai_testset.json`: the 30-filing test set, scored and kept as last vs best.
- Hooks: `run_eod` queues the night's notes once its record is in; the filings job queues notes for the new in-scope
  filings; the filing / deal alerts carry the AI line; attention and the overview's position rows carry the notes;
  `GET /api/ai` gains `notes`, `testset`, `queue.tonight`; `GET /api/ai/notes`, `GET /api/ai/notes/{id}`,
  `POST /api/ai/notes/run`, `POST /api/ai/testset/run`. `ai_notes` gains `source_key` and the UNIQUE guard (ALTER TABLE).
- Tests: `tests/test_ai_notes.py` (31).

### 2026-11-15: 🤖 Local AI · PR 3 · A + B · suggestions and trade "why" notes (backend)
- `backend/ai/suggest.py`, table `ai_suggestions`: six birth rules by code (skip, exit, flag, hold_options, roll_or_exit,
  backtest on Sunday) from tonight's notes, the plans, the books and the calendar; the model writes only the one-line
  why (validated like a note, code fallback); the open cap and the mute; expiry on every scheduler tick; accept through
  the hand action's own function once (real.skip_order, options.book.hold_today; "ui" actions navigate), dismiss with a
  reason, later once; outcomes 5 sessions on and the scorecard; the Telegram list, `sugg` / `accept N` / `yes N` (two-step
  for exit and hold) / `dismiss N [reason]` / `why N`; the monthly scorecard line; `real.morning` `ai_flags` and the
  preview's "🤖" line; attention; `GET /api/ai` `suggestions`; the `/api/ai/suggestions*` routes.
- `backend/ai/why.py`: the trades closed today in the four books and the held names that gapped or hit a stop, the
  evidence by code (trade row, day move, industry average, NIFTY, filings and deals), the one line "likely cause: …" as an
  `ai_notes` row of kind `why`, `ai_why` on the trade rows of the four summaries, the evening message "🧾 Today's exits,
  explained" once, `POST /api/ai/why/run`. Hooks: `run_eod` queues why then suggest after the notes; `AIConfig
  .max_suggestions_open / suggest_muted / why`.
- Tests: `tests/test_ai_suggest.py` (23), `tests/test_ai_why.py` (12).

### 2026-11-15: 🤖 Local AI · PR 3 · C + D · morning brief and ask the app (backend)
- `backend/ai/brief.py`: the facts from the books (Real morning plan, futures plan and roll queue, options state and chain
  line, the night's high notes, results on held names, VIX, event days), the night model's ≤ 5 lines validated like a
  note, the `ai_notes` row of kind `brief`, the Telegram message, the `ai_brief` scheduler job at `ai.brief_time` through
  the queue (kind `brief`; `guard.brief_window` to 9:15 AM). `backend/ai/ask.py`: the 14 whitelisted read-only tools with
  typed arguments coerced by code, the tool pick, the answer on the day model with the numbers check and the rejection,
  the refusal text, table `ai_asks`, kind `ask` allowed any time on the day model only.
- Hooks: `AIConfig.brief / brief_time / ask`; Telegram `ask <question>` ("thinking…" first, 60 s); `POST /api/ai/ask`,
  `GET /api/ai/asks`; `GET /api/ai` gains `brief` and `asks`; attention `info` item for an ask that got no answer.
- Tests: `tests/test_ai_brief.py` (15), `tests/test_ai_ask.py` (19).

### 2026-11-15: 🤖 AI view · a rating beside every system-suggested stock (backend)
- `backend/ai/view.py`, table `ai_views`: the facts and candidate levels by code, prompt `view-v1` with the previous view
  and the calibration note, the validator (verdict recomputed by code), the night job after the suggestions (plan, held,
  futures, Follow, Screens; capped), outcomes at 5 / 10 / 20, the shuffle test, the record with the by-week table, the lean,
  the worst bucket and the unlock rule; `ai_view` on the plan, breakout, Follow, Screens, futures plan and position rows;
  `GET /api/ai/view`, `/api/ai/view/record`, `POST /api/ai/view/run`, `GET /api/ai` `view`; the `view_` keys with the lock
  rule (400); the three locked switches wired off (rank ties in `real._plan`, size by score in `real.morning` /
  `send_orders` with Telegram `full SYMBOL`, the exit-watch alert); the dry-run AI line, the nightly count, the weekly
  record line; the ask tool `levels`.
- Tests: `tests/test_ai_view.py` (47).

### 2026-11-16: Batch 1 · one day summary, why per stock, the AI marker, AI quiet hours (backend)
- 🌙 `backend/alerts/daysum.py` + `messages.day_summary` + the scheduler job `day_summary` at `alerts.day_summary_time`
  (3:40 PM; `alerts.day_summary`, the schedule row "🌙 Day summary"): one close-of-day message across Real, Paper,
  Futures, Options, the signal track and the AI. The options 3:35 PM summary line and the flow day-summary line are no
  longer sent on their own (their rows and stats stay).
- 🧾 `backend/ai/why.py` `merge()`: a stock closed in several books the same day is one item, one model call, one
  `multi:<SYM>:<day>` row whose `data.keys` lets `attach()` find it for every trade row; one line in the evening message
  with the books' nets.
- 🤖 `messages.py`: "<i>AI ·</i> " on every model-written line, "[AI] " in the header of a message the model wrote.
- 🤖 `AIConfig.quiet_from / quiet_to` (23:00 / 09:00), `dispatch.AI_QUIET_KINDS`, `Notifier.send(..., quiet=True)`, the
  `ai-quiet:<day>` outbox batch, `Notifier.flush_quiet()` at `quiet_to` (scheduler tick) or with the brief.
- Tests: `tests/test_day_summary.py` (12), `tests/test_ai_quiet.py` (11), `tests/test_ai_why.py` (+4).

### 2026-11-17: ✨ Today card, Overnight, live heat and the Week story (backend)
- `backend/ai/today.py` + `GET /api/today-card` + stream topic `today_card` (60 s): the phase by the clock, the headline,
  the one thing, orders / watch / books, the brief's lines (tagged), labels-only actions. `view.overnight(day)` + `GET
  /api/ai/overnight`. `backend/engine/heat.py` + `GET /api/plan/heat` + stream topic `plan_heat` (60 s open / 10 min
  closed). `backend/engine/week.py` + `GET /api/week`; `backend/ai/week_story.py` (job `ai_week`, prompt `week-v1`, one
  `ai_notes` row of kind `week`), the Sunday 8:00 PM job and the guard's Sunday night window, the catch-up after the
  ratings in `run_eod`, `POST /api/week/write`, `messages.ai_week_story`; `AIConfig.week`.
- Tests: `tests/test_today_card.py` (18), `tests/test_plan_heat.py` (11), `tests/test_week.py` (28).

### 2026-11-17: 🧩 Options · more entries
- `OptionsConfig`: `reentry_same_bias` (on), `reentry_late` (on) + `reentry_until` "13:00", `afternoon_sell` (on) +
  `afternoon_time` "13:30" + `afternoon_max_range_pct` 0.6; `max_trades_day` 2 → 3 (a saved 2 raised once,
  `migrated.options_entries`); the clock keys checked HH:MM on save (422). `book`: `_same_bias_candidate`, the late bias
  window (`late_on`, `reentry_end`), the `afternoon` step (`_afternoon`, `_enter_pair`, `_mark_pair`, `_exit_spread`),
  `entries_text`, `exits_text_afternoon`, `today.hint`, the 9th rule line; `bias.day_range` / `in_band`;
  `messages.options_afternoon`, "re-entry (2 of 3)", the no-trade line's afternoon look; day summary "(incl. the
  afternoon pair)"; asif replays the pair's rows with VWAP off; Home / attention / brief read the pair's sides.
- Options page: three switches, the guards' entry window / more entries, status hints, the pair's four legs, the
  afternoon step; Settings help for the six keys.
- Tests: `tests/test_options_entries.py` (21); the old-flow tests run with the three modes off and 2 trades a day
  (`OLD_FLOW` in `tests/test_options_book.py`); adapted: the flipped re-entry's timeline text, the switches dict, the
  rules count (9), the config defaults, the day-summary options part.

### 2026-11-17: 🧩 Options · exit rules and Report as if
- `OptionsConfig.stop_pct` 50 → 100 (2×), `stop_pct_expiry` 35 → 70, new `vwap_exit` (on) gating the VWAP branch of
  `book._mark`; `book.exits_text` ("exits: premium 2× · VWAP on") on the entry message, the timeline and the open footer;
  the rules text follows the settings; `PUT /api/options/settings` takes `vwap_exit`; the Options page's "VWAP exit"
  switch; Settings help. Saved settings still win over the new defaults.
- `backend/options/asif.py` + `GET /api/options/asif?days=` + the "Report as if · exit rules" panel (as is · 2× only ·
  2× + VWAP · 1.5× only, per-trade fold): closed spreads replayed on the chain snapshots, VWAP exits kept at their real
  time, never invented.
- Tests: `tests/test_options_asif.py` (9), `tests/test_options_book.py` (+3), `tests/test_options_alerts.py` (+1).

### 2026-11-17: 💡 Tips · a Telegram channel's calls, decoded, tracked and scored
- New standalone `backend/tips/` (reader, filter, decode, plan, book, track): Telethon reader on your own account
  (own thread + asyncio loop; down → the public preview page every 30 s), HTML export import, code-first filter with
  the 3B model for the rest, regex decode (aliases, zones, spot stops, Target 0, CRUDE on MCX), plans, the Tips paper
  book (fills at quotes, charges, half at T1 + stop to cost, trail, time stop, the channel's exit auto-followed), quotes
  every 5 s, the record. `TipsConfig` (section `tips`), env `TIPS_TG_API_ID` / `TIPS_TG_API_HASH` / `TIPS_TG_SESSION`,
  the login flow, `/api/tips/*`, stream topic `tips`, Telegram 💡 lines and commands, health rows `tips_reader` /
  `tips_quotes`, kind `tips` in `NEVER_HELD`, `telethon==1.45.0`.
- Tests: `tests/test_tips_*.py` (98) with `tests/fixtures/tips_posts.json` (30 real posts).

### 2026-11-18: 💰 Real · fill confirmation (after the 18 Nov incident) and the hand tools
- `real.py`: positions carry `confirmed` / `confirmed_at` / `confirmed_by` / `unconfirmed_since`; `_book` books a BUY
  unconfirmed, `add_position` confirmed by "owner"; the EXIT gate in `watch_stops`, `send_orders` and `retry_order`
  (`_gate`, `_assert_exit_ok` / `UnconfirmedExit`); `confirm_position`, `confirm_from_api`, `fills_line`,
  `fills_health`, `fills_state`; the hand tools `close_position`, `add_trade`, `void_trade` (`counted()` leaves voided
  trades out of the summary, Home, the timeline, the week, the "why" lines and ask). `real_confirm` job at
  `real.confirm_time`, the fill check + "Real vs webhook side" line in the evening; the once-a-day gate alert.
- New `backend/broker/tradetron_api.py` (read-only, tolerant parser, 12 calls/min, key never logged); `.env.example`
  gains `TRADETRON_API_KEY` / `TRADETRON_API_URL`. Migration `_migrate_real_confirm`. `RealConfig.tt_sid`,
  `confirm_time`, `confirm_alert` (+ `check_real`). Telegram `filled SYM` / `unfilled SYM` + `yes`. Routes `POST
  /api/real/position/{symbol}/confirm`, `/close`, `POST /api/real/confirm`, `POST /api/real/trade`, `POST
  /api/real/trade/{id}/void`. Health row `real_fills`; attention: red "stop hit but the buy was never confirmed".
- Real page: the "⏳ fill not confirmed · ✓ filled / ✗ never filled" line under an unconfirmed row, "stop held" /
  "unconfirmed" tags, the fill-check line with Check fills now, "Sold outside the app" in ✎, "Mark as never filled…"
  on a trade, "+ Add a closed trade"; Settings help for the three keys. The attention line about a missing token no
  longer names the broker.
- Tests: `tests/test_real_confirm.py` (35); adapted: the stop / edit tests confirm their fills first (`confirm_all`),
  the hand-built states carry `confirmed`, the init flags list.

### 2026-11-20: Intraday Flow and Futures removed (20 Nov 2026)
- The ⚡ Intraday Flow (signals / paper intraday, the canvas, the live 1-minute feed, the flow backtest, the journey)
  and the 📐 stock futures book (data layer, Backtest F, the four accounts, the real sender) are gone:
  `backend/intraday/`, `backend/futures/`, `backend/tools/probe_futures.py`, the Flow / Futures pages
  (`FlowPage`, `FlowBacktest`, `FlowStrategy`, `JourneyPanel`, `FuturesPage`, `FuturesBacktest`), `/api/flow*`,
  `/api/futures*`, the stream topics `flow`, `journey`, `flow_live`, `backtest`, `futures`, `futures_morning`, the
  scheduler hooks (the feed tick, `futures_data` in the evening job, the futures preview / send / stops / roll and the
  Backtest F re-run), the Telegram `fut skip / fut hold` commands and the flow / futures messages, `FlowConfig` /
  `FuturesConfig`, `TRADETRON_FUTURES_TOKEN`, the futures / flow lines of the day summary, Home, Portfolio, the Week
  page, the attention dots, the health rows (1-minute candles, futures contracts / candles, F&O ban) and the AI's
  facts, tools (`futures_summary`, `backtest_f`) and suggestion kinds (`roll_or_exit`, `backtest`).
- Moved, not removed: `resample` and `from_kite` → `backend/options/candles_util.py`; `sessions_to_expiry` →
  `backend/options/instruments.py` (the options book's NIFTY-future VWAP and expiry count are unchanged). The
  breakout "⚡ intraday heads-up" (`backend/alerts/intraday.py`, `intraday_flags`, the `intraday` / `close_check`
  jobs) is a different feature and stays.
- **Kept, never dropped**: the downloaded tables `candles_intraday`, `futures_contracts`, `candles_fut_daily`, `fo_ban`
  (no longer refreshed) and the book tables `flow_runs`, `flow_signals`, `flow_positions`, `flow_backtests`,
  `futures_runs`, `futures_state`, `futures_orders`, `futures_trades`, `futures_equity` (no code reads or writes them).
  The saved `config.flow` / `config.futures` sections and the `flow.*` / `futures.*` app settings stay in
  `app_settings`; `load_config` ignores them. `_migrate_capital_300k` no longer touches `flow.nodes` / `flow.setups`.
- Home: the Futures card, the intraday rows / strip items and the "Intraday loss limit" are gone; the "Today · all
  books" card reads swing · options; `overview.feed` is always "close". Strategies: the Trend Breakout panel only.
- Tests: `test_flow*.py` and `test_futures_*.py` deleted; the shared tests adapted (the kept tables are seeded and
  shown not to be read); new: the saved flow / futures sections load and the kept tables survive `init_db`, old
  futures suggestion rows stay history only.
