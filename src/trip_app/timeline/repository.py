"""여행 범위와 고정된 정렬 키로 사건을 조회한다."""

from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import Row, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from trip_app.decisions.models import Decision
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
    ) -> Sequence[Row[tuple[TimelineEvent, Decision]]]:
        query = (
            select(TimelineEvent, Decision)
            .join(Decision, Decision.id == TimelineEvent.decision_id)
            .where(TimelineEvent.trip_id == trip_id, Decision.trip_id == trip_id)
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
