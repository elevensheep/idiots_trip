"""여행 타임라인의 공개 목록과 내부 커서 값."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel

from trip_app.decisions.schemas import DecisionView


class TimelineItem(BaseModel):
    id: UUID
    type: Literal["decision"]
    occurred_at: datetime
    created_at: datetime
    decision: DecisionView


class TimelinePage(BaseModel):
    items: list[TimelineItem]
    next_cursor: str | None


class TimelineCursor(BaseModel):
    trip_id: UUID
    occurred_at: AwareDatetime
    created_at: AwareDatetime
    id: UUID
