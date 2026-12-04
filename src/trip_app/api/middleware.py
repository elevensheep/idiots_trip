"""ASGI 요청 문맥과 안전한 접근 로그. 스트리밍 완료까지 문맥을 유지한다."""

import asyncio
from time import perf_counter
from uuid import uuid4

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from trip_app.api.errors import error_response
from trip_app.core.logger import environment_context, get_logger, request_id_context

logger = get_logger("trip_app.http")


class RequestContextMiddleware:
    def __init__(self, app: ASGIApp, *, preserve_response_id: bool = False) -> None:
        self.app = app
        self.preserve_response_id = preserve_response_id

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request_id = str(uuid4())
        token = request_id_context.set(request_id)
        resources = getattr(scope["app"].state, "resources", None)
        env_token = environment_context.set(resources.settings.app_env if resources else None)
        started_at = perf_counter()
        response_started = False
        status_code = 500

        async def send_with_id(message: Message) -> None:
            nonlocal response_started, status_code
            if message["type"] == "http.response.start":
                response_started = True
                status_code = message["status"]
                headers = message.get("headers", [])
                if not self.preserve_response_id or not any(
                    name.lower() == b"x-request-id" for name, _ in headers
                ):
                    headers = [(k, v) for k, v in headers if k.lower() != b"x-request-id"]
                    message = {
                        **message,
                        "headers": [*headers, (b"x-request-id", request_id.encode())],
                    }
            await send(message)

        try:
            await self.app(scope, receive, send_with_id)
        except asyncio.CancelledError:
            status_code = 499
            logger.info("request.cancelled")
            raise
        except Exception:
            logger.error("request.failed", error_code="internal_error", exc_info=True)
            if response_started:
                raise
            response = error_response(500, "internal_error", "서버에서 요청을 처리하지 못했습니다.")
            await response(scope, receive, send_with_id)
        finally:
            # 미일치 경로는 원문을 기록하지 않는다. 실제 ID·query도 기록하지 않는다.
            route = scope.get("route")
            logger.info(
                "request.completed",
                method=scope["method"],
                route_template=getattr(route, "path", None),
                status_code=status_code,
                duration_ms=round((perf_counter() - started_at) * 1000, 3),
            )
            environment_context.reset(env_token)
            request_id_context.reset(token)
