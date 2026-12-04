"""복불복 선택이 게임 서비스가 확정한 라운드 결과를 따르는지 검증한다."""

import asyncio
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from langsmith import get_tracing_context, tracing_context

from trip_app.agents.graph.builder.luck import LuckGraph, LuckOutcome
from trip_app.agents.graph.common.status import GraphStatus
from trip_app.core.exceptions import GameRoundMismatchError, GameRoundNotFoundError
from trip_app.games.rounds import GameRoundProgress, GameRoundStatus
from trip_app.games.schemas import (
    CandidateScore,
    CandidateSnapshot,
    GameResultSnapshot,
    RoundSnapshot,
)


@pytest.fixture
def round_snapshot():
    return RoundSnapshot(
        round_id=uuid4(),
        meeting_id=uuid4(),
        trip_id=uuid4(),
        recommendation_id=uuid4(),
        context_version=1,
        purpose="cafe",
        game_type="test-vote",
        rule_version="1",
        participant_ids=(uuid4(), uuid4()),
        candidates=(
            CandidateSnapshot(candidate_id=uuid4(), name="첫 번째 후보"),
            CandidateSnapshot(candidate_id=uuid4(), name="두 번째 후보"),
        ),
    )


class GameServiceDouble:
    def __init__(self) -> None:
        self.rounds = {}
        self.created_rounds = []
        self.submissions = {}

    async def ensure_round(self, round_snapshot):
        assert get_tracing_context()["enabled"] is False
        if round_snapshot.round_id not in self.rounds:
            self.created_rounds.append(round_snapshot.round_id)
            self.rounds[round_snapshot.round_id] = GameRoundProgress(
                round=round_snapshot, status=GameRoundStatus.OPEN
            )
            self.submissions[round_snapshot.round_id] = {}

    async def get_round(self, round_id):
        assert get_tracing_context()["enabled"] is False
        return self.rounds.get(round_id)

    def submit_vote(self, round_id, voter_id, candidate_id):
        progress = self.rounds[round_id]
        votes = self.submissions[round_id]
        votes[voter_id] = candidate_id
        if set(votes) != set(progress.round.participant_ids):
            return
        scores = tuple(
            CandidateScore(
                candidate_id=candidate.candidate_id,
                score=list(votes.values()).count(candidate.candidate_id),
            )
            for candidate in progress.round.candidates
        )
        highest = max(score.score for score in scores)
        self.rounds[round_id] = GameRoundProgress(
            round=progress.round,
            status=GameRoundStatus.COMPLETED,
            result=GameResultSnapshot(
                round=progress.round,
                completed_at=datetime.now(UTC),
                scores=scores,
                winning_candidate_ids=tuple(
                    score.candidate_id for score in scores if score.score == highest
                ),
                participant_count=len(votes),
            ),
        )


async def test_luck_waits_for_all_players_then_uses_committed_result(round_snapshot):
    games = GameServiceDouble()
    graph = LuckGraph(games)
    waiting = LuckOutcome(round_snapshot.round_id, GraphStatus.WAITING_FOR_GAME)
    assert await graph.run(round_snapshot) == waiting
    assert await graph.run(round_snapshot) == waiting
    assert games.created_rounds == [round_snapshot.round_id]

    first, second = round_snapshot.participant_ids
    selected = round_snapshot.candidates[1].candidate_id
    games.submit_vote(round_snapshot.round_id, first, selected)
    assert await graph.resume(round_snapshot.round_id) == waiting
    games.submit_vote(round_snapshot.round_id, second, selected)

    fresh_graph = LuckGraph(games)
    expected = LuckOutcome(round_snapshot.round_id, GraphStatus.SUCCEEDED, selected, (selected,))
    assert await fresh_graph.resume(round_snapshot.round_id) == expected
    assert await graph.resume(round_snapshot.round_id) == expected
    assert await graph.run(round_snapshot) == expected
    assert games.created_rounds == [round_snapshot.round_id]


async def test_luck_preserves_tie_with_no_selected_candidate(round_snapshot):
    games = GameServiceDouble()
    graph = LuckGraph(games)
    await graph.run(round_snapshot)
    winner_ids = tuple(candidate.candidate_id for candidate in round_snapshot.candidates)
    for voter, candidate in zip(round_snapshot.participant_ids, winner_ids, strict=True):
        games.submit_vote(round_snapshot.round_id, voter, candidate)

    result = await graph.resume(round_snapshot.round_id)

    assert result == LuckOutcome(
        round_snapshot.round_id, GraphStatus.TIED, winning_candidate_ids=winner_ids
    )


async def test_luck_resume_keeps_rounds_separate_and_does_not_reopen_them(round_snapshot):
    games = GameServiceDouble()
    graph = LuckGraph(games)
    other = round_snapshot.model_copy(update={"round_id": uuid4(), "game_type": "other-game"})
    await asyncio.gather(graph.run(round_snapshot), graph.run(other))
    games.rounds[other.round_id] = GameRoundProgress(
        round=other, status=GameRoundStatus.INVALIDATED
    )

    current, cancelled = await asyncio.gather(
        graph.resume(round_snapshot.round_id), graph.resume(other.round_id)
    )

    assert current.status == GraphStatus.WAITING_FOR_GAME
    assert cancelled == LuckOutcome(other.round_id, GraphStatus.CANCELLED)
    assert len(games.created_rounds) == 2
    assert set(games.created_rounds) == {round_snapshot.round_id, other.round_id}


async def test_luck_rejects_missing_and_mismatched_game_round(round_snapshot):
    games = GameServiceDouble()
    graph = LuckGraph(games)
    with pytest.raises(GameRoundNotFoundError):
        await graph.resume(round_snapshot.round_id)
    assert not games.created_rounds

    other_round = round_snapshot.model_copy(update={"round_id": uuid4()})
    games.rounds[round_snapshot.round_id] = GameRoundProgress(
        round=other_round, status=GameRoundStatus.OPEN
    )
    with pytest.raises(GameRoundMismatchError):
        await graph.resume(round_snapshot.round_id)

    other_context = round_snapshot.model_copy(update={"context_version": 2})
    games.rounds[round_snapshot.round_id] = GameRoundProgress(
        round=other_context, status=GameRoundStatus.OPEN
    )
    with pytest.raises(GameRoundMismatchError):
        await graph.run(round_snapshot)


async def test_luck_disables_tracing_during_game_io(round_snapshot):
    with tracing_context(enabled=True):
        await LuckGraph(GameServiceDouble()).run(round_snapshot)
        assert get_tracing_context()["enabled"] is True
