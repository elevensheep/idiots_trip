"""허용된 메타데이터만 기록하는 표준 logging 기반 JSON 로그."""

import json
import logging
import math
import re
from contextvars import ContextVar
from datetime import UTC, datetime

from trip_app.core.config import Settings

request_id_context: ContextVar[str | None] = ContextVar("trip_app_request_id", default=None)
environment_context: ContextVar[str | None] = ContextVar("trip_app_environment", default=None)

_IDENTIFIER = re.compile(r"[a-zA-Z][a-zA-Z0-9_.-]{0,127}\Z")
_REQUEST_ID = re.compile(r"[a-zA-Z0-9_-]{1,128}\Z")
_ROUTE = re.compile(r"/[a-zA-Z0-9_./{}:-]{0,255}\Z")
_METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS", "CONNECT", "TRACE"}
_LEVELS = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
_HANDLER_MARKER = "_trip_app_json_handler"


def _identifier(value: object) -> str | None:
    return value if isinstance(value, str) and _IDENTIFIER.fullmatch(value) else None


class JsonFormatter(logging.Formatter):
    """정적 이벤트 이름·허용 메타데이터만 기록하며 예외 본문은 출력하지 않는다."""

    def __init__(self, environment: str) -> None:
        super().__init__()
        self.environment = environment

    def format(self, record: logging.LogRecord) -> str:
        event = _identifier(getattr(record, "event", None))
        if event is None and not record.args:
            event = _identifier(record.msg)
        payload: dict[str, object] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=UTC)
            .isoformat(timespec="milliseconds")
            .replace("+00:00", "Z"),
            "service": "trip_app",
            "environment": environment_context.get() or self.environment,
            "level": record.levelname if record.levelname in _LEVELS else "INFO",
            "event": event or "log.event",
        }
        request_id = request_id_context.get()
        if isinstance(request_id, str) and _REQUEST_ID.fullmatch(request_id):
            payload["request_id"] = request_id
        error_code = _identifier(getattr(record, "error_code", None))
        if error_code is not None:
            payload["error_code"] = error_code
        method = getattr(record, "method", None)
        if isinstance(method, str) and method in _METHODS:
            payload["method"] = method
        route_template = getattr(record, "route_template", None)
        if isinstance(route_template, str) and _ROUTE.fullmatch(route_template):
            payload["route_template"] = route_template
        status_code = getattr(record, "status_code", None)
        if type(status_code) is int and 100 <= status_code <= 599:
            payload["status_code"] = status_code
        for name in ("duration_ms", "in_use", "waiting", "acquire_wait_ms"):
            value = getattr(record, name, None)
            if type(value) in (int, float) and math.isfinite(value) and value >= 0:
                payload[name] = value
        if record.exc_info is not None and record.exc_info[0] is not None:
            exception_type = _identifier(record.exc_info[0].__name__)
            if exception_type is not None:
                payload["exception_type"] = exception_type
        return json.dumps(payload, ensure_ascii=False, allow_nan=False)


def configure_logging(settings: Settings) -> None:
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
