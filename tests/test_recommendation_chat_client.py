"""실제 LangChain 바인딩이 직렬화하는 도구 계약을 모의 HTTP로 확인한다."""

import json

import httpx2
import pytest
from langchain_core.tools import tool

from trip_app.agents.chat_client import OpenAIChatClient
from trip_app.core.client import LLMMessage, LLMPoolError, LLMRequest, LLMToolCall

_TEST_KEY = "test-only-provider-credential"


@tool
def search_web() -> str:
    """현재 모임 목적에 맞는 웹 근거를 조회한다."""
    raise AssertionError("모델 어댑터는 도구를 실행하면 안 됩니다.")


@pytest.mark.parametrize("arguments", ["{}", "malformed-json"])
async def test_model_binds_only_requested_tools_and_parses_calls(arguments):
    def handler(request):
        assert request.url.path == "/v1/chat/completions"
        assert request.headers["authorization"] == f"Bearer {_TEST_KEY}"
        body = json.loads(request.content)
        assert body["model"] == "test-chat-model"
        assert body["messages"] == [
            {"role": "system", "content": "웹을 선택하세요."},
            {"role": "user", "content": "카페를 찾아주세요."},
        ]
        assert [item["function"]["name"] for item in body["tools"]] == ["search_web"]
        assert body["tools"][0]["function"]["parameters"]["properties"] == {}
        return httpx2.Response(
            200,
            json={
                "id": "chatcmpl_test",
                "object": "chat.completion",
                "created": 1,
                "model": "test-chat-model",
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "tool_calls",
                        "message": {
                            "role": "assistant",
                            "content": None,
                            "tool_calls": [
                                {
                                    "id": "call_test",
                                    "type": "function",
                                    "function": {"name": "search_web", "arguments": arguments},
                                }
                            ],
                        },
                    }
                ],
            },
        )

    client = OpenAIChatClient(
        model="test-chat-model",
        api_key=_TEST_KEY,
        timeout=1,
        transport=httpx2.MockTransport(handler),
    )
    message = LLMRequest(
        messages=(
            LLMMessage("system", "웹을 선택하세요."),
            LLMMessage("user", "카페를 찾아주세요."),
        ),
        tools=(search_web,),
    )
    try:
        if arguments == "{}":
            response = await client.generate(message)
            assert response.tool_calls == (LLMToolCall(name="search_web", arguments={}),)
            assert response.text == ""
        else:
            with pytest.raises(LLMPoolError, match="추천 모델 응답 형식"):
                await client.generate(message)
    finally:
        await client.aclose()
    assert client._async_http.is_closed
    assert client._http.is_closed


async def test_provider_errors_are_sanitized_without_sdk_retries():
    calls = []

    def handler(request):
        calls.append(request)
        return httpx2.Response(503, json={"error": {"message": _TEST_KEY}})

    client = OpenAIChatClient(
        model="test-chat-model",
        api_key=_TEST_KEY,
        timeout=1,
        transport=httpx2.MockTransport(handler),
    )
    try:
        with pytest.raises(LLMPoolError, match="추천 모델 호출에 실패했습니다") as error:
            await client.generate(LLMRequest(messages=(LLMMessage("user", "요청"),)))
        assert _TEST_KEY not in str(error.value)
        assert error.value.__suppress_context__
        assert len(calls) == 1
    finally:
        await client.aclose()
