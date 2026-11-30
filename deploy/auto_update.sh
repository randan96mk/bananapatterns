#!/bin/bash
# 🚀 Auto-deploy: run by the systemd timer every 2 minutes (deploy/install_auto_update.sh sets it up).
# Asks the running app whether it may deploy now (GET /api/deploy/control), fetches origin/main and, when main is ahead
# of this checkout, runs ./docker.sh update, waits for /health and rolls back to the previous commit on a failure.
# What happened goes to data/auto_update.json (the System page and the Telegram lines read it); every line of output
# goes to logs/auto_update.log. Nothing to stdout; errors also to stderr (the journal).
# Test hooks (never set on the server): AUTO_UPDATE_CONTROL_URL, AUTO_UPDATE_HEALTH_URL, AUTO_UPDATE_DOCKER,
# AUTO_UPDATE_HEALTH_WAIT (seconds, 120), AUTO_UPDATE_HEALTH_EVERY (seconds, 5).
set -u
cd "$(dirname "$0")/.." || exit 1
mkdir -p data logs
LOG=logs/auto_update.log
STATE=data/auto_update.json

exec 9>data/auto_update.lock
flock -n 9 || exit 0                       # a run is still going: this one does nothing

log() { printf '%s %s\n' "$(date '+%Y-%m-%d %H:%M:%S %z')" "$*" >>"$LOG"; }
err() { log "ERROR: $*"; printf 'auto_update: %s\n' "$*" >&2; }

env_val() {   # the last KEY=value in .env, quotes stripped ("" when missing)
    [ -f .env ] || return 0
    sed -n "s/^$1=//p" .env | tail -n 1 | sed -e 's/^["'\'']//' -e 's/["'\'']$//'
}

# the port: as docker.sh (BP_PORT, else 8000); under systemd BP_PORT comes from .env, as compose reads it
PORT="${BP_PORT:-$(env_val BP_PORT)}"
PORT="${PORT:-8000}"
CONTROL_URL="${AUTO_UPDATE_CONTROL_URL:-http://127.0.0.1:$PORT/api/deploy/control}"
HEALTH_URL="${AUTO_UPDATE_HEALTH_URL:-http://127.0.0.1:$PORT/health}"
DOCKER="${AUTO_UPDATE_DOCKER:-./docker.sh}"
HEALTH_WAIT="${AUTO_UPDATE_HEALTH_WAIT:-120}"
HEALTH_EVERY="${AUTO_UPDATE_HEALTH_EVERY:-5}"
PW="$(env_val BP_DASHBOARD_PASSWORD)"

fetch() {   # GET $1; the dashboard password (if .env sets one) goes through stdin, never on the command line
    if [ -n "$PW" ]; then
        printf 'user = "bp:%s"\n' "$(printf '%s' "$PW" | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g')" | curl -fsS -m 10 -K - "$1"
    else
        curl -fsS -m 10 "$1"
    fi
}

state_get() {   # one field of the state file ("" when missing)
    python3 - "$STATE" "$1" <<'PY' 2>/dev/null
import json, sys
try:
    v = json.load(open(sys.argv[1])).get(sys.argv[2], "")
except Exception:
    v = ""
print("" if v is None else v)
PY
}

# write_state key=value ... (key:=<json> for numbers); "touch" alone keeps the state and only moves seq + checked_at.
# Atomic (tmp + mv), always valid JSON; seq = previous + 1; an event is appended when the state changes (idle never).
write_state() {
    python3 - "$STATE" "$@" <<'PY'
import json, os, sys, tempfile
from datetime import datetime
path, args = sys.argv[1], sys.argv[2:]
try:
    old = json.load(open(path))
    old = old if isinstance(old, dict) else {}
except Exception:
    old = {}
now = datetime.now().astimezone().isoformat(timespec="seconds")
events = [e for e in old.get("events", []) if isinstance(e, dict)] if isinstance(old.get("events"), list) else []
seq = int(old.get("seq") or 0) + 1
if args == ["touch"]:
    new = dict(old)
else:
    new = {}
    for a in args:
        if ":=" in a:
            k, v = a.split(":=", 1)
            new[k] = json.loads(v)
        else:
            k, v = a.split("=", 1)
            new[k] = v
    st = new.get("state")
    sha = {"deployed": new.get("sha"), "held": new.get("pending"), "rolled_back": new.get("failed"), "down": new.get("failed"),
           "deploying": new.get("to")}.get(st, "")
    last = events[-1] if events else {}
    if st != "idle" and (last.get("state"), last.get("sha")) != (st, sha):
        ev = {"seq": seq, "at": now, "state": st, "sha": sha,
              "subject": new.get("subject") or new.get("pending_subject") or "", "why": new.get("why", ""), "error": new.get("error", "")}
        for k in ("took_s", "failed"):
            if k in new:
                ev[k] = new[k]
        if st == "rolled_back":
            ev["rolled_to"] = new.get("sha", "")
        events.append(ev)
new.update(seq=seq, checked_at=now, events=events[-20:])
fd, tmp = tempfile.mkstemp(dir=os.path.dirname(os.path.abspath(path)), prefix=".auto_update.")
with os.fdopen(fd, "w") as f:
    json.dump(new, f, indent=1)
os.replace(tmp, path)
PY
}

now_iso() { python3 -c 'from datetime import datetime; print(datetime.now().astimezone().isoformat(timespec="seconds"))'; }

wait_health() {   # up to HEALTH_WAIT seconds, every HEALTH_EVERY
    local waited=0
    while [ "$waited" -le "$HEALTH_WAIT" ]; do
        if curl -fs -m 5 "$HEALTH_URL" >/dev/null 2>&1; then return 0; fi
        sleep "$HEALTH_EVERY"
        waited=$((waited + HEALTH_EVERY))
    done
    return 1
}

run_docker() {   # $1: update | rebuild; its output appended to the log (and kept in $OUT for the error lines)
    log "running $DOCKER $1"
    "$DOCKER" "$1" >"$OUT" 2>&1
    local rc=$?
    cat "$OUT" >>"$LOG"
    log "$DOCKER $1 exited $rc"
    return "$rc"
}

OUT="$(mktemp)"
trap 'rm -f "$OUT"' EXIT

prev="$(state_get state)"
recovering=0
if ctl="$(fetch "$CONTROL_URL" 2>/dev/null)"; then
    parsed="$(printf '%s' "$ctl" | python3 -c '
import json, sys
c = json.load(sys.stdin)
print("1" if c.get("allowed_now") else "0")
print(str(c.get("why") or "").replace("\n", " "))
print(str(c.get("force_marker") or "[deploy now]").replace("\n", " "))' 2>/dev/null)" || parsed=""
    if [ -z "$parsed" ]; then
        err "the control answer is not JSON"
        write_state state=no_app why="app answer unreadable"
        exit 0
    fi
    allowed="$(printf '%s\n' "$parsed" | sed -n 1p)"
    why="$(printf '%s\n' "$parsed" | sed -n 2p)"
    marker="$(printf '%s\n' "$parsed" | sed -n 3p)"
elif [ "$prev" = "deploying" ]; then
    log "app not answering and the last run stopped mid-deploy: carrying on"
    allowed=1 why="recovering a deploy that stopped" marker="[deploy now]" recovering=1
elif [ "$prev" = "down" ]; then
    log "app not answering (still down after the last rollback)"
    write_state touch
    exit 0
else
    log "app not answering at $CONTROL_URL: nothing to do"
    write_state state=no_app why="app not answering"
    exit 0
fi

if ! git fetch -q origin main >>"$LOG" 2>&1; then
    err "git fetch origin main failed"
    write_state state=fetch_failed why="git fetch failed"
    exit 0
fi
local_sha="$(git rev-parse HEAD)"
remote_sha="$(git rev-parse origin/main)"
subject="$(git log -1 --format=%s "$remote_sha")"

deploy_ok() {   # $1: the sha now running, $2: the seconds it took
    write_state state=deployed sha="$1" subject="$(git log -1 --format=%s "$1")" at="$(now_iso)" took_s:="$2"
    log "deployed $1 in $2 s"
}

if [ "$local_sha" = "$remote_sha" ]; then
    if [ "$recovering" = 1 ]; then   # the pull went through before the last run stopped: build what is checked out
        t0=$(date +%s)
        if run_docker rebuild && wait_health; then deploy_ok "$local_sha" $(( $(date +%s) - t0 )); exit 0; fi
        write_state state=down failed="$local_sha" sha="$local_sha" error="$(tail -n 20 "$OUT")" at="$(now_iso)"
        err "rebuild of $local_sha did not come healthy: check the server"
        exit 0
    fi
    write_state state=idle local="$local_sha" subject="$(git log -1 --format=%s HEAD)"
    exit 0
fi

case "$prev" in rolled_back|down)
    if [ "$(state_get failed)" = "$remote_sha" ]; then   # this commit failed already: wait for a new one
        log "origin/main $remote_sha failed before: waiting for a new commit"
        write_state touch
        exit 0
    fi ;;
esac

if [ "$allowed" != 1 ] && ! git log -1 --format=%B "$remote_sha" | grep -qF -- "$marker"; then
    write_state state=held why="$why" pending="$remote_sha" pending_subject="$subject"
    log "held $remote_sha: $why"
    exit 0
fi

log "deploying $local_sha -> $remote_sha ($subject)"
write_state state=deploying from="$local_sha" to="$remote_sha" subject="$subject" started_at="$(now_iso)"
t0=$(date +%s)
git checkout -q main >>"$LOG" 2>&1 || log "git checkout main failed (carrying on)"   # a rolled-back box is detached
if run_docker update; then
    if wait_health; then
        deploy_ok "$(git rev-parse HEAD)" $(( $(date +%s) - t0 ))
        exit 0
    fi
    error="health did not answer in $HEALTH_WAIT s after the update"
else
    error="$(tail -n 20 "$OUT")"
    [ -n "$error" ] || error="docker.sh update failed"
fi
err "deploy of $remote_sha failed: rolling back to $local_sha"
if git checkout -q "$local_sha" >>"$LOG" 2>&1 && run_docker rebuild && wait_health; then
    write_state state=rolled_back failed="$remote_sha" sha="$local_sha" subject="$subject" error="$error" at="$(now_iso)"
    log "rolled back to $local_sha"
else
    write_state state=down failed="$remote_sha" sha="$local_sha" subject="$subject" error="$error" at="$(now_iso)"
    err "the rollback to $local_sha is not healthy: check the server"
fi
exit 0
