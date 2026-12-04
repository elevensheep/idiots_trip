"""위치와 목적을 받아 출처가 있는 후보를 검증하는 추천 그래프."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated, Literal, TypedDict

from langchain_core.tools import BaseTool, InjectedToolArg, tool
from langgraph.graph import END, START, StateGraph
from langsmith import tracing_context
from pydantic import BaseModel, Field, HttpUrl, TypeAdapter, ValidationError

from trip_app.agents.prompts import recommendation_messages
from trip_app.core.client import LLMClientPool, LLMPoolError, LLMRequest

Source = Literal["maps", "search"]
Outcome = Literal["succeeded", "insufficient_candidates", "tool_failed"]
_HTTP_URL = TypeAdapter(HttpUrl)


@dataclass(frozen=True, slots=True)
class RecommendationContext:
    purpose: str
    custom_purpose: str | None
    constraints: str | None
    latitude: float
    longitude: float


class SourceCandidate(BaseModel):
    title: str = Field(min_length=1, max_length=240)
    source_url: str = Field(min_length=1, max_length=2048)


class MapsGrounding(BaseModel):
    summary: str
    source_urls: list[str]


class Candidate(SourceCandidate):
    source: Source
    retrieved_at: datetime


Provider = Callable[[RecommendationContext], Awaitable[list[SourceCandidate]]]


MapsProvider = Callable[[RecommendationContext], Awaitable[MapsGrounding]]


class ProviderUnavailable(Exception):
    """외부 도구의 오류 세부 정보는 응답이나 추천 이력에 저장하지 않는다."""


class GraphState(TypedDict, total=False):
    context: RecommendationContext
    maps: MapsGrounding | None
    maps_failed: bool
    search: list[Candidate] | None
    search_failed: bool
    selected: set[str]
    selection_failed: bool
    candidates: list[Candidate]
    failed_sources: list[Source]
    status: Outcome


class RecommendationGraph:
    def __init__(
        self,
        *,
        maps: MapsProvider | None = None,
        search: Provider | None = None,
        pool: LLMClientPool | None = None,
        tool_timeout: float = 8,
    ):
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

        async def select_tools(state: GraphState):
            if pool is None or not tools:
                return {"selected": set(), "selection_failed": True}
            context = state["context"]
            request = LLMRequest(
                messages=recommendation_messages(
                    context.purpose, context.custom_purpose, context.constraints
                ),
                tools=tuple(tools.values()),
            )
            try:
                async with asyncio.timeout(tool_timeout), pool.acquire() as lease:
                    response = await lease.generate(request)
            except (LLMPoolError, TimeoutError):
                return {"selected": set(), "selection_failed": True}
            selected = {
                call.name
                for call in response.tool_calls
                if call.name in tools and call.arguments == {}
            }
            return {
                "selected": selected,
                "selection_failed": bool(response.tool_calls and not selected),
            }

        async def lookup_maps(state: GraphState):
            if "search_maps" not in state["selected"]:
                return {"maps": None}
            try:
                async with asyncio.timeout(tool_timeout):
                    return {
                        "maps": await tools["search_maps"].ainvoke({"context": state["context"]})
                    }
            except (ProviderUnavailable, TimeoutError):
                return {"maps_failed": True}

        async def lookup_search(state: GraphState):
            if "search_web" not in state["selected"]:
                return {"search": None}
            try:
                async with asyncio.timeout(tool_timeout):
                    items = await tools["search_web"].ainvoke({"context": state["context"]})
            except (ProviderUnavailable, TimeoutError):
                return {"search_failed": True}
            now = datetime.now(UTC)
            return {
                "search": [
                    Candidate(**item.model_dump(), source="search", retrieved_at=now)
                    for item in items
                ]
            }

        def validate(state: GraphState):
            seen: set[str] = set()
            candidates: list[Candidate] = []
            failed_sources: list[Source] = []
            if state.get("maps_failed"):
                failed_sources.append("maps")
            results = state.get("search")
            if state.get("search_failed"):
                failed_sources.append("search")
            for candidate in results or []:
                title = " ".join(candidate.title.split())
                try:
                    url = _HTTP_URL.validate_python(candidate.source_url)
                except ValidationError:
                    continue
                if (
                    not title
                    or url.scheme != "https"
                    or url.username is not None
                    or url.password is not None
                ):
                    continue
                url = str(url)
                if url in seen or len(url) > 2048:
                    continue
                seen.add(url)
                candidates.append(candidate.model_copy(update={"title": title, "source_url": url}))
                if len(candidates) == 3:
                    break
            return {"candidates": candidates, "failed_sources": failed_sources}

        def outcome(state: GraphState) -> Outcome:
            if state["candidates"]:
                return "succeeded"
            if state["failed_sources"] or state.get("selection_failed"):
                return "tool_failed"
            return "insufficient_candidates"

        def terminal(status: Outcome):
            def finish(_state: GraphState):
                return {"status": status}

            return finish

        builder = StateGraph(GraphState)
        builder.add_node("select_tools", select_tools)
        builder.add_edge(START, "select_tools")
        builder.add_node("maps", lookup_maps)
        builder.add_node("search", lookup_search)
        builder.add_node("validate", validate)
        for source in ("maps", "search"):
            builder.add_edge("select_tools", source)
        builder.add_edge(["maps", "search"], "validate")
        builder.add_conditional_edges(
            "validate",
            outcome,
            {status: status for status in ("succeeded", "insufficient_candidates", "tool_failed")},
        )
        for status in ("succeeded", "insufficient_candidates", "tool_failed"):
            builder.add_node(status, terminal(status))
            builder.add_edge(status, END)
        self.graph = builder.compile()

    async def run(self, context: RecommendationContext) -> GraphState:
        # 위치와 입력 제약은 운영 환경의 전역 트레이싱 설정에도 전송하지 않는다.
        with tracing_context(enabled=False):
            return await self.graph.ainvoke({"context": context})
