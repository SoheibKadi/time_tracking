"""The server must never bill the same time twice or accept impossible windows."""
import uuid
from datetime import datetime, timedelta, timezone

import pytest

START = datetime(2026, 12, 7, 10, 0, tzinfo=timezone.utc)


def _payload(session, start=START, minutes=10, **extra):
    return {
        "session_id": session["id"],
        "started_at": start.isoformat(),
        "ended_at": (start + timedelta(minutes=minutes)).isoformat(),
        "activity_level": 5,
        **extra,
    }


def _windows(client, contract, headers):
    return client.get(f"/v1/windows/contract/{contract['id']}", headers=headers).json()


def _post(client, headers, payload):
    return client.post("/v1/windows", headers=headers, json=payload)


def test_repeating_an_upload_returns_the_same_window(client, contract, session_obj, worker_headers):
    payload = _payload(session_obj, id=str(uuid.uuid4()))
    first, second = (_post(client, worker_headers, payload) for _ in range(2))
    assert (first.status_code, second.status_code) == (201, 200)
    assert first.json()["id"] == second.json()["id"] == payload["id"]
    assert len(_windows(client, contract, worker_headers)) == 1


def test_repeat_without_id_from_an_older_agent_is_not_billed_twice(client, contract, session_obj, worker_headers):
    for _ in range(2):
        assert _post(client, worker_headers, _payload(session_obj)).status_code in (200, 201)
    assert len(_windows(client, contract, worker_headers)) == 1


def test_repeat_does_not_restore_a_deleted_window(client, contract, session_obj, worker_headers):
    payload = _payload(session_obj, id=str(uuid.uuid4()))
    _post(client, worker_headers, payload)
    client.delete(f"/v1/windows/{payload['id']}", headers=worker_headers)
    assert _post(client, worker_headers, payload).json()["status"] == "deleted"


def test_window_id_of_another_worker_is_refused(client, session_obj, worker_headers, worker2_headers):
    payload = _payload(session_obj, id=str(uuid.uuid4()))
    _post(client, worker_headers, payload)
    c2 = client.post("/v1/contracts", headers=worker2_headers,
                     json={"title": "Other", "hourly_rate": 1, "client": {"name": "x"}}).json()
    s2 = client.post("/v1/sessions", headers=worker2_headers, json={"contract_id": c2["id"]}).json()
    assert _post(client, worker2_headers, {**payload, "session_id": s2["id"]}).status_code == 409


def test_overlapping_window_is_refused(client, session_obj, worker_headers):
    _post(client, worker_headers, _payload(session_obj))
    overlap = _payload(session_obj, start=START + timedelta(minutes=5))
    assert _post(client, worker_headers, overlap).status_code == 409


def test_adjacent_and_slightly_overlapping_windows_are_accepted(client, session_obj, worker_headers):
    """A small clock correction must not cost the worker a whole window."""
    _post(client, worker_headers, _payload(session_obj))
    slightly = START + timedelta(minutes=9, seconds=45)
    assert _post(client, worker_headers, _payload(session_obj, start=slightly)).status_code == 201
    after = slightly + timedelta(minutes=10)
    assert _post(client, worker_headers, _payload(session_obj, start=after)).status_code == 201


@pytest.mark.parametrize("change", [
    {"minutes": -10},
    {"minutes": 0},
    {"minutes": 48 * 60},
    {"start": datetime(2090, 1, 1, tzinfo=timezone.utc)},
    {"activity_level": 11},
    {"activity_level": -1},
    {"is_manual": True},
    {"is_manual": True, "manual_reason": "  "},
    {"activity_samples": [{"sample_index": 0, "keystrokes": -1, "mouse_clicks": 0,
                           "mouse_distance_px": 0, "sampled_at": START.isoformat()}]},
])
def test_impossible_windows_are_refused(client, contract, session_obj, worker_headers, change):
    assert _post(client, worker_headers, _payload(session_obj, **change)).status_code == 422
    assert _windows(client, contract, worker_headers) == []


def test_offsets_are_converted_to_utc(client, session_obj, worker_headers):
    """10:00+02:00 is 08:00 UTC, so it does not overlap 10:00 UTC."""
    _post(client, worker_headers, _payload(session_obj))
    local = START.replace(tzinfo=timezone(timedelta(hours=2)))
    assert _post(client, worker_headers, _payload(session_obj, start=local)).status_code == 201


def test_repeating_a_session_upload_keeps_one_session_and_its_start(client, contract, worker_headers):
    body = {"id": str(uuid.uuid4()), "contract_id": contract["id"], "started_at": START.isoformat()}
    first = client.post("/v1/sessions", headers=worker_headers, json=body)
    second = client.post("/v1/sessions", headers=worker_headers, json=body)
    assert (first.status_code, second.status_code) == (201, 200)
    assert first.json()["id"] == second.json()["id"] == body["id"]
    assert first.json()["started_at"].startswith("2026-12-07T10:00:00")
    assert len(client.get(f"/v1/sessions/contract/{contract['id']}", headers=worker_headers).json()) == 1
