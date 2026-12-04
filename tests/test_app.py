import asyncio
import importlib
import json
from typing import Annotated
from uuid import UUID

import httpx2 as httpx
import pytest
from fastapi import Depends
from fastapi.testclient import TestClient

from trip_app.core.client import (
    AcquireTimeoutError,
    CallTimeoutError,
    LLMClientPool,
    LLMMessage,
    LLMNotConfiguredError,
    LLMRequest,
    PoolBusyError,
    PoolClosedError,
    PoolUnavailableError,
)
from trip_app.core.config import Settings
from trip_app.core.logger import JsonFormatter, request_id_context
from trip_app.dependencies.clients import get_llm_pool
from trip_app.dependencies.config import get_settings
from trip_app.dependencies.services import get_health_service
from trip_app.main import app, create_app


@pytest.fixture
def settings():
    return Settings(_env_file=None, app_env="test")


class LifecycleClient:
    def __init__(self):
        self.close_count = 0

    async def generate(self, request):
        raise AssertionError("모델 호출을 하지 않는 테스트다")

    async def stream(self, request):
        raise AssertionError("스트림을 호출하지 않는 테스트다")
        yield

    async def aclose(self):
        self.close_count += 1


def test_import_does_not_create_resources():
    assert callable(app)
    assert app.state.resources is None


def test_resources_follow_lifespan_and_apps_are_isolated(settings):
    first, second = create_app(settings), create_app(settings)
    assert first.state.resources is None
    with TestClient(first), TestClient(second):
        assert first.state.resources is not second.state.resources
        assert first.state.resources.llm_pool is not second.state.resources.llm_pool
        assert first.state.resources.settings is settings
        pool = first.state.resources.llm_pool
    assert pool.closed
    assert first.state.resources is None
    assert second.state.resources is None


def test_cleanup_after_lifespan_body_failure(settings):
    application = create_app(settings)
    with pytest.raises(RuntimeError, match="body failure"):
        with TestClient(application):
            pool = application.state.resources.llm_pool
            raise RuntimeError("body failure")
    assert application.state.resources is None
    assert pool.closed


def test_startup_failure_closes_partial_clients(settings):
    first_client = LifecycleClient()
    calls = 0

    async def factory():
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("second creation failed")
        return first_client

    application = create_app(settings, llm_client_factory=factory)
    with pytest.raises(RuntimeError, match="second creation failed"), TestClient(application):
        pytest.fail("시작 실패 앱이 요청 처리에 진입했다")
    assert calls == 2
    assert first_client.close_count == 1
    assert application.state.resources is None


def test_configured_factory_is_used_once_per_slot_and_closed(settings):
    clients = []

    async def factory():
        client = LifecycleClient()
        clients.append(client)
        return client

    application = create_app(settings, llm_client_factory=factory)
    with TestClient(application) as client:
        assert client.get("/api/v1/health/ready").json() == {
            "status": "ready",
            "llm": "configured",
            "database": "unconfigured",
        }
        assert len(clients) == settings.llm_pool_size
        assert all(item.close_count == 0 for item in clients)
    assert all(item.close_count == 1 for item in clients)


def test_recommendation_environment_configures_pool_without_network():
    settings = Settings(
        _env_file=None, app_env="test", recommendation_model="model", gemini_api_key="test-key"
    )
    application = create_app(settings)
    with TestClient(application) as client:
        assert client.get("/api/v1/health/ready").json()["llm"] == "configured"
        pool = application.state.resources.llm_pool
    assert pool.closed


def test_health_and_openapi_have_only_implemented_endpoints(settings):
    with TestClient(create_app(settings)) as client:
        assert client.get("/api/v1/health/live").json() == {"status": "ok"}
        assert client.get("/api/v1/health/ready").json() == {
            "status": "ready",
            "llm": "unconfigured",
            "database": "unconfigured",
        }
        paths = client.get("/openapi.json").json()["paths"]
        assert {
            "/api/v1/health/live",
            "/api/v1/health/ready",
            "/api/v1/users/sessions",
            "/api/v1/meetings",
            "/api/v1/meetings/{meeting_id}/games",
            "/api/v1/meetings/{meeting_id}/games/{round_id}/submission",
        } <= set(paths)
        assert client.get("/api/v1/trips").status_code == 404


def test_domain_router_scaffolds_exist():
    for name in (
        "trips",
        "photos",
        "histories",
    ):
        domain = importlib.import_module(f"trip_app.{name}.routers")
        assert domain.router.routes == []


@pytest.mark.parametrize("path", ["/api/v1/health/live", "/api/v1/health/ready", "/not-found"])
def test_server_request_ids_even_on_errors(settings, path):
    with TestClient(create_app(settings)) as client:
        first = client.get(path, headers={"X-Request-ID": "untrusted"})
        second = client.get(path)
    assert UUID(first.headers["X-Request-ID"]).version == 4
    assert first.headers["X-Request-ID"] != second.headers["X-Request-ID"]
    if first.status_code >= 400:
        assert first.json()["error"]["request_id"] == first.headers["X-Request-ID"]


def test_dependencies_share_app_resources_and_allow_override(settings):
    application = create_app(settings)

    @application.get("/_test/resources")
    async def inspect(
        configuration: Annotated[Settings, Depends(get_settings)],
        pool: Annotated[LLMClientPool, Depends(get_llm_pool)],
    ):
        return {
            "settings": configuration is settings,
            "pool": pool is application.state.resources.llm_pool,
        }

    with TestClient(application) as client:
        assert client.get("/_test/resources").json() == {"settings": True, "pool": True}
        application.dependency_overrides[get_settings] = lambda: Settings(_env_file=None)
        application.dependency_overrides[get_llm_pool] = lambda: object()
        assert client.get("/_test/resources").json() == {"settings": False, "pool": False}


def test_health_router_uses_service_dependency(settings):
    class Replacement:
        async def readiness(self):
            raise PoolClosedError

    application = create_app(settings)
    application.dependency_overrides[get_health_service] = Replacement
    with TestClient(application) as client:
        response = client.get("/api/v1/health/ready")
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "pool_closed"


def test_request_without_lifespan_is_rejected(settings):
    # 컨텍스트 없이 쓰는 TestClient는 lifespan을 실행하지 않는다.
    client = TestClient(create_app(settings))
    try:
        response = client.get("/api/v1/health/ready")
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "app_not_ready"
    finally:
        client.close()


def test_unconfigured_llm_returns_explicit_error(settings):
    application = create_app(settings)

    @application.get("/_test/llm")
    async def call_llm(pool: Annotated[LLMClientPool, Depends(get_llm_pool)]):
        async with pool.acquire() as lease:
            await lease.generate(LLMRequest(messages=(LLMMessage(role="user", content="hello"),)))

    with TestClient(application) as client:
        response = client.get("/_test/llm")
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "llm_not_configured"
    assert response.json()["error"]["request_id"] == response.headers["X-Request-ID"]


@pytest.mark.parametrize(
    ("exception", "status", "code"),
    [
        (PoolBusyError, 503, "pool_busy"),
        (PoolClosedError, 503, "pool_closed"),
        (PoolUnavailableError, 503, "pool_unavailable"),
        (AcquireTimeoutError, 504, "llm_acquire_timeout"),
        (CallTimeoutError, 504, "llm_call_timeout"),
        (LLMNotConfiguredError, 503, "llm_not_configured"),
    ],
)
def test_http_error_mapping(settings, exception, status, code):
    application = create_app(settings)

    @application.get("/_test/failure")
    async def fail():
        raise exception("private-provider-token")

    with TestClient(application) as client:
        response = client.get("/_test/failure")
    assert response.status_code == status
    assert response.json()["error"]["code"] == code
    assert response.json()["error"]["request_id"] == response.headers["X-Request-ID"]
    assert "private-provider-token" not in response.text


def test_internal_errors_and_validation_hide_input(settings):
    application = create_app(settings)

    @application.get("/_test/internal")
    async def internal():
        raise RuntimeError("private-provider-token")

    @application.get("/_test/validate")
    async def validate(count: int):
        return {"count": count}

    with TestClient(application) as client:
        for url, status, code in (
            ("/_test/internal", 500, "internal_error"),
            ("/_test/validate?count=private-provider-token", 422, "invalid_request"),
        ):
            response = client.get(url)
            assert response.status_code == status
            assert response.json()["error"]["code"] == code
            assert "private-provider-token" not in response.text
            assert response.json()["error"]["request_id"] == response.headers["X-Request-ID"]


async def test_concurrent_request_context_and_safe_http_logs(settings, monkeypatch):
    import logging

    application = create_app(settings)
    arrived = 0
    all_arrived = asyncio.Event()
    records = []
    formatter = JsonFormatter("test")

    @application.get("/_test/concurrent/{item_id}")
    async def concurrent(item_id: str):
        nonlocal arrived
        arrived += 1
        if arrived == 8:
            all_arrived.set()
        await asyncio.wait_for(all_arrived.wait(), timeout=5)
        return {"request_id": request_id_context.get()}

    http_logger = logging.getLogger("trip_app.http")
    original_handle = http_logger.handle

    def capture(record):
        records.append(json.loads(formatter.format(record)))
        original_handle(record)

    monkeypatch.setattr(http_logger, "handle", capture)
    async with application.router.lifespan_context(application):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=application), base_url="http://testserver"
        ) as client:
            responses = await asyncio.gather(
                *(
                    client.get(
                        f"/_test/concurrent/private-{i}?token=private-token",
                        headers={"Authorization": "Bearer private-token"},
                    )
                    for i in range(8)
                )
            )
    ids = [response.headers["X-Request-ID"] for response in responses]
    assert len(set(ids)) == 8
    assert all(
        response.json()["request_id"] == identifier
        for response, identifier in zip(responses, ids, strict=True)
    )
    assert {record["request_id"] for record in records} == set(ids)
    assert all(record["route_template"] == "/_test/concurrent/{item_id}" for record in records)
    assert "private-" not in json.dumps(records)
    assert request_id_context.get() is None
