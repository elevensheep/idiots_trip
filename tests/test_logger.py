import asyncio
import io
import json
import logging

import pytest
from structlog.stdlib import ProcessorFormatter

from trip_app.core.config import Settings
from trip_app.core.logger import JsonFormatter, configure_logging, get_logger, request_id_context


def make_record(message="request.completed", *, args=(), exc_info=None, **extra):
    record = logging.LogRecord("trip_app.http", logging.INFO, __file__, 1, message, args, exc_info)
    record.__dict__.update(extra)
    return record


def test_json_contains_only_allowed_metadata():
    token = request_id_context.set("request-123")
    try:
        output = JsonFormatter("test").format(
            make_record(
                method="GET",
                route_template="/api/v1/groups/{group_id}",
                status_code=200,
                duration_ms=1.5,
                error_code="example.code",
                authorization="Bearer secret",
                headers={"cookie": "secret"},
                body={"password": "secret"},
                url="/private?token=secret",
            )
        )
    finally:
        request_id_context.reset(token)
    payload = json.loads(output)
    assert payload["event"] == "request.completed"
    assert payload["request_id"] == "request-123"
    assert payload["route_template"] == "/api/v1/groups/{group_id}"
    assert payload["method"] == "GET"
    assert payload["status_code"] == 200
    assert payload["duration_ms"] == 1.5
    assert payload["error_code"] == "example.code"
    assert payload["environment"] == "test"
    assert payload["service"] == "trip_app"
    assert payload["timestamp"].endswith("Z")
    assert "secret" not in output
    assert not {"authorization", "headers", "body", "url"} & payload.keys()


def test_message_arguments_and_exception_text_are_not_logged():
    secret = "private-provider-secret-value"
    record = make_record(
        "provider failed: %s", args=(secret,), exc_info=(RuntimeError, RuntimeError(secret), None)
    )
    output = JsonFormatter("test").format(record)
    payload = json.loads(output)
    assert payload["event"] == "log.event"
    assert payload["exception_type"] == "RuntimeError"
    assert secret not in output
    assert "provider failed" not in output


@pytest.mark.parametrize(
    "extra",
    [
        {"route_template": "/api?token=secret"},
        {"method": "secret"},
        {"duration_ms": float("nan")},
        {"duration_ms": float("inf")},
        {"duration_ms": -1},
        {"status_code": True},
        {"status_code": 999},
        {"error_code": "secret value\n"},
    ],
)
def test_invalid_metadata_is_omitted(extra):
    payload = json.loads(JsonFormatter("test").format(make_record(**extra)))
    assert next(iter(extra)) not in payload


async def test_request_context_is_isolated_and_reset_after_failure():
    ready = asyncio.Event()
    seen = []

    async def worker(identifier, fail=False):
        token = request_id_context.set(identifier)
        try:
            ready.set()
            await ready.wait()
            await asyncio.sleep(0)
            seen.append(json.loads(JsonFormatter("test").format(make_record()))["request_id"])
            if fail:
                raise RuntimeError("expected")
        finally:
            request_id_context.reset(token)

    results = await asyncio.gather(
        worker("first", fail=True), worker("second"), return_exceptions=True
    )
    assert isinstance(results[0], RuntimeError)
    assert set(seen) == {"first", "second"}
    assert request_id_context.get() is None


@pytest.fixture
def app_logger():
    logger = logging.getLogger("trip_app")
    original_handlers, original_level, original_propagate = (
        logger.handlers[:],
        logger.level,
        logger.propagate,
    )
    logger.handlers = []
    try:
        yield logger
    finally:
        for handler in logger.handlers:
            if handler not in original_handlers:
                handler.close()
        logger.handlers = original_handlers
        logger.setLevel(original_level)
        logger.propagate = original_propagate


def test_logging_configuration_is_repeatable_and_preserves_root(app_logger):
    root = logging.getLogger()
    original_root_handlers = root.handlers[:]
    foreign_handlers = app_logger.handlers[:]
    configure_logging(Settings(_env_file=None, app_env="test"))
    first_handler = next(
        handler
        for handler in app_logger.handlers
        if getattr(handler, "_trip_app_json_handler", False)
    )
    configure_logging(Settings(_env_file=None, app_env="production", log_level="WARNING"))
    assert app_logger.handlers == [*foreign_handlers, first_handler]
    assert root.handlers == original_root_handlers
    assert app_logger.level == logging.WARNING
    assert app_logger.propagate is False
    output = io.StringIO()
    first_handler.setStream(output)
    logging.getLogger("trip_app.http").warning("request.completed")
    lines = output.getvalue().splitlines()
    assert len(lines) == 1
    assert json.loads(lines[0])["environment"] == "production"


def test_structlog_node_metadata_and_exception_class_are_sanitized(app_logger):
    configure_logging(Settings(_env_file=None, app_env="test"))
    (handler,) = (h for h in app_logger.handlers if getattr(h, "_trip_app_json_handler", False))
    assert isinstance(handler.formatter, ProcessorFormatter)
    output = io.StringIO()
    handler.setStream(output)
    logger = get_logger("trip_app.agents.graph").bind(graph="information", node="collect")

    try:
        raise ValueError("private-api-key")
    except ValueError:
        logger.warning(
            "graph.node.failed",
            status="failed",
            duration_ms=12,
            exc_info=True,
            prompt="private-prompt",
            response="private-model-output",
        )

    (line,) = output.getvalue().splitlines()
    payload = json.loads(line)
    assert payload["event"] == "graph.node.failed"
    assert payload["graph"] == "information"
    assert payload["node"] == "collect"
    assert payload["status"] == "failed"
    assert payload["duration_ms"] == 12
    assert payload["exception_type"] == "ValueError"
    assert "private-" not in line
