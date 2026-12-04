"""외부 API 없이 추천의 성공과 실패 분기를 검증한다."""

import asyncio
import json

from langchain_core.utils.function_calling import convert_to_openai_tool

from trip_app.agents.graph import RecommendationContext, RecommendationGraph, SourceCandidate
from trip_app.agents.prompts import TOOL_SELECTION_PROMPT
from trip_app.core.client import LLMToolCall

CONTEXT = RecommendationContext("cafe", None, None, 37.5, 127.0)


async def test_search_failure_and_empty_results_are_distinct(recommendation_pool):
    async def empty(_context):
        return []

    empty_run = await RecommendationGraph(search=empty, pool=await recommendation_pool()).run(
        CONTEXT
    )
    assert empty_run["status"] == "insufficient_candidates"
    assert empty_run["failed_sources"] == []
    unconfigured = await RecommendationGraph(search=empty).run(CONTEXT)
    assert unconfigured["status"] == "tool_failed"
    assert unconfigured["failed_sources"] == []


async def test_graph_times_out_and_cancels_provider(recommendation_pool):
    stopped = asyncio.Event()

    async def wait(_context):
        try:
            await asyncio.Event().wait()
        finally:
            stopped.set()

    result = await RecommendationGraph(
        search=wait, pool=await recommendation_pool(), tool_timeout=0.05
    ).run(CONTEXT)
    assert result["status"] == "tool_failed"
    assert stopped.is_set()


async def test_graph_limits_and_deduplicates_evidence(recommendation_pool):
    async def search(_context):
        return [
            SourceCandidate(title="위험 링크", source_url="javascript:alert(1)"),
            SourceCandidate(title="중복 결과", source_url="https://valid.example"),
            SourceCandidate(title="중복 결과", source_url="https://valid.example/"),
            *[
                SourceCandidate(
                    title=f"검색 결과 {number}", source_url=f"https://s{number}.example"
                )
                for number in range(4)
            ],
        ]

    result = await RecommendationGraph(search=search, pool=await recommendation_pool()).run(CONTEXT)
    assert result["status"] == "succeeded"
    assert [item.source_url for item in result["candidates"]] == [
        "https://valid.example/",
        "https://s0.example/",
        "https://s1.example/",
    ]


async def test_prompt_and_model_control_selected_tools(recommendation_pool):
    invoked, requests = [], []

    async def search(context):
        invoked.append(context)
        return []

    async def maps(_context):
        raise AssertionError("선택하지 않은 지도 도구는 실행하지 않는다.")

    pool = await recommendation_pool(
        calls=(
            LLMToolCall("unregistered", {}),
            LLMToolCall("search_maps", {"latitude": 0}),
            LLMToolCall("search_web", {}),
            LLMToolCall("search_web", {}),
        ),
        capture=requests,
    )
    graph = RecommendationGraph(maps=maps, search=search, pool=pool)
    result = await graph.run(CONTEXT)
    assert result["status"] == "insufficient_candidates"
    assert invoked == [CONTEXT]
    (request,) = requests
    assert request.messages[0].content == TOOL_SELECTION_PROMPT
    assert json.loads(request.messages[1].content) == {
        "purpose": "cafe",
        "custom_purpose": None,
        "constraints": None,
    }
    specs = [convert_to_openai_tool(tool)["function"] for tool in request.tools]
    assert {spec["name"] for spec in specs} == {"search_maps", "search_web"}
    assert all(spec["parameters"]["properties"] == {} for spec in specs)


async def test_model_can_skip_all_external_calls(recommendation_pool):
    async def search(_):
        raise AssertionError("선택하지 않은 검색 도구는 실행하지 않는다.")

    graph = RecommendationGraph(search=search, pool=await recommendation_pool(calls=[]))
    result = await graph.run(CONTEXT)
    assert result["status"] == "insufficient_candidates"
