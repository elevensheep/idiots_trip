"""후보 확정과 저장된 최종 결정의 공개 계약."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from trip_app.meetings.schemas import Purpose


class ConfirmDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_id: UUID
    candidate_id: UUID
    game_round_id: UUID | None = None


class DecisionView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    meeting_id: UUID
    trip_id: UUID
    run_id: UUID
    candidate_id: UUID
    game_round_id: UUID | None
    decided_by: UUID
    purpose: Purpose
    title: str
    source_url: str
    retrieved_at: datetime
    decided_at: datetime
