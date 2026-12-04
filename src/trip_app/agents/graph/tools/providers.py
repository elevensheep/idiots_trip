"""공급자 응답을 추천 근거와 일회성 지도 응답으로 받는다."""

import asyncio
import json
from urllib.parse import urlsplit

import httpx2
from pydantic import ValidationError

from trip_app.agents.graph import (
    MapsGrounding,
    ProviderUnavailable,
    RecommendationContext,
    SourceCandidate,
)

_TAVILY_URL = "https://api.tavily.com/search"
_MAPS_URL = "https://mapstools.googleapis.com/mcp"
_PURPOSES = {
    "restaurant": "식당",
    "cafe": "카페",
    "activity": "놀거리",
    "sightseeing": "관광지",
    "any": "여행 중 방문할 장소",
}


def _purpose_query(context: RecommendationContext) -> str:
    purpose = context.custom_purpose or _PURPOSES[context.purpose]
    if context.constraints:
        return f"{purpose}, 조건: {context.constraints}"
    return purpose


def _web_link(value: object) -> bool:
    if not isinstance(value, str) or any(
        ch.isspace() or ch == "\\" or ord(ch) < 32 for ch in value
    ):
        return False
    try:
        url = urlsplit(value)
        return url.scheme == "https" and bool(url.hostname) and url.username is None
    except ValueError:
        return False


class TavilySearch:
    """웹 검색 응답에서 원문 링크와 페이지 제목만 사용한다."""

    def __init__(
        self,
        api_key: str,
        *,
        timeout_seconds: float = 8,
        transport: httpx2.AsyncBaseTransport | None = None,
    ) -> None:
        self._api_key = api_key
        self._timeout_seconds = timeout_seconds
        self._transport = transport

    async def __call__(self, context: RecommendationContext) -> list[SourceCandidate]:
        # 검색 질의에는 모임 기준 좌표를 약 1km 단위로 줄여 전달한다.
        location = f"{context.latitude:.2f}, {context.longitude:.2f}"
        query = f"위도 경도 ({location}) 인근 {_purpose_query(context)} 공식 안내"
        query = " ".join(query.split())
        # 공급자 질의 한도를 넘겨도 사용자가 입력한 제약을 일부 빼서 검색하지 않는다.
        if len(query) > 400:
            raise ProviderUnavailable("웹 검색 질의가 너무 깁니다.")
        try:
            async with (
                asyncio.timeout(self._timeout_seconds),
                httpx2.AsyncClient(
                    timeout=self._timeout_seconds,
                    transport=self._transport,
                    trust_env=False,
                ) as client,
            ):
                response = await client.post(
                    _TAVILY_URL,
                    headers={"Authorization": f"Bearer {self._api_key}"},
                    json={
                        "query": query,
                        "search_depth": "basic",
                        "max_results": 5,
                        "include_answer": False,
                        "include_raw_content": False,
                        "safe_search": True,
                    },
                )
                response.raise_for_status()
                payload = response.json()
                rows = payload.get("results") if isinstance(payload, dict) else None
                if not isinstance(rows, list):
                    raise ValueError
        except (TimeoutError, httpx2.HTTPError, ValueError):
            raise ProviderUnavailable("웹 검색 요청에 실패했습니다.") from None

        candidates = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            title, url = row.get("title"), row.get("url")
            if not isinstance(title, str) or not title.strip() or not _web_link(url):
                continue
            try:
                candidates.append(
                    SourceCandidate(title=f"웹 검색 결과 · {title.strip()}", source_url=url)
                )
            except ValidationError:
                continue
        if rows and not candidates:
            raise ProviderUnavailable("웹 검색 응답을 해석하지 못했습니다.")
        return candidates


async def _maps_reply(response: httpx2.Response) -> dict:
    media_type = response.headers.get("content-type", "").partition(";")[0].strip().lower()
    if media_type == "application/json":
        await response.aread()
        payload = response.json()
        if isinstance(payload, dict) and payload.get("id") == 1:
            return payload
    if media_type == "text/event-stream":
        data = []
        async for line in response.aiter_lines():
            if not line and data:
                payload = json.loads("\n".join(data))
                data.clear()
                if isinstance(payload, dict) and payload.get("id") == 1:
                    return payload
            elif line.startswith("data:"):
                data.append(line[5:].removeprefix(" "))
    raise ValueError


def _maps_grounding(reply: dict) -> MapsGrounding:
    result = reply.get("result")
    if reply.get("jsonrpc") != "2.0" or not isinstance(result, dict) or result.get("isError"):
        raise ValueError

    payload = result.get("structuredContent")
    if not isinstance(payload, dict):
        raise ValueError

    summary, places = payload.get("summary", ""), payload.get("places", [])
    if not isinstance(summary, str) or not isinstance(places, list):
        raise ValueError
    if not summary.strip() and not places:
        return MapsGrounding(summary="", source_urls=[])
    if not summary.strip() or not places:
        raise ValueError

    sources = []
    for place in places:
        if not isinstance(place, dict):
            raise ValueError
        links = place.get("googleMapsLinks")
        if not isinstance(links, dict) or not _web_link(links.get("placeUrl")):
            raise ValueError
        sources.append(links["placeUrl"])
    return MapsGrounding(summary=summary, source_urls=sources)


class GoogleMapsLookup:
    """공식 MCP의 검색 결과를 출처와 함께 일회성 응답으로 반환한다."""

    def __init__(
        self,
        api_key: str,
        *,
        timeout_seconds: float = 8,
        transport: httpx2.AsyncBaseTransport | None = None,
    ) -> None:
        self._api_key = api_key
        self._timeout_seconds = timeout_seconds
        self._transport = transport

    async def __call__(self, context: RecommendationContext) -> MapsGrounding:
        try:
            async with (
                asyncio.timeout(self._timeout_seconds),
                httpx2.AsyncClient(
                    timeout=self._timeout_seconds,
                    transport=self._transport,
                    trust_env=False,
                ) as client,
                client.stream(
                    "POST",
                    _MAPS_URL,
                    headers={
                        "X-Goog-Api-Key": self._api_key,
                        "Accept": "application/json, text/event-stream",
                    },
                    json={
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "tools/call",
                        "params": {
                            "name": "search_places",
                            "arguments": {
                                "text_query": _purpose_query(context),
                                "language_code": "ko",
                                "page_size": 5,
                                "location_bias": {
                                    "circle": {
                                        "center": {
                                            "latitude": context.latitude,
                                            "longitude": context.longitude,
                                        }
                                    }
                                },
                            },
                        },
                    },
                ) as response,
            ):
                response.raise_for_status()
                return _maps_grounding(await _maps_reply(response))
        except (TimeoutError, httpx2.HTTPError, ValueError):
            raise ProviderUnavailable("Google Maps 조회에 실패했습니다.") from None
