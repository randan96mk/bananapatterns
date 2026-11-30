"""🚀 Auto-deploy: the server pulls main (deploy/auto_update.sh on a systemd timer, every 2 minutes).

The script asks `GET /api/deploy/control` whether it may deploy now (`control`), fetches origin/main and, when main is
ahead of the server, runs ./docker.sh update, waits for /health and rolls back on a failure. It writes what happened
to data/auto_update.json (`read_state`); the System page shows it (`status`) and the scheduler tick sends one Telegram
line per new deployed / rolled back / down / held event (`notify_new_events`). The pure parts live here; nothing in
this module runs git except `running_sha` (once, `git rev-parse HEAD` when BP_GIT_SHA is not set).
"""

import json
import os
import subprocess
from datetime import datetime, time
from html import escape
from pathlib import Path
from typing import Optional

from backend.config import BASE_DIR, DATA_DIR, IST
from backend.ingest import holidays as hol
from backend.logging_config.logger import setup_logger
from backend.timefmt import ampm, ampm_date

logger = setup_logger("deploy")

CHECK_EVERY_MIN = 2                    # the timer (deploy/bananapatterns-update.timer: OnUnitActiveSec=2min)
TIMER_STALE_MIN = 5                    # no check for this long: the timer is not running
EVENTS_KEPT = 20                       # the script keeps the last 20 events in the state file
NOTIFY_STATES = ("deployed", "rolled_back", "down", "held")
SETTINGS_KEYS = ("auto", "hold_from", "hold_to", "telegram")
NOT_RUNNING = "timer not running · run sudo ./deploy/install_auto_update.sh on the server"

_sha: Optional[str] = None


def state_path() -> Path:
    """data/auto_update.json (the script writes it on the host; the container sees it through the data/ mount);
    BP_DEPLOY_STATE overrides it."""
    p = os.getenv("BP_DEPLOY_STATE")
    return Path(p) if p else DATA_DIR / "auto_update.json"


def running_sha() -> str:
    """The commit this app runs: BP_GIT_SHA (baked into the image by docker.sh), else `git rev-parse HEAD` of the repo,
    read once and cached; "unknown" when neither answers."""
    global _sha
    if _sha is None:
        sha = os.getenv("BP_GIT_SHA", "").strip()
        if not sha:
            try:
                out = subprocess.run(["git", "rev-parse", "HEAD"], cwd=str(BASE_DIR), capture_output=True, text=True, timeout=5)
                sha = out.stdout.strip() if out.returncode == 0 else ""
            except Exception:
                sha = ""
        _sha = sha or "unknown"
    return _sha


def short(sha) -> str:
    return str(sha)[:7] if sha else ""


def _hm(s: str) -> time:
    h, _, m = str(s).partition(":")
    return time(int(h), int(m))


def _parse(v) -> Optional[datetime]:
    """An ISO time from the state file as IST (a naive one is taken as IST); None when missing or unreadable."""
    if not v:
        return None
    try:
        dt = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt.replace(tzinfo=IST) if dt.tzinfo is None else dt.astimezone(IST)


def hold_text(cfg) -> str:
    return f"held {ampm(cfg.hold_from)}–{ampm(cfg.hold_to)} on trading days"


def control(config, now: Optional[datetime] = None) -> dict:
    """What the server's script obeys: allowed_now = auto and (not a trading day or outside hold_from–hold_to)."""
    d = config.deploy
    now = (now or datetime.now(IST)).astimezone(IST)
    out = {"enabled": bool(d.auto), "allowed_now": True, "why": "", "force_marker": d.force_marker,
           "deployed": running_sha(), "hold_from": d.hold_from, "hold_to": d.hold_to, "until": ampm(d.hold_to)}
    if not d.auto:
        out.update(allowed_now=False, why="auto-deploy is off")
    elif hol.is_trading_day(now.date()) and _hm(d.hold_from) <= now.time() < _hm(d.hold_to):
        out.update(allowed_now=False, why=f"market open until {ampm(d.hold_to)}")
    elif not hol.is_trading_day(now.date()):
        out["why"] = "not a trading day"
    else:
        out["why"] = "outside the market hours"
    return out


def read_state(path: Optional[Path] = None) -> Optional[dict]:
    """The state file as a dict; None when it is missing, unreadable or not a JSON object."""
    try:
        data = json.loads(Path(path or state_path()).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _events(state: Optional[dict]) -> list[dict]:
    ev = (state or {}).get("events")
    return [e for e in ev if isinstance(e, dict)] if isinstance(ev, list) else []


def events_view(state: Optional[dict]) -> list[dict]:
    """The last 20 events, newest first: {seq, at (12-hour), state, sha (7), text (subject / error / why)}."""
    out = []
    for e in reversed(_events(state)[-EVENTS_KEPT:]):
        at = _parse(e.get("at"))
        text = e.get("error") or e.get("subject") or e.get("why") or ""
        out.append({"seq": e.get("seq"), "at": ampm_date(at) if at else "", "state": str(e.get("state") or ""),
                    "sha": short(e.get("sha")), "text": str(text).splitlines()[0] if text else ""})
    return out


def _ago(then: Optional[datetime], now: datetime) -> str:
    if then is None:
        return "no check yet"
    m = int((now - then).total_seconds() // 60)
    return "last under 1 min ago" if m < 1 else f"last {m} min ago"


def _held_why(why: str, cfg) -> str:
    return f"held until {ampm(cfg.hold_to)} (market open)" if str(why).startswith("market open") else f"held ({why or 'waiting'})"


def status(config, now: Optional[datetime] = None, path: Optional[Path] = None) -> dict:
    """The System card: the state file, the control, timer_seen (a check in the last 5 minutes), the hold window text,
    the tone (ok / warn / bad), the three lines and the last 20 events with 12-hour times."""
    now = (now or datetime.now(IST)).astimezone(IST)
    cfg = config.deploy
    st = read_state(path)
    ctl = control(config, now)
    checked = _parse((st or {}).get("checked_at"))
    timer_seen = bool(checked and 0 <= (now - checked).total_seconds() < TIMER_STALE_MIN * 60)
    state = str((st or {}).get("state") or "")
    events = _events(st)
    sha = ctl["deployed"]
    run = f"running {short(sha) if sha != 'unknown' else 'unknown'}"
    last_dep = next((e for e in reversed(events) if e.get("state") == "deployed"), None)
    if last_dep and sha != "unknown" and str(last_dep.get("sha") or "").startswith(sha[:7]):
        at = _parse(last_dep.get("at"))
        run += f" · {last_dep.get('subject') or ''}".rstrip(" ·")
        if at:
            took = last_dep.get("took_s")
            run += f" · deployed {ampm(at)}" + (f" ({took} s)" if took is not None else "")
    elif st and st.get("subject") and sha != "unknown" and str(st.get("local") or st.get("sha") or "").startswith(sha[:7]):
        run += f" · {st['subject']}"
    if state in ("idle", "deployed"):
        main = "main: level with the server"
    elif state == "held":
        main = f"main ahead: {short(st.get('pending'))} · {st.get('pending_subject') or ''} · {_held_why(st.get('why'), cfg)}"
    elif state == "deploying":
        started = _parse(st.get("started_at"))
        main = f"main ahead: {short(st.get('to'))} · deploying" + (f" since {ampm(started)}" if started else "")
    elif state == "rolled_back":
        main = f"main ahead: {short(st.get('failed'))} · failed · rolled back to {short(st.get('sha'))}"
    elif state == "down":
        main = f"deploy of {short(st.get('failed'))} failed and the rollback is not healthy · check the server"
    elif state == "no_app":
        main = "main: not checked · the app was not answering"
    else:
        main = "main: no check yet"
    checks = f"checks every {CHECK_EVERY_MIN} min · {_ago(checked, now)}"
    if state in ("rolled_back", "down"):
        tone = "bad"
    elif timer_seen and state in ("idle", "deployed"):
        tone = "ok"
    else:
        tone = "warn"
    label = {"idle": "level", "deployed": "deployed", "held": "held", "deploying": "deploying", "rolled_back": "rolled back",
             "down": "down", "no_app": "app not answering"}.get(state, "no check yet")
    if not timer_seen:
        label = "timer not running"
    elif not cfg.auto:
        label = "paused"
    return {"state": st, "control": ctl, "timer_seen": timer_seen, "hold": hold_text(cfg), "tone": tone, "label": label,
            "lines": [run, main, checks], "timer_note": "" if timer_seen else NOT_RUNNING,
            "settings": {k: getattr(cfg, k) for k in (*SETTINGS_KEYS, "force_marker")}, "events": events_view(st)}


def line_for(event: dict, config) -> Optional[str]:
    """The Telegram line for one event (None for the states that send nothing)."""
    s, sha = event.get("state"), short(event.get("sha"))
    if s == "deployed":
        at = _parse(event.get("at"))
        parts = [f"🚀 deployed {sha}", str(event.get("subject") or "")]
        if at:
            parts.append(ampm(at))
        if event.get("took_s") is not None:
            parts.append(f"{event['took_s']} s")
        return " · ".join(p for p in parts if p)
    if s == "rolled_back":
        err = str(event.get("error") or "").strip().splitlines()
        return " · ".join(p for p in (f"⛔ deploy of {short(event.get('failed')) or sha} failed",
                                      f"rolled back to {short(event.get('rolled_to')) or '?'}", err[0] if err else "") if p)
    if s == "down":
        return f"🔴 deploy of {short(event.get('failed')) or sha} failed and the rollback is not healthy · check the server"
    if s == "held":
        return " · ".join(p for p in (f"⏸ deploy {_held_why(event.get('why'), config.deploy)}", sha,
                                      str(event.get("subject") or "")) if p)
    return None


def notify_new_events(config, notifier, path: Optional[Path] = None) -> int:
    """Called by every scheduler tick: one Telegram line per new deployed / rolled_back / down / held event (held once
    per pending sha) since the last seq noted in app_settings deploy.notified_seq. Never raises; a missing file is
    nothing; deploy.telegram off sends nothing (the seq still moves, so nothing old arrives when it is turned on)."""
    try:
        st = read_state(path)
        if not st:
            return 0
        from backend.database.models import get_db, get_setting, set_setting
        with get_db() as conn:
            last = int(get_setting(conn, "deploy.notified_seq") or 0)
        new = [e for e in _events(st) if isinstance(e.get("seq"), int) and e["seq"] > last]
        if not new:
            return 0
        sent = 0
        for e in sorted(new, key=lambda x: x["seq"]):
            if not config.deploy.telegram or e.get("state") not in NOTIFY_STATES:
                continue
            text = line_for(e, config)
            if text and notifier.send(f"deploy|{e['state']}|{e.get('sha') or ''}", "system", escape(text)):
                sent += 1
        with get_db() as conn:
            set_setting(conn, "deploy.notified_seq", str(max(e["seq"] for e in new)))
        return sent
    except Exception:
        logger.exception("Deploy notification failed")
        return 0
