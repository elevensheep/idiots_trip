"""DB 없는 사용자 단위 검증. 실제 저장·SQL 검증은 PostgreSQL 통합 테스트에서 수행한다."""

from contextlib import asynccontextmanager
from dataclasses import FrozenInstanceError
from datetime import UTC, datetime, timedelta
from secrets import token_urlsafe
from uuid import uuid4

import pytest
from pydantic import ValidationError
from starlette.requests import HTTPConnection

from trip_app.core.config import Settings
from trip_app.core.domain_errors import DomainError
from trip_app.dependencies.auth import _authenticate, _bearer
from trip_app.users.models import User, UserSession
from trip_app.users.schemas import GuestSessionCreate
from trip_app.users.service import Principal, UserService, token_digest

NOW = datetime(2026, 12, 4, 9, tzinfo=UTC)


class TransactionDouble:
    def __init__(self):
        self.commits = 0
        self.rollbacks = 0

    @asynccontextmanager
    async def begin(self):
        try:
            yield
        except BaseException:
            self.rollbacks += 1
            raise
        else:
            self.commits += 1


class RepositoryDouble:
    def __init__(self):
        self.credential = None
        self.user = None
        self.lookup_hashes = []
        self.failure = None

    async def add_guest(self, user, credential):
        if self.failure:
            raise self.failure
        self.user, self.credential = user, credential

    async def find_credential(self, token_hash):
        self.lookup_hashes.append(token_hash)
        if self.credential and self.credential.token_hash == token_hash:
            return self.credential, self.user
        return None

    async def revoke(self, session_id, user_id, now):
        assert self.credential.id == session_id
        assert self.user.id == user_id
        if self.credential.revoked_at is None:
            self.credential.revoked_at = now


def make_service():
    session, repository = TransactionDouble(), RepositoryDouble()
    settings = Settings(_env_file=None, guest_session_ttl_seconds=120)
    service = UserService(session, settings, clock=lambda: NOW, repository=repository)
    return service, session, repository


async def test_guest_issue_only_persists_digest_and_returns_secret_once():
    service, session, repository = make_service()
    first = await service.issue_guest("여행자")
    assert len(first.access_token) == 43
    assert repository.credential.token_hash == token_digest(first.access_token)
    assert repository.credential.token_hash != first.access_token
    assert first.access_token not in repr(first)
    assert first.expires_at == NOW + timedelta(seconds=120)
    assert first.user.id == repository.user.id
    assert session.commits == 1
    second = await service.issue_guest("다른 기기")
    assert second.user.id != first.user.id
    assert second.access_token != first.access_token


async def test_failed_issue_rolls_back_business_transaction():
    service, session, repository = make_service()
    repository.failure = RuntimeError("업무 실패")
    with pytest.raises(RuntimeError):
        await service.issue_guest("여행자")
    assert session.commits == 0
    assert session.rollbacks == 1


async def test_authentication_returns_immutable_identity_and_hashes_lookup():
    service, _, repository = make_service()
    issued = await service.issue_guest("여행자")
    principal = await service.authenticate(issued.access_token)
    assert principal.user_id == issued.user.id
    assert principal.session_id == repository.credential.id
    assert repository.lookup_hashes == [token_digest(issued.access_token)]
    with pytest.raises(FrozenInstanceError):
        principal.user_id = uuid4()


@pytest.mark.parametrize("offset", [timedelta(seconds=-1), timedelta()])
async def test_expiration_boundary_is_rejected(offset):
    service, _, repository = make_service()
    issued = await service.issue_guest("여행자")
    repository.credential.expires_at = NOW + offset
    with pytest.raises(DomainError) as error:
        await service.authenticate(issued.access_token)
    assert error.value.status_code == 401


async def test_revocation_is_idempotent_and_does_not_delete_user():
    service, session, repository = make_service()
    issued = await service.issue_guest("여행자")
    principal = await service.authenticate(issued.access_token)
    await service.revoke(principal)
    first_revoked_at = repository.credential.revoked_at
    await service.revoke(principal)
    assert repository.credential.revoked_at == first_revoked_at
    assert repository.user.id == principal.user_id
    assert session.commits == 3
    with pytest.raises(DomainError):
        await service.authenticate(issued.access_token)
    assert await service.authenticate(issued.access_token, allow_revoked=True) == principal
    repository.credential.expires_at = NOW
    with pytest.raises(DomainError):
        await service.authenticate(issued.access_token, allow_revoked=True)


@pytest.mark.parametrize("token", ["", "x" * 257])
async def test_invalid_token_is_rejected_before_lookup(token):
    service, _, repository = make_service()
    with pytest.raises(DomainError):
        await service.authenticate(token)
    assert repository.lookup_hashes == []


async def test_unknown_credential_does_not_echo_secret():
    service, _, _ = make_service()
    secret = token_urlsafe(32)
    with pytest.raises(DomainError) as error:
        await service.authenticate(secret)
    assert secret not in str(error.value)
    assert secret not in repr(error.value)


@pytest.mark.parametrize("value", ["", "Basic data", "Bearer", "Bearer ", "Bearer " + "x" * 257])
def test_invalid_authorization_headers(value):
    connection = HTTPConnection({"type": "http", "headers": [(b"authorization", value.encode())]})
    with pytest.raises(DomainError):
        _bearer(connection)


def test_bearer_parsing_is_case_insensitive():
    secret = token_urlsafe(32)
    connection = HTTPConnection(
        {"type": "websocket", "headers": [(b"authorization", f"bEaReR {secret}".encode())]}
    )
    assert _bearer(connection) == secret


@pytest.mark.parametrize("value", ["", "  ", "x" * 51])
def test_display_name_constraints(value):
    with pytest.raises(ValidationError):
        GuestSessionCreate(display_name=value)


def test_display_name_trim_and_spoofed_identity_rejection():
    assert GuestSessionCreate(display_name="  여행자  ").display_name == "여행자"
    with pytest.raises(ValidationError):
        GuestSessionCreate(display_name="여행자", user_id=uuid4())


async def test_auth_dependency_closes_short_session_before_return(monkeypatch):
    principal = Principal(uuid4(), uuid4(), "여행자")
    closed = False
    secret = token_urlsafe(32)

    class DatabaseDouble:
        @asynccontextmanager
        async def session(self):
            nonlocal closed
            yield object()
            closed = True

    class ServiceDouble:
        def __init__(self, session, settings):
            pass

        async def authenticate(self, token, *, allow_revoked):
            assert token == secret
            assert not allow_revoked
            return principal

    monkeypatch.setattr("trip_app.dependencies.auth.UserService", ServiceDouble)
    connection = HTTPConnection(
        {"type": "http", "headers": [(b"authorization", f"Bearer {secret}".encode())]}
    )
    result = await _authenticate(
        _bearer(connection), DatabaseDouble(), Settings(_env_file=None), allow_revoked=False
    )
    assert result == principal and closed


def test_models_only_have_session_digest_column():
    assert "token_hash" in UserSession.__table__.columns
    assert "access_token" not in UserSession.__table__.columns
    assert User.__table__.schema == "app"
