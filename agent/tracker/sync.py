"""HTTP sync agent: uploads pending windows and screenshots to the backend."""
import logging
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Optional

import httpx

from tracker.config import config
from tracker.database import SessionLocal
from tracker.models import LocalActivitySample, LocalScreenshot, LocalSession, LocalWindow, SyncStatus

logger = logging.getLogger(__name__)

_RETRY_INTERVAL = 300   # seconds between sync attempts
_MAX_BACKOFF = 3600
_BACKLOG_WARNING = timedelta(hours=1)

# The worker can delete a screenshot for 60 seconds, which also drops its window.
# Wait a little longer than that before uploading either of them.
_UPLOAD_DELAY = timedelta(seconds=75)

# The server understood the request and will never accept it. Anything else
# (timeouts, 401, 429, 5xx, ...) is temporary, so the data stays pending.
_REFUSED = {400, 404, 409, 422}


class TemporaryError(Exception):
    """Something was not uploaded and must be tried again later."""


def _utc(value: datetime) -> str:
    """SQLite drops the timezone; all local times are UTC."""
    return value.replace(tzinfo=timezone.utc).isoformat()


def _reason(response: httpx.Response) -> str:
    try:
        detail = response.json()["detail"]
        return detail if isinstance(detail, str) else detail[0]["msg"]
    except Exception:
        return f"error {response.status_code}"


class SyncAgent(threading.Thread):
    """Uploads local data. `on_problem` gets a message for the worker, or None when solved."""

    def __init__(self, on_problem: Callable[[Optional[str]], None] = lambda message: None):
        super().__init__(daemon=True, name="SyncAgent")
        self._stop_event = threading.Event()
        self._backoff = _RETRY_INTERVAL
        self._on_problem = on_problem
        self._problem: Optional[str] = None

    def stop(self) -> None:
        self._stop_event.set()

    def run(self) -> None:
        while not self._stop_event.is_set():
            try:
                self._sync()
                self._backoff = _RETRY_INTERVAL
            except Exception as exc:
                logger.warning("Sync error: %s", exc)
                self._backoff = min(self._backoff * 2, _MAX_BACKOFF)
                self._report_backlog()
            self._stop_event.wait(self._backoff)

    # ── internal ──────────────────────────────────────────────────────────────

    def _report(self, message: Optional[str]) -> None:
        if message != self._problem:
            self._problem = message
            if message:
                logger.warning("%s", message)
            self._on_problem(message)

    def _report_backlog(self) -> None:
        """Being offline for a while is normal; tell the worker when it lasts."""
        limit = datetime.now(timezone.utc).replace(tzinfo=None) - _BACKLOG_WARNING
        with SessionLocal() as db:
            waiting = db.query(LocalWindow).filter(
                LocalWindow.sync_status == SyncStatus.pending,
                LocalWindow.ended_at > LocalWindow.started_at,
                LocalWindow.ended_at < limit,
            ).count()
        if waiting:
            self._report("Tracked time is not reaching the server. It is saved here and will be uploaded later.")

    def _client(self) -> httpx.Client:
        return httpx.Client(
            base_url=config.server_url,
            headers={"Authorization": f"Bearer {config.access_token}"},
            timeout=30,
        )

    def _refresh_token_if_needed(self, client: httpx.Client) -> bool:
        resp = client.get("/v1/contracts")
        if resp.status_code != 401:
            return True
        # Try refreshing
        r = httpx.post(
            f"{config.server_url}/v1/auth/refresh",
            json={"refresh_token": config.refresh_token},
            timeout=15,
        )
        if r.status_code == 200:
            data = r.json()
            config.access_token = data["access_token"]
            config.refresh_token = data["refresh_token"]
            config.save()
            client.headers["Authorization"] = f"Bearer {config.access_token}"
            return True
        if r.status_code in (401, 403, 422):
            return False
        raise TemporaryError(f"could not refresh the login: error {r.status_code}")

    def _sync(self) -> None:
        with self._client() as client:
            if not self._refresh_token_if_needed(client):
                self._report("Your login has expired. Log in again to upload your tracked time.")
                return
            self._sync_blocklist(client)
            problems: list[str] = []
            failures = [
                *self._sync_sessions(client, problems),
                *self._sync_windows(client, problems),
                *self._sync_screenshots(client, problems),
            ]
        if problems:
            self._report(problems[0])
        elif not failures:
            self._report(None)
        if failures:
            raise TemporaryError("; ".join(failures))

    def _sync_blocklist(self, client: httpx.Client) -> None:
        try:
            r = client.get("/v1/blocklist")
            if r.status_code == 200:
                from tracker.blocklist import blocklist
                patterns = [item["pattern"] for item in r.json()]
                blocklist.update(patterns)
        except Exception as exc:
            logger.debug("Blocklist sync failed: %s", exc)

    # Each result is committed as soon as the server confirms it, so an error later
    # in the batch cannot undo it. Each method returns its temporary failures.

    def _sync_sessions(self, client: httpx.Client, problems: list[str]) -> list[str]:
        failures = []
        with SessionLocal() as db:
            for s in db.query(LocalSession).filter(LocalSession.remote_session_id.is_(None)).all():
                r = client.post("/v1/sessions", json={
                    "id": s.id, "contract_id": s.contract_id, "started_at": _utc(s.started_at),
                })
                if r.status_code in (200, 201):
                    s.remote_session_id = r.json()["id"]
                    db.commit()
                elif r.status_code in _REFUSED:
                    # Can be solved, e.g. by reactivating the contract, so keep trying
                    problems.append(f"The server refused a work session ({_reason(r)}). "
                                    "Its time is saved here but not billed.")
                else:
                    failures.append(f"session: error {r.status_code}")
        return failures

    def _sync_windows(self, client: httpx.Client, problems: list[str]) -> list[str]:
        failures, refused, reason = [], 0, ""
        deletable_after = datetime.now(timezone.utc).replace(tzinfo=None) - _UPLOAD_DELAY
        with SessionLocal() as db:
            still_deletable = db.query(LocalScreenshot.window_id).filter(
                LocalScreenshot.captured_at > deletable_after)
            pending = (
                db.query(LocalWindow, LocalSession.remote_session_id)
                .join(LocalSession, LocalSession.id == LocalWindow.session_id)
                .filter(
                    LocalSession.remote_session_id.is_not(None),
                    LocalWindow.sync_status == SyncStatus.pending,
                    LocalWindow.ended_at > LocalWindow.started_at,  # only closed windows
                    LocalWindow.id.not_in(still_deletable),
                )
                .order_by(LocalWindow.started_at)
                .all()
            )
            for w, remote_session_id in pending:
                samples = db.query(LocalActivitySample).filter(LocalActivitySample.window_id == w.id).all()
                r = client.post("/v1/windows", json={
                    "id": w.id,
                    "session_id": remote_session_id,
                    "started_at": _utc(w.started_at),
                    "ended_at": _utc(w.ended_at),
                    "activity_level": w.activity_level,
                    "is_manual": w.is_manual,
                    "manual_reason": w.manual_reason,
                    "activity_samples": [
                        {
                            "sample_index": s.sample_index,
                            "keystrokes": s.keystrokes,
                            "mouse_clicks": s.mouse_clicks,
                            "scroll_clicks": s.scroll_clicks,
                            "mouse_distance_px": s.mouse_distance_px,
                            "sampled_at": _utc(s.sampled_at),
                        }
                        for s in samples
                    ],
                })
                if r.status_code in (200, 201):
                    w.remote_id = r.json()["id"]
                    w.sync_status = SyncStatus.uploaded
                elif r.status_code in _REFUSED:
                    w.sync_status = SyncStatus.rejected
                    refused, reason = refused + 1, _reason(r)
                    logger.warning("Window %s was refused: %s", w.id, reason)
                else:
                    failures.append(f"window: error {r.status_code}")
                db.commit()
        if refused:
            problems.append(f"{refused} time window(s) were refused by the server and are not billed: {reason}")
        return failures

    def _sync_screenshots(self, client: httpx.Client, problems: list[str]) -> list[str]:
        failures = []
        with SessionLocal() as db:
            pending = (
                db.query(LocalScreenshot, LocalWindow.remote_id)
                .join(LocalWindow, LocalWindow.id == LocalScreenshot.window_id)
                .filter(LocalScreenshot.sync_status == SyncStatus.pending, LocalWindow.remote_id.is_not(None))
                .all()
            )
            for s, remote_window_id in pending:
                path = Path(s.local_path)
                if not path.exists():
                    s.sync_status = SyncStatus.rejected
                    db.commit()
                    problems.append("A screenshot file is missing and could not be uploaded.")
                    continue
                with open(path, "rb") as f:
                    r = client.post(
                        "/v1/screenshots",
                        data={"window_id": remote_window_id, "captured_at": _utc(s.captured_at)},
                        files={"file": ("screenshot.png", f, "image/png")},
                    )
                if r.status_code in (201, 409):  # 409: an earlier attempt already arrived
                    s.sync_status = SyncStatus.uploaded
                    db.commit()
                    path.unlink(missing_ok=True)
                elif r.status_code in _REFUSED:
                    s.sync_status = SyncStatus.rejected
                    db.commit()
                    problems.append(f"The server refused a screenshot: {_reason(r)}")
                else:
                    failures.append(f"screenshot: error {r.status_code}")
        return failures
