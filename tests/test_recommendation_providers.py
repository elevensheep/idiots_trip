import asyncio
import json
from dataclasses import replace

import httpx2
import pytest

from trip_app.agents.graph import ProviderUnavailable, RecommendationContext
from trip_app.agents.graph.tools.providers import GoogleMapsLookup, TavilySearch

_CONTEXT = RecommendationContext(
    purpose="cafe",
    custom_purpose=None,
    constraints="반려동물 입장 가능",
    latitude=37.123456,
    longitude=127.654321,
)
_TEST_KEY = "test-only-private-credential"


async def test_tavily_uses_coarse_location_and_keeps_only_labeled_page_results():
    def handler(request):
        assert str(request.url) == "https://api.tavily.com/search"
        assert request.headers["authorization"] == f"Bearer {_TEST_KEY}"
        arguments = json.loads(request.content)
        assert "37.12, 127.65" in arguments["query"]
        assert "37.123456" not in arguments["query"]
        assert "카페" in arguments["query"]
        assert _CONTEXT.constraints in arguments["query"]
        assert arguments["include_raw_content"] is False
        assert arguments["include_answer"] is False
        return httpx2.Response(
            200,
            json={
                "answer": "discard",
                "results": [
                    {
                        "title": "  지역 카페 목록  ",
                        "url": "https://example.com/cafes",
                        "content": "discard",
                    },
                    {"title": "invalid", "url": "javascript:alert(1)"},
                    {"title": "oversized " * 100, "url": "https://example.com/bad"},
                    {"title": "ambiguous", "url": "https://example.com\\@example.net"},
                ],
            },
        )

    search = TavilySearch(_TEST_KEY, transport=httpx2.MockTransport(handler))
    results = await search(_CONTEXT)
    assert [result.model_dump() for result in results] == [
        {"title": "웹 검색 결과 · 지역 카페 목록", "source_url": "https://example.com/cafes"}
    ]


async def test_tavily_rejects_overlong_query_without_truncating_constraints():
    def handler(_):
        pytest.fail("공급자 호출 없이 실패해야 합니다.")

    search = TavilySearch(_TEST_KEY, transport=httpx2.MockTransport(handler))
    with pytest.raises(ProviderUnavailable, match="질의가 너무 깁니다"):
        await search(replace(_CONTEXT, constraints="반려동물 입장 가능 " * 40))


@pytest.mark.parametrize(
    "response",
    [
        httpx2.Response(429, json={"error": _TEST_KEY}),
        httpx2.Response(200, content=b"not-json"),
        httpx2.Response(200, json={"results": "unexpected"}),
        httpx2.Response(200, json={"results": [{"title": _TEST_KEY}]}),
    ],
)
async def test_tavily_sanitizes_failed_or_invalid_provider_responses(response):
    search = TavilySearch(_TEST_KEY, transport=httpx2.MockTransport(lambda _: response))
    with pytest.raises(ProviderUnavailable) as raised:
        await search(_CONTEXT)
    assert _TEST_KEY not in str(raised.value)
    assert raised.value.__context__ is None or raised.value.__suppress_context__


@pytest.mark.parametrize("streaming", [False, True])
async def test_google_calls_documented_mcp_tool_and_preserves_attributed_summary(streaming):
    source = "https://www.google.com/maps?test=1"
    summary = "근처 카페입니다. [0]"
    reply = {
        "jsonrpc": "2.0",
        "id": 1,
        "result": {
            "structuredContent": {
                "summary": summary,
                "places": [{"googleMapsLinks": {"placeUrl": source}}],
                "contentToken": "discard",
            }
        },
    }

    def handler(request):
        assert str(request.url) == "https://mapstools.googleapis.com/mcp"
        assert request.headers["x-goog-api-key"] == _TEST_KEY
        arguments = json.loads(request.content)
        assert arguments["method"] == "tools/call"
        assert arguments["params"]["name"] == "search_places"
        call = arguments["params"]["arguments"]
        assert call["location_bias"]["circle"]["center"] == {
            "latitude": _CONTEXT.latitude,
            "longitude": _CONTEXT.longitude,
        }
        assert call["page_size"] <= 5
        assert not call.get("include_extended_details")
        if streaming:
            return httpx2.Response(
                200,
                headers={"Content-Type": "text/event-stream; charset=utf-8"},
                content=f": heartbeat\n\nevent: message\ndata: {json.dumps(reply)}\n\n",
            )
        return httpx2.Response(200, json=reply)

    maps = GoogleMapsLookup(_TEST_KEY, transport=httpx2.MockTransport(handler))
    grounding = await maps(_CONTEXT)
    assert grounding.summary == summary
    assert grounding.source_urls == [source]


async def test_google_rejects_mcp_tool_failure_without_forwarding_payload():
    def handler(_):
        return httpx2.Response(
            200,
            json={"jsonrpc": "2.0", "id": 1, "result": {"isError": True, "content": [_TEST_KEY]}},
        )

    maps = GoogleMapsLookup(_TEST_KEY, transport=httpx2.MockTransport(handler))
    with pytest.raises(ProviderUnavailable, match="Google Maps") as raised:
        await maps(_CONTEXT)
    assert _TEST_KEY not in str(raised.value)


@pytest.mark.parametrize("adapter", [GoogleMapsLookup, TavilySearch])
async def test_providers_apply_timeout_and_cancellable_io(adapter):
    started = asyncio.Event()

    async def handler(_):
        started.set()
        await asyncio.Future()

    transport = httpx2.MockTransport(handler)
    provider = adapter(_TEST_KEY, transport=transport, timeout_seconds=0.05)
    with pytest.raises(ProviderUnavailable):
        await provider(_CONTEXT)
    assert started.is_set()

    started.clear()
    provider = adapter(_TEST_KEY, transport=transport, timeout_seconds=8)
    task = asyncio.create_task(provider(_CONTEXT))
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
