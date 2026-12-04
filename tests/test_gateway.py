"""게이트웨이가 전송 실패를 기존 오류 응답 형식으로 반환하는지 확인한다."""

from unittest.mock import AsyncMock

import pytest
from celery.exceptions import OperationalError
from fastapi.testclient import TestClient

from trip_app.core.config import GatewaySettings
from trip_app.gateway import create_gateway
from trip_app.tasks.client import ApiQueue


@pytest.mark.parametrize(
    ("failure", "status", "code"),
    [
        (RuntimeError, 502, "api_upstream_unavailable"),
        (OperationalError, 503, "api_queue_unavailable"),
        (TimeoutError, 504, "api_request_timeout"),
    ],
)
def test_forwarding_failure_returns_safe_error(monkeypatch, failure, status, code):
    private_error = "테스트 전용 내부 주소와 인증 정보"
    forward = AsyncMock(side_effect=failure(private_error))
    monkeypatch.setattr(ApiQueue, "forward", forward)

    with TestClient(create_gateway(GatewaySettings(_env_file=None, app_env="test"))) as client:
        result = client.get("/api/v1/health/live")

    assert result.status_code == status
    assert result.json()["error"]["code"] == code
    assert result.json()["error"]["request_id"] == result.headers["x-request-id"]
    assert private_error not in result.text
    forward.assert_awaited_once()
