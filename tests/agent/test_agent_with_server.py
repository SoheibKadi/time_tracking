"""The real agent sync against the real API: both sides must agree."""
from contextlib import contextmanager
from datetime import datetime, timedelta

from tracker.database import SessionLocal
from tracker.models import LocalActivitySample, LocalSession, LocalWindow, SyncStatus
from tracker.sync import SyncAgent


def test_offline_work_arrives_once_even_if_the_reply_is_lost(client, db, contract, worker_headers, monkeypatch):
    start = datetime(2026, 12, 7, 10, 0)
    with SessionLocal() as local:
        s = LocalSession(contract_id=contract["id"], is_active=False, started_at=start)
        local.add(s)
        local.flush()
        for n in range(2):
            at = start + timedelta(minutes=10 * n)
            w = LocalWindow(session_id=s.id, contract_id=contract["id"], started_at=at,
                            ended_at=at + timedelta(minutes=10), activity_level=5)
            local.add(w)
            local.flush()
            local.add(LocalActivitySample(window_id=w.id, sample_index=0, keystrokes=1, mouse_clicks=2,
                                          scroll_clicks=3, mouse_distance_px=4, sampled_at=at))
        local.commit()

    client.headers.update(worker_headers)

    @contextmanager
    def connection():
        yield client

    agent = SyncAgent()
    monkeypatch.setattr(agent, "_client", connection)
    agent._sync()

    # Forget everything the server confirmed, as if every reply had been lost
    with SessionLocal() as local:
        local.query(LocalSession).one().remote_session_id = None
        for w in local.query(LocalWindow):
            w.sync_status, w.remote_id = SyncStatus.pending, None
        local.commit()
    agent._sync()

    windows = client.get(f"/v1/windows/contract/{contract['id']}").json()
    assert len(windows) == 2
    invoice = client.post("/v1/invoices", json={
        "contract_id": contract["id"], "period_start": "2026-12-07", "period_end": "2026-12-07"}).json()
    assert invoice["total_hours"] == 0.33
    from app.models import ActivitySample
    assert [s.scroll_clicks for s in db.query(ActivitySample)] == [3, 3]
