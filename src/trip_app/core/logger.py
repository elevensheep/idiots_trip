"""structlog으로 허용된 메타데이터를 JSON으로 기록한다."""

import logging
import re
import sys
from collections.abc import Callable
from contextvars import ContextVar
from datetime import UTC, datetime

import structlog
from structlog.processors import JSONRenderer
from structlog.stdlib import BoundLogger, ExtraAdder, ProcessorFormatter, filter_by_level
from structlog.typing import EventDict

from trip_app.core.config import EnvironmentSettings

request_id_context: ContextVar[str | None] = ContextVar("trip_app_request_id", default=None)
environment_context: ContextVar[str | None] = ContextVar("trip_app_environment", default=None)

_IDENTIFIER = re.compile(r"[a-zA-Z][a-zA-Z0-9_.-]{0,127}\Z")
_REQUEST_ID = re.compile(r"[a-zA-Z0-9_-]{1,128}\Z")
_ROUTE = re.compile(r"/[a-zA-Z0-9_./{}:-]{0,255}\Z")
_METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS", "CONNECT", "TRACE"}
_LEVELS = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
_IDENTIFIER_FIELDS = ("error_code", "graph", "node", "status")
_MEASUREMENT_FIELDS = ("duration_ms", "in_use", "waiting", "acquire_wait_ms")
_HANDLER_MARKER = "_trip_app_json_handler"


def _identifier(value: object) -> str | None:
    return value if isinstance(value, str) and _IDENTIFIER.fullmatch(value) else None


def _stdlib_event(_logger: object, _method: str, event: EventDict) -> EventDict:
    record = event["_record"]
    positional_args = event.pop("positional_args", ())
    event["event"] = _identifier(getattr(record, "event", None)) or (
        None if positional_args else _identifier(record.msg)
    )
    return event


def _allow_metadata(environment: str) -> Callable[[object, str, EventDict], EventDict]:
    def sanitize(_logger: object, _method: str, event: EventDict) -> EventDict:
        record = event["_record"]
        name = None if event.get("positional_args") else _identifier(event.get("event"))
        payload = {
            "timestamp": datetime.fromtimestamp(record.created, tz=UTC)
            .isoformat(timespec="milliseconds")
            .replace("+00:00", "Z"),
            "service": "trip_app",
            "environment": environment_context.get() or environment,
            "level": record.levelname if record.levelname in _LEVELS else "INFO",
            "event": name or "log.event",
        }
        request_id = request_id_context.get()
        if isinstance(request_id, str) and _REQUEST_ID.fullmatch(request_id):
            payload["request_id"] = request_id
        for field in _IDENTIFIER_FIELDS:
            if (value := _identifier(event.get(field))) is not None:
                payload[field] = value
        method = event.get("method")
        if isinstance(method, str) and method in _METHODS:
            payload["method"] = method
        route_template = event.get("route_template")
        if isinstance(route_template, str) and _ROUTE.fullmatch(route_template):
            payload["route_template"] = route_template
        status_code = event.get("status_code")
        if type(status_code) is int and 100 <= status_code <= 599:
            payload["status_code"] = status_code
        for field in _MEASUREMENT_FIELDS:
            value = event.get(field)
            if type(value) in (int, float) and 0 <= value <= sys.float_info.max:
                payload[field] = value
        exc_info = event.get("exc_info")
        if exc_info is True:
            exc_info = sys.exc_info()
        if isinstance(exc_info, tuple) and exc_info and isinstance(exc_info[0], type):
            if (name := _identifier(exc_info[0].__name__)) is not None:
                payload["exception_type"] = name
        return payload

    return sanitize


def get_logger(name: str) -> BoundLogger:
    """전역 structlog 설정과 독립적인 앱 로거를 반환한다."""
    return structlog.wrap_logger(
        logging.getLogger(name),
        processors=[filter_by_level, ProcessorFormatter.wrap_for_formatter],
        wrapper_class=BoundLogger,
        context_class=dict,
    ).bind()


def _json_formatter(environment: str) -> ProcessorFormatter:
    return ProcessorFormatter(
        foreign_pre_chain=[
            _stdlib_event,
            ExtraAdder(
                allow=(
                    *_IDENTIFIER_FIELDS,
                    *_MEASUREMENT_FIELDS,
                    "method",
                    "route_template",
                    "status_code",
                )
            ),
        ],
        processors=[
            _allow_metadata(environment),
            JSONRenderer(ensure_ascii=False, allow_nan=False),
        ],
        use_get_message=False,
        pass_foreign_args=True,
    )


JsonFormatter = _json_formatter


def configure_logging(settings: EnvironmentSettings) -> None:
    """앱 logger만 구성하며 root/uvicorn logger의 handler는 변경하지 않는다."""
    logger = logging.getLogger("trip_app")
    owned_handlers = [h for h in logger.handlers if getattr(h, _HANDLER_MARKER, False)]
    if owned_handlers:
        handler = owned_handlers[0]
        for duplicate in owned_handlers[1:]:
            logger.removeHandler(duplicate)
            duplicate.close()
    else:
        handler = logging.StreamHandler()
        setattr(handler, _HANDLER_MARKER, True)
        logger.addHandler(handler)
    handler.setLevel(logging.NOTSET)
    handler.setFormatter(JsonFormatter(settings.app_env))
    logger.setLevel(settings.log_level)
    logger.propagate = False
