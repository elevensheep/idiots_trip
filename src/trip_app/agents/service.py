"""도구 실행 전후에만 트랜잭션을 열어 모임과 추천 이력을 동기화한다."""

import asyncio
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from trip_app.agents.graph import RecommendationContext, RecommendationGraph
from trip_app.agents.graph.common.information_state import InformationState
from trip_app.agents.graph.common.status import GraphStatus
from trip_app.agents.schemas import RecommendationView
from trip_app.core.config import Settings
from trip_app.core.exceptions import DomainError
from trip_app.dependencies.auth import Principal
from trip_app.histories.models import RecommendationCandidate, RecommendationRun
from trip_app.meetings.service import MeetingService, gps_ready


class RecommendationService:
    def __init__(self, session: AsyncSession, settings: Settings, graph: RecommendationGraph):
        self.session = session
        self.meetings = MeetingService(session, settings)
        self.run_timeout = 2 * settings.recommendation_tool_timeout_seconds + 2
        self.graph = graph

    async def _view(self, run: RecommendationRun) -> RecommendationView:
        candidates = await self.session.scalars(
            select(RecommendationCandidate)
            .where(RecommendationCandidate.run_id == run.id)
            .order_by(RecommendationCandidate.position)
        )
        status = run.status
        finished_at = run.finished_at
        if status == GraphStatus.RUNNING and run.expires_at <= datetime.now(UTC):
            status, finished_at = GraphStatus.TOOL_FAILED, run.expires_at
        return RecommendationView(
            id=run.id,
            meeting_id=run.meeting_id,
            meeting_version=run.meeting_version,
            purpose=run.purpose,
            status=status,
            candidates=list(candidates),
            failed_sources=run.failed_sources,
            started_at=run.started_at,
            finished_at=finished_at,
        )

    async def get(self, meeting_id: UUID, run_id: UUID, actor: Principal) -> RecommendationView:
        async with self.session.begin():
            await self.meetings.authorize(meeting_id, actor, lock=True)
            run = await self.session.get(RecommendationRun, run_id)
            if run is None or run.meeting_id != meeting_id:
                raise DomainError(404, "recommendation_not_found", "추천 실행을 찾을 수 없습니다.")
            return await self._view(run)

    async def start(self, meeting_id: UUID, key: UUID, actor: Principal) -> RecommendationView:
        async with self.session.begin():
            meeting, membership = await self.meetings.authorize(meeting_id, actor, lock=True)
            existing = await self.session.scalar(
                select(RecommendationRun).where(
                    RecommendationRun.meeting_id == meeting_id,
                    RecommendationRun.requested_by == actor.user_id,
                    RecommendationRun.request_key == key,
                )
            )
            if existing is not None:
                return await self._view(existing)
            now = datetime.now(UTC)
            if not gps_ready(membership, self.meetings.settings, now):
                raise DomainError(409, "gps_not_ready", "현재 위치를 다시 확인하세요.")
            await self.session.execute(
                update(RecommendationRun)
                .where(
                    RecommendationRun.meeting_id == meeting_id,
                    RecommendationRun.status == GraphStatus.RUNNING,
                    RecommendationRun.expires_at <= now,
                )
                .values(status=GraphStatus.TOOL_FAILED, finished_at=RecommendationRun.expires_at)
            )
            running = await self.session.scalar(
                select(RecommendationRun.id).where(
                    RecommendationRun.meeting_id == meeting_id,
                    RecommendationRun.status == GraphStatus.RUNNING,
                )
            )
            if running is not None:
                raise DomainError(409, "recommendation_running", "모임에서 추천을 조회 중입니다.")
            context = RecommendationContext(
                meeting.purpose,
                meeting.custom_purpose,
                meeting.constraints,
                meeting.base_latitude,
                meeting.base_longitude,
            )
            run = RecommendationRun(
                meeting_id=meeting_id,
                requested_by=actor.user_id,
                request_key=key,
                meeting_version=meeting.version,
                purpose=context.purpose,
                custom_purpose=context.custom_purpose,
                constraints=context.constraints,
                base_latitude=context.latitude,
                base_longitude=context.longitude,
                status=GraphStatus.RUNNING,
                started_at=now,
                expires_at=now + timedelta(seconds=self.run_timeout + 8),
            )
            self.session.add(run)
            await self.session.flush()
            run_id = run.id

        try:
            async with asyncio.timeout(self.run_timeout):
                result = await self.graph.run(context)
        except TimeoutError:
            result = {"status": GraphStatus.TOOL_FAILED}
        # 요청 취소 또는 프로세스 종료로 저장이 중단되면 만료 후 새 요청이 실행권을 회수한다.
        return await self._complete(meeting_id, run_id, actor, result)

    async def _complete(
        self, meeting_id: UUID, run_id: UUID, actor: Principal, result: InformationState
    ) -> RecommendationView:
        async with self.session.begin():
            meeting, membership = await self.meetings.authorize(meeting_id, actor, lock=True)
            run = await self.session.get(RecommendationRun, run_id, populate_existing=True)
            now = datetime.now(UTC)
            if run.status != GraphStatus.RUNNING or run.expires_at <= now:
                return await self._view(run)
            run.finished_at = now
            if meeting.version != run.meeting_version:
                run.status = GraphStatus.STALE
                return await self._view(run)
            run.status = result["status"]
            run.failed_sources = result.get("failed_sources", [])
            self.session.add_all(
                RecommendationCandidate(
                    run_id=run_id,
                    position=position,
                    **candidate.model_dump(),
                )
                for position, candidate in enumerate(result.get("candidates", []))
            )
            await self.session.flush()
            answer = await self._view(run)
            answer.maps_preview = result.get("maps")
            return answer
