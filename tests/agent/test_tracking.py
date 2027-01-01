"""Tracked time must match time worked. The clock is injected, so nothing here sleeps."""
import threading
from datetime import datetime, timedelta, timezone

import pytest

from tracker import controller as controller_module
from tracker.config import config
from tracker.controller import SessionController
from tracker.database import SessionLocal
from tracker.models import LocalActivitySample, LocalScreenshot, LocalSession, LocalWindow, SyncStatus

T0 = datetime(2026, 12, 7, 10, 0, tzinfo=timezone.utc)


class Sampler:
    def __init__(self):
        self.running, self.active = False, True

    def start(self):
        self.running = True

    def stop(self):
        self.running = False

    def flush(self):
        return {"keystrokes": 5 if self.active is True else 0, "mouse_clicks": 0,
                "scroll_clicks": 1 if self.active == "scroll" else 0,
                "mouse_distance_px": 50 if self.active == "move" else 0}


class Rig:
    def __init__(self, monkeypatch, tmp_path):
        self.now, self.states, self.prompts, self.shots = T0, [], 0, 0
        monkeypatch.setattr(config, "contract_id", "c")
        monkeypatch.setattr(config, "idle_timeout_min", 5)
        monkeypatch.setattr(config, "idle_autopause_sec", 120)
        monkeypatch.setattr(config, "spool_dir", str(tmp_path))
        monkeypatch.setattr(controller_module, "_now", lambda: self.now)
        monkeypatch.setattr(controller_module.sc, "capture", self.capture)
        monkeypatch.setattr(controller_module.random, "randint", lambda a, b: 300)
        self.during_capture = lambda: None
        self.c = SessionController(self.states.append, self.prompt, lambda path, wid: None)
        self.sampler = self.c._sampler = Sampler()

    def capture(self):
        self.shots += 1
        self.during_capture()
        return b"png", "sha", self.now

    def prompt(self):
        self.prompts += 1

    def run(self, minutes):
        for _ in range(int(minutes * 6)):
            self.now += timedelta(seconds=10)
            self.c._tick()


@pytest.fixture()
def rig(monkeypatch, tmp_path):
    return Rig(monkeypatch, tmp_path)


def _billed(status=SyncStatus.pending):
    """Minutes per closed window that will be uploaded."""
    with SessionLocal() as db:
        rows = db.query(LocalWindow).filter(
            LocalWindow.sync_status == status, LocalWindow.ended_at > LocalWindow.started_at,
        ).order_by(LocalWindow.started_at)
        return [(w.ended_at - w.started_at).total_seconds() / 60 for w in rows]


def test_continuous_work_is_billed_exactly(rig):
    rig.c.start_tracking()
    rig.run(25)
    rig.c.stop_tracking()
    assert _billed() == [10, 10, 5]
    assert rig.prompts == 0 and rig.shots == 3


def test_auto_pause_excludes_idle_time(rig):
    rig.c.start_tracking()
    rig.run(3)
    rig.sampler.active = False
    rig.run(8)
    assert rig.prompts == 1
    assert rig.states[-1] == "paused" and not rig.sampler.running
    assert _billed() == [3]


def test_idle_time_across_a_window_boundary_is_excluded(rig):
    rig.c.start_tracking()
    rig.run(8)
    rig.sampler.active = False
    rig.run(4)
    assert _billed() == [], "must not upload while the idle question is open"
    rig.run(4)
    assert rig.states[-1] == "paused"
    assert _billed() == [8]
    with SessionLocal() as db:
        assert db.query(LocalWindow).filter(LocalWindow.sync_status == SyncStatus.held).count() == 0


def test_confirming_keeps_the_idle_time(rig):
    rig.c.start_tracking()
    rig.run(8)
    rig.sampler.active = False
    rig.run(5.5)
    rig.c.confirm_still_working()
    rig.run(3)
    assert rig.states[-1] == "tracking"
    rig.c.stop_tracking()
    assert _billed() == [10, 6.5]


@pytest.mark.parametrize("end", ["pause", "stop_tracking"])
def test_ending_from_the_idle_prompt_excludes_idle_time(rig, end):
    rig.c.start_tracking()
    rig.run(3)
    rig.sampler.active = False
    rig.run(5.5)
    getattr(rig.c, end)()
    assert _billed() == [3]


def test_resuming_after_the_prompt_is_not_paused_again(rig):
    rig.c.start_tracking()
    rig.sampler.active = False
    rig.run(5.5)
    rig.c.pause()
    rig.sampler.active = True
    rig.c.start_tracking()
    rig.run(4)
    assert rig.states[-1] == "tracking"


def test_late_answer_after_auto_pause_changes_nothing(rig):
    rig.c.start_tracking()
    rig.run(3)
    rig.sampler.active = False
    rig.run(8)
    rig.c.confirm_still_working()
    rig.c.pause()
    assert rig.states == ["tracking", "paused"] and _billed() == [3]


@pytest.mark.parametrize("kind", ["scroll", "move"])
def test_reading_with_the_mouse_is_not_idle(rig, kind):
    rig.sampler.active = kind
    rig.c.start_tracking()
    rig.run(9)
    assert rig.prompts == 0


def test_manual_window_does_not_prompt(rig):
    rig.c.start_tracking()
    rig.c.set_manual_override("In a meeting")
    rig.sampler.active = False
    rig.run(9)
    assert rig.prompts == 0
    rig.run(1)
    assert _billed() == [10]


def test_sleep_is_not_billed(rig):
    rig.c.start_tracking()
    rig.run(4)
    rig.now += timedelta(hours=8)
    rig.c._tick()
    rig.run(3)
    rig.c.stop_tracking()
    assert _billed() == [4, 3]


def test_stopping_right_after_sleep_is_not_billed(rig):
    rig.c.start_tracking()
    rig.run(4)
    rig.now += timedelta(hours=8)
    rig.c.stop_tracking()
    assert _billed() == [4]


def test_no_screenshot_after_stop(rig):
    rig.c.start_tracking()
    rig.run(4)
    rig.c.stop_tracking()
    rig.run(20)
    assert rig.shots == 0


def test_screenshot_in_progress_is_discarded_when_stopped(rig, tmp_path):
    rig.c.start_tracking()
    rig.during_capture = rig.c.stop_tracking
    rig.run(6)
    with SessionLocal() as db:
        assert db.query(LocalScreenshot).count() == 0
    assert list(tmp_path.glob("*.png")) == []


def test_pause_and_resume_takes_one_screenshot_per_window(rig):
    rig.c.start_tracking()
    rig.run(1)
    rig.c.pause()
    rig.c.start_tracking()
    rig.run(9)
    assert rig.shots == 1


def test_shutdown_saves_the_window_and_ends_the_thread(rig):
    rig.c.start()
    rig.c.start_tracking()
    rig.now += timedelta(seconds=30)
    rig.c.shutdown()
    rig.c.join(5)
    assert not rig.c.is_alive() and not rig.sampler.running
    assert _billed() == [0.5]
    assert all(t.daemon for t in threading.enumerate() if t is not threading.main_thread())


def _crashed_window(started, samples, status=SyncStatus.pending):
    started = started.replace(tzinfo=None)
    with SessionLocal() as db:
        s = LocalSession(contract_id="c", started_at=started)
        db.add(s)
        db.flush()
        w = LocalWindow(session_id=s.id, contract_id="c", started_at=started, ended_at=started, sync_status=status)
        db.add(w)
        db.flush()
        for i in range(samples):
            db.add(LocalActivitySample(window_id=w.id, sample_index=i, keystrokes=150, mouse_clicks=0,
                                       scroll_clicks=0, mouse_distance_px=0,
                                       sampled_at=started + timedelta(minutes=i + 1)))
        db.commit()


def test_crashed_window_is_recovered_up_to_its_last_sample(rig):
    _crashed_window(T0 - timedelta(hours=1), samples=4)
    rig.c.recover()
    assert _billed() == [4]
    with SessionLocal() as db:
        assert db.query(LocalWindow).one().activity_level == 4


def test_old_or_deleted_windows_are_not_recovered(rig):
    """Recovering weeks-old time could change periods that were already invoiced."""
    _crashed_window(T0 - timedelta(days=4), samples=4)
    _crashed_window(T0 - timedelta(hours=1), samples=4, status=SyncStatus.deleted)
    rig.c.recover()
    assert _billed() == [] and _billed(SyncStatus.deleted) == []


def test_held_windows_are_released_after_a_crash(rig):
    rig.c.start_tracking()
    rig.run(8)
    rig.sampler.active = False
    rig.run(4)
    fresh = SessionController(lambda s: None, lambda: None, lambda p, w: None)
    fresh.recover()
    assert _billed() == [8]


def test_deleted_window_stays_deleted_when_it_closes(rig):
    rig.c.start_tracking()
    rig.run(2)
    with SessionLocal() as db:
        db.query(LocalWindow).one().sync_status = SyncStatus.deleted
        db.commit()
    rig.c.stop_tracking()
    assert _billed() == []
