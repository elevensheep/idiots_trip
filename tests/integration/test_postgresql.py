"""명시적으로 허용한 로컬 PostgreSQL에서만 DDL·트랜잭션을 검증한다."""

import asyncio
import os
from uuid import uuid4

import pytest
import pytest_asyncio
from pydantic import SecretStr
from sqlalchemy import Column, Integer, MetaData, String, Table, select, text
from sqlalchemy.engine import make_url

from trip_app.core.config import Settings
from trip_app.core.database import (
    Database,
    DatabaseAcquireTimeoutError,
    DatabaseCommandTimeoutError,
    DatabaseUnavailableError,
)

# tests/conftest.py는 앱 환경을 격리하므로 전용 TEST_* 설정만 사용한다.
TEST_URL = os.environ.get("TEST_POSTGRES_URL")
ALLOW_DDL = os.environ.get("TEST_POSTGRES_ALLOW_DDL") == "1"
pytestmark = pytest.mark.skipif(
    not TEST_URL or not ALLOW_DDL,
    reason="실제 PostgreSQL 미실행: TEST_POSTGRES_URL과 TEST_POSTGRES_ALLOW_DDL=1 필요",
)


@pytest_asyncio.fixture(params=["null", "queue"])
async def database(request):
    # 원격 Supabase 자격 증명으로 실수로 테스트 DDL을 적용하지 않는다.
    try:
        host = make_url(TEST_URL).host
    except Exception:
        pytest.fail("TEST_POSTGRES_URL 형식을 확인하세요.", pytrace=False)
    if host not in {"localhost", "127.0.0.1", "::1"}:
        pytest.fail("통합 테스트 DDL은 로컬 전용 PostgreSQL에서만 허용합니다.", pytrace=False)
    schema = f"trip_app_test_{uuid4().hex}"
    configuration = Settings(
        _env_file=None,
        app_env="test",
        db_enabled=True,
        database_url=TEST_URL,
        db_connection_mode="direct",
        db_schema=schema,
        db_ssl_mode="disable",
        db_max_concurrent_connections=3,
        db_pool_mode=request.param,
    )
    db = Database(configuration)
    try:
        await db.check_connection()
        async with db.session() as session:
            await session.execute(text(f'CREATE SCHEMA "{schema}"'))
            await session.execute(
                text(f'CREATE TABLE "{schema}".probe (id integer PRIMARY KEY, value text NOT NULL)')
            )
            await session.commit()
        yield db, schema
    finally:
        try:
            async with db.session() as session:
                await session.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
                await session.commit()
        finally:
            await db.aclose()


async def test_postgresql_sessions_are_distinct_and_isolate_uncommitted_data(database):
    db, schema = database
    inserted = asyncio.Event()
    observed = asyncio.Event()
    sessions = []

    async def writer():
        async with db.session() as session:
            sessions.append(session)
            await session.execute(
                text(f'INSERT INTO "{schema}".probe VALUES (1, :value)'), {"value": "committed"}
            )
            inserted.set()
            await observed.wait()
            await session.commit()

    async def reader():
        await inserted.wait()
        async with db.session() as session:
            sessions.append(session)
            assert await session.scalar(text(f'SELECT count(*) FROM "{schema}".probe')) == 0
            await session.rollback()
        observed.set()

    await asyncio.wait_for(asyncio.gather(writer(), reader()), timeout=20)
    assert sessions[0] is not sessions[1]
    async with db.session() as session:
        assert await session.scalar(text(f'SELECT value FROM "{schema}".probe WHERE id=1')) == (
            "committed"
        )


async def test_postgresql_rollback_and_session_cleanup_do_not_commit(database):
    db, schema = database
    async with db.session() as session:
        await session.execute(text(f"INSERT INTO \"{schema}\".probe VALUES (1, 'rollback')"))
        await session.rollback()
    with pytest.raises(RuntimeError, match="업무 실패"):
        async with db.session() as session:
            await session.execute(text(f"INSERT INTO \"{schema}\".probe VALUES (2, 'failure')"))
            raise RuntimeError("업무 실패")
    async with db.session() as session:
        await session.execute(text(f"INSERT INTO \"{schema}\".probe VALUES (3, 'uncommitted')"))
    async with db.session() as session:
        assert await session.scalar(text(f'SELECT count(*) FROM "{schema}".probe')) == 0


async def test_postgresql_cancelled_query_releases_connection(database):
    db, _schema = database
    started = asyncio.Event()

    async def slow_query():
        async with db.session() as session:
            started.set()
            await session.execute(text("SELECT pg_sleep(20)"))

    task = asyncio.create_task(slow_query())
    await started.wait()
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await asyncio.wait_for(db.check_connection(), timeout=10)
    assert db.in_use == 0


async def test_runtime_schema_translation_and_transaction_defaults(database):
    db, schema = database
    probe = Table("probe", MetaData(schema="app"), Column("id", Integer), Column("value", String))
    async with db.session() as session:
        await session.execute(probe.insert().values(id=1, value="translated"))
        await session.commit()
        assert await session.scalar(select(probe.c.value)) == "translated"
        assert await session.scalar(text("SHOW search_path")) == f"{schema}, pg_catalog"
        # 세션 상태를 바꿔도 다음 업무 트랜잭션은 검증한 설정값을 다시 적용한다.
        await session.execute(text("SET statement_timeout = '2min'"))
        await session.commit()
        assert await session.scalar(text("SHOW statement_timeout")) == "30s"


async def test_postgresql_lock_timeout_rolls_back_and_releases_connection(database):
    source, schema = database
    db = Database(source._settings.model_copy(update={"db_lock_timeout_ms": 30}))
    try:
        async with db.session() as setup:
            await setup.execute(text(f"INSERT INTO \"{schema}\".probe VALUES (1, 'original')"))
            await setup.commit()
        async with db.session() as holder:
            await holder.execute(text(f'SELECT * FROM "{schema}".probe WHERE id=1 FOR UPDATE'))

            async def blocked_writer():
                async with db.session() as writer:
                    await writer.execute(
                        text(f"UPDATE \"{schema}\".probe SET value='blocked' WHERE id=1")
                    )

            with pytest.raises(DatabaseCommandTimeoutError):
                await asyncio.create_task(blocked_writer())
            assert db.in_use == 1
            await holder.rollback()
        assert db.in_use == 0
        await db.check_connection()
    finally:
        await db.aclose()


async def test_limit_follows_actual_checkout_and_commit_not_session_scope(database):
    source, _schema = database
    settings = source._settings.model_copy(
        update={
            "db_max_concurrent_connections": 1,
            "db_pool_size": 1,
            "db_acquire_timeout_seconds": 0.05,
        }
    )
    db = Database(settings)
    try:
        async with db.session() as first:
            await first.execute(text("SELECT 1"))
            assert db.in_use == 1
            with pytest.raises(DatabaseAcquireTimeoutError):
                await asyncio.create_task(db.check_connection())
            assert db.in_use == 1
            await first.commit()
            assert db.in_use == 0
            # first는 아직 열려 있어도 commit으로 실제 연결을 반환했으므로 진행한다.
            await asyncio.create_task(db.check_connection())
            assert db.in_use == 0
            await first.execute(text("SELECT 1"))
        assert db.in_use == 0
    finally:
        await db.aclose()


async def test_server_and_driver_timeouts_return_connections(database):
    source, _schema = database
    for statement_ms, command_seconds in ((30, 2), (5000, 0.03)):
        db = Database(
            source._settings.model_copy(
                update={
                    "db_statement_timeout_ms": statement_ms,
                    "db_command_timeout_seconds": command_seconds,
                }
            )
        )
        try:
            with pytest.raises(DatabaseCommandTimeoutError):
                async with db.session() as session:
                    await session.execute(text("SELECT pg_sleep(3)"))
            assert db.in_use == 0
            await db.check_connection()
            assert db.in_use == 0
        finally:
            await db.aclose()


async def test_failed_login_releases_admission_and_hides_driver_message(database):
    source, _schema = database
    url = source._settings.normalized_database_url().set(username=f"absent_{uuid4().hex}")
    db = Database(
        source._settings.model_copy(
            update={"database_url": SecretStr(url.render_as_string(hide_password=False))}
        )
    )
    try:
        for _ in range(2):
            with pytest.raises(DatabaseUnavailableError) as error:
                async with db.session() as session:
                    await session.execute(text("SELECT 1"))
            assert "absent_" not in str(error.value)
            assert db.in_use == 0
    finally:
        await db.aclose()


@pytest.mark.parametrize("connection_mode", ["direct", "session"])
async def test_alembic_uses_only_prepared_business_schema(database, monkeypatch, connection_mode):
    from alembic import command
    from alembic.config import Config

    db, schema = database
    monkeypatch.setenv("MIGRATION_DATABASE_URL", TEST_URL)
    monkeypatch.setenv("MIGRATION_DB_CONNECTION_MODE", connection_mode)
    monkeypatch.setenv("MIGRATION_DB_SSL_MODE", "disable")
    monkeypatch.setenv("DB_SCHEMA", schema)
    config = Config("alembic.ini")
    # 명령은 자체 asyncio.run을 사용한다. DB DDL은 이 로컬 테스트 스키마만 사용한다.
    await asyncio.to_thread(command.upgrade, config, "head")
    await asyncio.to_thread(command.current, config)
    await asyncio.to_thread(command.check, config)
    async with db.session() as session:
        tables = set(
            (
                await session.scalars(
                    text("SELECT tablename FROM pg_catalog.pg_tables WHERE schemaname=:schema"),
                    {"schema": schema},
                )
            ).all()
        )
        from trip_app.core.models import Base

        assert tables == {"probe", "alembic_version"} | {
            table.name for table in Base.metadata.tables.values()
        }


async def test_fastapi_lifespan_and_request_dependency_use_real_postgresql(database):
    from typing import Annotated

    import httpx2 as httpx
    from fastapi import Depends
    from sqlalchemy.ext.asyncio import AsyncSession

    from trip_app.dependencies.db import get_db_session
    from trip_app.main import create_app

    source, schema = database
    application = create_app(source._settings)

    @application.get("/_test/db")
    async def probe(session: Annotated[AsyncSession, Depends(get_db_session)]):
        return {"value": await session.scalar(text("SELECT 1"))}

    async with application.router.lifespan_context(application):
        resources = application.state.resources
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=application), base_url="http://testserver"
        ) as client:
            assert (await client.get("/_test/db")).json() == {"value": 1}
            assert resources.database.in_use == 0
            assert (await client.get("/api/v1/health/ready")).json()["database"] == "connected"
            assert resources.database.in_use == 0
        async with source.session() as session:
            tables = list(
                await session.scalars(
                    text("SELECT tablename FROM pg_catalog.pg_tables WHERE schemaname=:schema"),
                    {"schema": schema},
                )
            )
            assert tables == ["probe"]  # 앱 시작·요청은 DDL을 실행하지 않는다.
    assert resources.database.closed and resources.llm_pool.closed
    assert application.state.resources is None
