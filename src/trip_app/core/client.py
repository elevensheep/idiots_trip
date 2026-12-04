"""제공자 중립 비동기 LLM 계약과 앱 수명 풀.

슬롯마다 독립된 클라이언트를 배타적으로 대여한다. 호출 시간 초과·취소·치명
오류가 발생하면 클라이언트를 폐기한다. 자동 재생성·재시도는 하지 않으며,
모든 슬롯을 잃으면 PoolUnavailableError를 반환한다. 대화 상태는 저장하지 않는다.
"""

from __future__ import annotations

import asyncio
import logging
import math
import sys
from collections import deque
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from langchain_core.tools import BaseTool

logger = logging.getLogger(__name__)


class LLMPoolError(Exception):
    """앱 계층 LLM 자원 오류."""


class PoolBusyError(LLMPoolError):
    """동시 사용 슬롯과 대기열 포화."""


class PoolClosedError(LLMPoolError):
    """풀 종료 또는 사용권 회수."""


class PoolUnavailableError(LLMPoolError):
    """정상 클라이언트 슬롯이 남아 있지 않음."""


class AcquireTimeoutError(LLMPoolError):
    """슬롯 획득 시간 초과."""


class CallTimeoutError(LLMPoolError):
    """호출·스트림·스트림 정리 시간 초과."""


class LLMNotConfiguredError(LLMPoolError):
    """외부 제공자 미연결."""


class LLMClientFatalError(LLMPoolError):
    """어댑터가 재사용 불가능하다고 분류한 오류."""


@dataclass(frozen=True, slots=True)
class LLMMessage:
    role: str
    content: str


@dataclass(frozen=True, slots=True)
class LLMRequest:
    messages: tuple[LLMMessage, ...]
    options: Mapping[str, object] = field(default_factory=dict)
    tools: tuple[BaseTool, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "messages", tuple(self.messages))
        object.__setattr__(self, "tools", tuple(self.tools))
        object.__setattr__(self, "options", MappingProxyType(dict(self.options)))


@dataclass(frozen=True, slots=True)
class LLMToolCall:
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True, slots=True)
class LLMResponse:
    text: str
    tool_calls: tuple[LLMToolCall, ...] = ()


class AsyncLLMClient(Protocol):
    async def generate(self, request: LLMRequest) -> LLMResponse: ...

    def stream(self, request: LLMRequest) -> AsyncIterator[str]: ...

    async def aclose(self) -> None:
        """진행 중 스트림과 소유한 전송 자원을 모두 닫는다."""
        ...


LLMClientFactory = Callable[[], Awaitable[AsyncLLMClient]]


class UnconfiguredLLMClient:
    """외부 통신을 하지 않는 기본 어댑터. 모델 응답을 흉내 내지 않는다."""

    async def generate(self, request: LLMRequest) -> LLMResponse:
        raise LLMNotConfiguredError

    async def stream(self, request: LLMRequest) -> AsyncIterator[str]:
        raise LLMNotConfiguredError
        yield ""  # pragma: no cover

    async def aclose(self) -> None:
        pass


async def create_unconfigured_client() -> AsyncLLMClient:
    return UnconfiguredLLMClient()


class _DeadlineExpired(Exception):
    """제공자가 직접 발생시킨 TimeoutError와 구분한다."""


def _consume_task_result(task: asyncio.Task[Any]) -> None:
    if not task.cancelled():
        task.exception()


async def _await_value[T](awaitable: Awaitable[T]) -> T:
    return await awaitable


async def _bounded[T](
    awaitable: Awaitable[T],
    limit_seconds: float,
    tracked: set[asyncio.Task[Any]] | None = None,
) -> T:
    """취소를 무시하는 어댑터에도 호출자 대기는 제한한다. 해당 슬롯은 폐기한다."""
    task = asyncio.create_task(_await_value(awaitable))
    task.add_done_callback(_consume_task_result)
    if tracked is not None:
        tracked.add(task)
        task.add_done_callback(tracked.discard)
    try:
        done, _ = await asyncio.wait({task}, timeout=limit_seconds)
    except BaseException:
        task.cancel()
        raise
    if not done:
        task.cancel()
        raise _DeadlineExpired
    return task.result()


async def _finish_cleanup[T](awaitable: Awaitable[T]) -> T:
    """호출자의 반복 취소에도 자체 한도가 있는 정리를 마친 후 취소를 전달한다."""
    task = asyncio.create_task(_await_value(awaitable))
    cancellation: asyncio.CancelledError | None = None
    while True:
        try:
            result = await asyncio.shield(task)
            break
        except asyncio.CancelledError as exc:
            if task.cancelled():
                raise
            cancellation = exc
    if cancellation is not None:
        raise cancellation
    return result


@dataclass(eq=False, slots=True)
class _Resource:
    client: AsyncLLMClient
    cleanup_timeout: float
    retired: bool = False
    close_task: asyncio.Task[None] | None = None

    async def close(self) -> None:
        # 대여 반환과 앱 종료가 경합해도 종료 호출은 자원당 한 번이다.
        if self.close_task is None:
            self.close_task = asyncio.create_task(self._close())
        await asyncio.shield(self.close_task)

    async def _close(self) -> None:
        try:
            await _bounded(self.client.aclose(), self.cleanup_timeout)
        except _DeadlineExpired:
            logger.warning("llm.client_close_timeout")
        except (Exception, asyncio.CancelledError):
            logger.warning("llm.client_close_failed", exc_info=True)


class _ManagedStream:
    """전용 task가 생성·읽기·종료를 맡아 어댑터의 비동기 문맥을 보존한다.

    소비자가 요청한 토큰만 읽는다. 크기 1의 명령 큐로 무제한 선행 읽기를 막는다.
    """

    def __init__(self, lease: LLMLease, request: LLMRequest, deadline: float) -> None:
        self._lease = lease
        self._request = request
        self._deadline = deadline
        self._commands: asyncio.Queue[asyncio.Future[str] | None] = asyncio.Queue(maxsize=1)
        self._reading = False
        self._terminal = False
        self.closed = False
        self.exhausted = False
        self._worker = asyncio.create_task(self._run())
        lease._pool._operations.add(self._worker)
        self._worker.add_done_callback(lease._pool._operations.discard)
        self._worker.add_done_callback(_consume_task_result)

    async def _run(self) -> None:
        iterator: AsyncIterator[str] | None = None
        try:
            while True:
                pending = await self._commands.get()
                if pending is None:
                    return
                self._reading = True
                try:
                    if iterator is None:
                        iterator = self._lease._resource.client.stream(self._request)
                    chunk = await anext(iterator)
                except StopAsyncIteration as exc:
                    self.exhausted = True
                    self._terminal = True
                    if not pending.done():
                        pending.set_exception(exc)
                    return
                except BaseException as exc:
                    self._terminal = True
                    if not pending.done():
                        pending.set_exception(exc)
                    return
                finally:
                    self._reading = False
                if not pending.done():
                    pending.set_result(chunk)
        finally:
            if iterator is not None:
                close = getattr(iterator, "aclose", None)
                if close is None:
                    if not self.exhausted:
                        self._lease._tainted = True
                else:
                    # ContextVar 토큰과 AnyIO cancel scope는 반드시 이 task에서 해제한다.
                    await close()

    def __aiter__(self) -> _ManagedStream:
        return self

    async def __anext__(self) -> str:
        self._lease._check_active()
        if self.closed:
            raise RuntimeError("The stream context has exited.")
        if self._terminal:
            raise StopAsyncIteration
        remaining = self._deadline - asyncio.get_running_loop().time()
        if remaining <= 0:
            self._lease._tainted = True
            raise CallTimeoutError
        pending: asyncio.Future[str] = asyncio.get_running_loop().create_future()
        self._commands.put_nowait(pending)
        try:
            return await _bounded(pending, remaining)
        except _DeadlineExpired as exc:
            self._lease._tainted = True
            raise CallTimeoutError from exc
        except (asyncio.CancelledError, LLMClientFatalError):
            self._lease._tainted = True
            raise

    async def aclose(self) -> None:
        self.closed = True
        if not self._worker.done():
            if self._reading or self._commands.full():
                self._worker.cancel()
            else:
                self._commands.put_nowait(None)
        try:
            await _bounded(asyncio.shield(self._worker), self._lease._pool._cleanup_timeout)
        except _DeadlineExpired as exc:
            self._worker.cancel()
            self._lease._tainted = True
            raise CallTimeoutError from exc


class LLMLease:
    """획득한 task 안에서만 사용하는 배타적 사용권."""

    def __init__(self, pool: LLMClientPool, resource: _Resource, owner: asyncio.Task[Any]) -> None:
        self._pool = pool
        self._resource = resource
        self._owner = owner
        self._released = False
        self._busy = False
        self._tainted = False

    def _check_active(self) -> None:
        if asyncio.current_task() is not self._owner:
            raise RuntimeError("Use a lease only in the task that acquired it.")
        # 풀 종료 grace 동안은 진행 중인 스트림의 완료를 허용한다.
        if self._released:
            raise PoolClosedError
        if self._tainted:
            raise LLMClientFatalError

    def _start_operation(self) -> None:
        self._check_active()
        if self._busy:
            raise RuntimeError("Concurrent operations on one lease are unsupported.")
        self._busy = True

    async def generate(self, request: LLMRequest) -> LLMResponse:
        self._start_operation()
        try:
            return await _bounded(
                self._resource.client.generate(request),
                self._pool._call_timeout,
                self._pool._operations,
            )
        except _DeadlineExpired as exc:
            self._tainted = True
            raise CallTimeoutError from exc
        except (asyncio.CancelledError, LLMClientFatalError):
            self._tainted = True
            raise
        finally:
            self._busy = False

    @asynccontextmanager
    async def stream(self, request: LLMRequest) -> AsyncIterator[AsyncIterator[str]]:
        """스트림 소비 전체에 한도를 적용하며 소비자 대기 시간도 포함한다."""
        self._start_operation()
        managed: _ManagedStream | None = None
        timer = asyncio.timeout(self._pool._call_timeout)
        try:
            async with timer:
                managed = _ManagedStream(
                    self,
                    request,
                    asyncio.get_running_loop().time() + self._pool._call_timeout,
                )
                yield managed
        except TimeoutError as exc:
            if timer.expired():
                self._tainted = True
                raise CallTimeoutError from exc
            raise
        except (asyncio.CancelledError, LLMClientFatalError):
            self._tainted = True
            raise
        finally:
            pending_exception = sys.exc_info()[0] is not None
            try:
                if managed is not None:
                    try:
                        await _finish_cleanup(managed.aclose())
                    except BaseException:
                        self._tainted = True
                        if not pending_exception:
                            raise
                        logger.warning("llm.stream_close_failed", exc_info=True)
            finally:
                self._busy = False


class LLMClientPool:
    def __init__(
        self,
        *,
        pool_size: int,
        max_waiters: int,
        acquire_timeout_seconds: float,
        call_timeout_seconds: float,
        shutdown_grace_seconds: float,
    ) -> None:
        if type(pool_size) is not int or pool_size <= 0:
            raise ValueError("pool_size must be a positive integer.")
        if type(max_waiters) is not int or max_waiters < 0:
            raise ValueError("max_waiters must be a non-negative integer.")
        for name, value in (
            ("acquire_timeout_seconds", acquire_timeout_seconds),
            ("call_timeout_seconds", call_timeout_seconds),
            ("shutdown_grace_seconds", shutdown_grace_seconds),
        ):
            if isinstance(value, bool) or not math.isfinite(value) or value <= 0:
                raise ValueError(f"{name} must be finite and positive.")
        self._condition = asyncio.Condition()
        self._available: deque[_Resource] = deque()
        self._resources: list[_Resource] = []
        self._active: dict[LLMLease, asyncio.Task[Any]] = {}
        self._operations: set[asyncio.Task[Any]] = set()
        self._pool_size = pool_size
        self._max_waiters = max_waiters
        self._acquire_timeout = acquire_timeout_seconds
        self._call_timeout = call_timeout_seconds
        self._shutdown_grace = shutdown_grace_seconds
        self._cleanup_timeout = shutdown_grace_seconds
        self._waiting = 0
        self._usable = 0
        self._closed = False
        self._close_task: asyncio.Task[None] | None = None

    @classmethod
    async def create(
        cls,
        factory: LLMClientFactory,
        *,
        pool_size: int,
        max_waiters: int,
        acquire_timeout_seconds: float,
        call_timeout_seconds: float,
        shutdown_grace_seconds: float,
    ) -> LLMClientPool:
        pool = cls(
            pool_size=pool_size,
            max_waiters=max_waiters,
            acquire_timeout_seconds=acquire_timeout_seconds,
            call_timeout_seconds=call_timeout_seconds,
            shutdown_grace_seconds=shutdown_grace_seconds,
        )
        try:
            for _ in range(pool_size):
                client = await factory()
                if any(resource.client is client for resource in pool._resources):
                    raise ValueError("Factory returned the same instance for multiple slots.")
                resource = _Resource(client, pool._cleanup_timeout)
                pool._resources.append(resource)
                pool._available.append(resource)
                pool._usable += 1
        except BaseException:
            pool._closed = True
            await _finish_cleanup(pool._close_all())
            raise
        return pool

    @property
    def closed(self) -> bool:
        return self._closed

    @property
    def in_use(self) -> int:
        return len(self._active)

    @property
    def waiting(self) -> int:
        return self._waiting

    @property
    def usable(self) -> int:
        return self._usable

    def _check_open(self) -> None:
        if self._closed:
            raise PoolClosedError
        if self._usable == 0:
            raise PoolUnavailableError

    async def _take(self) -> LLMLease:
        started = asyncio.get_running_loop().time()
        timer = asyncio.timeout(self._acquire_timeout)
        try:
            async with timer:
                async with self._condition:
                    self._check_open()
                    if not self._available:
                        if self._waiting >= self._max_waiters:
                            logger.warning(
                                "llm.pool_busy",
                                extra={"in_use": self.in_use, "waiting": self.waiting},
                            )
                            raise PoolBusyError
                        self._waiting += 1
                        try:
                            await self._condition.wait_for(
                                lambda: bool(self._available) or self._closed or self._usable == 0
                            )
                        finally:
                            self._waiting -= 1
                        self._check_open()
                    resource = self._available.popleft()
                    owner = asyncio.current_task()
                    if owner is None:  # pragma: no cover
                        raise RuntimeError("An asyncio task is required.")
                    lease = LLMLease(self, resource, owner)
                    self._active[lease] = owner
                    logger.debug(
                        "llm.acquired",
                        extra={
                            "in_use": self.in_use,
                            "waiting": self.waiting,
                            "acquire_wait_ms": (asyncio.get_running_loop().time() - started) * 1000,
                        },
                    )
                    return lease
        except TimeoutError as exc:
            if timer.expired():
                logger.warning("llm.acquire_timeout")
                raise AcquireTimeoutError from exc
            raise

    @asynccontextmanager
    async def acquire(self) -> AsyncIterator[LLMLease]:
        lease = await self._take()
        try:
            yield lease
        finally:
            await _finish_cleanup(self._release(lease))

    async def _release(self, lease: LLMLease) -> None:
        async with self._condition:
            if lease not in self._active:
                return
            del self._active[lease]
            lease._released = True
            if lease._busy:
                lease._tainted = True
            resource = lease._resource
            if lease._tainted and not resource.retired:
                resource.retired = True
                self._usable -= 1
            if not lease._tainted and not self._closed:
                self._available.append(resource)
            self._condition.notify_all()
        if lease._tainted:
            logger.warning("llm.client_retired")
            await resource.close()

    async def _wait_until_idle(self) -> None:
        async with self._condition:
            await self._condition.wait_for(lambda: not self._active)

    async def _close_all(self) -> None:
        await asyncio.gather(*(resource.close() for resource in self._resources))

    async def _shutdown(self, initiator: asyncio.Task[Any] | None) -> None:
        async with self._condition:
            self._closed = True
            self._available.clear()
            # 사용권 안에서 종료를 호출한 task 자신을 기다리는 교착을 막는다.
            for lease, owner in tuple(self._active.items()):
                if owner is initiator:
                    lease._released = True
                    del self._active[lease]
            self._condition.notify_all()
        logger.info("llm.pool_closing")
        try:
            async with asyncio.timeout(self._shutdown_grace):
                await self._wait_until_idle()
        except TimeoutError:
            pass
        async with self._condition:
            owners = set(self._active.values())
            for lease in self._active:
                lease._released = True
            self._active.clear()
            self._usable = 0
            self._condition.notify_all()
        for owner in owners:
            if owner is not initiator:
                owner.cancel()
        for operation in tuple(self._operations):
            operation.cancel()
        pending_owners = {owner for owner in owners if owner is not initiator and not owner.done()}
        if pending_owners:
            # 스트림 정리가 전송 자원 종료보다 먼저 끝날 기회를 준다.
            await asyncio.wait(pending_owners, timeout=self._cleanup_timeout)
        await self._close_all()
        logger.info("llm.pool_closed")

    async def aclose(self) -> None:
        if self._close_task is None:
            self._close_task = asyncio.create_task(self._shutdown(asyncio.current_task()))
        await _finish_cleanup(asyncio.shield(self._close_task))
