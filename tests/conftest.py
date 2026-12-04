from contextlib import AsyncExitStack

import pytest
import pytest_asyncio

from trip_app.core.client import LLMClientPool, LLMResponse, LLMToolCall, UnconfiguredLLMClient
from trip_app.core.config import GatewaySettings, Settings


@pytest.fixture(autouse=True)
def isolated_app_environment(monkeypatch):
    for settings in (Settings, GatewaySettings):
        monkeypatch.setitem(settings.model_config, "env_file", None)
        for name in settings.model_fields:
            monkeypatch.delenv(name.upper(), raising=False)


@pytest_asyncio.fixture
async def recommendation_pool():
    async with AsyncExitStack() as stack:

        async def create(*, calls=None, capture=None):
            class Model(UnconfiguredLLMClient):
                async def generate(self, request):
                    if capture is not None:
                        capture.append(request)
                    selected = (
                        calls
                        if calls is not None
                        else (LLMToolCall(tool.name, {}) for tool in request.tools)
                    )
                    return LLMResponse(text="", tool_calls=tuple(selected))

            async def factory():
                return Model()

            pool = await LLMClientPool.create(
                factory,
                pool_size=1,
                max_waiters=1,
                acquire_timeout_seconds=1,
                call_timeout_seconds=1,
                shutdown_grace_seconds=1,
            )
            stack.push_async_callback(pool.aclose)
            return pool

        yield create
