"""저장·조회만 수행한다. 업무 서비스가 트랜잭션을 제어한다."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from trip_app.users.models import User, UserSession


class UserRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def add_guest(self, user: User, credential: UserSession) -> None:
        self.session.add(user)
        await self.session.flush()
        self.session.add(credential)
        await self.session.flush()

    async def find_credential(self, token_hash: str) -> tuple[UserSession, User] | None:
        result = await self.session.execute(
            select(UserSession, User)
            .join(User, UserSession.user_id == User.id)
            .where(UserSession.token_hash == token_hash)
        )
        row = result.one_or_none()
        return (row[0], row[1]) if row else None

    async def revoke(self, session_id: UUID, user_id: UUID, now: datetime) -> None:
        await self.session.execute(
            update(UserSession)
            .where(
                UserSession.id == session_id,
                UserSession.user_id == user_id,
                UserSession.revoked_at.is_(None),
            )
            .values(revoked_at=now)
        )
