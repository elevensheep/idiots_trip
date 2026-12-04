"""여행 접근 권한과 타임라인 조회 경계."""

from base64 import b64decode, urlsafe_b64encode
from binascii import Error as Base64Error
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from trip_app.core.config import Settings
from trip_app.core.exceptions import DomainError
from trip_app.decisions.schemas import DecisionView
from trip_app.dependencies.auth import Principal
from trip_app.games.schemas import GameResultSnapshot
from trip_app.meetings.service import MeetingService
from trip_app.timeline.repository import TimelineRepository
from trip_app.timeline.schemas import (
    GameResultTimelineItem,
    TimelineCursor,
    TimelineItem,
    TimelinePage,
)


def _decode_cursor(cursor: str, trip_id: UUID) -> TimelineCursor:
    try:
        key = TimelineCursor.model_validate_json(b64decode(cursor, altchars=b"-_", validate=True))
    except (Base64Error, ValueError, ValidationError):
        raise DomainError(
            422, "invalid_timeline_cursor", "타임라인의 조회 위치를 확인하세요."
        ) from None
    if key.trip_id != trip_id:
        raise DomainError(422, "invalid_timeline_cursor", "타임라인의 조회 위치를 확인하세요.")
    return key


class TimelineService:
    def __init__(self, session: AsyncSession, settings: Settings):
        self.session = session
        self.meetings = MeetingService(session, settings)
        self.repository = TimelineRepository(session)

    async def page(
        self, trip_id: UUID, principal: Principal, limit: int, cursor: str | None
    ) -> TimelinePage:
        async with self.session.begin():
            trip = await self.repository.trip(trip_id)
            if trip is None:
                raise DomainError(404, "trip_not_found", "여행을 찾을 수 없습니다.")
            await self.meetings.authorize(trip.meeting_id, principal, lock=True)
            before = _decode_cursor(cursor, trip_id) if cursor is not None else None
            rows = await self.repository.page(trip_id, limit + 1, before)
            items: list[TimelineItem | GameResultTimelineItem] = []
            for event, decision, game_round in rows[:limit]:
                item: TimelineItem | GameResultTimelineItem
                if game_round is not None:
                    item = GameResultTimelineItem(
                        id=event.id,
                        type="game_result",
                        occurred_at=event.occurred_at,
                        created_at=event.created_at,
                        game_result=GameResultSnapshot.model_validate(game_round.result),
                    )
                else:
                    item = TimelineItem(
                        id=event.id,
                        type="decision",
                        occurred_at=event.occurred_at,
                        created_at=event.created_at,
                        decision=DecisionView.model_validate(decision),
                    )
                items.append(item)
            next_cursor = None
            if len(rows) > limit:
                last = items[-1]
                key = TimelineCursor(
                    trip_id=trip_id,
                    occurred_at=last.occurred_at,
                    created_at=last.created_at,
                    id=last.id,
                )
                next_cursor = urlsafe_b64encode(key.model_dump_json().encode()).decode("ascii")
            return TimelinePage(items=items, next_cursor=next_cursor)
