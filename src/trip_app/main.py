"""앱 조립과 lifespan. import 시 환경 로딩·네트워크 연결을 시작하지 않는다."""

import logging
from contextlib import AsyncExitStack, asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse

from trip_app.agents.chat_client import OpenAIChatClient
from trip_app.agents.graph import RecommendationGraph
from trip_app.agents.providers import GoogleMapsLookup, TavilySearch
from trip_app.api.errors import error_response
from trip_app.api.middleware import RequestContextMiddleware
from trip_app.api.router import router
from trip_app.core.client import (
    AcquireTimeoutError,
    CallTimeoutError,
    LLMClientFactory,
    LLMClientPool,
    LLMNotConfiguredError,
    LLMPoolError,
    PoolBusyError,
    PoolClosedError,
    PoolUnavailableError,
    create_unconfigured_client,
)
from trip_app.core.config import Settings
from trip_app.core.database import (
    Database,
    DatabaseAcquireTimeoutError,
    DatabaseClosedError,
    DatabaseCommandTimeoutError,
    DatabaseError,
    DatabaseNotConfiguredError,
)
from trip_app.core.domain_errors import DomainError
from trip_app.core.logger import configure_logging, environment_context
from trip_app.core.resources import AppNotReadyError, AppResources

logger = logging.getLogger("trip_app.lifecycle")


async def _database_error_handler(request: Request, exc: DatabaseError) -> JSONResponse:
    status, code = 503, "database_unavailable"
    if isinstance(exc, DatabaseNotConfiguredError):
        code = "database_not_configured"
    elif isinstance(exc, DatabaseClosedError):
        code = "database_closed"
    elif isinstance(exc, DatabaseAcquireTimeoutError):
        status, code = 504, "database_acquire_timeout"
    elif isinstance(exc, DatabaseCommandTimeoutError):
        status, code = 504, "database_command_timeout"
    logger.warning("database.request_rejected", extra={"error_code": code})
    return error_response(status, code, "DB 자원을 사용할 수 없습니다.")


async def _pool_error_handler(request: Request, exc: LLMPoolError) -> JSONResponse:
    status, code, message = 503, "llm_unavailable", "LLM 자원을 사용할 수 없습니다."
    if isinstance(exc, PoolBusyError):
        code = "pool_busy"
    elif isinstance(exc, PoolClosedError):
        code = "pool_closed"
    elif isinstance(exc, PoolUnavailableError):
        code = "pool_unavailable"
    elif isinstance(exc, LLMNotConfiguredError):
        code = "llm_not_configured"
        message = "LLM 제공자가 아직 연결되지 않았습니다."
    elif isinstance(exc, AcquireTimeoutError):
        status, code = 504, "llm_acquire_timeout"
    elif isinstance(exc, CallTimeoutError):
        status, code = 504, "llm_call_timeout"
    logger.warning("llm.request_rejected", extra={"error_code": code})
    return error_response(status, code, message)


def _build_recommendation_graph(settings: Settings, pool: LLMClientPool) -> RecommendationGraph:
    maps_key = settings.google_maps_api_key
    search_key = settings.tavily_api_key
    timeout = settings.recommendation_tool_timeout_seconds
    return RecommendationGraph(
        maps=(
            GoogleMapsLookup(maps_key.get_secret_value(), timeout_seconds=timeout)
            if maps_key and maps_key.get_secret_value().strip()
            else None
        ),
        search=(
            TavilySearch(search_key.get_secret_value(), timeout_seconds=timeout)
            if search_key and search_key.get_secret_value().strip()
            else None
        ),
        pool=pool,
        tool_timeout=timeout,
    )


def create_app(
    settings: Settings | None = None,
    *,
    llm_client_factory: LLMClientFactory | None = None,
    recommendation_graph: RecommendationGraph | None = None,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(application: FastAPI):
        configuration = settings if settings is not None else Settings()
        configure_logging(configuration)
        env_token = environment_context.set(configuration.app_env)
        try:
            async with AsyncExitStack() as stack:
                factory = llm_client_factory
                model = configuration.recommendation_model
                key = configuration.openai_api_key
                if factory is None and model is not None and key is not None:

                    async def openai_factory():
                        return OpenAIChatClient(
                            model=model,
                            api_key=key.get_secret_value(),
                            timeout=configuration.llm_call_timeout_seconds,
                        )

                    factory = openai_factory
                pool = await LLMClientPool.create(
                    factory if factory is not None else create_unconfigured_client,
                    pool_size=configuration.llm_pool_size,
                    max_waiters=configuration.llm_max_waiters,
                    acquire_timeout_seconds=configuration.llm_acquire_timeout_seconds,
                    call_timeout_seconds=configuration.llm_call_timeout_seconds,
                    shutdown_grace_seconds=configuration.shutdown_grace_seconds,
                )
                stack.push_async_callback(pool.aclose)
                database = None
                if configuration.db_enabled:
                    database = Database(configuration)
                    stack.push_async_callback(database.aclose)
                    await database.check_connection()
                application.state.resources = AppResources(
                    settings=configuration,
                    llm_pool=pool,
                    llm_configured=factory is not None,
                    database=database,
                    recommendation_graph=(
                        recommendation_graph
                        if recommendation_graph is not None
                        else _build_recommendation_graph(configuration, pool)
                    ),
                )
                logger.info("app.started")
                try:
                    yield
                finally:
                    application.state.resources = None
                    logger.info("app.stopping")
        finally:
            logger.info("app.stopped")
            environment_context.reset(env_token)

    application = FastAPI(title="여행 놀이 어시스턴트 API", version="0.1.0", lifespan=lifespan)
    application.state.resources = None
    application.add_middleware(RequestContextMiddleware)
    application.include_router(router)
    application.add_exception_handler(LLMPoolError, _pool_error_handler)
    application.add_exception_handler(DatabaseError, _database_error_handler)

    @application.exception_handler(DomainError)
    async def domain_error(request: Request, exc: DomainError) -> JSONResponse:
        response = error_response(exc.status_code, exc.code, exc.message)
        if exc.status_code == 401:
            response.headers["WWW-Authenticate"] = "Bearer"
        return response

    @application.exception_handler(AppNotReadyError)
    async def app_not_ready(request: Request, exc: AppNotReadyError) -> JSONResponse:
        return error_response(503, "app_not_ready", "앱 자원이 준비되지 않았습니다.")

    @application.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, exc: RequestValidationError) -> JSONResponse:
        return error_response(422, "invalid_request", "요청 형식이 올바르지 않습니다.")

    @application.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException) -> JSONResponse:
        response = error_response(
            exc.status_code, f"http_{exc.status_code}", "요청을 처리할 수 없습니다."
        )
        if exc.headers:
            response.headers.update(exc.headers)
        return response

    return application


app = create_app()
