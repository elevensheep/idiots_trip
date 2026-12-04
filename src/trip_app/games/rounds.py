"""게임 서비스가 그래프에 제공하는 라운드 상태와 조회 계약."""

from enum import StrEnum
from typing import Protocol, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, model_validator

from trip_app.core.exceptions import GameRoundMismatchError
from trip_app.games.schemas import GameResultSnapshot, RoundSnapshot, SubmissionStatus


class GameRoundStatus(StrEnum):
    OPEN = "open"
    COMPLETED = "completed"
    INVALIDATED = "invalidated"


class GameRoundProgress(BaseModel):
    """참여자 입력을 처리한 게임 서비스의 라운드 조회 결과."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    round: RoundSnapshot
    status: GameRoundStatus
    result: GameResultSnapshot | None = None

    @model_validator(mode="after")
    def validate_result(self) -> Self:
        if self.status == GameRoundStatus.COMPLETED:
            if self.result is None or self.result.round != self.round:
                raise ValueError("완료된 라운드는 동일한 라운드의 확정 결과가 필요합니다.")
        elif self.result is not None:
            raise ValueError("확정 결과는 완료된 라운드에만 포함할 수 있습니다.")
        return self


class GameRoundGateway(Protocol):
    """서버의 게임 서비스에서 라운드를 준비하고 저장된 상태를 조회한다."""

    async def ensure_round(self, round_snapshot: RoundSnapshot) -> None:
        """같은 ID와 스냅샷의 재호출은 멱등하게 처리하고, 스냅샷 충돌은 거절한다."""
        ...

    async def get_round(self, round_id: UUID) -> GameRoundProgress | None:
        """저장된 라운드 상태와 확정 결과를 반환한다."""
        ...


class GameRoundView(GameRoundProgress):
    submission_status: SubmissionStatus | None
    participant_statuses: dict[UUID, SubmissionStatus]
    outcome: str
    selected_candidate_id: UUID | None


class StoredRoundGateway:
    """요청 트랜잭션에서 읽은 라운드를 그래프의 별도 task에 전달한다."""

    def __init__(self, progress: GameRoundProgress):
        self.progress = progress

    async def ensure_round(self, round_snapshot: RoundSnapshot) -> None:
        if self.progress.round != round_snapshot:
            raise GameRoundMismatchError("요청한 게임 라운드와 저장된 정보가 일치하지 않습니다.")

    async def get_round(self, round_id: UUID) -> GameRoundProgress | None:
        if self.progress.round.round_id == round_id:
            return self.progress
        return None
