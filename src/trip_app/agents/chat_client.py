"""Gemini의 도구 선택을 앱의 비동기 LLM 계약으로 연결한다."""

from collections.abc import AsyncIterator

import httpx2
from langchain_core.exceptions import ModelError
from langchain_core.messages import AIMessage
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_google_genai.chat_models import ChatGoogleGenerativeAIError
from langsmith import tracing_context

from trip_app.core.client import LLMRequest, LLMResponse, LLMToolCall
from trip_app.core.exceptions import LLMPoolError


class GeminiChatClient:
    """Celery 작업 안에서 Gemini Developer API 클라이언트를 사용한다."""

    def __init__(
        self,
        *,
        model: str,
        api_key: str,
        timeout: float,
        transport: httpx2.AsyncBaseTransport | None = None,
    ) -> None:
        self._model_name = model
        self._api_key = api_key
        self._timeout = timeout
        self._transport = transport
        self._model: ChatGoogleGenerativeAI | None = None

    def _get_model(self) -> ChatGoogleGenerativeAI:
        if self._model is None:
            self._model = ChatGoogleGenerativeAI(
                model=self._model_name,
                api_key=self._api_key,
                vertexai=False,
                base_url="https://generativelanguage.googleapis.com",
                timeout=self._timeout,
                # 이 SDK 옵션은 최초 호출을 포함한 시도 횟수다.
                max_retries=1,
                client_args={"trust_env": False, "transport": self._transport},
            )
        return self._model

    async def generate(self, request: LLMRequest) -> LLMResponse:
        try:
            with tracing_context(enabled=False):
                model = self._get_model()
                runnable = model.bind_tools(request.tools) if request.tools else model
                result = await runnable.ainvoke(
                    [(message.role, message.content) for message in request.messages]
                )
        except (ChatGoogleGenerativeAIError, ModelError, httpx2.HTTPError, ValueError):
            raise LLMPoolError("추천 모델 호출에 실패했습니다.") from None
        if not isinstance(result, AIMessage) or (
            result.invalid_tool_calls and not result.tool_calls
        ):
            raise LLMPoolError("추천 모델 응답 형식이 올바르지 않습니다.")
        return LLMResponse(
            text=str(result.text),
            tool_calls=tuple(
                LLMToolCall(name=call["name"], arguments=call["args"]) for call in result.tool_calls
            ),
        )

    async def stream(self, request: LLMRequest) -> AsyncIterator[str]:
        if request.tools:
            raise LLMPoolError("도구 호출에는 일반 생성 요청을 사용하세요.")
        try:
            with tracing_context(enabled=False):
                async for chunk in self._get_model().astream(
                    [(message.role, message.content) for message in request.messages]
                ):
                    if chunk.text:
                        yield str(chunk.text)
        except (ChatGoogleGenerativeAIError, ModelError, httpx2.HTTPError, ValueError):
            raise LLMPoolError("추천 모델 호출에 실패했습니다.") from None

    async def aclose(self) -> None:
        if self._model is not None:
            await self._model.aclose()
