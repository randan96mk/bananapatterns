"""🚀 Auto-deploy: the control the server's script obeys (hold window on trading days only), the state file read for the
System card (timer_seen, 12-hour event times), the Telegram lines (one per new event, held once per sha), the routes
and their validation, and deploy/auto_update.sh itself against a temp git repo pair with a fake docker.sh."""

import fcntl
import json
import os
import shutil
import subprocess
import threading
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from backend import deploy
from backend.alerts.dispatch import Notifier
from backend.config import IST, AlertsConfig, AppConfig, DeployConfig, PERSISTED_SECTIONS
from tests.test_alerts import FakeTG

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "deploy" / "auto_update.sh"
TUE = datetime(2026, 12, 1, 11, 0, tzinfo=IST)          # a trading day, inside 9:00 AM – 3:45 PM
TUE_LATE = datetime(2026, 12, 1, 15, 45, tzinfo=IST)    # the hold ends at 3:45 PM
SAT = datetime(2026, 12, 5, 11, 0, tzinfo=IST)          # weekend
XMAS = datetime(2026, 12, 25, 11, 0, tzinfo=IST)        # NSE holiday (a Friday)


@pytest.fixture(autouse=True)
def sha(monkeypatch):
    monkeypatch.setenv("BP_GIT_SHA", "d883cfb0123456789")
    monkeypatch.setattr(deploy, "_sha", None)


# --- control ---------------------------------------------------------------------------------------------------------

def test_section_defaults_and_validation():
    assert PERSISTED_SECTIONS["deploy"] is DeployConfig
    d = AppConfig().deploy
    assert (d.auto, d.hold_from, d.hold_to, d.force_marker, d.telegram) == (True, "09:00", "15:45", "[deploy now]", True)
    c = AppConfig()
    for bad in ({"hold_from": "9"}, {"hold_to": "25:00"}, {"hold_from": "16:00"}, {"hold_from": "15:45"}, {"hold_to": "9:7"}):
        with pytest.raises(ValueError):
            c.update_section("deploy", bad)
        assert (c.deploy.hold_from, c.deploy.hold_to) == ("09:00", "15:45")        # rolled back
    assert c.update_section("deploy", {"hold_from": "9:15"})["hold_from"] == "09:15"


def test_control_auto_off_is_never_allowed():
    c = AppConfig()
    c.deploy.auto = False
    for now in (TUE, SAT):
        out = deploy.control(c, now)
        assert out["allowed_now"] is False and out["enabled"] is False and out["why"] == "auto-deploy is off"


def test_control_trading_day_inside_the_window_holds():
    out = deploy.control(AppConfig(), TUE)
    assert out["allowed_now"] is False and out["why"] == "market open until 3:45 PM"
    assert set(out) >= {"enabled", "allowed_now", "why", "force_marker", "deployed"}
    assert out["force_marker"] == "[deploy now]" and out["deployed"] == "d883cfb0123456789"
    assert deploy.control(AppConfig(), TUE.replace(hour=9, minute=0))["allowed_now"] is False


def test_control_outside_the_window_and_on_closed_days_allows():
    c = AppConfig()
    assert deploy.control(c, TUE_LATE)["allowed_now"] is True
    assert deploy.control(c, TUE.replace(hour=8, minute=59))["allowed_now"] is True
    assert deploy.control(c, SAT)["allowed_now"] is True and deploy.control(c, SAT)["why"] == "not a trading day"
    assert deploy.control(c, XMAS)["allowed_now"] is True


def test_running_sha_falls_back_to_git_then_unknown(monkeypatch):
    monkeypatch.delenv("BP_GIT_SHA")
    monkeypatch.setattr(deploy.subprocess, "run", lambda *a, **kw: (_ for _ in ()).throw(OSError("no git")))
    assert deploy.running_sha() == "unknown"
    monkeypatch.setattr(deploy, "_sha", None)

    class R:
        returncode, stdout = 0, "abcdef1234\n"
    monkeypatch.setattr(deploy.subprocess, "run", lambda *a, **kw: R())
    assert deploy.running_sha() == "abcdef1234"


# --- state file + status ---------------------------------------------------------------------------------------------

def _state(path: Path, **kw) -> dict:
    path.write_text(json.dumps(kw))
    return kw


def _ev(seq, state, sha, at=TUE, **kw):
    return {"seq": seq, "at": at.isoformat(), "state": state, "sha": sha, **kw}


def test_read_state_missing_partial_full(tmp_path):
    p = tmp_path / "s.json"
    assert deploy.read_state(p) is None
    p.write_text('{"state": "idle", "seq": ')                                   # half written
    assert deploy.read_state(p) is None
    p.write_text("[1, 2]")
    assert deploy.read_state(p) is None
    full = _state(p, state="idle", seq=3, checked_at=TUE.isoformat(), local="d883cfb", events=[])
    assert deploy.read_state(p) == full


def test_status_without_a_state_file(tmp_path):
    out = deploy.status(AppConfig(), TUE, tmp_path / "none.json")
    assert out["state"] is None and out["timer_seen"] is False and out["tone"] == "warn"
    assert out["label"] == "timer not running" and "install_auto_update.sh" in out["timer_note"]
    assert out["lines"] == ["running d883cfb", "main: no check yet", "checks every 2 min · no check yet"]
    assert out["hold"] == "held 9:00 AM–3:45 PM on trading days" and out["events"] == []


def test_status_partial_file_is_not_a_crash(tmp_path):
    p = tmp_path / "s.json"
    _state(p, state="held")                                                      # no checked_at, no pending
    out = deploy.status(AppConfig(), TUE, p)
    assert out["timer_seen"] is False and out["lines"][1].startswith("main ahead:")


def test_status_full_file_timer_seen_by_age_and_12_hour_events(tmp_path):
    p = tmp_path / "s.json"
    dep = _ev(4, "deployed", "d883cfb0123456789", at=TUE.replace(hour=15, minute=46), subject="💡 Tips: cmp + wait", took_s=62)
    held = _ev(5, "held", "5fecd5c999", at=TUE.replace(hour=10), subject="₿ BTC alert", why="market open until 3:45 PM")
    _state(p, state="held", seq=9, checked_at=(TUE - timedelta(minutes=1)).isoformat(), pending="5fecd5c999",
           pending_subject="₿ BTC alert", why="market open until 3:45 PM", events=[dep, held])
    out = deploy.status(AppConfig(), TUE, p)
    assert out["timer_seen"] is True and out["tone"] == "warn" and out["label"] == "held"
    assert out["lines"] == ["running d883cfb · 💡 Tips: cmp + wait · deployed 3:46 PM (62 s)",
                            "main ahead: 5fecd5c · ₿ BTC alert · held until 3:45 PM (market open)",
                            "checks every 2 min · last 1 min ago"]
    assert [e["at"] for e in out["events"]] == ["10:00 AM, 1 Dec", "3:46 PM, 1 Dec"]      # newest first (by seq)
    assert out["events"][0] == {"seq": 5, "at": "10:00 AM, 1 Dec", "state": "held", "sha": "5fecd5c", "text": "₿ BTC alert"}
    old = deploy.status(AppConfig(), TUE + timedelta(minutes=6), p)
    assert old["timer_seen"] is False and old["label"] == "timer not running" and old["tone"] == "warn"


def test_status_tones(tmp_path):
    p = tmp_path / "s.json"
    fresh = TUE.isoformat()
    _state(p, state="idle", checked_at=fresh, local="d883cfb0123456789", subject="x")
    assert deploy.status(AppConfig(), TUE, p)["tone"] == "ok"
    assert deploy.status(AppConfig(), TUE, p)["lines"][1] == "main: level with the server"
    _state(p, state="rolled_back", checked_at=fresh, failed="20b58a0aaa", sha="d883cfb0123456789")
    s = deploy.status(AppConfig(), TUE, p)
    assert s["tone"] == "bad" and s["lines"][1] == "main ahead: 20b58a0 · failed · rolled back to d883cfb"
    _state(p, state="down", checked_at=fresh, failed="20b58a0aaa")
    assert deploy.status(AppConfig(), TUE, p)["tone"] == "bad"


def test_events_keep_only_the_last_20():
    st = {"events": [_ev(i, "held", f"{i:07d}") for i in range(1, 31)]}
    v = deploy.events_view(st)
    assert len(v) == 20 and v[0]["seq"] == 30 and v[-1]["seq"] == 11


# --- Telegram --------------------------------------------------------------------------------------------------------

def _notifier():
    tg = FakeTG()
    return Notifier(AlertsConfig(chat_id="42"), tg), tg


def test_notify_one_line_per_new_event_and_none_twice(tmp_path):
    p = tmp_path / "s.json"
    events = [_ev(1, "deploying", "20b58a0aaa"),
              _ev(2, "deployed", "20b58a0aaa", at=TUE.replace(hour=15, minute=46), subject="💡 Tips: cmp + wait", took_s=62),
              _ev(3, "rolled_back", "5fecd5cbbb", failed="5fecd5cbbb", rolled_to="20b58a0aaa", error="build failed: boom\nStep 2"),
              _ev(4, "down", "7777777ccc", failed="7777777ccc"),
              _ev(5, "no_app", "")]
    _state(p, state="down", seq=5, events=events)
    n, tg = _notifier()
    assert deploy.notify_new_events(AppConfig(), n, p) == 3
    assert [h for _, h in tg.sent] == ["🚀 deployed 20b58a0 · 💡 Tips: cmp + wait · 3:46 PM · 62 s",
                                       "⛔ deploy of 5fecd5c failed · rolled back to 20b58a0 · build failed: boom",
                                       "🔴 deploy of 7777777 failed and the rollback is not healthy · check the server"]
    assert deploy.notify_new_events(AppConfig(), n, p) == 0 and len(tg.sent) == 3
    events.append(_ev(6, "deployed", "8888888ddd", subject="fix & <b>", took_s=40))
    _state(p, state="deployed", seq=6, events=events)
    assert deploy.notify_new_events(AppConfig(), n, p) == 1
    assert tg.sent[-1][1] == "🚀 deployed 8888888 · fix &amp; &lt;b&gt; · 11:00 AM · 40 s"


def test_notify_held_once_per_sha(tmp_path):
    p = tmp_path / "s.json"
    why = "market open until 3:45 PM"
    events = [_ev(1, "held", "20b58a0aaa", subject="💡 Tips: x", why=why)]
    _state(p, events=events)
    n, tg = _notifier()
    deploy.notify_new_events(AppConfig(), n, p)
    events += [_ev(2, "deploying", "20b58a0aaa"), _ev(3, "held", "20b58a0aaa", subject="💡 Tips: x", why=why),
               _ev(4, "held", "5fecd5cbbb", subject="₿ y", why=why)]
    _state(p, events=events)
    deploy.notify_new_events(AppConfig(), n, p)
    assert [h for _, h in tg.sent] == ["⏸ deploy held until 3:45 PM (market open) · 20b58a0 · 💡 Tips: x",
                                       "⏸ deploy held until 3:45 PM (market open) · 5fecd5c · ₿ y"]


def test_notify_telegram_off_and_missing_file(tmp_path):
    p = tmp_path / "s.json"
    n, tg = _notifier()
    assert deploy.notify_new_events(AppConfig(), n, p) == 0                       # missing file: nothing
    _state(p, events=[_ev(1, "deployed", "20b58a0aaa", took_s=5)])
    c = AppConfig()
    c.deploy.telegram = False
    assert deploy.notify_new_events(c, n, p) == 0 and tg.sent == []
    c.deploy.telegram = True                                                       # turned back on: the old event stays unsent
    assert deploy.notify_new_events(c, n, p) == 0 and tg.sent == []
    p.write_text("{broken")
    assert deploy.notify_new_events(c, n, p) == 0


def test_notify_never_raises(tmp_path):
    p = tmp_path / "s.json"
    _state(p, events=[_ev(1, "deployed", "20b58a0aaa")])

    class Boom:
        def send(self, *a, **kw):
            raise RuntimeError("boom")
    assert deploy.notify_new_events(AppConfig(), Boom(), p) == 0


def test_scheduler_tick_sends_the_line(monkeypatch, tmp_path):
    from backend.alerts.jobs import Scheduler
    from tests.test_alerts import FakeState
    p = Path(os.environ["BP_DEPLOY_STATE"])
    _state(p, events=[_ev(1, "deployed", "20b58a0aaa", subject="s", took_s=9)])
    tg = FakeTG()
    st = FakeState()
    st.config.alerts.chat_id = "42"
    Scheduler(st, notifier_factory=lambda cfg: Notifier(cfg, tg)).tick(datetime(2026, 12, 5, 3, 7, tzinfo=IST))
    assert any(h.startswith("🚀 deployed 20b58a0") for _, h in tg.sent)


# --- routes ----------------------------------------------------------------------------------------------------------

@pytest.fixture
def api(monkeypatch, fake_kite, make_client):
    monkeypatch.setenv("BP_NO_SCHEDULER", "1")
    monkeypatch.setenv("BP_NO_CRYPTO", "1")
    monkeypatch.delenv("KITE_ACCESS_TOKEN", raising=False)
    monkeypatch.setenv("KITE_API_KEY", "key123")
    monkeypatch.setenv("KITE_API_SECRET", "sec")
    from fastapi.testclient import TestClient

    from backend import main
    client = make_client(fake_kite, history_years=1)
    client.config.access_token = ""
    monkeypatch.setattr(main, "KiteClient", lambda kc, ic: client)
    with TestClient(main.app) as tc:
        yield tc


def test_routes_control_status_and_settings(api):
    ctl = api.get("/api/deploy/control").json()
    assert set(ctl) >= {"enabled", "allowed_now", "why", "force_marker", "deployed"} and ctl["deployed"] == "d883cfb0123456789"
    st = api.get("/api/deploy").json()
    assert set(st) >= {"state", "control", "timer_seen", "hold", "lines", "events", "settings", "tone"}
    assert api.put("/api/deploy/settings", json={"hold_from": "9:5"}).status_code == 422
    assert api.put("/api/deploy/settings", json={"hold_from": "16:00"}).status_code == 422          # from ≥ to
    assert api.put("/api/deploy/settings", json={"hold_from": "15:45"}).status_code == 422
    assert api.put("/api/deploy/settings", json={}).status_code == 422
    r = api.put("/api/deploy/settings", json={"auto": False, "hold_from": "09:15", "hold_to": "15:30", "telegram": False})
    assert r.status_code == 200 and r.json()["settings"]["auto"] is False and r.json()["hold"] == "held 9:15 AM–3:30 PM on trading days"
    assert api.get("/api/config/deploy").json()["hold_to"] == "15:30"
    assert api.get("/api/deploy/control").json()["allowed_now"] is False
    from backend.config import load_config
    assert load_config().deploy.hold_from == "09:15"                               # saved like the other sections


# --- the script ------------------------------------------------------------------------------------------------------

NEEDS = [shutil.which(x) for x in ("bash", "flock", "git", "curl", "python3")]
script = pytest.mark.skipif(not all(NEEDS), reason="bash / flock / git / curl / python3 missing")

FAKE_DOCKER = """#!/bin/bash
echo "$1" >> "$FAKE_DIR/calls"
if [ "$1" = update ]; then
    if [ -e "$FAKE_DIR/fail_update" ]; then echo "build failed: boom"; exit 1; fi
    git pull -q --ff-only || exit 1
fi
exit 0
"""


class _Srv:
    """The app's two answers: /api/deploy/control (self.control) and /health (self.healthy)."""

    def __init__(self):
        self.control = {"enabled": True, "allowed_now": True, "why": "", "force_marker": "[deploy now]", "deployed": "x"}
        self.healthy = True
        srv = self

        class H(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path == "/api/deploy/control":
                    body, code = json.dumps(srv.control).encode(), 200
                elif self.path == "/health":
                    body, code = b'{"status": "ok"}', 200 if srv.healthy else 503
                else:
                    body, code = b"", 404
                self.send_response(code)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()


@pytest.fixture
def world(tmp_path):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "BP_"))}
    env.update(GIT_CONFIG_GLOBAL=str(tmp_path / "gitconfig"), GIT_CONFIG_NOSYSTEM="1", GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t",
               GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t", FAKE_DIR=str(tmp_path))
    (tmp_path / "gitconfig").write_text("[init]\n\tdefaultBranch = main\n[commit]\n\tgpgsign = false\n")

    def git(cwd, *a):
        return subprocess.run(["git", *a], cwd=cwd, env=env, check=True, capture_output=True, text=True).stdout.strip()
    seed, origin, app = tmp_path / "seed", tmp_path / "origin.git", tmp_path / "app"
    seed.mkdir()
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    git(seed, "init", "-q", "-b", "main")
    (seed / "f.txt").write_text("one\n")
    git(seed, "add", "f.txt")
    git(seed, "commit", "-q", "-m", "first")
    git(seed, "remote", "add", "origin", str(origin))
    git(seed, "push", "-q", "origin", "main")
    git(tmp_path, "clone", "-q", str(origin), str(app))
    (app / "deploy").mkdir()
    shutil.copy(SCRIPT, app / "deploy" / "auto_update.sh")
    fake = tmp_path / "fake_docker.sh"
    fake.write_text(FAKE_DOCKER)
    fake.chmod(0o755)
    srv = _Srv()
    env.update(AUTO_UPDATE_CONTROL_URL=f"http://127.0.0.1:{srv.port}/api/deploy/control",
               AUTO_UPDATE_HEALTH_URL=f"http://127.0.0.1:{srv.port}/health", AUTO_UPDATE_DOCKER=str(fake),
               AUTO_UPDATE_HEALTH_WAIT="2", AUTO_UPDATE_HEALTH_EVERY="1")

    class W:
        pass
    w = W()
    w.tmp, w.app, w.srv, w.env, w.git = tmp_path, app, srv, env, git
    w.first = git(app, "rev-parse", "HEAD")

    def push(msg="second"):
        (seed / "f.txt").write_text((seed / "f.txt").read_text() + msg + "\n")
        git(seed, "commit", "-qam", msg)
        git(seed, "push", "-q", "origin", "main")
        return git(seed, "rev-parse", "HEAD")
    w.push = push

    def run():
        r = subprocess.run(["bash", str(app / "deploy" / "auto_update.sh")], cwd=tmp_path, env=env, capture_output=True,
                           text=True, timeout=60)
        assert r.returncode == 0, r.stderr
        assert r.stdout == ""                                                       # nothing to stdout
        return r
    w.run = run
    w.state = lambda: json.loads((app / "data" / "auto_update.json").read_text())
    w.calls = lambda: (tmp_path / "calls").read_text().split() if (tmp_path / "calls").exists() else []
    yield w
    srv.httpd.shutdown()


@script
def test_script_level_is_idle(world):
    world.run()
    s = world.state()
    assert s["state"] == "idle" and s["local"] == world.first and s["seq"] == 1 and s["checked_at"] and s["events"] == []
    world.run()
    assert world.state()["seq"] == 2 and world.calls() == []


@script
def test_script_ahead_and_allowed_deploys(world):
    second = world.push("💡 Tips: cmp + wait")
    world.run()
    s = world.state()
    assert world.calls() == ["update"]
    assert s["state"] == "deployed" and s["sha"] == second and s["subject"] == "💡 Tips: cmp + wait" and isinstance(s["took_s"], int)
    assert [e["state"] for e in s["events"]] == ["deploying", "deployed"] and s["events"][-1]["sha"] == second
    assert world.git(world.app, "rev-parse", "HEAD") == second
    world.run()                                                                     # level now: idle, no new event
    assert world.state()["state"] == "idle" and len(world.state()["events"]) == 2 and world.calls() == ["update"]
    log = (world.app / "logs" / "auto_update.log").read_text()
    assert "deployed " + second in log and log.splitlines()[0][:4].isdigit()


@script
def test_script_ahead_and_held(world):
    world.srv.control.update(allowed_now=False, why="market open until 3:45 PM")
    second = world.push("₿ BTC alert")
    world.run()
    s = world.state()
    assert world.calls() == [] and s["state"] == "held" and s["pending"] == second and s["pending_subject"] == "₿ BTC alert"
    assert s["why"] == "market open until 3:45 PM" and world.git(world.app, "rev-parse", "HEAD") == world.first
    world.run()                                                                     # still held: one event per pending sha
    assert [e["state"] for e in world.state()["events"]] == ["held"]


@script
def test_script_force_marker_deploys_inside_the_hold(world):
    world.srv.control.update(allowed_now=False, why="market open until 3:45 PM")
    second = world.push("hotfix [deploy now]")
    world.run()
    assert world.calls() == ["update"] and world.state()["state"] == "deployed" and world.state()["sha"] == second


@script
def test_script_update_fails_rolls_back(world):
    (world.tmp / "fail_update").write_text("")
    second = world.push("broken")
    world.run()
    s = world.state()
    assert world.calls() == ["update", "rebuild"]
    assert s["state"] == "rolled_back" and s["failed"] == second and s["sha"] == world.first and "build failed: boom" in s["error"]
    assert world.git(world.app, "rev-parse", "HEAD") == world.first
    assert s["events"][-1]["rolled_to"] == world.first
    world.run()                                                                     # the same bad commit is not retried
    assert world.calls() == ["update", "rebuild"] and world.state()["state"] == "rolled_back"
    (world.tmp / "fail_update").unlink()
    third = world.push("fixed")                                                     # a new good commit deploys from detached HEAD
    world.run()
    assert world.state()["state"] == "deployed" and world.git(world.app, "rev-parse", "HEAD") == third


@script
def test_script_rollback_not_healthy_is_down(world):
    (world.tmp / "fail_update").write_text("")
    world.srv.healthy = False
    world.push("broken")
    world.run()
    assert world.state()["state"] == "down"


@script
def test_script_lock_held_exits_without_touching_anything(world):
    (world.app / "data").mkdir(exist_ok=True)
    world.push()
    with open(world.app / "data" / "auto_update.lock", "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        world.run()
    assert not (world.app / "data" / "auto_update.json").exists() and world.calls() == []


@script
def test_script_app_not_answering(world):
    world.push()
    world.srv.httpd.shutdown()
    world.srv.httpd.server_close()
    world.run()
    s = world.state()
    assert s["state"] == "no_app" and s["why"] == "app not answering" and world.calls() == []
    assert world.git(world.app, "rev-parse", "HEAD") == world.first
