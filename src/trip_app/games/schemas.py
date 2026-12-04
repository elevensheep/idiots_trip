"""게임 원본과 후속 타임라인 기록이 공유하는 내부 스냅샷 계약."""

from enum import StrEnum
from typing import Annotated, Self
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, model_validator

from trip_app.meetings.schemas import Context, Purpose

NonEmptyText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class CandidateSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    candidate_id: UUID
    name: NonEmptyText


class RoundSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    round_id: UUID
    meeting_id: UUID
    trip_id: UUID
    recommendation_id: UUID
    context_version: int = Field(ge=1)
    purpose: Purpose
    custom_purpose: str | None = None
    constraints: str | None = None
    parent_round_id: UUID | None = None
    game_type: NonEmptyText
    rule_version: NonEmptyText
    participant_ids: tuple[UUID, ...] = Field(min_length=1)
    candidates: tuple[CandidateSnapshot, ...] = Field(min_length=1)

    def matches_context(self, context: Context, participant_ids: set[UUID]) -> bool:
        return (
            self.purpose == context.purpose
            and self.custom_purpose == context.custom_purpose
            and self.constraints == context.constraints
            and set(self.participant_ids) == participant_ids
        )

    @model_validator(mode="after")
    def validate_distinct_entries(self) -> Self:
        if len(set(self.participant_ids)) != len(self.participant_ids):
            raise ValueError("같은 참여자를 라운드에 중복 등록할 수 없습니다.")
        if len({candidate.candidate_id for candidate in self.candidates}) != len(self.candidates):
            raise ValueError("같은 후보를 라운드에 중복 등록할 수 없습니다.")
        return self


class CreateGameRound(BaseModel):
    model_config = ConfigDict(extra="forbid")

    round_id: UUID
    recommendation_id: UUID
    parent_round_id: UUID | None = None


Score = Annotated[int, Field(strict=True, ge=0, le=2)]


class SubmitGameInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scores: dict[UUID, Score] | None


class SubmissionStatus(StrEnum):
    PENDING = "pending"
    SUBMITTED = "submitted"
    ABSTAINED = "abstained"


class CandidateScore(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    candidate_id: UUID
    score: float = Field(allow_inf_nan=False)


class GameResultSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    round: RoundSnapshot
    completed_at: AwareDatetime
    scores: tuple[CandidateScore, ...] = Field(min_length=1)
    winning_candidate_ids: tuple[UUID, ...] = Field(min_length=1)
    participant_count: int = Field(ge=1)

    @property
    def is_tie(self) -> bool:
        return len(self.winning_candidate_ids) > 1

    @model_validator(mode="after")
    def validate_round_references(self) -> Self:
        candidate_ids = {candidate.candidate_id for candidate in self.round.candidates}
        score_ids = {score.candidate_id for score in self.scores}
        winner_ids = set(self.winning_candidate_ids)
        if score_ids != candidate_ids or len(score_ids) != len(self.scores):
            raise ValueError("라운드 후보마다 집계 점수가 하나씩 필요합니다.")
        if not winner_ids <= candidate_ids or len(winner_ids) != len(self.winning_candidate_ids):
            raise ValueError("결과 후보는 해당 라운드의 서로 다른 후보여야 합니다.")
        if self.participant_count > len(self.round.participant_ids):
            raise ValueError("실제 참여 인원이 라운드의 참여 대상 수를 초과할 수 없습니다.")
        return self
