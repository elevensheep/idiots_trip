"""참가자 게임에 사용할 라운드를 열고 확정된 결과를 읽는다."""

from typing import NotRequired, TypedDict
from uuid import UUID

from trip_app.agents.graph.common.base_node import BaseNode
from trip_app.agents.graph.common.status import GraphStatus
from trip_app.core.exceptions import GameRoundMismatchError, GameRoundNotFoundError
from trip_app.games.rounds import GameRoundGateway, GameRoundStatus
from trip_app.games.schemas import RoundSnapshot


class LuckGameState(TypedDict):
    round_id: UUID
    round_snapshot: NotRequired[RoundSnapshot]
    selected_candidate_id: NotRequired[UUID]
    winning_candidate_ids: NotRequired[tuple[UUID, ...]]
    status: GraphStatus


class EnsureRoundNode(BaseNode[LuckGameState]):
    def __init__(self, games: GameRoundGateway) -> None:
        super().__init__(graph_name="luck", name="ensure_round")
        self.games = games

    async def run(self, state: LuckGameState) -> dict:
        await self.games.ensure_round(state["round_snapshot"])
        return {}


class ResolveRoundNode(BaseNode[LuckGameState]):
    def __init__(self, games: GameRoundGateway) -> None:
        super().__init__(graph_name="luck", name="resolve_round")
        self.games = games

    async def run(self, state: LuckGameState) -> dict:
        progress = await self.games.get_round(state["round_id"])
        if progress is None:
            raise GameRoundNotFoundError("게임 라운드를 찾을 수 없습니다.")
        expected = state.get("round_snapshot")
        if progress.round.round_id != state["round_id"] or (
            expected is not None and progress.round != expected
        ):
            raise GameRoundMismatchError("요청한 게임 라운드와 저장된 정보가 일치하지 않습니다.")
        if progress.status == GameRoundStatus.OPEN:
            return {"status": GraphStatus.WAITING_FOR_GAME}
        if progress.status == GameRoundStatus.INVALIDATED:
            return {"status": GraphStatus.CANCELLED}

        result = progress.result
        if result is None:
            raise GameRoundMismatchError("완료된 라운드에 확정 결과가 없습니다.")
        winners = result.winning_candidate_ids
        if result.is_tie:
            return {"status": GraphStatus.TIED, "winning_candidate_ids": winners}
        return {
            "status": GraphStatus.SUCCEEDED,
            "selected_candidate_id": winners[0],
            "winning_candidate_ids": winners,
        }
