"""로컬 PostgreSQL의 실제 Alembic·HTTP 인증·모임 트랜잭션 검증."""

import asyncio
import hashlib
import os
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx2 as httpx
import pytest
import pytest_asyncio
from alembic import command
from alembic.config import Config
from sqlalchemy import event, text
from sqlalchemy.engine import make_url

from trip_app.core.config import Settings
from trip_app.core.database import Database
from trip_app.main import create_app

TEST_URL = os.environ.get("TEST_POSTGRES_URL")
pytestmark = pytest.mark.skipif(
    not TEST_URL or os.environ.get("TEST_POSTGRES_ALLOW_DDL") != "1",
    reason="실제 PostgreSQL 미실행: TEST_POSTGRES_URL과 TEST_POSTGRES_ALLOW_DDL=1 필요",
)


@pytest_asyncio.fixture(params=["null", "queue"])
async def api(request, monkeypatch):
    if make_url(TEST_URL).host not in {"localhost", "127.0.0.1", "::1"}:
        pytest.fail("업무 통합 테스트 DDL은 로컬 PostgreSQL에서만 허용합니다.", pytrace=False)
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
    config = Config("alembic.ini")
    monkeypatch.setenv("MIGRATION_DATABASE_URL", TEST_URL)
    monkeypatch.setenv("MIGRATION_DB_SSL_MODE", "disable")
    monkeypatch.setenv("DB_SCHEMA", schema)
    try:
        async with db.session() as session:
            await session.execute(text(f'CREATE SCHEMA "{schema}"'))
            await session.commit()
        await asyncio.to_thread(command.upgrade, config, "head")
        app = create_app(settings)
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://testserver"
            ) as client:
                yield client, db, schema
        # 실제 revision의 되돌리기와 재적용도 검증한다.
        await asyncio.to_thread(command.downgrade, config, "base")
        await asyncio.to_thread(command.upgrade, config, "head")
    finally:
        try:
            async with db.session() as session:
                await session.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
                await session.commit()
        finally:
            await db.aclose()


def location(**changes):
    values = {
        "latitude": 37.5,
        "longitude": 127.0,
        "accuracy_meters": 20,
        "measured_at": datetime.now(UTC).isoformat(),
    }
    return values | changes


async def guest(client, name="참여자"):
    response = await client.post("/api/v1/users/sessions", json={"display_name": name})
    assert response.status_code == 201
    body = response.json()
    return {"Authorization": f"Bearer {body['access_token']}"}, body


async def create_meeting(client, headers, **changes):
    payload = {"purpose": "any", "location": location()} | changes
    response = await client.post(
        "/api/v1/meetings", headers=headers | {"Idempotency-Key": str(uuid4())}, json=payload
    )
    assert response.status_code == 201
    return response.json()


async def invite(client, owner, meeting_id):
    response = await client.post(f"/api/v1/meetings/{meeting_id}/invites", headers=owner)
    assert response.status_code in {200, 201}
    return response.json()["invite_token"]


async def join(client, headers, token):
    return await client.post(
        "/api/v1/meetings/join",
        headers=headers,
        json={"invite_token": token, "location": location()},
    )


async def test_session_hash_expiry_revocation_and_safe_errors(api):
    client, db, schema = api
    headers, issued = await guest(client)
    assert (await client.get("/api/v1/users/me", headers=headers)).json()["id"] == issued["user"][
        "id"
    ]
    async with db.session() as session:
        stored = (
            await session.execute(text(f'SELECT token_hash FROM "{schema}".user_sessions'))
        ).scalar_one()
        assert stored == hashlib.sha256(issued["access_token"].encode()).hexdigest()
        assert stored != issued["access_token"]
    response = await client.get("/api/v1/users/me", headers={"Authorization": "Bearer invalid"})
    assert response.status_code == 401
    assert response.json()["error"]["request_id"] == response.headers["X-Request-ID"]
    assert (
        await client.delete("/api/v1/users/sessions/current", headers=headers)
    ).status_code == 204
    assert (await client.get("/api/v1/users/me", headers=headers)).status_code == 401
    headers, issued = await guest(client, "만료")
    async with db.session() as session:
        await session.execute(
            text(f'UPDATE "{schema}".user_sessions SET expires_at=:expiry WHERE user_id=:user'),
            {"expiry": datetime.now(UTC) - timedelta(seconds=1), "user": issued["user"]["id"]},
        )
        await session.commit()
    assert (await client.get("/api/v1/users/me", headers=headers)).status_code == 401


async def test_creation_retry_concurrency_and_single_trip(api):
    client, db, schema = api
    owner, _ = await guest(client)
    headers = owner | {"Idempotency-Key": str(uuid4())}
    payload = {"purpose": "restaurant", "location": location()}
    responses = await asyncio.gather(
        *(client.post("/api/v1/meetings", headers=headers, json=payload) for _ in range(4))
    )
    assert all(response.status_code in {200, 201} for response in responses)
    assert len({response.json()["id"] for response in responses}) == 1
    response = await client.post(
        "/api/v1/meetings", headers=headers, json=payload | {"purpose": "cafe"}
    )
    assert response.status_code == 409
    async with db.session() as session:
        for table in ("meetings", "trips", "meeting_memberships"):
            assert await session.scalar(text(f'SELECT count(*) FROM "{schema}".{table}')) == 1


async def test_creation_failure_rolls_back_meeting_membership_and_trip(api):
    from trip_app.trips.models import Trip

    client, db, schema = api
    owner, _ = await guest(client)

    def fail(*args):
        raise RuntimeError("원자성 검증용 실패")

    event.listen(Trip, "before_insert", fail)
    try:
        response = await client.post(
            "/api/v1/meetings",
            headers=owner | {"Idempotency-Key": str(uuid4())},
            json={"purpose": "any", "location": location()},
        )
        assert response.status_code == 500
    finally:
        event.remove(Trip, "before_insert", fail)
    async with db.session() as session:
        for table in ("meetings", "trips", "meeting_memberships"):
            assert await session.scalar(text(f'SELECT count(*) FROM "{schema}".{table}')) == 0


async def test_join_privacy_access_leave_and_rejoin(api):
    client, _db, _schema = api
    owner, _ = await guest(client, "생성자")
    member, member_body = await guest(client, "참여자")
    outsider, _ = await guest(client, "외부")
    meeting = await create_meeting(client, owner)
    meeting_id = meeting["id"]
    assert (await client.get(f"/api/v1/meetings/{meeting_id}", headers=outsider)).status_code == 403
    token = await invite(client, owner, meeting_id)
    responses = await asyncio.gather(join(client, member, token), join(client, member, token))
    assert all(response.status_code in {200, 201} for response in responses)
    detail = (await client.get(f"/api/v1/meetings/{meeting_id}", headers=member)).json()
    assert len(detail["members"]) == 2
    assert all("latitude" not in item and "location" not in item for item in detail["members"])
    assert sum(item["user_id"] == member_body["user"]["id"] for item in detail["members"]) == 1
    assert (
        await client.delete(f"/api/v1/meetings/{meeting_id}/members/me", headers=owner)
    ).status_code == 409
    assert (
        await client.delete(f"/api/v1/meetings/{meeting_id}/members/me", headers=member)
    ).status_code == 204
    assert (await client.get(f"/api/v1/meetings/{meeting_id}", headers=member)).status_code == 403
    assert (await join(client, member, token)).status_code in {200, 201}


async def test_owner_context_version_and_fixed_base_location(api):
    client, _db, _schema = api
    owner, _ = await guest(client)
    member, _ = await guest(client)
    meeting = await create_meeting(client, owner)
    meeting_id = meeting["id"]
    token = await invite(client, owner, meeting_id)
    await join(client, member, token)
    detail = (await client.get(f"/api/v1/meetings/{meeting_id}", headers=owner)).json()
    payload = {"purpose": "cafe", "expected_version": detail["version"]}
    assert (
        await client.patch(f"/api/v1/meetings/{meeting_id}/context", headers=member, json=payload)
    ).status_code == 403
    response = await client.patch(
        f"/api/v1/meetings/{meeting_id}/context", headers=owner, json=payload
    )
    assert response.status_code == 200
    assert (
        await client.patch(f"/api/v1/meetings/{meeting_id}/context", headers=owner, json=payload)
    ).status_code == 409
    response = await client.put(
        f"/api/v1/meetings/{meeting_id}/members/me/location",
        headers=owner,
        json=location(latitude=35.0),
    )
    assert response.status_code == 200
    detail = (await client.get(f"/api/v1/meetings/{meeting_id}", headers=owner)).json()
    assert detail["base_location"] == meeting["base_location"]


async def test_invitation_rotation_expiry_revocation_and_owner_only(api):
    client, db, schema = api
    owner, _ = await guest(client)
    member, _ = await guest(client)
    meeting = await create_meeting(client, owner)
    meeting_id = meeting["id"]
    first = await invite(client, owner, meeting_id)
    assert (
        await client.post(f"/api/v1/meetings/{meeting_id}/invites", headers=member)
    ).status_code == 403
    second = await invite(client, owner, meeting_id)
    assert (await join(client, member, first)).status_code in {404, 422}
    async with db.session() as session:
        await session.execute(
            text(f'UPDATE "{schema}".meeting_invitations SET expires_at=:expiry'),
            {"expiry": datetime.now(UTC) - timedelta(seconds=1)},
        )
        await session.commit()
    assert (await join(client, member, second)).status_code in {404, 422}
    third = await invite(client, owner, meeting_id)
    assert (
        await client.delete(f"/api/v1/meetings/{meeting_id}/invites", headers=owner)
    ).status_code == 204
    assert (await join(client, member, third)).status_code in {404, 422}


@pytest.mark.parametrize(
    "changes",
    [
        {"latitude": 91},
        {"longitude": -181},
        {"accuracy_meters": 50.01},
        {"measured_at": (datetime.now(UTC) - timedelta(minutes=5)).isoformat()},
        {"measured_at": (datetime.now(UTC) + timedelta(minutes=5)).isoformat()},
        {"measured_at": "2026-01-01T00:00:00"},
    ],
)
async def test_invalid_gps_is_rejected_without_creation(api, changes):
    client, db, schema = api
    owner, _ = await guest(client)
    response = await client.post(
        "/api/v1/meetings",
        headers=owner | {"Idempotency-Key": str(uuid4())},
        json={"purpose": "any", "location": location(**changes)},
    )
    assert response.status_code == 422
    async with db.session() as session:
        assert await session.scalar(text(f'SELECT count(*) FROM "{schema}".meetings')) == 0


async def test_partial_context_preserves_omitted_fields_and_validates_merged_state(api):
    client, _db, _schema = api
    owner, _ = await guest(client)
    meeting = await create_meeting(client, owner, purpose="restaurant", constraints="채식")
    path = f"/api/v1/meetings/{meeting['id']}/context"
    response = await client.patch(
        path,
        headers=owner,
        json={
            "expected_version": meeting["version"],
            "constraints": "실내",
        },
    )
    assert response.status_code == 200
    updated = response.json()
    assert updated["purpose"] == "restaurant"
    assert updated["constraints"] == "실내"
    response = await client.patch(
        path, headers=owner, json={"expected_version": updated["version"]}
    )
    assert response.status_code == 200
    assert response.json()["version"] == updated["version"]
    response = await client.patch(
        path,
        headers=owner,
        json={
            "expected_version": updated["version"],
            "purpose": "custom",
        },
    )
    assert response.status_code == 422
    response = await client.patch(
        path,
        headers=owner,
        json={
            "expected_version": updated["version"],
            "constraints": None,
        },
    )
    assert response.status_code == 200
    assert response.json()["constraints"] is None
    assert response.json()["purpose"] == "restaurant"


async def test_stale_gps_changes_readiness_without_blocking_authorized_read(api):
    client, db, schema = api
    owner, issued = await guest(client)
    meeting = await create_meeting(client, owner)
    async with db.session() as session:
        await session.execute(
            text(f'UPDATE "{schema}".meeting_memberships SET measured_at=:measured'),
            {"measured": datetime.now(UTC) - timedelta(minutes=5)},
        )
        await session.commit()
    response = await client.get(f"/api/v1/meetings/{meeting['id']}", headers=owner)
    assert response.status_code == 200
    member = next(
        item for item in response.json()["members"] if item["user_id"] == issued["user"]["id"]
    )
    assert not member["gps_ready"]


async def test_join_cannot_supply_another_participant_identity(api):
    client, db, schema = api
    owner, issued = await guest(client)
    member, _ = await guest(client)
    meeting = await create_meeting(client, owner)
    token = await invite(client, owner, meeting["id"])
    async with db.session() as session:
        stored = await session.scalar(
            text(f'SELECT token_hash FROM "{schema}".meeting_invitations')
        )
        assert stored == hashlib.sha256(token.encode()).hexdigest()
        assert stored != token
    response = await client.post(
        "/api/v1/meetings/join",
        headers=member,
        json={
            "invite_token": token,
            "location": location(),
            "user_id": issued["user"]["id"],
        },
    )
    assert response.status_code == 422
    async with db.session() as session:
        assert (
            await session.scalar(text(f'SELECT count(*) FROM "{schema}".meeting_memberships')) == 1
        )
