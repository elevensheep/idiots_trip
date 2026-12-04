"""모임의 추천을 위한 정보 수집 그래프 조립."""

from langgraph.graph import END, START, StateGraph
from langsmith import tracing_context

from trip_app.agents.graph.common.information_state import (
    InformationState,
    MapsProvider,
    Provider,
    RecommendationContext,
)
from trip_app.agents.graph.common.status import GraphStatus
from trip_app.agents.graph.node.information import (
    FinishInformationNode,
    MapsNode,
    SelectToolsNode,
    ValidateEvidenceNode,
    WebSearchNode,
    information_outcome,
)
from trip_app.agents.graph.tools.recommendation import build_tools
from trip_app.core.client import LLMClientPool


class RecommendationGraph:
    def __init__(
        self,
        *,
        maps: MapsProvider | None = None,
        search: Provider | None = None,
        pool: LLMClientPool | None = None,
        tool_timeout: float = 8,
    ):
        tools = build_tools(maps, search)
        select = SelectToolsNode(tools, pool, tool_timeout)
        maps_node = MapsNode(tools.get("search_maps"), tool_timeout)
        search_node = WebSearchNode(tools.get("search_web"), tool_timeout)
        validate = ValidateEvidenceNode()

        builder = StateGraph(InformationState)
        builder.add_node(select.name, select)
        builder.add_node(maps_node.name, maps_node)
        builder.add_node(search_node.name, search_node)
        builder.add_node(validate.name, validate)
        builder.add_edge(START, select.name)
        builder.add_edge(select.name, maps_node.name)
        builder.add_edge(select.name, search_node.name)
        builder.add_edge([maps_node.name, search_node.name], validate.name)
        outcomes = (
            GraphStatus.SUCCEEDED,
            GraphStatus.INSUFFICIENT_CANDIDATES,
            GraphStatus.TOOL_FAILED,
        )
        for status in outcomes:
            finish = FinishInformationNode(status)
            builder.add_node(finish.name, finish)
            builder.add_edge(finish.name, END)
        builder.add_conditional_edges(
            validate.name, information_outcome, {status: status.value for status in outcomes}
        )
        self.graph = builder.compile()

    async def run(self, context: RecommendationContext) -> InformationState:
        # 전역 트레이싱 설정이 활성화돼도 위치와 제약을 전송하지 않는다.
        with tracing_context(enabled=False):
            return await self.graph.ainvoke({"context": context, "status": GraphStatus.RUNNING})
