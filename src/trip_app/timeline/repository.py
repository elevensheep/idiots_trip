"""여행 범위와 고정된 정렬 키로 사건을 조회한다."""

from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import Row, and_, or_, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from trip_app.decisions.models import Decision
from trip_app.games.models import GameRound
from trip_app.games.rounds import GameRoundStatus
from trip_app.timeline.models import TimelineEvent
from trip_app.timeline.schemas import TimelineCursor
from trip_app.trips.models import Trip


class TimelineRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def trip(self, trip_id: UUID) -> Trip | None:
        return await self.session.get(Trip, trip_id)

    async def page(
        self, trip_id: UUID, limit: int, before: TimelineCursor | None
    ) -> Sequence[Row[tuple[TimelineEvent, Decision | None, GameRound | None]]]:
        query = (
            select(TimelineEvent, Decision, GameRound)
            .outerjoin(
                Decision,
                and_(Decision.id == TimelineEvent.decision_id, Decision.trip_id == trip_id),
            )
            .outerjoin(
                GameRound,
                and_(
                    GameRound.id == TimelineEvent.game_round_id,
                    GameRound.trip_id == trip_id,
                    GameRound.status == GameRoundStatus.COMPLETED.value,
                ),
            )
            .where(
                TimelineEvent.trip_id == trip_id,
                or_(Decision.id.is_not(None), GameRound.id.is_not(None)),
            )
        )
        if before is not None:
            query = query.where(
                tuple_(TimelineEvent.occurred_at, TimelineEvent.created_at, TimelineEvent.id)
                < tuple_(before.occurred_at, before.created_at, before.id)
            )
        query = query.order_by(
            TimelineEvent.occurred_at.desc(),
            TimelineEvent.created_at.desc(),
            TimelineEvent.id.desc(),
        ).limit(limit)
        result = await self.session.execute(query)
        return result.all()
