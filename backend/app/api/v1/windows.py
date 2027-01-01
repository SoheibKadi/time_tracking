import uuid
from datetime import datetime, timedelta, timezone
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy.orm import Session

from app.deps import get_db, get_current_user
from app.models import User, WorkSession, TimeWindow, ActivitySample, WindowStatus, Contract
from app.schemas import WindowCreate, WindowOut, DisputeResolve
from app.ws import mark_updated

router = APIRouter(prefix="/windows", tags=["windows"])

# Clock corrections can make neighbouring windows overlap slightly. Refusing those
# would cost the worker a whole window, so only a real overlap is refused.
OVERLAP_TOLERANCE = timedelta(seconds=30)


def _find_repeat(body: WindowCreate, user: User, db: Session) -> Optional[TimeWindow]:
    """Return the window an earlier attempt of this upload created, if any."""
    if body.id:
        found = db.query(TimeWindow).filter(TimeWindow.id == body.id).first()
        if found:
            if found.session.worker_id != user.id or found.session_id != body.session_id:
                raise HTTPException(status_code=409, detail="Window id is already in use")
            return found
    # Older agents send no id, so an identical window counts as a repeat too
    return db.query(TimeWindow).filter(
        TimeWindow.session_id == body.session_id,
        TimeWindow.started_at == body.started_at,
        TimeWindow.ended_at == body.ended_at,
    ).first()


@router.post("", response_model=WindowOut, status_code=201)
def submit_window(
    body: WindowCreate,
    response: Response,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    session = db.query(WorkSession).filter(WorkSession.id == body.session_id, WorkSession.worker_id == user.id).first()
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")

    repeat = _find_repeat(body, user, db)
    if repeat:
        response.status_code = 200
        return repeat

    overlap = (
        db.query(TimeWindow)
        .join(WorkSession)
        .filter(
            WorkSession.worker_id == user.id,
            TimeWindow.status != WindowStatus.deleted,
            TimeWindow.started_at < body.ended_at - OVERLAP_TOLERANCE,
            TimeWindow.ended_at > body.started_at + OVERLAP_TOLERANCE,
        )
        .first()
    )
    if overlap:
        raise HTTPException(status_code=409, detail="This time overlaps a window that is already recorded")

    window = TimeWindow(
        id=body.id or uuid.uuid4(),
        session_id=body.session_id,
        started_at=body.started_at,
        ended_at=body.ended_at,
        activity_level=body.activity_level,
        is_manual=body.is_manual,
        manual_reason=body.manual_reason,
    )
    db.add(window)
    db.flush()

    for sample in body.activity_samples:
        db.add(ActivitySample(
            window_id=window.id,
            sample_index=sample.sample_index,
            keystrokes=sample.keystrokes,
            mouse_clicks=sample.mouse_clicks,
            scroll_clicks=sample.scroll_clicks,
            mouse_distance_px=sample.mouse_distance_px,
            sampled_at=sample.sampled_at,
        ))

    db.commit()
    db.refresh(window)

    # Signal WebSocket clients watching this contract's share link
    contract = db.query(Contract).filter(Contract.id == session.contract_id).first()
    if contract:
        mark_updated(str(contract.share_token))

    return window

@router.delete("/{window_id}", status_code=204)
def delete_window(
    window_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    window = (
        db.query(TimeWindow)
        .join(WorkSession)
        .filter(TimeWindow.id == window_id, WorkSession.worker_id == user.id)
        .first()
    )
    if not window:
        raise HTTPException(status_code=404, detail="Window not found")
    window.status = WindowStatus.deleted
    db.commit()
    return Response(status_code=204)


@router.get("/contract/{contract_id}", response_model=List[WindowOut])
def list_windows(
    contract_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return (
        db.query(TimeWindow)
        .join(WorkSession)
        .filter(WorkSession.contract_id == contract_id, WorkSession.worker_id == user.id)
        .order_by(TimeWindow.started_at.desc())
        .all()
    )


@router.patch("/{window_id}/dispute/resolve", response_model=WindowOut)
def resolve_dispute(
    window_id: uuid.UUID,
    body: DisputeResolve,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    window = (
        db.query(TimeWindow)
        .join(WorkSession)
        .filter(TimeWindow.id == window_id, WorkSession.worker_id == user.id)
        .first()
    )
    if not window:
        raise HTTPException(status_code=404, detail="Window not found")
    if window.status != WindowStatus.disputed:
        raise HTTPException(status_code=400, detail="Window is not in disputed state")

    window.status = WindowStatus.accepted_dispute if body.accept else WindowStatus.rejected_dispute
    window.resolved_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(window)
    return window
