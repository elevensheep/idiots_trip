"""모임 범위에서 결정과 확정 대상 후보를 조회한다."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from trip_app.decisions.models import Decision
from trip_app.histories.models import RecommendationCandidate, RecommendationRun


class DecisionRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def by_id(self, meeting_id: UUID, decision_id: UUID) -> Decision | None:
        return await self.session.scalar(
            select(Decision).where(Decision.meeting_id == meeting_id, Decision.id == decision_id)
        )

    async def by_run(self, meeting_id: UUID, run_id: UUID) -> Decision | None:
        return await self.session.scalar(
            select(Decision).where(Decision.meeting_id == meeting_id, Decision.run_id == run_id)
        )

    async def run(self, meeting_id: UUID, run_id: UUID) -> RecommendationRun | None:
        return await self.session.scalar(
            select(RecommendationRun).where(
                RecommendationRun.meeting_id == meeting_id, RecommendationRun.id == run_id
            )
        )

    async def candidate(self, run_id: UUID, candidate_id: UUID) -> RecommendationCandidate | None:
        return await self.session.scalar(
            select(RecommendationCandidate).where(
                RecommendationCandidate.run_id == run_id, RecommendationCandidate.id == candidate_id
            )
        )
