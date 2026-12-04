"""게스트 세션 발급·검증·폐기 업무 단위."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from hashlib import sha256
from secrets import token_urlsafe
from uuid import UUID, uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from trip_app.core.config import Settings
from trip_app.core.domain_errors import DomainError
from trip_app.users.models import User, UserSession, utc_now
from trip_app.users.repository import UserRepository
from trip_app.users.schemas import SessionIssued, UserView


@dataclass(frozen=True, slots=True)
class Principal:
    user_id: UUID
    session_id: UUID
    display_name: str


def token_digest(token: str) -> str:
    return sha256(token.encode("utf-8")).hexdigest()


def unauthorized() -> DomainError:
    return DomainError(401, "invalid_session", "유효한 참여자 세션이 필요합니다.")


class UserService:
    def __init__(
        self,
        session: AsyncSession,
        settings: Settings,
        *,
        clock: Callable[[], datetime] = utc_now,
        repository: UserRepository | None = None,
    ):
        self.session = session
        self.settings = settings
        self.clock = clock
        self.repository = repository if repository is not None else UserRepository(session)

    async def issue_guest(self, display_name: str) -> SessionIssued:
        now = self.clock()
        token = token_urlsafe(32)
        user = User(id=uuid4(), display_name=display_name, created_at=now)
        credential = UserSession(
            id=uuid4(),
            user_id=user.id,
            token_hash=token_digest(token),
            created_at=now,
            expires_at=now + timedelta(seconds=self.settings.guest_session_ttl_seconds),
        )
        async with self.session.begin():
            await self.repository.add_guest(user, credential)
        return SessionIssued(
            access_token=token,
            expires_at=credential.expires_at,
            user=UserView(id=user.id, display_name=user.display_name),
        )

    async def authenticate(self, token: str, *, allow_revoked: bool = False) -> Principal:
        if not token or len(token) > 256:
            raise unauthorized()
        result = await self.repository.find_credential(token_digest(token))
        if result is None:
            raise unauthorized()
        credential, user = result
        if credential.expires_at <= self.clock() or (
            credential.revoked_at is not None and not allow_revoked
        ):
            raise unauthorized()
        return Principal(user.id, credential.id, user.display_name)

    async def revoke(self, principal: Principal) -> None:
        async with self.session.begin():
            await self.repository.revoke(principal.session_id, principal.user_id, self.clock())
