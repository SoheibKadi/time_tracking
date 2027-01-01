import uuid
from datetime import datetime, timedelta, timezone
from typing import Annotated, Optional, List
from pydantic import AfterValidator, BaseModel, Field, model_validator

from app.models.window import WindowStatus


# Agent windows last 10 minutes; the margin covers late ticks and older agents,
# which could take a few minutes longer around an idle prompt.
MAX_WINDOW = timedelta(minutes=20)
CLOCK_SKEW = timedelta(minutes=5)


def _to_utc(value: datetime) -> datetime:
    """Older agents send UTC without an offset."""
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


UtcDatetime = Annotated[datetime, AfterValidator(_to_utc)]


class ActivitySampleIn(BaseModel):
    sample_index: int = Field(ge=0)
    keystrokes: int = Field(ge=0)
    mouse_clicks: int = Field(ge=0)
    scroll_clicks: int = Field(default=0, ge=0)
    mouse_distance_px: int = Field(ge=0)
    sampled_at: datetime


class ActivitySampleOut(ActivitySampleIn):
    id: uuid.UUID
    window_id: uuid.UUID

    model_config = {"from_attributes": True}


class WindowCreate(BaseModel):
    # Chosen by the agent so that repeating an upload cannot create a second window
    id: Optional[uuid.UUID] = None
    session_id: uuid.UUID
    started_at: UtcDatetime
    ended_at: UtcDatetime
    activity_level: Optional[int] = Field(default=None, ge=0, le=10)
    is_manual: bool = False
    manual_reason: Optional[str] = None
    activity_samples: List[ActivitySampleIn] = []

    @model_validator(mode="after")
    def _check(self):
        if self.ended_at <= self.started_at:
            raise ValueError("ended_at must be after started_at")
        if self.ended_at - self.started_at > MAX_WINDOW:
            raise ValueError(f"a window cannot be longer than {MAX_WINDOW}")
        if self.ended_at > datetime.now(timezone.utc) + CLOCK_SKEW:
            raise ValueError("a window cannot be in the future")
        if self.is_manual and not (self.manual_reason or "").strip():
            raise ValueError("a manual window needs a reason")
        return self


class WindowOut(BaseModel):
    id: uuid.UUID
    session_id: uuid.UUID
    started_at: datetime
    ended_at: datetime
    activity_level: Optional[int]
    is_manual: bool
    manual_reason: Optional[str]
    status: WindowStatus
    disputed_at: Optional[datetime]
    dispute_reason: Optional[str]
    resolved_at: Optional[datetime]

    model_config = {"from_attributes": True}


class DisputeRequest(BaseModel):
    reason: Optional[str] = None


class DisputeResolve(BaseModel):
    accept: bool   # True = accept dispute (exclude from billing), False = reject
