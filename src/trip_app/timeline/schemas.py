"""여행 타임라인의 공개 목록과 내부 커서 값."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, Field

from trip_app.decisions.schemas import DecisionView
from trip_app.games.schemas import GameResultSnapshot


class TimelineItem(BaseModel):
    id: UUID
    type: Literal["decision"]
    occurred_at: datetime
    created_at: datetime
    decision: DecisionView


class GameResultTimelineItem(BaseModel):
    id: UUID
    type: Literal["game_result"]
    occurred_at: datetime
    created_at: datetime
    game_result: GameResultSnapshot


class TimelinePage(BaseModel):
    items: list[Annotated[TimelineItem | GameResultTimelineItem, Field(discriminator="type")]]
    next_cursor: str | None


class TimelineCursor(BaseModel):
    trip_id: UUID
    occurred_at: AwareDatetime
    created_at: AwareDatetime
    id: UUID
