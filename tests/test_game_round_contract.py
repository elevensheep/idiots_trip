"""게임 서비스가 그래프에 전달할 상태와 결과의 유효성을 확인한다."""

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from pydantic import ValidationError

from trip_app.games.rounds import GameRoundProgress, GameRoundStatus
from trip_app.games.schemas import (
    CandidateScore,
    CandidateSnapshot,
    GameResultSnapshot,
    RoundSnapshot,
)


@pytest.fixture
def finished_result() -> GameResultSnapshot:
    candidate = CandidateSnapshot(candidate_id=uuid4(), name="후보")
    round_snapshot = RoundSnapshot(
        round_id=uuid4(),
        meeting_id=uuid4(),
        trip_id=uuid4(),
        recommendation_id=uuid4(),
        context_version=1,
        purpose="restaurant",
        game_type="score",
        rule_version="v1",
        participant_ids=(uuid4(),),
        candidates=(candidate,),
    )
    return GameResultSnapshot(
        round=round_snapshot,
        completed_at=datetime.now(UTC),
        scores=(CandidateScore(candidate_id=candidate.candidate_id, score=1),),
        winning_candidate_ids=(candidate.candidate_id,),
        participant_count=1,
    )


def test_completed_game_progress_round_trips(finished_result):
    progress = GameRoundProgress(
        round=finished_result.round,
        status=GameRoundStatus.COMPLETED,
        result=finished_result,
    )

    assert GameRoundProgress.model_validate_json(progress.model_dump_json()) == progress


@pytest.mark.parametrize("status", [GameRoundStatus.OPEN, GameRoundStatus.INVALIDATED])
def test_unfinished_game_progress_rejects_a_result(finished_result, status):
    with pytest.raises(ValidationError):
        GameRoundProgress(round=finished_result.round, status=status, result=finished_result)


def test_completed_game_progress_requires_a_result(finished_result):
    with pytest.raises(ValidationError):
        GameRoundProgress(round=finished_result.round, status=GameRoundStatus.COMPLETED)


def test_completed_game_progress_rejects_mismatched_round_snapshot(finished_result):
    updated_snapshot = finished_result.round.model_copy(update={"context_version": 2})

    with pytest.raises(ValidationError):
        GameRoundProgress(
            round=updated_snapshot,
            status=GameRoundStatus.COMPLETED,
            result=finished_result,
        )
