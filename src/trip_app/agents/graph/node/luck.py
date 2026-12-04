"""복불복 후보를 검증하고 UUID 하나를 뽑는 노드."""

from collections.abc import Callable
from typing import NotRequired, TypedDict
from uuid import UUID

from trip_app.agents.graph.common.base_node import BaseNode
from trip_app.agents.graph.common.status import GraphStatus
from trip_app.core.exceptions import InvalidGraphInputError

CandidateChooser = Callable[[tuple[UUID, ...]], UUID]


class LuckGameState(TypedDict):
    candidate_ids: tuple[UUID, ...]
    selected_candidate_id: NotRequired[UUID]
    status: GraphStatus


class DrawCandidateNode(BaseNode[LuckGameState]):
    def __init__(self, choose: CandidateChooser) -> None:
        super().__init__(graph_name="luck", name="draw_candidate")
        self._choose = choose

    async def run(self, state: LuckGameState) -> dict:
        candidates = state["candidate_ids"]
        if not candidates or any(not isinstance(candidate, UUID) for candidate in candidates):
            raise InvalidGraphInputError("복불복에 유효한 후보 ID를 하나 이상 제공하세요.")
        if len(set(candidates)) != len(candidates):
            raise InvalidGraphInputError("복불복 후보 ID는 서로 달라야 합니다.")

        selected = self._choose(candidates)
        if selected not in candidates:
            raise InvalidGraphInputError("선택된 ID가 복불복 후보 목록에 없습니다.")
        return {"selected_candidate_id": selected, "status": GraphStatus.SUCCEEDED}
