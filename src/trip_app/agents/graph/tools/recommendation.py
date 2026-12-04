"""정보 수집 그래프의 공급자 조회 도구 등록."""

from typing import Annotated

from langchain_core.tools import BaseTool, InjectedToolArg, tool

from trip_app.agents.graph.common.information_state import (
    MapsGrounding,
    MapsProvider,
    Provider,
    RecommendationContext,
    SourceCandidate,
)


def build_tools(maps: MapsProvider | None, search: Provider | None) -> dict[str, BaseTool]:
    tools: dict[str, BaseTool] = {}

    if maps is not None:

        @tool
        async def search_maps(
            context: Annotated[RecommendationContext, InjectedToolArg],
        ) -> MapsGrounding:
            """기준 위치 인근 장소의 지도 미리보기와 Google Maps 출처를 조회한다."""
            return await maps(context)

        tools[search_maps.name] = search_maps

    if search is not None:

        @tool
        async def search_web(
            context: Annotated[RecommendationContext, InjectedToolArg],
        ) -> list[SourceCandidate]:
            """모임 목적과 제약에 관련된 웹 원문 링크 후보를 조회한다."""
            return await search(context)

        tools[search_web.name] = search_web
    return tools
