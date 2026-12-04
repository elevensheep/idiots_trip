"""LangChain 모델의 도구 선택을 앱의 비동기 LLM 계약으로 연결한다."""

from collections.abc import AsyncIterator

import httpx2
from langchain_core.messages import AIMessage
from langchain_openai import ChatOpenAI
from langsmith import tracing_context
from openai import OpenAIError

from trip_app.core.client import LLMRequest, LLMResponse, LLMToolCall
from trip_app.core.exceptions import LLMPoolError


class OpenAIChatClient:
    """LLM 풀의 한 슬롯이 이 모델과 HTTP 전송 자원을 소유한다."""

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
        self._http = httpx2.Client(timeout=timeout, trust_env=False)
        self._async_http = httpx2.AsyncClient(
            timeout=timeout,
            trust_env=False,
            transport=transport,
        )
        self._model: ChatOpenAI | None = None

    def _get_model(self) -> ChatOpenAI:
        if self._model is None:
            self._model = ChatOpenAI(
                model=self._model_name,
                api_key=self._api_key,
                base_url="https://api.openai.com/v1",
                timeout=self._timeout,
                max_retries=0,
                use_responses_api=False,
                http_client=self._http,
                http_async_client=self._async_http,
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
        except (OpenAIError, ValueError):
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
        except (OpenAIError, ValueError):
            raise LLMPoolError("추천 모델 호출에 실패했습니다.") from None

    async def aclose(self) -> None:
        try:
            await self._async_http.aclose()
        finally:
            self._http.close()
