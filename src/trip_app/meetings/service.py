"""모임의 권한·GPS·동시성·트랜잭션 경계."""

from datetime import UTC, datetime, timedelta
from hashlib import sha256
from secrets import token_urlsafe
from uuid import UUID, uuid4

from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from trip_app.core.config import Settings
from trip_app.core.exceptions import DomainError
from trip_app.dependencies.auth import Principal
from trip_app.games.repository import GameRepository
from trip_app.meetings.models import Invitation, Meeting, Membership
from trip_app.meetings.repository import MeetingRepository
from trip_app.meetings.schemas import (
    BaseLocation,
    Context,
    CreateMeeting,
    InviteView,
    JoinMeeting,
    Location,
    MeetingView,
    MemberView,
    UpdateContext,
)
from trip_app.trips.models import Trip


def validate_location(location: Location, settings: Settings, now: datetime) -> None:
    age = (now - location.measured_at).total_seconds()
    if age < -settings.gps_max_future_seconds:
        raise DomainError(422, "gps_future", "위치 측정 시각을 확인하세요.")
    if age > settings.gps_max_age_seconds:
        raise DomainError(422, "gps_stale", "현재 위치를 다시 확인하세요.")
    if location.accuracy_meters > settings.gps_max_accuracy_meters:
        raise DomainError(422, "gps_inaccurate", "더 정확한 현재 위치가 필요합니다.")


def gps_ready(member: Membership, settings: Settings, now: datetime) -> bool:
    try:
        validate_location(
            Location(
                latitude=member.latitude,
                longitude=member.longitude,
                accuracy_meters=member.accuracy_meters,
                measured_at=member.measured_at,
            ),
            settings,
            now,
        )
    except DomainError:
        return False
    return member.active


def merge_context(current: Context, payload: UpdateContext) -> Context:
    values = current.model_dump()
    values.update(payload.model_dump(exclude_unset=True, exclude={"expected_version"}))
    try:
        return Context.model_validate(values)
    except ValidationError:
        raise DomainError(
            422, "invalid_meeting_context", "목적과 직접 입력 설명을 확인하세요."
        ) from None


class MeetingService:
    def __init__(self, session: AsyncSession, settings: Settings):
        self.session = session
        self.settings = settings
        self.repository = MeetingRepository(session)
        self.games = GameRepository(session)

    async def authorize(self, meeting_id: UUID, principal: Principal, *, owner=False, lock=False):
        meeting = await self.repository.meeting(meeting_id, lock=lock)
        if meeting is None:
            raise DomainError(404, "meeting_not_found", "모임을 찾을 수 없습니다.")
        membership = await self.repository.membership(meeting_id, principal.user_id)
        if membership is None or not membership.active:
            raise DomainError(403, "meeting_forbidden", "모임 접근 권한이 없습니다.")
        if owner and meeting.owner_id != principal.user_id:
            raise DomainError(403, "meeting_owner_required", "생성자만 변경할 수 있습니다.")
        return meeting, membership

    @staticmethod
    def _set_location(member: Membership, location: Location):
        member.latitude = location.latitude
        member.longitude = location.longitude
        member.accuracy_meters = location.accuracy_meters
        member.measured_at = location.measured_at

    async def _view(self, meeting: Meeting, principal: Principal) -> MeetingView:
        await self.repository.flush()
        members = await self.repository.members(meeting.id)
        mine = next(member for member, _name in members if member.user_id == principal.user_id)
        trip = await self.repository.trip(meeting.id)
        now = datetime.now(UTC)
        return MeetingView(
            id=meeting.id,
            trip_id=trip.id,
            owner_id=meeting.owner_id,
            purpose=meeting.purpose,
            constraints=meeting.constraints,
            custom_purpose=meeting.custom_purpose,
            version=meeting.version,
            base_location=BaseLocation(
                latitude=meeting.base_latitude, longitude=meeting.base_longitude
            ),
            members=[
                MemberView(
                    user_id=member.user_id,
                    display_name=name,
                    active=member.active,
                    gps_ready=gps_ready(member, self.settings, now),
                )
                for member, name in members
            ],
            my_location=Location(
                latitude=mine.latitude,
                longitude=mine.longitude,
                accuracy_meters=mine.accuracy_meters,
                measured_at=mine.measured_at,
            ),
        )

    async def create(self, principal: Principal, key: UUID, payload: CreateMeeting) -> MeetingView:
        fingerprint = sha256(payload.model_dump_json().encode()).hexdigest()
        async with self.session.begin():
            meeting = await self.repository.by_key(principal.user_id, key)
            if meeting is None:
                now = datetime.now(UTC)
                validate_location(payload.location, self.settings, now)
                meeting = await self.repository.insert_meeting(
                    dict(
                        id=uuid4(),
                        owner_id=principal.user_id,
                        creation_key=key,
                        creation_fingerprint=fingerprint,
                        purpose=payload.purpose,
                        custom_purpose=payload.custom_purpose,
                        constraints=payload.constraints,
                        version=1,
                        base_latitude=payload.location.latitude,
                        base_longitude=payload.location.longitude,
                        created_at=now,
                    )
                )
                if meeting is not None:
                    member = Membership(
                        meeting_id=meeting.id, user_id=principal.user_id, active=True, joined_at=now
                    )
                    self._set_location(member, payload.location)
                    self.repository.add(member)
                    self.repository.add(Trip(meeting_id=meeting.id, created_at=now))
                else:
                    # ON CONFLICT의 대기는 생성자의 transaction 완료까지 이어진다.
                    meeting = await self.repository.by_key(principal.user_id, key)
            if meeting.creation_fingerprint != fingerprint:
                raise DomainError(
                    409, "idempotency_conflict", "같은 키에 다른 입력을 사용할 수 없습니다."
                )
            return await self._view(meeting, principal)

    async def get(self, meeting_id: UUID, principal: Principal) -> MeetingView:
        async with self.session.begin():
            meeting, _member = await self.authorize(meeting_id, principal, lock=True)
            return await self._view(meeting, principal)

    async def issue_invite(self, meeting_id: UUID, principal: Principal) -> InviteView:
        async with self.session.begin():
            await self.authorize(meeting_id, principal, owner=True, lock=True)
            now = datetime.now(UTC)
            await self.repository.revoke_invitations(meeting_id, now)
            token = token_urlsafe(32)
            expires_at = now + timedelta(seconds=self.settings.invite_ttl_seconds)
            self.repository.add(
                Invitation(
                    meeting_id=meeting_id,
                    token_hash=sha256(token.encode()).hexdigest(),
                    expires_at=expires_at,
                )
            )
            return InviteView(invite_token=token, expires_at=expires_at)

    async def revoke_invite(self, meeting_id: UUID, principal: Principal) -> None:
        async with self.session.begin():
            await self.authorize(meeting_id, principal, owner=True, lock=True)
            await self.repository.revoke_invitations(meeting_id, datetime.now(UTC))

    async def join(self, principal: Principal, payload: JoinMeeting) -> MeetingView:
        async with self.session.begin():
            token_hash = sha256(payload.invite_token.encode()).hexdigest()
            invite = await self.repository.invitation(token_hash)
            if invite is None:
                raise DomainError(404, "invite_invalid", "유효한 초대를 확인하세요.")
            # 초대 조회 후 생성자 회전/폐기와 경쟁할 수 있으므로 모임 잠금 뒤 다시 읽는다.
            meeting = await self.repository.meeting(invite.meeting_id, lock=True)
            await self.session.refresh(invite)
            now = datetime.now(UTC)
            if invite.revoked_at is not None or invite.expires_at <= now:
                raise DomainError(404, "invite_invalid", "유효한 초대를 확인하세요.")
            validate_location(payload.location, self.settings, now)
            member = await self.repository.membership(meeting.id, principal.user_id)
            if member is None or not member.active:
                await self.games.invalidate_open(meeting.id)
            if member is None:
                member = Membership(
                    meeting_id=meeting.id, user_id=principal.user_id, active=True, joined_at=now
                )
                self.repository.add(member)
            elif not member.active:
                member.active = True
                member.joined_at = now
                member.left_at = None
            self._set_location(member, payload.location)
            meeting.version += 1
            return await self._view(meeting, principal)

    async def update_location(
        self, meeting_id: UUID, principal: Principal, location: Location
    ) -> MeetingView:
        async with self.session.begin():
            meeting, member = await self.authorize(meeting_id, principal, lock=True)
            validate_location(location, self.settings, datetime.now(UTC))
            self._set_location(member, location)
            meeting.version += 1
            return await self._view(meeting, principal)

    async def update_context(
        self, meeting_id: UUID, principal: Principal, payload: UpdateContext
    ) -> MeetingView:
        async with self.session.begin():
            meeting, _member = await self.authorize(meeting_id, principal, owner=True, lock=True)
            if meeting.version != payload.expected_version:
                raise DomainError(
                    409, "meeting_version_conflict", "최신 모임 상태를 다시 확인하세요."
                )
            if payload.model_fields_set - {"expected_version"}:
                current = Context(
                    purpose=meeting.purpose,
                    constraints=meeting.constraints,
                    custom_purpose=meeting.custom_purpose,
                )
                merged = merge_context(current, payload)
                if merged != current:
                    await self.games.invalidate_open(meeting.id)
                meeting.purpose = merged.purpose
                meeting.constraints = merged.constraints
                meeting.custom_purpose = merged.custom_purpose
                meeting.version += 1
            return await self._view(meeting, principal)

    async def leave(self, meeting_id: UUID, principal: Principal) -> None:
        async with self.session.begin():
            meeting = await self.repository.meeting(meeting_id, lock=True)
            if meeting is None:
                raise DomainError(404, "meeting_not_found", "모임을 찾을 수 없습니다.")
            member = await self.repository.membership(meeting_id, principal.user_id)
            if member is None:
                raise DomainError(403, "meeting_forbidden", "모임 접근 권한이 없습니다.")
            if meeting.owner_id == principal.user_id:
                raise DomainError(
                    409, "meeting_owner_cannot_leave", "생성자는 모임을 탈퇴할 수 없습니다."
                )
            if member.active:
                await self.games.invalidate_open(meeting_id)
                member.active = False
                member.left_at = datetime.now(UTC)
                meeting.version += 1
