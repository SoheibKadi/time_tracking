"""Suite C — SessionController pure logic (5 tests)."""
from unittest.mock import MagicMock

import pytest

from tracker.controller import SessionController
from tracker.config import config
from tracker.database import SessionLocal
from tracker.models import LocalWindow


def _controller():
    """A SessionController without a running thread."""
    return SessionController(lambda state: None, lambda: None, lambda path, window_id: None)


def test_activity_level_formula():
    c = _controller()
    mock_db = MagicMock()
    # 1050 keystrokes, 0 clicks: score = 1050 / 150 = 7.0
    sample = MagicMock()
    sample.keystrokes = 1050
    sample.mouse_clicks = 0
    sample.scroll_clicks = 0
    mock_db.query.return_value.filter.return_value.all.return_value = [sample]
    result = c._compute_activity_level("test-id", mock_db)
    assert result == 7


def test_activity_level_max_clamp():
    c = _controller()
    mock_db = MagicMock()
    # Very high: 3000 keystrokes → score = 20 → clamped to 10
    sample = MagicMock(keystrokes=3000, mouse_clicks=0, scroll_clicks=0)
    mock_db.query.return_value.filter.return_value.all.return_value = [sample]
    assert c._compute_activity_level("x", mock_db) == 10


def test_activity_level_zero():
    c = _controller()
    mock_db = MagicMock()
    sample = MagicMock(keystrokes=0, mouse_clicks=0, scroll_clicks=0)
    mock_db.query.return_value.filter.return_value.all.return_value = [sample]
    assert c._compute_activity_level("x", mock_db) == 0


def test_activity_level_counts_clicks_and_scroll():
    c = _controller()
    mock_db = MagicMock()
    # 150 keys + 60 clicks * 5 + 75 scrolls * 2 = 600 -> 600 / 150 = 4
    sample = MagicMock(keystrokes=150, mouse_clicks=60, scroll_clicks=75)
    mock_db.query.return_value.filter.return_value.all.return_value = [sample]
    assert c._compute_activity_level("x", mock_db) == 4


def test_tests_do_not_use_the_real_database():
    from tracker import database
    assert "agent-tests-" in str(database._DB_PATH)


def test_start_requires_contract_id(monkeypatch):
    monkeypatch.setattr(config, "contract_id", "")
    c = _controller()
    with pytest.raises(RuntimeError, match="No contract configured"):
        c.start_tracking()


def test_manual_override_sets_flag(monkeypatch):
    monkeypatch.setattr(config, "contract_id", "c")
    c = _controller()
    c._sampler = MagicMock()
    c._sampler.flush.return_value = dict.fromkeys(
        ("keystrokes", "mouse_clicks", "scroll_clicks", "mouse_distance_px"), 0)
    c.start_tracking()
    c.set_manual_override("Watching a tutorial")
    with SessionLocal() as db:
        window = db.query(LocalWindow).one()
        assert window.is_manual is True
        assert window.manual_reason == "Watching a tutorial"
