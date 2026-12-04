"""서로 다른 클라이언트와 앱 재시작을 실제 PostgreSQL에서 검증한다."""

import asyncio
import os
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx2 as httpx
import pytest
import pytest_asyncio
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.engine import make_url

from trip_app.agents.graph import MapsGrounding, RecommendationGraph, SourceCandidate
from trip_app.core.config import Settings
from trip_app.core.database import Database
from trip_app.main import create_app

TEST_URL = os.environ.get("TEST_POSTGRES_URL")
pytestmark = pytest.mark.skipif(
    not TEST_URL or os.environ.get("TEST_POSTGRES_ALLOW_DDL") != "1",
    reason="실제 PostgreSQL 미실행: TEST_POSTGRES_URL과 TEST_POSTGRES_ALLOW_DDL=1 필요",
)


@pytest_asyncio.fixture(params=["null", "queue"])
async def prepared_database(request, monkeypatch):
    if make_url(TEST_URL).host not in {"localhost", "127.0.0.1", "::1"}:
        pytest.fail("재접속 테스트 DDL은 로컬 PostgreSQL에서만 허용합니다.", pytrace=False)
    schema = f"trip_app_test_{uuid4().hex}"
    settings = Settings(
        _env_file=None,
        app_env="test",
        db_enabled=True,
        database_url=TEST_URL,
        db_connection_mode="direct",
        db_ssl_mode="disable",
        db_schema=schema,
        db_pool_mode=request.param,
    )
    db = Database(settings)
    monkeypatch.setenv("MIGRATION_DATABASE_URL", TEST_URL)
    monkeypatch.setenv("MIGRATION_DB_SSL_MODE", "disable")
    monkeypatch.setenv("DB_SCHEMA", schema)
    try:
        async with db.session() as session:
            await session.execute(text(f'CREATE SCHEMA "{schema}"'))
            await session.commit()
        await asyncio.to_thread(command.upgrade, Config("alembic.ini"), "head")
        yield settings, db, schema
    finally:
        try:
            async with db.session() as session:
                await session.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
                await session.commit()
        finally:
            await db.aclose()


@asynccontextmanager
async def clients_for_app(settings, graph=None):
    app = create_app(settings, recommendation_graph=graph)
    async with app.router.lifespan_context(app):
        async with (
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://testserver"
            ) as first,
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://testserver"
            ) as second,
        ):
            yield app, first, second


def location():
    return {
        "latitude": 37.5,
        "longitude": 127.0,
        "accuracy_meters": 20,
        "measured_at": datetime.now(UTC).isoformat(),
    }


async def guest(client, name):
    response = await client.post("/api/v1/users/sessions", json={"display_name": name})
    assert response.status_code == 201
    issued = response.json()
    return {"Authorization": f"Bearer {issued['access_token']}"}, issued["user"]["id"]


async def test_two_clients_restore_same_identity_and_membership_after_restart(prepared_database):
    settings, db, schema = prepared_database
    async with clients_for_app(settings) as (app, owner_client, member_client):
        first_resources = app.state.resources
        owner, owner_id = await guest(owner_client, "생성자")
        member, member_id = await guest(member_client, "참여자")
        created = await owner_client.post(
            "/api/v1/meetings",
            headers=owner | {"Idempotency-Key": str(uuid4())},
            json={"purpose": "cafe", "location": location()},
        )
        assert created.status_code == 201
        meeting = created.json()
        invite = await owner_client.post(f"/api/v1/meetings/{meeting['id']}/invites", headers=owner)
        assert invite.status_code == 201
        joined = await member_client.post(
            "/api/v1/meetings/join",
            headers=member,
            json={"invite_token": invite.json()["invite_token"], "location": location()},
        )
        assert joined.status_code == 200
        async with db.session() as session:
            membership_ids = set(
                await session.scalars(text(f'SELECT id FROM "{schema}".meeting_memberships'))
            )
            await session.execute(
                text(f'UPDATE "{schema}".meeting_memberships SET measured_at=:stale'),
                {"stale": datetime.now(UTC) - timedelta(minutes=5)},
            )
            await session.commit()
    assert first_resources.database.closed and first_resources.llm_pool.closed

    # 새 앱·엔진·두 클라이언트는 이전 메모리를 재사용하지 않고 저장한 토큰으로 복원한다.
    async with clients_for_app(settings) as (app, owner_client, member_client):
        assert app.state.resources.database is not first_resources.database
        assert (await owner_client.get("/api/v1/users/me", headers=owner)).json()["id"] == owner_id
        assert (await member_client.get("/api/v1/users/me", headers=member)).json()[
            "id"
        ] == member_id
        details = await asyncio.gather(
            owner_client.get(f"/api/v1/meetings/{meeting['id']}", headers=owner),
            member_client.get(f"/api/v1/meetings/{meeting['id']}", headers=member),
        )
        assert all(response.status_code == 200 for response in details)
        for response in details:
            current = response.json()
            assert current["id"] == meeting["id"]
            assert current["trip_id"] == meeting["trip_id"]
            assert {item["user_id"] for item in current["members"]} == {owner_id, member_id}
            assert all(not item["gps_ready"] for item in current["members"])
            assert current["base_location"] == meeting["base_location"]
        async with db.session() as session:
            assert (
                set(await session.scalars(text(f'SELECT id FROM "{schema}".meeting_memberships')))
                == membership_ids
            )
            assert await session.scalar(text(f'SELECT count(*) FROM "{schema}".users')) == 2


class LoseCreationResponse(httpx.AsyncBaseTransport):
    """서버가 commit한 뒤 응답을 잃는 전송 장애만 재현한다."""

    def __init__(self, app):
        self.inner = httpx.ASGITransport(app=app)
        self.dropped = False

    async def handle_async_request(self, request):
        response = await self.inner.handle_async_request(request)
        if request.method == "POST" and request.url.path == "/api/v1/meetings" and not self.dropped:
            self.dropped = True
            assert response.status_code == 201
            await response.aclose()
            raise httpx.ReadError("테스트용 응답 유실", request=request)
        return response

    async def aclose(self):
        await self.inner.aclose()


async def test_lost_creation_response_retries_same_request_after_restart(prepared_database):
    settings, db, schema = prepared_database
    payload = {"purpose": "restaurant", "location": location()}
    key = str(uuid4())
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=LoseCreationResponse(app), base_url="http://testserver"
        ) as client:
            owner, owner_id = await guest(client, "응답 유실")
            with pytest.raises(httpx.ReadError):
                await client.post(
                    "/api/v1/meetings", headers=owner | {"Idempotency-Key": key}, json=payload
                )
        async with db.session() as session:
            created_id = await session.scalar(text(f'SELECT id FROM "{schema}".meetings'))
            assert created_id is not None

    async with clients_for_app(settings) as (_app, client, _other):
        retry = await client.post(
            "/api/v1/meetings", headers=owner | {"Idempotency-Key": key}, json=payload
        )
        assert retry.status_code in {200, 201}
        assert retry.json()["id"] == str(created_id)
        assert retry.json()["owner_id"] == owner_id
        async with db.session() as session:
            for table in ("users", "meetings", "meeting_memberships", "trips"):
                assert await session.scalar(text(f'SELECT count(*) FROM "{schema}".{table}')) == 1


async def test_revoked_session_remains_revoked_after_restart(prepared_database):
    settings, _db, _schema = prepared_database
    async with clients_for_app(settings) as (_app, first, second):
        revoked, _ = await guest(first, "폐기할 세션")
        retained, retained_id = await guest(second, "유지할 세션")
        assert (
            await first.delete("/api/v1/users/sessions/current", headers=revoked)
        ).status_code == 204

    async with clients_for_app(settings) as (_app, first, second):
        response = await first.get("/api/v1/users/me", headers=revoked)
        assert response.status_code == 401
        assert response.json()["error"]["code"] == "invalid_session"
        assert (await second.get("/api/v1/users/me", headers=retained)).json()["id"] == retained_id


async def test_recommendation_decision_and_timeline_survive_restart(
    prepared_database, recommendation_pool
):
    settings, _db, _schema = prepared_database
    searched = []

    async def search(context):
        searched.append(context)
        return [
            SourceCandidate(title="첫 번째 검색 결과", source_url="https://one.example/info"),
            SourceCandidate(title="두 번째 검색 결과", source_url="https://two.example/info"),
        ]

    async def maps(_context):
        return MapsGrounding(
            summary="일시 표시 지도 응답", source_urls=["https://maps.google.com/?cid=123"]
        )

    graph = RecommendationGraph(maps=maps, search=search, pool=await recommendation_pool())
    async with clients_for_app(settings, graph) as (
        _app,
        first,
        second,
    ):
        owner, _owner_id = await guest(first, "생성자")
        member, _member_id = await guest(second, "참여자")
        outsider, _other_id = await guest(second, "외부 사용자")
        created = await first.post(
            "/api/v1/meetings",
            headers=owner | {"Idempotency-Key": str(uuid4())},
            json={"purpose": "cafe", "location": location()},
        )
        assert created.status_code == 201
        meeting = created.json()
        prefix = f"/api/v1/meetings/{meeting['id']}"
        invite = await first.post(f"{prefix}/invites", headers=owner)
        joined = await second.post(
            "/api/v1/meetings/join",
            headers=member,
            json={
                "invite_token": invite.json()["invite_token"],
                "location": {**location(), "latitude": 35.0},
            },
        )
        assert joined.status_code == 200
        headers = member | {"Idempotency-Key": str(uuid4())}
        response = await second.post(f"{prefix}/recommendations", headers=headers)
        assert response.status_code == 201
        assert response.headers["Cache-Control"] == "no-store"
        run = response.json()
        assert run["status"] == "succeeded"
        assert run["maps_preview"]["summary"] == "일시 표시 지도 응답"
        assert len(searched) == 1
        assert searched[0].purpose == "cafe" and searched[0].latitude == 37.5
        replay = await second.post(f"{prefix}/recommendations", headers=headers)
        assert replay.json()["id"] == run["id"] and replay.json()["maps_preview"] is None
        assert len(searched) == 1

        decision_payload = {"run_id": run["id"], "candidate_id": run["candidates"][0]["id"]}
        forbidden = await second.post(f"{prefix}/decisions", headers=member, json=decision_payload)
        assert forbidden.status_code == 403
        writes = await asyncio.gather(
            first.post(f"{prefix}/decisions", headers=owner, json=decision_payload),
            second.post(f"{prefix}/decisions", headers=owner, json=decision_payload),
        )
        assert [res.status_code for res in writes] == [201, 201]
        decision = writes[0].json()
        assert writes[1].json() == decision
        conflict = await first.post(
            f"{prefix}/decisions",
            headers=owner,
            json=decision_payload | {"candidate_id": run["candidates"][1]["id"]},
        )
        assert conflict.status_code == 409
        # 두 번째 추천과 결정은 과거 기록을 덮어쓰지 않는다.
        second_run = (
            await first.post(
                f"{prefix}/recommendations", headers=owner | {"Idempotency-Key": str(uuid4())}
            )
        ).json()
        newer = await first.post(
            f"{prefix}/decisions",
            headers=owner,
            json={"run_id": second_run["id"], "candidate_id": second_run["candidates"][1]["id"]},
        )
        assert newer.status_code == 201
        newer_decision = newer.json()

    async with clients_for_app(settings) as (_app, first, second):
        history = await second.get(f"{prefix}/recommendations/{run['id']}", headers=member)
        assert history.json()["candidates"] == run["candidates"]
        assert history.json()["maps_preview"] is None
        read = await first.get(f"{prefix}/decisions/{decision['id']}", headers=owner)
        assert read.status_code == 200 and read.json() == decision

        path = f"/api/v1/trips/{meeting['trip_id']}/timeline"
        forbidden = await second.get(path, headers=outsider)
        assert forbidden.status_code == 403
        page = (await second.get(path, headers=member, params={"limit": 1})).json()
        assert len(page["items"]) == 1
        assert page["items"][0]["decision"] == newer_decision
        previous = (
            await second.get(path, headers=member, params={"cursor": page["next_cursor"]})
        ).json()
        assert previous["next_cursor"] is None
        assert len(previous["items"]) == 1
        assert previous["items"][0]["type"] == "decision"
        assert previous["items"][0]["decision"] == decision


async def test_recommendation_discards_results_after_concurrent_context_change(
    prepared_database, recommendation_pool
):
    settings, db, schema = prepared_database
    settings = settings.model_copy(update={"db_max_concurrent_connections": 1, "db_pool_size": 1})
    started, release = asyncio.Event(), asyncio.Event()

    async def search(_context):
        started.set()
        await release.wait()
        return [SourceCandidate(title="오래된 결과", source_url="https://old.example/")]

    graph = RecommendationGraph(search=search, pool=await recommendation_pool())
    async with clients_for_app(settings, graph) as (
        _app,
        first,
        second,
    ):
        owner, _owner_id = await guest(first, "생성자")
        response = await first.post(
            "/api/v1/meetings",
            json={"purpose": "cafe", "location": location()},
            headers=owner | {"Idempotency-Key": str(uuid4())},
        )
        assert response.status_code == 201
        meeting = response.json()
        prefix = f"/api/v1/meetings/{meeting['id']}"
        task = asyncio.create_task(
            first.post(
                f"{prefix}/recommendations", headers=owner | {"Idempotency-Key": str(uuid4())}
            )
        )
        try:
            await asyncio.wait_for(started.wait(), timeout=3)
            concurrent = await second.post(
                f"{prefix}/recommendations", headers=owner | {"Idempotency-Key": str(uuid4())}
            )
            assert concurrent.status_code == 409
            assert concurrent.json()["error"]["code"] == "recommendation_running"
            patched = await second.patch(
                f"{prefix}/context",
                headers=owner,
                json={"purpose": "restaurant", "expected_version": meeting["version"]},
            )
            assert patched.status_code == 200
        finally:
            release.set()
            result = await task
        assert result.status_code == 201
        assert result.json()["status"] == "stale"
        assert result.json()["candidates"] == []
        async with db.session() as session:
            assert (
                await session.scalar(
                    text(f'SELECT count(*) FROM "{schema}".recommendation_candidates')
                )
                == 0
            )
