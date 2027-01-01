"""Sync must never lose or duplicate tracked time, whatever the network does."""
import json
import uuid
from datetime import datetime, timedelta

import httpx
import pytest

from tracker.database import SessionLocal
from tracker.models import LocalActivitySample, LocalScreenshot, LocalSession, LocalWindow, SyncStatus
from tracker.sync import SyncAgent

START = datetime(2026, 12, 7, 10, 0)


class Server:
    """Fake server. `fail` maps a path to a list of statuses/exceptions to return first."""

    def __init__(self):
        self.windows, self.sessions, self.screenshots, self.fail = [], [], 0, {}

    def __call__(self, request):
        path = request.url.path
        queued = self.fail.get(path)
        if queued:
            outcome = queued.pop(0)
            if isinstance(outcome, Exception):
                raise outcome
            if outcome is not None:
                return httpx.Response(outcome, json={"detail": "nope"})
        if path == "/v1/sessions":
            self.sessions.append(json.loads(request.content))
            return httpx.Response(201, json={"id": str(uuid.uuid4())})
        if path == "/v1/windows":
            self.windows.append(json.loads(request.content))
            return httpx.Response(201, json={"id": str(uuid.uuid4())})
        if path == "/v1/screenshots":
            self.screenshots += 1
            return httpx.Response(201, json={})
        return httpx.Response(200, json=[])


@pytest.fixture()
def server():
    return Server()


@pytest.fixture()
def problems():
    return []


@pytest.fixture()
def sync(server, problems, monkeypatch):
    agent = SyncAgent(on_problem=problems.append)
    monkeypatch.setattr(agent, "_client", lambda: httpx.Client(
        base_url="http://server.invalid", transport=httpx.MockTransport(server)))

    def run():
        try:
            agent._sync()
        except Exception as exc:
            return exc
    return run


def _session(active=True, remote="remote"):
    with SessionLocal() as db:
        s = LocalSession(contract_id="c", is_active=active, remote_session_id=remote, started_at=START)
        db.add(s)
        db.commit()
        return s.id


def _window(session_id, n=0, status=SyncStatus.pending):
    with SessionLocal() as db:
        start = START + timedelta(minutes=10 * n)
        w = LocalWindow(session_id=session_id, contract_id="c", started_at=start,
                        ended_at=start + timedelta(minutes=10), activity_level=5, sync_status=status)
        db.add(w)
        db.commit()
        return w.id


def _shot(window_id, tmp_path, captured_at=START):
    path = tmp_path / f"{window_id}.png"
    path.write_bytes(b"png")
    with SessionLocal() as db:
        db.add(LocalScreenshot(window_id=window_id, captured_at=captured_at, local_path=str(path), sha256="x"))
        db.commit()
    return path


def _statuses():
    with SessionLocal() as db:
        return [w.sync_status.value for w in db.query(LocalWindow).order_by(LocalWindow.started_at)]


def test_session_stopped_while_offline_is_uploaded(sync, server):
    sid = _session(active=False, remote=None)
    _window(sid, 0)
    _window(sid, 1)
    sync()
    assert server.sessions[0]["id"] == sid
    assert server.sessions[0]["started_at"] == "2026-12-07T10:00:00+00:00"
    assert _statuses() == ["uploaded", "uploaded"]


@pytest.mark.parametrize("status", [401, 408, 429, 500, 502, 503])
def test_temporary_error_is_retried(sync, server, status):
    _window(_session())
    server.fail["/v1/windows"] = [status]
    assert sync() is not None, "the caller must know, so that it backs off"
    assert _statuses() == ["pending"]
    sync()
    assert _statuses() == ["uploaded"]


def test_one_failing_window_does_not_block_the_others(sync, server):
    sid = _session()
    for n in range(3):
        _window(sid, n)
    server.fail["/v1/windows"] = [500]
    sync()
    assert _statuses() == ["pending", "uploaded", "uploaded"]


def test_timeout_does_not_resend_finished_windows(sync, server):
    sid = _session()
    ids = [_window(sid, n) for n in range(3)]
    server.fail["/v1/windows"] = [None, httpx.ReadTimeout("slow")]
    sync()
    assert _statuses() == ["uploaded", "pending", "pending"]
    sync()
    assert [w["id"] for w in server.windows] == ids


def test_times_are_sent_with_an_explicit_timezone(sync, server):
    _window(_session())
    sync()
    assert server.windows[0]["started_at"] == "2026-12-07T10:00:00+00:00"


@pytest.mark.parametrize("status", [404, 409, 422])
def test_refused_window_is_kept_and_reported(sync, server, problems, status):
    _window(_session())
    server.fail["/v1/windows"] = [status]
    sync()
    assert _statuses() == ["rejected"]
    assert "1" in problems[-1] and "refused" in problems[-1]


def test_refused_session_is_retried_and_reported(sync, server, problems):
    _window(_session(remote=None))
    server.fail["/v1/sessions"] = [400]
    sync()
    assert _statuses() == ["pending"]
    assert problems[-1]
    sync()
    assert _statuses() == ["uploaded"]
    assert problems[-1] is None


def test_expired_login_is_reported_and_loses_nothing(sync, server, problems, monkeypatch):
    _window(_session())
    server.fail["/v1/contracts"] = [401]
    monkeypatch.setattr("tracker.sync.httpx.post", lambda *a, **k: httpx.Response(401))
    sync()
    assert "log in" in problems[-1].lower()
    assert _statuses() == ["pending"]


def test_server_error_while_refreshing_login_is_not_a_login_problem(sync, server, problems, monkeypatch):
    server.fail["/v1/contracts"] = [401]
    monkeypatch.setattr("tracker.sync.httpx.post", lambda *a, **k: httpx.Response(503))
    assert sync() is not None
    assert not any(p and "log in" in p.lower() for p in problems)


def test_deleted_and_held_windows_are_not_uploaded(sync, server):
    sid = _session()
    _window(sid, 0, SyncStatus.deleted)
    _window(sid, 1, SyncStatus.held)
    sync()
    assert server.windows == []


def test_window_waits_until_its_screenshot_can_no_longer_be_deleted(sync, server, tmp_path):
    wid = _window(_session())
    _shot(wid, tmp_path, captured_at=datetime.utcnow())
    sync()
    assert server.windows == [] and _statuses() == ["pending"]
    with SessionLocal() as db:
        db.query(LocalScreenshot).one().captured_at = datetime.utcnow() - timedelta(minutes=2)
        db.commit()
    sync()
    assert _statuses() == ["uploaded"] and server.screenshots == 1


@pytest.mark.parametrize("status,kept", [(502, True), (409, False)])
def test_screenshot_retry(sync, server, tmp_path, status, kept):
    """502 is retried; 409 means an earlier attempt already arrived."""
    path = _shot(_window(_session()), tmp_path)
    server.fail["/v1/screenshots"] = [status]
    sync()
    assert path.exists() is kept
    sync()
    assert not path.exists()


def test_samples_are_uploaded(sync, server):
    wid = _window(_session())
    with SessionLocal() as db:
        db.add(LocalActivitySample(window_id=wid, sample_index=0, keystrokes=3, mouse_clicks=2,
                                   scroll_clicks=1, mouse_distance_px=9, sampled_at=START))
        db.commit()
    sync()
    assert server.windows[0]["activity_samples"][0]["scroll_clicks"] == 1


def test_long_outage_is_reported(problems):
    SyncAgent(on_problem=problems.append)._report_backlog()
    assert problems == []
    _window(_session())
    SyncAgent(on_problem=problems.append)._report_backlog()
    assert "not reaching the server" in problems[0]
