"""Session / window state machine for the agent."""
import logging
import random
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Optional

from tracker import screenshot as sc
from tracker.activity import ActivitySampler
from tracker.config import config
from tracker.database import SessionLocal
from tracker.models import LocalActivitySample, LocalScreenshot, LocalSession, LocalWindow, SyncStatus

logger = logging.getLogger(__name__)

TICK = 1                # seconds between state checks
SAMPLE_INTERVAL = 60    # seconds per activity sample
WINDOW_DURATION = 600   # 10 minutes per window
SLEEP_GAP = 60          # a longer pause between ticks means the computer slept
RECOVERY_LIMIT = timedelta(hours=72)  # SPEC §10: how long unsynced data is kept


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _naive(value: datetime) -> datetime:
    """SQLite returns UTC datetimes without a timezone."""
    return value.replace(tzinfo=None)


class SessionController(threading.Thread):
    """Drives the tracking loop in a background thread.

    Emits callbacks so the UI can react:
      on_state_change(state: str)   -- 'idle' | 'tracking' | 'paused'
      on_idle_prompt()              -- ask user if still working
      on_screenshot_captured(path)  -- show preview / grace-period dialog

    The UI and the loop both change the state, so every change holds `_lock`.
    """

    def __init__(
        self,
        on_state_change: Callable[[str], None],
        on_idle_prompt: Callable[[], None],
        on_screenshot_captured: Callable[[str, str], None],
    ):
        super().__init__(daemon=True, name="SessionController")
        self._on_state_change = on_state_change
        self._on_idle_prompt = on_idle_prompt
        self._on_screenshot_captured = on_screenshot_captured

        self._lock = threading.RLock()
        # Not `_stop`: that would replace an internal method of Thread
        self._stop_event = threading.Event()
        self._sampler = ActivitySampler()

        self._tracking = False
        self._session_id: Optional[str] = None
        self._window_id: Optional[str] = None
        self._window_start = self._last_tick = self._last_sample = self._last_active = _now()
        self._sample_index = 0
        self._is_manual = False
        self._screenshot_at: Optional[datetime] = None
        self._prompted_at: Optional[datetime] = None  # idle question is open since then
        self._holding = False  # closed windows are waiting for the idle question

    # ── public control API (called from UI thread) ────────────────────────────

    def recover(self) -> None:
        """Finish windows left open by a crash. Call once, before tracking starts."""
        with self._lock, SessionLocal() as db:
            unfinished = db.query(LocalWindow).filter(
                (LocalWindow.sync_status == SyncStatus.held)
                | ((LocalWindow.sync_status == SyncStatus.pending)
                   & (LocalWindow.ended_at <= LocalWindow.started_at)),
                LocalWindow.id != (self._window_id or ""),
            ).all()
            for w in unfinished:
                if w.started_at < _naive(_now() - RECOVERY_LIMIT):
                    logger.warning("Window from %s was never finished and is too old to recover", w.started_at)
                    continue
                samples = db.query(LocalActivitySample).filter(LocalActivitySample.window_id == w.id).all()
                # We cannot ask about idle time any more, so count up to the last activity
                times = [s.sampled_at for s in samples if w.is_manual or self._is_active(vars(s))]
                self._finish(db, w, max(times, default=w.started_at))
                logger.info("Recovered window %s – %s", w.started_at, w.ended_at)
            db.commit()

    def start_tracking(self) -> None:
        if not config.contract_id:
            raise RuntimeError("No contract configured")
        with self._lock:
            if self._tracking:
                return
            now = _now()
            self._ensure_session(now)
            self._start_window(now)
            self._last_tick = self._last_sample = self._last_active = now
            self._prompted_at = None
            self._sampler.flush()  # drop anything counted before this moment
            self._sampler.start()
            self._tracking = True
            self._on_state_change("tracking")

    def pause(self) -> None:
        with self._lock:
            if self._tracking:
                self._end_tracking()
                self._on_state_change("paused")

    def stop_tracking(self) -> None:
        with self._lock:
            if self._tracking:
                self._end_tracking()
            self._close_session()
            self._on_state_change("idle")

    def shutdown(self) -> None:
        """Save the current window and end the thread. Nothing is captured afterwards."""
        self.stop_tracking()
        self._stop_event.set()

    def confirm_still_working(self) -> None:
        """User responded 'yes' to idle prompt: the idle time counts."""
        with self._lock:
            if self._tracking:
                self._resolve_idle(_now())

    def set_manual_override(self, reason: str) -> None:
        """Mark the current window as manual."""
        with self._lock:
            if not self._window_id:
                return
            with SessionLocal() as db:
                w = db.get(LocalWindow, self._window_id)
                w.is_manual = True
                w.manual_reason = reason
                db.commit()
            self._is_manual = True
            self._resolve_idle(_now())

    # ── thread loop ───────────────────────────────────────────────────────────

    def run(self) -> None:
        while not self._stop_event.wait(TICK):
            try:
                self._tick()
            except Exception:
                logger.exception("Tracking step failed; trying again")

    def _tick(self) -> None:
        prompt = False
        screenshot_for = None
        with self._lock:
            if not self._tracking:
                return
            now = _now()
            if (now - self._last_tick).total_seconds() > SLEEP_GAP:
                self._split_after_sleep(now)
                return
            self._last_tick = now

            if (now - self._last_sample).total_seconds() >= SAMPLE_INTERVAL:
                sample = self._sampler.flush()
                self._save_sample(sample, now)
                self._last_sample = now
                # While the idle question is open only an answer counts (SPEC §8.4)
                if self._is_active(sample) and not self._prompted_at:
                    self._resolve_idle(now)
            if self._is_manual:
                self._last_active = now

            if self._prompted_at:
                if (now - self._prompted_at).total_seconds() >= config.idle_autopause_sec:
                    self.pause()
                    return
            elif (now - self._last_active).total_seconds() >= config.idle_timeout_min * 60:
                self._prompted_at = now
                prompt = True

            if self._screenshot_at and now >= self._screenshot_at:
                self._screenshot_at = None
                screenshot_for = self._window_id

            if (now - self._window_start).total_seconds() >= WINDOW_DURATION:
                self._roll_window(now)

        if prompt:
            self._on_idle_prompt()
        if screenshot_for:
            self._take_screenshot(screenshot_for)

    # ── state changes (all called with the lock held) ─────────────────────────

    @staticmethod
    def _is_active(sample) -> bool:
        return any(sample[k] for k in ("keystrokes", "mouse_clicks", "scroll_clicks", "mouse_distance_px"))

    def _resolve_idle(self, now: datetime) -> None:
        """The worker is active: keep everything recorded so far."""
        self._last_active = now
        self._prompted_at = None
        self._release_held()

    def _end_tracking(self) -> None:
        now = _now()
        slept = (now - self._last_tick).total_seconds() > SLEEP_GAP
        end = self._last_tick if slept else now
        sample = self._sampler.flush()
        self._sampler.stop()
        self._tracking = False
        if self._prompted_at:
            end = self._last_active  # the idle time was not confirmed
        elif self._is_active(sample):
            self._save_sample(sample, end)
        self._prompted_at = None
        self._release_held(end)
        self._close_window(end)

    def _split_after_sleep(self, now: datetime) -> None:
        """Close the window at the moment the computer went to sleep."""
        logger.info("No ticks between %s and %s; not counting that time", self._last_tick, now)
        if self._prompted_at:
            self.pause()
            return
        self._release_held()
        self._close_window(self._last_tick)
        self._sampler.flush()
        self._start_window(now)
        self._last_tick = self._last_sample = self._last_active = now

    def _roll_window(self, now: datetime) -> None:
        # If the worker may be idle, wait with the upload: this time may not count
        if (now - self._last_active).total_seconds() >= SAMPLE_INTERVAL:
            self._holding = True
        self._close_window(now, hold=self._holding)
        self._start_window(now)

    def _release_held(self, end: Optional[datetime] = None) -> None:
        """Let held windows upload, cut off at `end` if the idle time does not count."""
        if not self._holding:
            return
        self._holding = False
        with SessionLocal() as db:
            for w in db.query(LocalWindow).filter(LocalWindow.sync_status == SyncStatus.held):
                self._finish(db, w, min(w.ended_at, _naive(end)) if end else w.ended_at)
            db.commit()

    def _ensure_session(self, now: datetime) -> None:
        with SessionLocal() as db:
            active = db.query(LocalSession).filter(
                LocalSession.contract_id == config.contract_id,
                LocalSession.is_active.is_(True),
            ).first()
            if not active:
                active = LocalSession(contract_id=config.contract_id, started_at=now)
                db.add(active)
                db.commit()
            self._session_id = active.id

    def _start_window(self, now: datetime) -> None:
        with SessionLocal() as db:
            w = LocalWindow(
                session_id=self._session_id,
                contract_id=config.contract_id,
                started_at=now,
                ended_at=now,  # will be updated on close
            )
            db.add(w)
            db.commit()
            self._window_id = w.id
        self._window_start = now
        self._sample_index = 0
        self._is_manual = False
        self._screenshot_at = now + timedelta(seconds=random.randint(30, WINDOW_DURATION - 30))

    def _close_window(self, end: datetime, hold: bool = False) -> None:
        if not self._window_id:
            return
        with SessionLocal() as db:
            self._finish(db, db.get(LocalWindow, self._window_id), _naive(end), hold)
            db.commit()
        self._window_id = None
        self._screenshot_at = None

    def _finish(self, db, w: LocalWindow, end: datetime, hold: bool = False) -> None:
        w.ended_at = max(end, w.started_at)
        w.activity_level = self._compute_activity_level(w.id, db)
        if w.sync_status == SyncStatus.deleted:
            return
        w.sync_status = SyncStatus.held if hold else SyncStatus.pending
        if w.ended_at == w.started_at:  # nothing left to bill, so keep no screenshot either
            w.sync_status = SyncStatus.deleted
            for shot in db.query(LocalScreenshot).filter(LocalScreenshot.window_id == w.id):
                Path(shot.local_path).unlink(missing_ok=True)
                db.delete(shot)

    def _close_session(self) -> None:
        if not self._session_id:
            return
        with SessionLocal() as db:
            s = db.get(LocalSession, self._session_id)
            s.is_active = False
            s.ended_at = _now()
            db.commit()
        self._session_id = None

    def _save_sample(self, sample: dict, now: datetime) -> None:
        with SessionLocal() as db:
            db.add(LocalActivitySample(
                window_id=self._window_id,
                sample_index=self._sample_index,
                keystrokes=sample["keystrokes"],
                mouse_clicks=sample["mouse_clicks"],
                scroll_clicks=sample["scroll_clicks"],
                mouse_distance_px=sample["mouse_distance_px"],
                sampled_at=now,
            ))
            db.commit()
        self._sample_index += 1

    # ── screenshots ───────────────────────────────────────────────────────────

    def _take_screenshot(self, window_id: str) -> None:
        """Capture without the lock (it is slow), then keep it only if still tracking."""
        try:
            data, sha256, captured_at = sc.capture()
            with self._lock:
                if not self._tracking or self._window_id != window_id:
                    logger.info("Screenshot discarded: tracking ended during the capture")
                    return
                path = sc.save_to_spool(window_id, data)
                with SessionLocal() as db:
                    db.add(LocalScreenshot(
                        window_id=window_id,
                        captured_at=captured_at,
                        local_path=str(path),
                        sha256=sha256,
                    ))
                    db.commit()
            self._on_screenshot_captured(str(path), window_id)
        except Exception as exc:
            logger.error("Screenshot failed: %s", exc)

    def _compute_activity_level(self, window_id: str, db) -> int:
        samples = db.query(LocalActivitySample).filter(LocalActivitySample.window_id == window_id).all()
        total_keys = sum(s.keystrokes for s in samples)
        total_clicks = sum(s.mouse_clicks for s in samples)
        total_scroll = sum(s.scroll_clicks for s in samples)
        score = (total_keys + total_clicks * 5 + total_scroll * 2) / config.activity_scale_factor
        return max(0, min(10, round(score)))
