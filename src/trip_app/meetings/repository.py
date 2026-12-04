"""비동기 저장·조회. commit은 업무 서비스가 소유한다."""

from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from trip_app.meetings.models import Invitation, Meeting, Membership
from trip_app.trips.models import Trip
from trip_app.users.models import User


class MeetingRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def by_key(self, owner_id: UUID, key: UUID) -> Meeting | None:
        return await self.session.scalar(
            select(Meeting)
            .where(Meeting.owner_id == owner_id, Meeting.creation_key == key)
            .with_for_update()
        )

    async def insert_meeting(self, values: dict) -> Meeting | None:
        return await self.session.scalar(
            insert(Meeting)
            .values(**values)
            .on_conflict_do_nothing(index_elements=[Meeting.owner_id, Meeting.creation_key])
            .returning(Meeting)
        )

    async def meeting(self, meeting_id: UUID, *, lock: bool = False) -> Meeting | None:
        query = select(Meeting).where(Meeting.id == meeting_id)
        if lock:
            # 잠금으로 얻은 최신 행을 세션에 남은 이전 객체에도 반영한다.
            query = query.with_for_update().execution_options(populate_existing=True)
        return await self.session.scalar(query)

    async def membership(self, meeting_id: UUID, user_id: UUID) -> Membership | None:
        return await self.session.scalar(
            select(Membership).where(
                Membership.meeting_id == meeting_id,
                Membership.user_id == user_id,
            )
        )

    async def members(self, meeting_id: UUID):
        result = await self.session.execute(
            select(Membership, User.display_name)
            .join(User, User.id == Membership.user_id)
            .where(Membership.meeting_id == meeting_id, Membership.active.is_(True))
            .order_by(Membership.joined_at, Membership.id)
        )
        return result.all()

    async def trip(self, meeting_id: UUID) -> Trip:
        return await self.session.scalar(select(Trip).where(Trip.meeting_id == meeting_id))

    async def invitation(self, token_hash: str) -> Invitation | None:
        return await self.session.scalar(
            select(Invitation).where(Invitation.token_hash == token_hash)
        )

    async def revoke_invitations(self, meeting_id: UUID, now):
        await self.session.execute(
            update(Invitation)
            .where(Invitation.meeting_id == meeting_id, Invitation.revoked_at.is_(None))
            .values(revoked_at=now)
        )

    def add(self, instance):
        self.session.add(instance)

    async def flush(self):
        await self.session.flush()
