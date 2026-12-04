"""Redis 7.2에서 앱 요청이 Celery를 거쳐 업무 FastAPI로 전달되는지 확인한다."""

import os
import socket
import time
from contextlib import contextmanager
from threading import Thread
from urllib.parse import urlsplit
from uuid import uuid4

import pytest
import uvicorn
from celery import _state
from celery.contrib.testing.worker import start_worker
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from redis import Redis
from starlette.responses import JSONResponse, Response

from trip_app.core.config import GatewaySettings
from trip_app.gateway import create_gateway
from trip_app.tasks.celery_app import create_celery
from trip_app.tasks.http import register_http_tasks

TEST_REDIS_URL = os.environ.get("TEST_REDIS_URL")
pytestmark = pytest.mark.skipif(not TEST_REDIS_URL, reason="실제 Redis 미실행: TEST_REDIS_URL 필요")


@contextmanager
def serve_upstream(app):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, log_level="error", lifespan="on", ws="none"))
        thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 5
            while not server.started and thread.is_alive() and time.monotonic() < deadline:
                time.sleep(0.01)
            assert server.started, "업무 API 테스트 서버가 시작되지 않았습니다."
            yield f"http://127.0.0.1:{port}"
        finally:
            server.should_exit = True
            thread.join(timeout=5)
            assert not thread.is_alive(), "업무 API 테스트 서버가 종료되지 않았습니다."


def test_gateway_forwards_the_api_contract_through_redis_72(monkeypatch):
    try:
        host = urlsplit(TEST_REDIS_URL).hostname
    except ValueError:
        pytest.fail("TEST_REDIS_URL 형식을 확인하세요.", pytrace=False)
    if host not in {"127.0.0.1", "::1", "localhost"}:
        pytest.fail("Redis 통합 테스트는 로컬 전용 서버에서만 실행합니다.", pytrace=False)

    with Redis.from_url(TEST_REDIS_URL, socket_connect_timeout=2, socket_timeout=2) as redis:
        info = redis.info("server")
        assert info["redis_version"].split(".")[:2] == ["7", "2"]

    upstream = FastAPI()
    request_id = str(uuid4())
    trip_id = str(uuid4())
    auth = {"Authorization": "Bearer test-guest-session"}
    key = str(uuid4())
    body = {"purpose": "cafe", "custom_purpose": "카페"}

    @upstream.post("/api/v1/meetings")
    async def create_meeting(request: Request):
        assert request.headers["authorization"] == auth["Authorization"]
        assert request.headers["idempotency-key"] == key
        assert request.headers["content-type"] == "application/json"
        assert await request.json() == body
        return JSONResponse(
            {"trip_id": trip_id},
            status_code=201,
            headers={"X-Request-ID": request_id, "Cache-Control": "no-store"},
        )

    @upstream.get("/api/v1/trips/{requested_trip}/timeline")
    async def get_timeline(requested_trip: str, limit: int, cursor: str):
        assert requested_trip == trip_id
        assert (limit, cursor) == (2, "커서+/=")
        return {"items": [], "next_cursor": None}

    @upstream.get("/api/v1/users/me")
    async def get_user():
        return JSONResponse(
            {"error": {"code": "session_required", "request_id": request_id}},
            status_code=401,
            headers={"WWW-Authenticate": "Bearer", "X-Request-ID": request_id},
        )

    @upstream.delete("/api/v1/users/sessions/current")
    async def delete_session(request: Request):
        assert request.headers["authorization"] == auth["Authorization"]
        return Response(status_code=204)

    # 테스트 워커가 설정한 Celery 기본 앱은 종료 후 복원한다.
    monkeypatch.setattr(_state, "default_app", _state.default_app)
    monkeypatch.setattr(_state._tls, "current_app", _state.get_current_app())
    queue = f"trip_app_test_{uuid4().hex}"
    with serve_upstream(upstream) as url:
        address = urlsplit(url)
        monkeypatch.setenv("API_UPSTREAM_HOST", address.hostname)
        monkeypatch.setenv("API_UPSTREAM_PORT", str(address.port))
        settings = GatewaySettings(
            _env_file=None,
            app_env="test",
            celery_broker_url=TEST_REDIS_URL,
            celery_result_backend=TEST_REDIS_URL,
            api_forward_timeout_seconds=5,
        )
        with create_celery(settings) as worker, create_celery(settings) as producer:
            worker.conf.update(task_default_queue=queue, worker_hijack_root_logger=False)
            producer.conf.task_default_queue = queue
            register_http_tasks(worker, settings)
            gateway = create_gateway(settings=settings, celery_app=producer)
            try:
                with (
                    start_worker(worker, queues=[queue], pool="solo", perform_ping_check=False),
                    TestClient(gateway) as client,
                ):
                    created = client.post(
                        "/api/v1/meetings",
                        headers=auth | {"Idempotency-Key": key},
                        json=body,
                    )
                    assert created.status_code == 201
                    assert created.json() == {"trip_id": trip_id}
                    assert created.headers["x-request-id"] == request_id
                    assert created.headers["cache-control"] == "no-store"

                    redirected = client.post(
                        "/api/v1/meetings/",
                        headers=auth | {"Idempotency-Key": key},
                        json=body,
                        follow_redirects=False,
                    )
                    assert redirected.status_code == 307
                    assert redirected.headers["location"] == "/api/v1/meetings"

                    listed = client.get(
                        f"/api/v1/trips/{trip_id}/timeline",
                        headers=auth,
                        params={"limit": 2, "cursor": "커서+/="},
                    )
                    assert listed.status_code == 200
                    assert listed.json() == {"items": [], "next_cursor": None}

                    unauthorized = client.get("/api/v1/users/me")
                    assert unauthorized.status_code == 401
                    assert unauthorized.json()["error"]["code"] == "session_required"
                    assert unauthorized.headers["www-authenticate"] == "Bearer"
                    assert unauthorized.headers["x-request-id"] == request_id

                    revoked = client.delete("/api/v1/users/sessions/current", headers=auth)
                    assert revoked.status_code == 204
                    assert revoked.content == b""
            finally:
                with worker.connection_for_write() as connection, connection.channel() as channel:
                    channel.queue_delete(queue=queue)
