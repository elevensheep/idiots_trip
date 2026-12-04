"""복불복 추첨의 독립적인 LangGraph 실행 경로."""

from collections.abc import Iterable
from secrets import choice
from uuid import UUID

from langgraph.graph import END, START, StateGraph
from langsmith import tracing_context

from trip_app.agents.graph.common.status import GraphStatus
from trip_app.agents.graph.node.luck import CandidateChooser, DrawCandidateNode, LuckGameState


class LuckGraph:
    def __init__(self, *, choose: CandidateChooser = choice) -> None:
        graph = StateGraph(LuckGameState)
        graph.add_node("draw_candidate", DrawCandidateNode(choose))
        graph.add_edge(START, "draw_candidate")
        graph.add_edge("draw_candidate", END)
        self._graph = graph.compile()

    async def run(self, candidate_ids: Iterable[UUID]) -> LuckGameState:
        """현재 라운드가 확정한 후보 ID를 한 번 추첨한다."""
        with tracing_context(enabled=False):
            return await self._graph.ainvoke(
                {"candidate_ids": tuple(candidate_ids), "status": GraphStatus.RUNNING}
            )
