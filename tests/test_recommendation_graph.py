"""외부 API 없이 추천의 성공과 실패 분기를 검증한다."""

import asyncio

from trip_app.agents.graph import RecommendationContext, RecommendationGraph, SourceCandidate

CONTEXT = RecommendationContext("cafe", None, None, 37.5, 127.0)


async def test_search_failure_and_empty_results_are_distinct():
    async def empty(_context):
        return []

    empty_run = await RecommendationGraph(search=empty).run(CONTEXT)
    assert empty_run["status"] == "insufficient_candidates"
    assert empty_run["failed_sources"] == []
    unconfigured = await RecommendationGraph().run(CONTEXT)
    assert unconfigured["status"] == "tool_failed"
    assert unconfigured["failed_sources"] == ["search"]


async def test_graph_times_out_and_cancels_provider():
    stopped = asyncio.Event()

    async def wait(_context):
        try:
            await asyncio.Event().wait()
        finally:
            stopped.set()

    result = await RecommendationGraph(search=wait, tool_timeout=0.01).run(CONTEXT)
    assert result["status"] == "tool_failed"
    assert stopped.is_set()


async def test_graph_limits_and_deduplicates_evidence():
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

    result = await RecommendationGraph(search=search).run(CONTEXT)
    assert result["status"] == "succeeded"
    assert [item.source_url for item in result["candidates"]] == [
        "https://valid.example/",
        "https://s0.example/",
        "https://s1.example/",
    ]
