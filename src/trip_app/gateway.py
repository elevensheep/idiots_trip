"""모바일 앱의 HTTP 요청을 받아 Celery로 보내는 게이트웨이."""

from contextlib import asynccontextmanager

from celery import Celery
from celery.exceptions import CeleryError, OperationalError
from fastapi import FastAPI, Request, Response
from pydantic import ValidationError
from redis.exceptions import RedisError

from trip_app.api.errors import error_response
from trip_app.api.middleware import RequestContextMiddleware
from trip_app.core.config import GatewaySettings
from trip_app.core.logger import configure_logging
from trip_app.tasks.celery_app import create_celery
from trip_app.tasks.client import ApiQueue
from trip_app.tasks.http import API_METHODS, REQUEST_HEADERS, ApiRequest


def create_gateway(
    settings: GatewaySettings | None = None, *, celery_app: Celery | None = None
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(application: FastAPI):
        configuration = settings if settings is not None else GatewaySettings()
        configure_logging(configuration)
        queue_app = celery_app if celery_app is not None else create_celery(configuration)
        application.state.api_queue = ApiQueue(queue_app, configuration.api_forward_timeout_seconds)
        try:
            yield
        finally:
            application.state.api_queue = None
            if celery_app is None:
                queue_app.close()

    application = FastAPI(
        title="여행 놀이 어시스턴트 게이트웨이", openapi_url=None, lifespan=lifespan
    )
    application.state.api_queue = None
    application.add_middleware(RequestContextMiddleware, preserve_response_id=True)

    @application.api_route("/api/v1/{api_path:path}", methods=list(API_METHODS))
    async def forward(request: Request) -> Response:
        queue = request.app.state.api_queue
        if queue is None:
            return error_response(503, "app_not_ready", "요청 게이트웨이가 준비되지 않았습니다.")
        try:
            payload = ApiRequest(
                method=request.method,
                path=request.scope["path"],
                query=request.scope["query_string"],
                headers={
                    key: value for key, value in request.headers.items() if key in REQUEST_HEADERS
                },
                body=await request.body(),
            )
        except ValidationError:
            return error_response(404, "api_path_not_found", "요청할 API 경로를 찾을 수 없습니다.")
        try:
            reply = await queue.forward(payload)
        except TimeoutError:
            return error_response(504, "api_request_timeout", "API 응답 시간이 초과됐습니다.")
        except (CeleryError, OperationalError, RedisError, OSError):
            return error_response(503, "api_queue_unavailable", "요청 큐에 연결할 수 없습니다.")
        except (RuntimeError, ValidationError):
            return error_response(502, "api_upstream_unavailable", "업무 API에 연결할 수 없습니다.")
        return Response(content=reply.body, status_code=reply.status_code, headers=reply.headers)

    return application


app = create_gateway()
