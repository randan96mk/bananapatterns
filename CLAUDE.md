# BananaPatterns — notes for Claude

Personal trading app: a FastAPI backend (`backend/`, `run.py`, SQLite) and a React + Vite frontend (`frontend/src`).
NSE stocks via Kite (read-only quotes/candles), BTC options via Delta Exchange India, Telegram alerts.

## House rules
- On screen, times are 12-hour IST (`ampm` in `backend/timefmt.py` / `frontend/src/timefmt.js`); settings stay HH:MM inside.
- Every page works at 390 px wide: no squeezed text, no horizontal page scroll.
- Never silently remove UI content; recorded data (trades, signals, logs) is never deleted (archive = move).
- Secrets live only in `.env` — never in git, logs or chat. The server's public IP and the relay phone are never written anywhere.
- Real trading always keeps confirmations, an enable switch and a kill switch. Paper is the default.
- Never read the owner's own broker holdings/positions — only the app's own tagged orders/records.
- Never scrape bananapatterns.com. The Kotak broker API is not used.
- Plan first, mock first (PNG) for any UI change; small PRs into `main`. `[deploy now]` in the PR title deploys during market hours.

## Strategy guide (required)
Every strategy must have a block in `frontend/src/components/StrategyGuide.jsx` (id `guide-<key>`);
add/update it in the same PR as any strategy change. The block is written from the live settings
(`GET /api/strategies/guide` in `backend/api/routes.py`). `tests/test_strategy_guide.py` fails without it
(add a new strategy to its `STRATEGIES` registry too).

Current keys: `breakout`, `options`, `pebuy`, `strangle`, `goldbrk`, `dailysell`, `sweeps`, `tips`, `legacy`.

## Checks
- `ruff check --select F,E9 backend tests`
- `python -m pytest -q -p no:cacheprovider`
- `cd frontend && npx vite build`
