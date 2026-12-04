"""도구 선택·조회·검증을 담당하는 정보 수집 노드."""

import asyncio
from datetime import UTC, datetime

from langchain_core.tools import BaseTool
from pydantic import HttpUrl, TypeAdapter, ValidationError

from trip_app.agents.graph.common.base_node import BaseNode
from trip_app.agents.graph.common.information_state import Candidate, InformationState, Source
from trip_app.agents.graph.common.status import GraphStatus
from trip_app.agents.prompts import information_prompt, recommendation_messages
from trip_app.core.client import LLMClientPool, LLMRequest
from trip_app.core.exceptions import LLMPoolError, ProviderUnavailable

_HTTP_URL = TypeAdapter(HttpUrl)


class SelectToolsNode(BaseNode[InformationState]):
    def __init__(self, tools: dict[str, BaseTool], pool: LLMClientPool | None, timeout: float):
        super().__init__(graph_name="information", name="select_tools")
        self.tools = tools
        self.pool = pool
        self.timeout = timeout
        self.prompt = information_prompt()

    async def run(self, state: InformationState) -> dict:
        if self.pool is None or not self.tools:
            return {"selected": set(), "selection_failed": True}
        context = state["context"]
        request = LLMRequest(
            messages=recommendation_messages(
                self.prompt, context.purpose, context.custom_purpose, context.constraints
            ),
            tools=tuple(self.tools.values()),
        )
        try:
            async with asyncio.timeout(self.timeout), self.pool.acquire() as lease:
                response = await lease.generate(request)
        except (LLMPoolError, TimeoutError):
            return {"selected": set(), "selection_failed": True}
        selected = {
            call.name
            for call in response.tool_calls
            if call.name in self.tools and call.arguments == {}
        }
        return {
            "selected": selected,
            "selection_failed": bool(response.tool_calls and not selected),
        }


class MapsNode(BaseNode[InformationState]):
    def __init__(self, tool: BaseTool | None, timeout: float):
        super().__init__(graph_name="information", name="maps")
        self.tool = tool
        self.timeout = timeout

    async def run(self, state: InformationState) -> dict:
        if self.tool is None or self.tool.name not in state["selected"]:
            return {"maps": None}
        try:
            async with asyncio.timeout(self.timeout):
                return {"maps": await self.tool.ainvoke({"context": state["context"]})}
        except (ProviderUnavailable, TimeoutError):
            return {"maps_failed": True}


class WebSearchNode(BaseNode[InformationState]):
    def __init__(self, tool: BaseTool | None, timeout: float):
        super().__init__(graph_name="information", name="search")
        self.tool = tool
        self.timeout = timeout

    async def run(self, state: InformationState) -> dict:
        if self.tool is None or self.tool.name not in state["selected"]:
            return {"search": None}
        try:
            async with asyncio.timeout(self.timeout):
                items = await self.tool.ainvoke({"context": state["context"]})
        except (ProviderUnavailable, TimeoutError):
            return {"search_failed": True}
        now = datetime.now(UTC)
        return {
            "search": [
                Candidate(**item.model_dump(), source="search", retrieved_at=now) for item in items
            ]
        }


class ValidateEvidenceNode(BaseNode[InformationState]):
    def __init__(self):
        super().__init__(graph_name="information", name="validate")

    async def run(self, state: InformationState) -> dict:
        seen: set[str] = set()
        candidates: list[Candidate] = []
        failed_sources: list[Source] = []
        if state.get("maps_failed"):
            failed_sources.append("maps")
        if state.get("search_failed"):
            failed_sources.append("search")
        for candidate in state.get("search") or []:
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
            canonical_url = str(url)
            if canonical_url in seen or len(canonical_url) > 2048:
                continue
            seen.add(canonical_url)
            candidates.append(
                candidate.model_copy(update={"title": title, "source_url": canonical_url})
            )
            if len(candidates) == 3:
                break
        return {"candidates": candidates, "failed_sources": failed_sources}


def information_outcome(state: InformationState) -> GraphStatus:
    if state["candidates"]:
        return GraphStatus.SUCCEEDED
    if state["failed_sources"] or state.get("selection_failed"):
        return GraphStatus.TOOL_FAILED
    return GraphStatus.INSUFFICIENT_CANDIDATES


class FinishInformationNode(BaseNode[InformationState]):
    def __init__(self, status: GraphStatus):
        super().__init__(graph_name="information", name=status.value)
        self.status = status

    async def run(self, state: InformationState) -> dict:
        return {"status": self.status}
