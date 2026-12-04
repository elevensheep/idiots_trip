import asyncio
from contextlib import asynccontextmanager

import pytest

from trip_app.core.client import (
    AcquireTimeoutError,
    CallTimeoutError,
    LLMClientFatalError,
    LLMClientPool,
    LLMMessage,
    LLMNotConfiguredError,
    LLMRequest,
    LLMResponse,
    PoolBusyError,
    PoolClosedError,
    PoolUnavailableError,
    create_unconfigured_client,
)

REQUEST = LLMRequest(messages=(LLMMessage("user", "어디로 갈까요?"),))


class FakeClient:
    def __init__(self, generate=None, stream=None):
        self.generate_handler = generate
        self.stream_handler = stream
        self.close_count = 0
        self.stream_close_count = 0

    async def generate(self, request):
        if self.generate_handler is not None:
            return await self.generate_handler(request)
        return LLMResponse("가까운 카페")

    def stream(self, request):
        return self.stream_handler(request) if self.stream_handler else self._stream()

    async def _stream(self):
        try:
            yield "가까운 "
            yield "카페"
        finally:
            self.stream_close_count += 1

    async def aclose(self):
        self.close_count += 1


@asynccontextmanager
async def make_pool(*clients, max_waiters=1, acquire_timeout=1, call_timeout=1, shutdown_grace=0.1):
    pending = iter(clients)

    async def factory():
        return next(pending)

    pool = await LLMClientPool.create(
        factory,
        pool_size=len(clients),
        max_waiters=max_waiters,
        acquire_timeout_seconds=acquire_timeout,
        call_timeout_seconds=call_timeout,
        shutdown_grace_seconds=shutdown_grace,
    )
    try:
        yield pool
    finally:
        await pool.aclose()


async def wait_for_waiters(pool, count):
    async with asyncio.timeout(2):
        while pool.waiting != count:  # noqa: ASYNC110 - 외부 관측 상태에 Event가 없다.
            await asyncio.sleep(0)


async def acquire_once(pool):
    async with pool.acquire():
        pass


def test_request_copies_options_and_messages():
    options, messages = {"temperature": 0}, [LLMMessage("user", "hello")]
    request = LLMRequest(messages=messages, options=options)
    options["temperature"] = 1
    messages.clear()
    assert request.options["temperature"] == 0
    assert len(request.messages) == 1
    with pytest.raises(TypeError):
        request.options["temperature"] = 2


async def test_default_client_never_fabricates_a_response():
    client = await create_unconfigured_client()
    with pytest.raises(LLMNotConfiguredError):
        await client.generate(REQUEST)
    with pytest.raises(LLMNotConfiguredError):
        await anext(client.stream(REQUEST))
    await client.aclose()


@pytest.mark.parametrize("duplicate", [False, True])
async def test_partial_initialization_failure_closes_created_clients(duplicate):
    client, calls = FakeClient(), 0

    async def factory():
        nonlocal calls
        calls += 1
        if calls == 2 and not duplicate:
            raise RuntimeError("factory failed")
        return client

    with pytest.raises(ValueError if duplicate else RuntimeError):
        await LLMClientPool.create(
            factory,
            pool_size=2,
            max_waiters=0,
            acquire_timeout_seconds=1,
            call_timeout_seconds=1,
            shutdown_grace_seconds=0.1,
        )
    assert client.close_count == 1


async def test_startup_cancellation_closes_created_clients():
    client = FakeClient()
    entered = asyncio.Event()
    calls = 0

    async def factory():
        nonlocal calls
        calls += 1
        if calls == 2:
            entered.set()
            await asyncio.Event().wait()
        return client

    creating = asyncio.create_task(
        LLMClientPool.create(
            factory,
            pool_size=2,
            max_waiters=0,
            acquire_timeout_seconds=1,
            call_timeout_seconds=1,
            shutdown_grace_seconds=0.1,
        )
    )
    await entered.wait()
    creating.cancel()
    with pytest.raises(asyncio.CancelledError):
        await creating
    assert client.close_count == 1


async def test_concurrency_and_waiter_limits():
    client = FakeClient()
    async with make_pool(client) as pool:
        async with pool.acquire():
            waiter = asyncio.create_task(acquire_once(pool))
            await wait_for_waiters(pool, 1)
            with pytest.raises(PoolBusyError):
                await acquire_once(pool)
            assert pool.in_use == pool.waiting == 1
        await waiter
        assert pool.in_use == pool.waiting == 0
    assert client.close_count == 1


async def test_actual_generate_concurrency_and_request_isolation():
    entered = asyncio.Event()
    finish = asyncio.Event()
    active, maximum = 0, 0

    async def generate(request):
        nonlocal active, maximum
        active += 1
        maximum = max(maximum, active)
        if active == 2:
            entered.set()
        try:
            await finish.wait()
            return LLMResponse(request.messages[0].content)
        finally:
            active -= 1

    async with make_pool(
        FakeClient(generate=generate), FakeClient(generate=generate), max_waiters=6
    ) as pool:

        async def run(index):
            async with pool.acquire() as lease:
                return await lease.generate(LLMRequest((LLMMessage("user", f"group-{index}"),)))

        tasks = [asyncio.create_task(run(i)) for i in range(8)]
        await entered.wait()
        await wait_for_waiters(pool, 6)
        assert maximum == 2
        finish.set()
        results = await asyncio.gather(*tasks)
        assert [result.text for result in results] == [f"group-{i}" for i in range(8)]
        assert maximum == 2
        assert pool.in_use == pool.waiting == 0


async def test_zero_waiters_rejects_immediately():
    async with make_pool(FakeClient(), max_waiters=0) as pool:
        async with pool.acquire():
            with pytest.raises(PoolBusyError):
                await acquire_once(pool)


async def test_acquire_timeout_releases_waiter_position():
    async with make_pool(FakeClient(), acquire_timeout=0.02) as pool:
        async with pool.acquire():
            with pytest.raises(AcquireTimeoutError):
                await acquire_once(pool)
            assert pool.waiting == 0
        await acquire_once(pool)


async def test_cancelled_waiter_preserves_capacity():
    async with make_pool(FakeClient()) as pool:
        async with pool.acquire():
            waiter = asyncio.create_task(acquire_once(pool))
            await wait_for_waiters(pool, 1)
            waiter.cancel()
            with pytest.raises(asyncio.CancelledError):
                await waiter
            assert pool.waiting == 0
            assert pool.in_use == 1
        await acquire_once(pool)


async def test_ordinary_failure_and_provider_timeout_keep_healthy_slot():
    failures = [RuntimeError("temporary failure"), TimeoutError("provider-specific")]

    async def generate(request):
        if failures:
            raise failures.pop(0)
        return LLMResponse("recovered")

    async with make_pool(FakeClient(generate=generate)) as pool:
        for error in (RuntimeError, TimeoutError):
            with pytest.raises(error):
                async with pool.acquire() as lease:
                    await lease.generate(REQUEST)
            assert pool.in_use == 0
        async with pool.acquire() as lease:
            assert await lease.generate(REQUEST) == LLMResponse("recovered")


async def test_generation_timeout_retires_slot_and_wakes_waiter():
    entered = asyncio.Event()

    async def generate(request):
        entered.set()
        await asyncio.Event().wait()

    client = FakeClient(generate=generate)
    async with make_pool(client, call_timeout=0.04) as pool:

        async def run():
            async with pool.acquire() as lease:
                await lease.generate(REQUEST)

        task = asyncio.create_task(run())
        await entered.wait()
        waiter = asyncio.create_task(acquire_once(pool))
        await wait_for_waiters(pool, 1)
        with pytest.raises(CallTimeoutError):
            await task
        with pytest.raises(PoolUnavailableError):
            await waiter
        assert pool.in_use == pool.waiting == 0
        assert client.close_count == 1
        with pytest.raises(PoolUnavailableError):
            await acquire_once(pool)
    assert client.close_count == 1


async def test_fatal_failure_retires_only_affected_client():
    async def generate(request):
        raise LLMClientFatalError("corrupt transport")

    broken, healthy = FakeClient(generate=generate), FakeClient()
    async with make_pool(broken, healthy) as pool:
        with pytest.raises(LLMClientFatalError):
            async with pool.acquire() as lease:
                await lease.generate(REQUEST)
        assert broken.close_count == 1
        async with pool.acquire() as lease:
            assert await lease.generate(REQUEST) == LLMResponse("가까운 카페")
    assert broken.close_count == healthy.close_count == 1


async def test_cancelled_generation_retires_client():
    entered = asyncio.Event()

    async def generate(request):
        entered.set()
        await asyncio.Event().wait()

    client = FakeClient(generate=generate)
    async with make_pool(client) as pool:

        async def worker():
            async with pool.acquire() as lease:
                await lease.generate(REQUEST)

        task = asyncio.create_task(worker())
        await entered.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert pool.in_use == 0
        assert client.close_count == 1


@pytest.mark.parametrize("mode", ["exhaust", "early_exit", "consumer_error", "provider_error"])
async def test_stream_close_and_healthy_slot_return(mode):
    client = FakeClient()

    async def source(request):
        try:
            yield "first"
            if mode == "provider_error":
                raise RuntimeError("provider failed")
            yield "second"
        finally:
            client.stream_close_count += 1

    client.stream_handler = source
    async with make_pool(client) as pool:

        async def consume():
            async with pool.acquire() as lease:
                async with lease.stream(REQUEST) as stream:
                    assert pool.in_use == 1
                    if mode == "consumer_error":
                        assert await anext(stream) == "first"
                        raise RuntimeError("consumer failed")
                    async for _token in stream:
                        if mode == "early_exit":
                            break

        if mode.endswith("error"):
            with pytest.raises(RuntimeError):
                await consume()
        else:
            await consume()
        assert client.stream_close_count == 1
        assert pool.in_use == 0
        await acquire_once(pool)


@pytest.mark.parametrize("consumer_wait", [False, True])
async def test_stream_total_timeout_includes_consumer_time(consumer_wait):
    client = FakeClient()

    async def source(request):
        try:
            yield "first"
            await asyncio.Event().wait()
        finally:
            client.stream_close_count += 1

    client.stream_handler = source
    async with make_pool(client, call_timeout=0.02) as pool:
        with pytest.raises(CallTimeoutError):
            async with pool.acquire() as lease:
                async with lease.stream(REQUEST) as stream:
                    assert await anext(stream) == "first"
                    if consumer_wait:
                        await asyncio.Event().wait()
                    else:
                        await anext(stream)
        assert pool.in_use == 0
        assert client.stream_close_count == client.close_count == 1


async def test_stream_cancellation_closes_iterator_and_retires_client():
    client, entered = FakeClient(), asyncio.Event()
    async with make_pool(client) as pool:

        async def worker():
            async with pool.acquire() as lease:
                async with lease.stream(REQUEST) as stream:
                    await anext(stream)
                    entered.set()
                    await asyncio.Event().wait()

        task = asyncio.create_task(worker())
        await entered.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert pool.in_use == 0
        assert client.stream_close_count == client.close_count == 1


async def test_stream_close_failure_retires_client():
    async def source(request):
        try:
            yield "first"
        finally:
            raise RuntimeError("stream cleanup failed")

    client = FakeClient(stream=source)
    async with make_pool(client) as pool:
        with pytest.raises(RuntimeError, match="stream cleanup failed"):
            async with pool.acquire() as lease:
                async with lease.stream(REQUEST) as stream:
                    await anext(stream)
        assert client.close_count == 1
        with pytest.raises(PoolUnavailableError):
            await acquire_once(pool)


async def test_shutdown_wakes_waiters_and_cancels_active_owner():
    entered = asyncio.Event()

    async def generate(request):
        entered.set()
        await asyncio.Event().wait()

    client = FakeClient(generate=generate)
    async with make_pool(client, shutdown_grace=0.01) as pool:

        async def worker():
            async with pool.acquire() as lease:
                await lease.generate(REQUEST)

        active = asyncio.create_task(worker())
        await entered.wait()
        waiter = asyncio.create_task(acquire_once(pool))
        await wait_for_waiters(pool, 1)
        await pool.aclose()
        with pytest.raises(asyncio.CancelledError):
            await active
        with pytest.raises(PoolClosedError):
            await waiter
        assert pool.closed
        assert pool.in_use == pool.waiting == 0
        with pytest.raises(PoolClosedError):
            await acquire_once(pool)
        await pool.aclose()
        assert client.close_count == 1


async def test_shutdown_inside_own_lease_does_not_deadlock():
    client = FakeClient()
    async with make_pool(client, shutdown_grace=1) as pool:
        async with pool.acquire() as lease:
            async with asyncio.timeout(0.2):
                await pool.aclose()
            with pytest.raises(PoolClosedError):
                await lease.generate(REQUEST)
        assert pool.in_use == 0
    assert client.close_count == 1


@pytest.mark.parametrize("streaming", [False, True])
async def test_shutdown_allows_active_operation_to_finish_in_grace(streaming):
    entered, finish = asyncio.Event(), asyncio.Event()

    async def generate(request):
        entered.set()
        await finish.wait()
        return LLMResponse("done")

    async def source(request):
        entered.set()
        yield "first"
        await finish.wait()
        yield "second"

    client = FakeClient(generate=generate, stream=source)
    async with make_pool(client, shutdown_grace=1) as pool:

        async def worker():
            async with pool.acquire() as lease:
                if streaming:
                    async with lease.stream(REQUEST) as stream:
                        return [token async for token in stream]
                return await lease.generate(REQUEST)

        task = asyncio.create_task(worker())
        await entered.wait()
        closing = asyncio.create_task(pool.aclose())
        async with asyncio.timeout(1):
            while not pool.closed:  # noqa: ASYNC110 - 종료 상태 관측을 위한 스케줄 양보.
                await asyncio.sleep(0)
        finish.set()
        assert await task == (["first", "second"] if streaming else LLMResponse("done"))
        await closing
        assert client.close_count == 1


async def test_client_cleanup_timeout_is_bounded():
    class SlowClient(FakeClient):
        async def aclose(self):
            self.close_count += 1
            await asyncio.Event().wait()

    client = SlowClient()
    async with make_pool(client, shutdown_grace=0.02) as pool:
        async with asyncio.timeout(0.5):
            await pool.aclose()
    assert client.close_count == 1


async def test_cancelled_shutdown_caller_still_finishes_cleanup():
    entered, finish = asyncio.Event(), asyncio.Event()

    class DelayedClient(FakeClient):
        async def aclose(self):
            self.close_count += 1
            entered.set()
            await finish.wait()

    client = DelayedClient()
    async with make_pool(client, shutdown_grace=1) as pool:
        closing = asyncio.create_task(pool.aclose())
        await entered.wait()
        closing.cancel()
        finish.set()
        with pytest.raises(asyncio.CancelledError):
            await closing
        assert pool.closed
        assert client.close_count == 1
        await pool.aclose()


async def test_lease_cannot_be_reused_after_exit_or_shared_with_another_task():
    async with make_pool(FakeClient()) as pool:
        async with pool.acquire() as lease:
            with pytest.raises(RuntimeError, match="task"):
                await asyncio.create_task(lease.generate(REQUEST))
        with pytest.raises(PoolClosedError):
            await lease.generate(REQUEST)


async def test_cancellation_resistant_provider_is_never_released_for_reuse():
    entered, finish, done = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def generate(request):
        entered.set()
        try:
            try:
                await finish.wait()
            except asyncio.CancelledError:
                await finish.wait()
            return LLMResponse("late result")
        finally:
            done.set()

    client = FakeClient(generate=generate)
    async with make_pool(client, call_timeout=0.02) as pool:
        try:
            with pytest.raises(CallTimeoutError):
                async with pool.acquire() as lease:
                    await lease.generate(REQUEST)
            with pytest.raises(PoolUnavailableError):
                await acquire_once(pool)
            assert not done.is_set()
        finally:
            finish.set()
            await asyncio.wait_for(done.wait(), timeout=1)
        assert client.close_count == 1


@pytest.mark.parametrize("early_exit", [False, True])
async def test_stream_preserves_task_context_during_iteration_and_cleanup(early_exit):
    from contextvars import ContextVar

    import anyio

    context = ContextVar("adapter_context")
    task_ids = []
    cleaned = False

    async def source(request):
        nonlocal cleaned
        token = context.set("active")
        try:
            with anyio.CancelScope():
                task_ids.append(id(asyncio.current_task()))
                yield "first"
                assert context.get() == "active"
                task_ids.append(id(asyncio.current_task()))
                yield "second"
        finally:
            task_ids.append(id(asyncio.current_task()))
            context.reset(token)
            cleaned = True

    async with make_pool(FakeClient(stream=source)) as pool:
        async with pool.acquire() as lease:
            async with lease.stream(REQUEST) as stream:
                async for _token in stream:
                    if early_exit:
                        break
        assert cleaned
        assert len(set(task_ids)) == 1
        assert context.get(None) is None
        assert pool.usable == 1


async def test_stream_without_independent_close_is_retired_after_early_exit():
    class Iterator:
        def __aiter__(self):
            return self

        async def __anext__(self):
            return "token"

    client = FakeClient(stream=lambda request: Iterator())
    async with make_pool(client) as pool:
        async with pool.acquire() as lease:
            async with lease.stream(REQUEST) as stream:
                await anext(stream)
        assert client.close_count == 1
        with pytest.raises(PoolUnavailableError):
            await acquire_once(pool)


async def test_shutdown_closes_stream_before_client_transport():
    entered = asyncio.Event()
    sequence = []

    async def source(request):
        try:
            entered.set()
            yield "first"
            await asyncio.Event().wait()
        finally:
            sequence.append("stream closed")

    class OrderedClient(FakeClient):
        async def aclose(self):
            sequence.append("client closed")
            await super().aclose()

    async with make_pool(OrderedClient(stream=source), shutdown_grace=0.03) as pool:

        async def worker():
            async with pool.acquire() as lease:
                async with lease.stream(REQUEST) as stream:
                    async for _token in stream:
                        pass

        task = asyncio.create_task(worker())
        await entered.wait()
        await pool.aclose()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert sequence == ["stream closed", "client closed"]
