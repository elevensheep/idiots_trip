"""실제 LangChain Gemini 바인딩의 도구 계약을 모의 HTTP로 확인한다."""

import json

import httpx2
import pytest

from trip_app.agents.chat_client import GeminiChatClient
from trip_app.agents.graph.tools.recommendation import build_tools
from trip_app.core.client import LLMMessage, LLMPoolError, LLMRequest, LLMToolCall

_TEST_KEY = "test-only-provider-credential"
_TEST_MODEL = "gemini-test"


class TrackingTransport(httpx2.MockTransport):
    def __init__(self, handler):
        super().__init__(handler)
        self.sync_closed = False
        self.async_closed = False

    def close(self):
        self.sync_closed = True

    async def aclose(self):
        self.async_closed = True


async def test_model_binds_only_requested_tools_and_parses_calls():
    async def search(_context):
        raise AssertionError("모델 어댑터는 도구를 실행하면 안 됩니다.")

    def handler(request):
        assert request.url.host == "generativelanguage.googleapis.com"
        assert request.url.path.endswith(f"/models/{_TEST_MODEL}:generateContent")
        assert request.headers["x-goog-api-key"] == _TEST_KEY
        body = json.loads(request.content)
        assert body["systemInstruction"]["parts"] == [{"text": "웹을 선택하세요."}]
        assert body["contents"] == [{"role": "user", "parts": [{"text": "카페를 찾아주세요."}]}]
        (group,) = body["tools"]
        (declaration,) = group["functionDeclarations"]
        assert declaration["name"] == "search_web"
        parameters = declaration.get("parametersJsonSchema", declaration.get("parameters", {}))
        assert not parameters.get("properties")
        return httpx2.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {
                            "role": "model",
                            "parts": [{"functionCall": {"name": "search_web", "args": {}}}],
                        },
                        "finishReason": "STOP",
                    }
                ]
            },
        )

    transport = TrackingTransport(handler)
    client = GeminiChatClient(model=_TEST_MODEL, api_key=_TEST_KEY, timeout=1, transport=transport)
    message = LLMRequest(
        messages=(
            LLMMessage("system", "웹을 선택하세요."),
            LLMMessage("user", "카페를 찾아주세요."),
        ),
        tools=tuple(build_tools(None, search).values()),
    )
    try:
        response = await client.generate(message)
        assert response.tool_calls == (LLMToolCall(name="search_web", arguments={}),)
        assert response.text == ""
    finally:
        await client.aclose()
    assert transport.async_closed
    assert transport.sync_closed


@pytest.mark.parametrize("status", [403, 503])
async def test_provider_errors_are_sanitized_without_sdk_retries(status):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx2.Response(
            status,
            json={
                "error": {
                    "code": status,
                    "status": "PERMISSION_DENIED" if status == 403 else "UNAVAILABLE",
                    "message": _TEST_KEY,
                }
            },
        )

    client = GeminiChatClient(
        model=_TEST_MODEL, api_key=_TEST_KEY, timeout=1, transport=httpx2.MockTransport(handler)
    )
    try:
        with pytest.raises(LLMPoolError, match="추천 모델 호출에 실패했습니다") as error:
            await client.generate(LLMRequest(messages=(LLMMessage("user", "요청"),)))
        assert _TEST_KEY not in str(error.value)
        assert error.value.__suppress_context__
        assert len(calls) == 1
    finally:
        await client.aclose()
