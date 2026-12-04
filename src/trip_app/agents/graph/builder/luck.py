"""참가자의 게임 결과를 이어 받아 복불복 선택을 반환한다."""

from dataclasses import dataclass
from uuid import UUID

from langgraph.graph import END, START, StateGraph
from langsmith import tracing_context

from trip_app.agents.graph.common.status import GraphStatus
from trip_app.agents.graph.node.luck import EnsureRoundNode, LuckGameState, ResolveRoundNode
from trip_app.core.exceptions import InvalidGraphInputError
from trip_app.games.rounds import GameRoundGateway
from trip_app.games.schemas import RoundSnapshot


@dataclass(frozen=True, slots=True)
class LuckOutcome:
    round_id: UUID
    status: GraphStatus
    selected_candidate_id: UUID | None = None
    winning_candidate_ids: tuple[UUID, ...] = ()


class LuckGraph:
    def __init__(self, games: GameRoundGateway) -> None:
        graph = StateGraph(LuckGameState)
        ensure = EnsureRoundNode(games)
        resolve = ResolveRoundNode(games)
        graph.add_node(ensure.name, ensure)
        graph.add_node(resolve.name, resolve)
        graph.add_conditional_edges(
            START,
            lambda state: state.get("round_snapshot") is not None,
            {True: ensure.name, False: resolve.name},
        )
        graph.add_edge(ensure.name, resolve.name)
        graph.add_edge(resolve.name, END)
        self._graph = graph.compile()

    async def run(self, round_snapshot: RoundSnapshot) -> LuckOutcome:
        """서버에서 준비한 스냅샷으로 라운드를 열고 현재 결과를 반환한다."""
        if not isinstance(round_snapshot, RoundSnapshot):
            raise InvalidGraphInputError("서버가 준비한 게임 라운드 스냅샷이 필요합니다.")
        return await self._resolve(
            {
                "round_id": round_snapshot.round_id,
                "round_snapshot": round_snapshot,
                "status": GraphStatus.RUNNING,
            }
        )

    async def resume(self, round_id: UUID) -> LuckOutcome:
        """게임 서비스가 제출을 처리한 뒤 저장된 라운드를 다시 확인한다."""
        if not isinstance(round_id, UUID):
            raise InvalidGraphInputError("유효한 게임 라운드 ID가 필요합니다.")
        return await self._resolve({"round_id": round_id, "status": GraphStatus.RUNNING})

    async def _resolve(self, state: LuckGameState) -> LuckOutcome:
        with tracing_context(enabled=False):
            result = await self._graph.ainvoke(state)
        return LuckOutcome(
            round_id=result["round_id"],
            status=result["status"],
            selected_candidate_id=result.get("selected_candidate_id"),
            winning_candidate_ids=result.get("winning_candidate_ids", ()),
        )
