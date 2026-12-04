"""업무 DB 자원. 연결 재사용과 실제 연결 사용권의 수명을 구분한다."""

import asyncio
import inspect
import logging
import ssl
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from asyncpg import PostgresError
from sqlalchemy import event, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import AsyncAdaptedQueuePool, NullPool
from sqlalchemy.util import await_only

from trip_app.core.config import Settings


class DatabaseError(RuntimeError):
    """외부 예외·접속 정보를 포함하지 않는 DB 오류."""

    def __init__(self, *args: object) -> None:
        super().__init__("Database operation failed.")


class DatabaseNotConfiguredError(DatabaseError):
    pass


class DatabaseClosedError(DatabaseError):
    pass


class DatabaseAcquireTimeoutError(DatabaseError):
    pass


class DatabaseCommandTimeoutError(DatabaseError):
    pass


class DatabaseUnavailableError(DatabaseError):
    pass


class DatabaseSessionOwnershipError(DatabaseError):
    pass


def build_ssl_context(mode: str, root_cert: Path | None = None) -> ssl.SSLContext | bool:
    """libpq query를 넘기지 않고 asyncpg의 TLS 옵션으로 명시적으로 변환한다."""
    if mode == "disable":
        return False
    if mode not in {"require", "verify-ca", "verify-full"}:
        raise ValueError("Unsupported database TLS mode.")
    try:
        context = ssl.create_default_context(cafile=str(root_cert) if root_cert else None)
    except (OSError, ssl.SSLError):
        raise DatabaseUnavailableError from None
    if mode == "require":
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
    elif mode == "verify-ca":
        context.check_hostname = False
    return context


def build_connect_args(settings: Settings, *, migration: bool = False) -> dict[str, Any]:
    """업무·DDL 연결에 각각 검증된 TLS와 시간 예산을 적용한다."""
    prefix = "migration_db" if migration else "db"
    args: dict[str, Any] = {
        "ssl": build_ssl_context(
            getattr(settings, f"{prefix}_ssl_mode"), getattr(settings, f"{prefix}_ssl_root_cert")
        ),
        "timeout": getattr(settings, f"{prefix}_connect_timeout_seconds"),
        "server_settings": {
            "search_path": f'"{settings.db_schema}",pg_catalog',
            "statement_timeout": str(getattr(settings, f"{prefix}_statement_timeout_ms")),
            "lock_timeout": str(getattr(settings, f"{prefix}_lock_timeout_ms")),
        },
    }
    if migration:
        # Alembic의 default schema 생략 규칙과 업무 스키마 비교가 충돌하지 않게 한다.
        args["server_settings"]["search_path"] = "pg_catalog"
    if not migration:
        args["command_timeout"] = settings.db_command_timeout_seconds
    return args


class _ConnectionLimit:
    def __init__(self, maximum: int, timeout: float) -> None:
        self._semaphore = asyncio.Semaphore(maximum)
        self.timeout = timeout
        self.closed = False
        self.in_use = 0

    async def acquire(self) -> None:
        if self.closed:
            raise DatabaseClosedError
        try:
            async with asyncio.timeout(self.timeout):
                await self._semaphore.acquire()
        except TimeoutError:
            raise DatabaseAcquireTimeoutError from None
        if self.closed:
            self._semaphore.release()
            raise DatabaseClosedError
        self.in_use += 1

    def release(self) -> None:
        self.in_use -= 1
        self._semaphore.release()


def _limited_pool_class(base: type, limit: _ConnectionLimit) -> type:
    class LimitedPool(base):
        # Pool events run after a physical connection may have been created. The
        # admission gate must therefore wrap _do_get, including connection setup.
        def _do_get(self):
            await_only(limit.acquire())
            try:
                return super()._do_get()
            except PoolTimeoutError:
                limit.release()
                raise DatabaseAcquireTimeoutError from None
            except BaseException:
                limit.release()
                raise

        def _do_return_conn(self, record):
            try:
                return super()._do_return_conn(record)
            finally:
                limit.release()

    return LimitedPool


class _OwnedAsyncSession(AsyncSession):
    """Session을 만든 task만 사용할 수 있다. 독립 작업은 새 세션을 연다."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._owner = asyncio.current_task()

    def _check_owner(self) -> None:
        if self._owner is not asyncio.current_task():
            raise DatabaseSessionOwnershipError

    async def __aenter__(self):
        self._check_owner()
        return self

    async def __aexit__(self, exc_type, exc_value, traceback):
        self._check_owner()
        # SQLAlchemy 기본 __aexit__의 별도 close task도 소유 검증과 충돌하지 않는다.
        await _finish_cleanup(AsyncSession.close(self))

    # Guard at attribute access as well as coroutine execution: begin/add are
    # synchronous while execute/commit are async. No implicit task-local session.
    def __getattribute__(self, name):
        operation = super().__getattribute__(name)
        if name in _SESSION_OPERATIONS:
            object.__getattribute__(self, "_check_owner")()
            if inspect.iscoroutinefunction(operation):

                async def owned_operation(*args, **kwargs):
                    self._check_owner()
                    return await operation(*args, **kwargs)

                return owned_operation
            if callable(operation):

                def owned_sync_operation(*args, **kwargs):
                    self._check_owner()
                    return operation(*args, **kwargs)

                return owned_sync_operation
        return operation


_SESSION_OPERATIONS = frozenset(
    {
        "add",
        "add_all",
        "begin",
        "begin_nested",
        "close",
        "commit",
        "connection",
        "delete",
        "delete_all",
        "execute",
        "expunge",
        "expunge_all",
        "flush",
        "get",
        "get_one",
        "invalidate",
        "merge",
        "merge_all",
        "refresh",
        "reset",
        "rollback",
        "run_sync",
        "scalar",
        "scalars",
        "stream",
        "stream_scalars",
    }
)


async def _finish_cleanup(coroutine) -> None:
    """반복 취소에도 반환/연결 종료를 완료한 뒤 취소를 전달한다."""
    task = asyncio.ensure_future(coroutine)
    cancelled = False
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            cancelled = True
    task.result()
    if cancelled:
        raise asyncio.CancelledError


class Database:
    def __init__(self, settings: Settings) -> None:
        if not settings.db_enabled:
            raise DatabaseNotConfiguredError
        self._settings = settings
        self._limit = _ConnectionLimit(
            settings.db_max_concurrent_connections, settings.db_acquire_timeout_seconds
        )
        self._sessions: dict[AsyncSession, asyncio.Task] = {}
        self._sessions_empty = asyncio.Event()
        self._sessions_empty.set()
        self._shutdown_lock = asyncio.Lock()
        self._disposed = False
        self._close_task: asyncio.Task | None = None
        pool_base = NullPool if settings.db_pool_mode == "null" else AsyncAdaptedQueuePool
        options: dict[str, Any] = {}
        if settings.db_pool_mode == "queue":
            options.update(
                pool_size=settings.db_pool_size,
                max_overflow=settings.db_max_overflow,
                pool_timeout=settings.db_pool_timeout_seconds,
                pool_recycle=settings.db_pool_recycle_seconds,
                pool_pre_ping=settings.db_pool_pre_ping,
            )
        # These loggers belong only to this engine. Driver exception text may
        # contain credentials, so SQLAlchemy's diagnostic output is suppressed.
        for name in (
            "sqlalchemy.engine.Engine.trip_app_db",
            f"{__name__}.LimitedPool.trip_app_db",
        ):
            private_logger = logging.getLogger(name)
            private_logger.handlers = [logging.NullHandler()]
            private_logger.propagate = False
        try:
            self.engine = create_async_engine(
                settings.normalized_database_url(),
                connect_args=build_connect_args(settings),
                poolclass=_limited_pool_class(pool_base, self._limit),
                hide_parameters=True,
                echo=False,
                logging_name="trip_app_db",
                pool_logging_name="trip_app_db",
                execution_options={"schema_translate_map": {"app": settings.db_schema}},
                **options,
            )
        except Exception:
            raise DatabaseUnavailableError from None

        @event.listens_for(self.engine.sync_engine, "begin")
        def configure_transaction(connection):
            # 재사용 연결의 이전 세션 상태에 의존하지 않는다. 값은 검증한 식별자·정수다.
            connection.exec_driver_sql(
                f'SET LOCAL search_path TO "{settings.db_schema}", pg_catalog'
            )
            connection.exec_driver_sql(
                f"SET LOCAL statement_timeout = {settings.db_statement_timeout_ms}"
            )
            connection.exec_driver_sql(f"SET LOCAL lock_timeout = {settings.db_lock_timeout_ms}")

        self.session_factory = async_sessionmaker(
            self.engine, class_=_OwnedAsyncSession, expire_on_commit=False, autoflush=False
        )

    @property
    def closed(self) -> bool:
        return self._limit.closed

    @property
    def in_use(self) -> int:
        return self._limit.in_use

    async def _close_session(self, session: AsyncSession) -> None:
        try:
            async with asyncio.timeout(self._settings.shutdown_grace_seconds):
                # 전용 정리 task에서 실행하므로 공개 메서드의 task 소유 검증을 우회한다.
                await AsyncSession.close(session)
        except (TimeoutError, SQLAlchemyError, OSError, PostgresError):
            try:
                async with asyncio.timeout(self._settings.shutdown_grace_seconds):
                    await AsyncSession.invalidate(session)
            except (TimeoutError, SQLAlchemyError, OSError, PostgresError):
                pass
            raise DatabaseUnavailableError from None

    @asynccontextmanager
    async def session(self) -> AsyncIterator[AsyncSession]:
        if self.closed:
            raise DatabaseClosedError
        session = self.session_factory()
        self._sessions[session] = asyncio.current_task()
        self._sessions_empty.clear()
        try:
            try:
                yield session
            except DatabaseError:
                raise
            except TimeoutError:
                raise DatabaseCommandTimeoutError from None
            except SQLAlchemyError as error:
                if getattr(getattr(error, "orig", None), "sqlstate", None) in {"57014", "55P03"}:
                    raise DatabaseCommandTimeoutError from None
                raise DatabaseUnavailableError from None
            except (OSError, PostgresError):
                raise DatabaseUnavailableError from None
        finally:
            try:
                await _finish_cleanup(self._close_session(session))
            finally:
                self._sessions.pop(session, None)
                if not self._sessions:
                    self._sessions_empty.set()

    async def check_connection(self) -> None:
        """DB 활성 시 실제 SELECT를 수행한다. 스키마/업무 테이블 DDL은 수행하지 않는다."""
        try:
            async with self.session() as session:
                await session.execute(text("SELECT 1"))
        except (DatabaseError, asyncio.CancelledError):
            raise
        except Exception:
            raise DatabaseUnavailableError from None

    async def _shutdown(self, initiator: asyncio.Task | None) -> None:
        async with self._shutdown_lock:
            if self._disposed:
                return
            self._limit.closed = True
            try:
                # 자신의 세션 안에서 종료해도 자기 자신을 기다리는 교착을 만들지 않는다.
                for session, owner in tuple(self._sessions.items()):
                    if owner is initiator:
                        await _finish_cleanup(self._close_session(session))
                        self._sessions.pop(session, None)
                if not self._sessions:
                    self._sessions_empty.set()
                async with asyncio.timeout(self._settings.shutdown_grace_seconds):
                    await self._sessions_empty.wait()
            except TimeoutError:
                owners = {
                    owner
                    for owner in self._sessions.values()
                    if owner is not initiator and not owner.done()
                }
                for owner in owners:
                    owner.cancel()
                if owners:
                    await asyncio.wait(owners, timeout=self._settings.shutdown_grace_seconds)
                for session in tuple(self._sessions):
                    try:
                        await _finish_cleanup(self._close_session(session))
                    finally:
                        self._sessions.pop(session, None)
                self._sessions_empty.set()
            finally:
                try:
                    await _finish_cleanup(self._dispose_engine())
                finally:
                    self._disposed = True

    async def _dispose_engine(self) -> None:
        # queue.dispose가 한 연결의 종료에서 취소되면 아직 큐에 남은 연결도 닫는다.
        # 새 checkout은 이미 차단했고 유휴 연결은 최대 pool_size개다.
        attempts = self._settings.db_pool_size + 1 if self._settings.db_pool_mode == "queue" else 1
        for _ in range(attempts):
            try:
                async with asyncio.timeout(self._settings.shutdown_grace_seconds):
                    await self.engine.dispose()
                return
            except TimeoutError:
                continue
            except (SQLAlchemyError, OSError, PostgresError):
                raise DatabaseUnavailableError from None
        raise DatabaseUnavailableError

    async def aclose(self) -> None:
        if self._close_task is None:
            self._close_task = asyncio.create_task(self._shutdown(asyncio.current_task()))
        await _finish_cleanup(asyncio.shield(self._close_task))
