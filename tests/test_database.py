"""실제 DB 없이 풀·TLS·취소 계약을 확인한다. PostgreSQL 통합 결과와 구분한다."""

import asyncio
import logging
import ssl
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.pool import AsyncAdaptedQueuePool, NullPool
from sqlalchemy.util import await_only, greenlet_spawn

from trip_app.core.config import Settings
from trip_app.core.database import (
    Database,
    DatabaseAcquireTimeoutError,
    DatabaseClosedError,
    DatabaseNotConfiguredError,
    DatabaseSessionOwnershipError,
    DatabaseUnavailableError,
    _ConnectionLimit,
    _finish_cleanup,
    _limited_pool_class,
    build_connect_args,
    build_ssl_context,
)


def configuration(**overrides):
    return Settings(
        _env_file=None,
        db_enabled=True,
        database_url="postgresql://test:local-test-only@localhost/test",
        **overrides,
    )


@pytest.mark.parametrize(
    ("mode", "verified", "hostname"),
    [("require", False, False), ("verify-ca", True, False), ("verify-full", True, True)],
)
def test_ssl_modes_are_explicit(mode, verified, hostname):
    context = build_ssl_context(mode)
    assert isinstance(context, ssl.SSLContext)
    assert context.verify_mode == (ssl.CERT_REQUIRED if verified else ssl.CERT_NONE)
    assert context.check_hostname is hostname
    assert build_ssl_context("disable") is False


def test_ssl_ca_is_used_and_bad_content_is_safe(tmp_path):
    # 실행 환경의 시스템 CA 저장소에 의존하지 않는다.
    pem = (Path(__file__).parent / "fixtures" / "test-ca.pem").read_text()
    der = ssl.PEM_cert_to_DER_cert(pem)
    cert = tmp_path / "ca.pem"
    cert.write_text(pem)
    context = build_ssl_context("verify-full", cert)
    assert context.get_ca_certs(binary_form=True) == [der]
    cert.write_text("invalid private certificate content")
    with pytest.raises(DatabaseUnavailableError) as error:
        build_ssl_context("verify-full", cert)
    assert "private" not in str(error.value)


def test_connect_args_separate_budgets_and_schema():
    settings = configuration(
        db_schema="business", db_connection_mode="direct", db_connect_timeout_seconds=2
    )
    runtime = build_connect_args(settings)
    migration = build_connect_args(settings, migration=True)
    assert runtime["server_settings"] == {
        "search_path": '"business",pg_catalog',
        "statement_timeout": "30000",
        "lock_timeout": "5000",
    }
    assert runtime["timeout"] == 2
    assert runtime["command_timeout"] == 30
    assert migration["timeout"] == 10
    assert migration["server_settings"]["statement_timeout"] == "120000"
    assert "command_timeout" not in migration


def test_session_pooler_connection_does_not_send_startup_settings():
    settings = configuration(migration_db_connection_mode="session")
    assert "server_settings" not in build_connect_args(settings)
    assert "server_settings" not in build_connect_args(settings, migration=True)


async def test_engine_pool_selection_and_unused_null_options():
    null = Database(configuration(db_pool_size=20, db_max_concurrent_connections=1))
    queue = Database(configuration(db_pool_mode="queue", db_pool_size=2, db_max_overflow=1))
    try:
        assert isinstance(null.engine.pool, NullPool)
        assert isinstance(queue.engine.pool, AsyncAdaptedQueuePool)
        assert queue.engine.pool.size() == 2
        assert queue.engine.pool._max_overflow == 1
        assert queue.engine.pool._pre_ping
        assert queue.engine.pool._recycle == 300
        assert null.engine.get_execution_options()["schema_translate_map"] == {"app": "trip_app"}
        assert null.engine.sync_engine.hide_parameters
        assert null.engine.echo is False
    finally:
        await null.aclose()
        await queue.aclose()
    assert null.closed and queue.closed
    with pytest.raises(DatabaseClosedError):
        async with null.session():
            pass
    with pytest.raises(DatabaseNotConfiguredError):
        Database(Settings(_env_file=None))


class ConnectionDouble:
    def __init__(self, connections):
        self.closed = False
        self.close_started = asyncio.Event()
        self.allow_close = None
        connections.append(self)

    def rollback(self):
        pass

    def close(self):
        self.close_started.set()
        if self.allow_close is not None:
            await_only(self.allow_close.wait())
        self.closed = True


@asynccontextmanager
async def checked_out(pool):
    connection = await greenlet_spawn(pool.connect)
    try:
        yield connection
    finally:
        await greenlet_spawn(connection.close)


def double_pool(mode, maximum=1, timeout=0.04, **kwargs):
    connections = []
    limit = _ConnectionLimit(maximum, timeout)
    base = NullPool if mode == "null" else AsyncAdaptedQueuePool
    options = {"pool_size": maximum, "max_overflow": 0, "timeout": 0.04} if mode == "queue" else {}
    pool = _limited_pool_class(base, limit)(
        lambda: ConnectionDouble(connections), **options, **kwargs
    )
    return pool, limit, connections


@pytest.mark.parametrize("mode", ["null", "queue"])
async def test_connection_limit_applies_until_checkin_with_finite_wait(mode):
    pool, limit, connections = double_pool(mode)
    try:
        async with checked_out(pool):
            assert limit.in_use == 1
            with pytest.raises(DatabaseAcquireTimeoutError):
                async with checked_out(pool):
                    pytest.fail("활성 연결 상한 초과")
            assert limit.in_use == 1
        assert limit.in_use == 0
        async with checked_out(pool):
            assert limit.in_use == 1
        assert len(connections) == (2 if mode == "null" else 1)
        assert connections[0].closed is (mode == "null")
    finally:
        await greenlet_spawn(pool.dispose)
    assert all(connection.closed for connection in connections)


async def test_queue_wait_timeout_releases_admission_slot():
    # gate 상한보다 재사용 풀이 작으면 queue 자체 timeout이 먼저 동작한다.
    limit = _ConnectionLimit(2, 1)
    connections = []
    pool = _limited_pool_class(AsyncAdaptedQueuePool, limit)(
        lambda: ConnectionDouble(connections), pool_size=1, max_overflow=0, timeout=0.03
    )
    async with checked_out(pool):
        with pytest.raises(DatabaseAcquireTimeoutError):
            async with checked_out(pool):
                pytest.fail("queue 용량 초과")
        assert limit.in_use == 1
    assert limit.in_use == 0
    await greenlet_spawn(pool.dispose)


@pytest.mark.parametrize("mode", ["null", "queue"])
async def test_waiting_cancellation_does_not_consume_a_slot(mode):
    pool, limit, _connections = double_pool(mode, timeout=1)
    async with checked_out(pool):
        task = asyncio.create_task(greenlet_spawn(pool.connect))
        await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert limit.in_use == 1
    assert limit.in_use == 0
    async with checked_out(pool):
        assert limit.in_use == 1
    await greenlet_spawn(pool.dispose)


@pytest.mark.parametrize("mode", ["null", "queue"])
async def test_connect_failure_and_cancel_release_slot(mode):
    for cancel in (False, True):
        entered = asyncio.Event()
        limit = _ConnectionLimit(1, 0.1)

        def creator(entered=entered, cancel=cancel):
            entered.set()
            if cancel:
                await_only(asyncio.Event().wait())
            raise OSError("private DSN from driver")

        base = NullPool if mode == "null" else AsyncAdaptedQueuePool
        pool = _limited_pool_class(base, limit)(creator)
        task = asyncio.create_task(greenlet_spawn(pool.connect))
        await entered.wait()
        assert limit.in_use == (1 if cancel else 0)
        if cancel:
            task.cancel()
        with pytest.raises(asyncio.CancelledError if cancel else OSError):
            await task
        assert limit.in_use == 0
        await greenlet_spawn(pool.dispose)


async def test_null_limit_covers_connection_setup_and_physical_close():
    pool, limit, connections = double_pool("null")
    connection = await greenlet_spawn(pool.connect)
    physical = connections[0]
    physical.allow_close = asyncio.Event()
    close = asyncio.create_task(greenlet_spawn(connection.close))
    await physical.close_started.wait()
    assert limit.in_use == 1
    with pytest.raises(DatabaseAcquireTimeoutError):
        await greenlet_spawn(pool.connect)
    physical.allow_close.set()
    await close
    assert limit.in_use == 0


async def test_cleanup_is_completed_before_repeated_cancellation_propagates():
    started, finish = asyncio.Event(), asyncio.Event()

    async def cleanup():
        started.set()
        await finish.wait()

    task = asyncio.create_task(_finish_cleanup(cleanup()))
    await started.wait()
    task.cancel()
    await asyncio.sleep(0)
    task.cancel()
    await asyncio.sleep(0)
    assert not task.done()
    finish.set()
    with pytest.raises(asyncio.CancelledError):
        await task


async def test_idle_sessions_do_not_hold_slots_and_cross_task_use_is_rejected():
    db = Database(configuration())
    # 표준 AsyncSession 컨텍스트도 소유 task에서 정상적으로 열고 닫힌다.
    async with db.session_factory() as factory_session:
        await factory_session.commit()
    async with db.session() as first, db.session() as second:
        assert first is not second
        assert db.in_use == 0
        await first.commit()  # SQL가 없으면 실제 연결을 획득하지 않는다.
        assert db.in_use == 0
        with pytest.raises(DatabaseSessionOwnershipError):
            await asyncio.create_task(first.execute(text("SELECT 1")))
        assert db.in_use == 0
    await db.aclose()


async def test_shutdown_waits_for_sessions_then_cancels_remaining_owners():
    db = Database(configuration(shutdown_grace_seconds=0.02))
    started = asyncio.Event()

    async def worker():
        async with db.session():
            started.set()
            await asyncio.Event().wait()

    task = asyncio.create_task(worker())
    await started.wait()
    await asyncio.wait_for(db.aclose(), timeout=1)
    assert task.cancelled()
    assert not db._sessions
    assert db.in_use == 0
    assert db.closed
    await db.aclose()


async def test_shutdown_cancellation_still_disposes_engine(monkeypatch):
    db = Database(configuration())
    started, finish = asyncio.Event(), asyncio.Event()
    original = db.engine.dispose

    async def dispose(self, close=True):
        started.set()
        await finish.wait()
        await original()

    monkeypatch.setattr(type(db.engine), "dispose", dispose)
    close = asyncio.create_task(db.aclose())
    await started.wait()
    close.cancel()
    await asyncio.sleep(0)
    assert not close.done()
    finish.set()
    with pytest.raises(asyncio.CancelledError):
        await close
    assert db._disposed


async def test_cleanup_timeout_invalidates_session_and_hides_errors(monkeypatch):
    db = Database(configuration(shutdown_grace_seconds=0.02))
    invalidated = []
    original = AsyncSession.invalidate

    async def stalled_close(session):
        await asyncio.Event().wait()

    async def invalidate(session):
        invalidated.append(session)
        await original(session)

    monkeypatch.setattr(AsyncSession, "close", stalled_close)
    monkeypatch.setattr(AsyncSession, "invalidate", invalidate)
    with pytest.raises(DatabaseUnavailableError):
        async with db.session() as session:
            pass
    assert invalidated == [session]
    assert not db._sessions
    await db.aclose()


async def test_engine_diagnostics_do_not_propagate_sql_or_driver_secrets(caplog):
    db = Database(configuration())
    try:
        with caplog.at_level(logging.DEBUG):
            db.engine.sync_engine.logger.error("SQL secret-bind-value")
            db.engine.pool.logger.error("driver private-dsn-value")
        assert "secret-bind-value" not in caplog.text
        assert "private-dsn-value" not in caplog.text
        assert not db.engine.sync_engine.logger.propagate
        assert not db.engine.pool.logger.propagate
    finally:
        await db.aclose()


async def test_queue_disposal_continues_after_one_connection_close_timeout(monkeypatch):
    db = Database(configuration(db_pool_mode="queue", shutdown_grace_seconds=0.02))
    original = type(db.engine).dispose
    calls = 0

    async def dispose(engine, close=True):
        nonlocal calls
        calls += 1
        if calls == 1:
            await asyncio.Event().wait()
        await original(engine, close=close)

    monkeypatch.setattr(type(db.engine), "dispose", dispose)
    await asyncio.wait_for(db.aclose(), timeout=1)
    assert calls == 2
    assert db._disposed
