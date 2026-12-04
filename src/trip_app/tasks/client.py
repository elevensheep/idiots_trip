"""HTTP 게이트웨이에서 Celery로 전달 요청을 보내고 결과를 기다린다."""

import asyncio
from contextlib import suppress
from math import ceil
from time import monotonic

from celery import Celery
from celery.exceptions import CeleryError, OperationalError
from celery.exceptions import TimeoutError as ResultTimeout
from redis.exceptions import RedisError

from trip_app.tasks.http import API_TASK, ApiRequest, ApiResponse

_QUEUE_ERRORS = (CeleryError, OperationalError, RedisError, OSError)


class ApiQueue:
    def __init__(self, app: Celery, wait_seconds: float):
        self.app = app
        self.wait_seconds = wait_seconds

    def _submit(self, request: ApiRequest) -> ApiResponse:
        deadline = monotonic() + self.wait_seconds
        result = self.app.send_task(
            API_TASK,
            args=[request.model_dump(mode="json")],
            argsrepr="(<HTTP request>,)",
            expires=self.wait_seconds,
            time_limit=ceil(self.wait_seconds) + 2,
            retry=False,
        )
        try:
            reply = result.get(timeout=max(0, deadline - monotonic()))
            return ApiResponse.model_validate(reply)
        finally:
            with suppress(*_QUEUE_ERRORS):
                result.forget()

    async def forward(self, request: ApiRequest) -> ApiResponse:
        async with asyncio.timeout(self.wait_seconds):
            try:
                return await asyncio.to_thread(self._submit, request)
            except ResultTimeout:
                raise TimeoutError from None
