"""DB/LLM 앱 수명 통합: DB 연결은 명시적인 더블로 검증한다."""

import asyncio
from contextlib import asynccontextmanager
from typing import Annotated

import pytest
from fastapi import Depends
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession

from trip_app.core.config import Settings
from trip_app.core.database import (
    DatabaseAcquireTimeoutError,
    DatabaseClosedError,
    DatabaseCommandTimeoutError,
    DatabaseNotConfiguredError,
    DatabaseUnavailableError,
)
from trip_app.dependencies.db import get_db_session
from trip_app.main import create_app


@pytest.fixture
def configured():
    return Settings(
        _env_file=None,
        app_env="test",
        db_enabled=True,
        database_url="postgresql://test:local-test-only@127.0.0.1:5432/test",
        db_connection_mode="direct",
        db_ssl_mode="disable",
    )


@pytest.fixture
def fake_database(monkeypatch):
    class FakeDatabase:
        instances = []
        startup_failure = None

        def __init__(self, settings):
            self.closed = False
            self.checks = 0
            self.failure = self.startup_failure
            self.sessions = []
            self.__class__.instances.append(self)

        async def check_connection(self):
            self.checks += 1
            if self.failure:
                raise self.failure

        @asynccontextmanager
        async def session(self):
            session = object()
            self.sessions.append(session)
            try:
                yield session
            finally:
                self.sessions.remove(session)

        async def aclose(self):
            self.closed = True

    monkeypatch.setattr("trip_app.main.Database", FakeDatabase)
    return FakeDatabase


class Client:
    def __init__(self):
        self.closed = False

    async def aclose(self):
        self.closed = True


def test_default_lifespan_loads_settings_and_owns_db_and_llm_pool(
    tmp_path, monkeypatch, fake_database
):
    clients = []

    def gemini_chat_client(*, model, api_key, timeout):
        assert model == "test-model"
        assert api_key == "test-key"
        assert timeout == 10
        client = Client()
        clients.append(client)
        return client

    env_file = tmp_path / ".env"
    monkeypatch.setitem(Settings.model_config, "env_file", env_file)
    monkeypatch.setattr("trip_app.main.GeminiChatClient", gemini_chat_client)
    application = create_app()
    env_file.write_text(
        "DB_ENABLED=true\n"
        "DATABASE_URL=postgresql://test@127.0.0.1:5432/test\n"
        "DB_CONNECTION_MODE=direct\n"
        "DB_SSL_MODE=disable\n"
        "RECOMMENDATION_MODEL=test-model\n"
        "GEMINI_API_KEY=test-key\n"
        "LLM_POOL_SIZE=1\n"
        "LLM_CALL_TIMEOUT_SECONDS=10\n",
        encoding="utf-8",
    )
    assert application.state.resources is None
    assert not fake_database.instances and not clients

    with TestClient(application) as client:
        for _ in range(2):
            ready = client.get("/api/v1/health/ready").json()
            assert ready["database"] == "connected"
            assert ready["llm"] == "configured"
        assert len(fake_database.instances) == len(clients) == 1
        assert fake_database.instances[0].checks == 3

    assert application.state.resources is None
    assert fake_database.instances[0].closed
    assert clients[0].closed


async def test_db_failure_closes_db_and_llm_before_resources_are_published(
    configured, fake_database
):
    clients = []

    async def factory():
        client = Client()
        clients.append(client)
        return client

    fake_database.startup_failure = DatabaseUnavailableError()
    application = create_app(configured, llm_client_factory=factory)
    with pytest.raises(DatabaseUnavailableError):
        async with application.router.lifespan_context(application):
            pytest.fail("필수 DB 확인에 실패한 앱이 시작됨")
    assert fake_database.instances[0].closed
    assert all(client.closed for client in clients)
    assert application.state.resources is None


async def test_startup_cancel_closes_prepared_resources(configured, fake_database):
    fake_database.startup_failure = asyncio.CancelledError()
    application = create_app(configured)
    with pytest.raises(asyncio.CancelledError):
        async with application.router.lifespan_context(application):
            pytest.fail("취소된 앱이 시작됨")
    assert fake_database.instances[0].closed
    assert application.state.resources is None


def test_local_mode_never_constructs_database(fake_database):
    with TestClient(create_app(Settings(_env_file=None))) as client:
        assert client.get("/api/v1/health/ready").json()["database"] == "unconfigured"
    assert fake_database.instances == []


def test_ready_checks_connection_and_reports_failure(configured, fake_database):
    application = create_app(configured)
    with TestClient(application) as client:
        db = application.state.resources.database
        assert db.checks == 1
        assert client.get("/api/v1/health/ready").json()["database"] == "connected"
        assert db.checks == 2
        db.failure = DatabaseUnavailableError("postgresql://private-dsn:secret@host/db")
        response = client.get("/api/v1/health/ready")
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "database_unavailable"
        assert "private-dsn" not in response.text
        assert "secret" not in response.text
        assert client.get("/api/v1/health/live").json() == {"status": "ok"}
        pool = application.state.resources.llm_pool
    assert db.closed and pool.closed
    assert application.state.resources is None


@pytest.mark.parametrize(
    ("error", "status", "code"),
    [
        (DatabaseNotConfiguredError, 503, "database_not_configured"),
        (DatabaseClosedError, 503, "database_closed"),
        (DatabaseUnavailableError, 503, "database_unavailable"),
        (DatabaseAcquireTimeoutError, 504, "database_acquire_timeout"),
        (DatabaseCommandTimeoutError, 504, "database_command_timeout"),
    ],
)
def test_db_errors_use_safe_existing_contract(error, status, code):
    application = create_app(Settings(_env_file=None))

    @application.get("/_test/error")
    async def fail():
        raise error("postgresql://private:secret@host/db")

    with TestClient(application) as client:
        response = client.get("/_test/error")
    assert response.status_code == status
    assert response.json()["error"]["code"] == code
    assert response.json()["error"]["request_id"] == response.headers["X-Request-ID"]
    assert "secret" not in response.text


def test_db_dependency_uses_request_scope_and_fails_explicitly_without_db(
    configured, fake_database
):
    def install_endpoint(application):
        @application.get("/_test/session")
        async def inspect(session: Annotated[AsyncSession, Depends(get_db_session)]):
            db = application.state.resources.database
            assert session in db.sessions
            return {"active": len(db.sessions)}

    application = create_app(configured)
    install_endpoint(application)
    with TestClient(application) as client:
        assert client.get("/_test/session").json() == {"active": 1}
        assert application.state.resources.database.sessions == []
    local = create_app(Settings(_env_file=None))
    install_endpoint(local)
    with TestClient(local) as client:
        response = client.get("/_test/session")
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "database_not_configured"
