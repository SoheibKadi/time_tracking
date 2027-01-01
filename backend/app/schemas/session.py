import uuid
from datetime import datetime, timezone
from typing import Optional
from pydantic import BaseModel, field_validator

from app.schemas.window import CLOCK_SKEW, UtcDatetime


class SessionCreate(BaseModel):
    # Both are sent by the agent: the id makes repeats safe, and started_at is
    # the real start, which may be long before an offline agent reconnects.
    id: Optional[uuid.UUID] = None
    contract_id: uuid.UUID
    started_at: Optional[UtcDatetime] = None
    memo: Optional[str] = None

    @field_validator("started_at")
    @classmethod
    def _not_in_the_future(cls, value):
        if value and value > datetime.now(timezone.utc) + CLOCK_SKEW:
            raise ValueError("a session cannot start in the future")
        return value


class SessionUpdate(BaseModel):
    action: str   # "pause" | "stop"
    memo: Optional[str] = None


class SessionOut(BaseModel):
    id: uuid.UUID
    contract_id: uuid.UUID
    started_at: datetime
    ended_at: Optional[datetime]
    memo: Optional[str]

    model_config = {"from_attributes": True}
