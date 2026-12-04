"""최종 선택과 기록 이벤트의 트랜잭션 경계."""

from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from trip_app.core.config import Settings
from trip_app.core.exceptions import DomainError
from trip_app.decisions.models import Decision
from trip_app.decisions.repository import DecisionRepository
from trip_app.decisions.schemas import ConfirmDecision, DecisionView
from trip_app.dependencies.auth import Principal
from trip_app.games.repository import GameRepository
from trip_app.games.rounds import GameRoundStatus
from trip_app.games.schemas import RoundSnapshot
from trip_app.meetings.models import Meeting
from trip_app.meetings.schemas import Context
from trip_app.meetings.service import MeetingService
from trip_app.timeline.models import TimelineEvent


class DecisionService:
    def __init__(self, session: AsyncSession, settings: Settings):
        self.session = session
        self.meetings = MeetingService(session, settings)
        self.repository = DecisionRepository(session)
        self.games = GameRepository(session)

    async def confirm(
        self, meeting_id: UUID, principal: Principal, payload: ConfirmDecision
    ) -> DecisionView:
        async with self.session.begin():
            # 탈퇴·조건 변경·동시 확정을 모임의 동일 잠금으로 직렬화한다.
            meeting, _member = await self.meetings.authorize(
                meeting_id, principal, owner=True, lock=True
            )
            existing = await self.repository.by_run(meeting_id, payload.run_id)
            if existing is not None:
                if (
                    existing.candidate_id != payload.candidate_id
                    or existing.game_round_id != payload.game_round_id
                ):
                    raise DomainError(
                        409, "decision_conflict", "이 추천에서 이미 다른 후보를 확정했습니다."
                    )
                return DecisionView.model_validate(existing)

            run = await self.repository.run(meeting_id, payload.run_id)
            if run is None:
                raise DomainError(404, "recommendation_not_found", "추천을 찾을 수 없습니다.")
            if run.status != "succeeded":
                raise DomainError(409, "recommendation_not_selectable", "완료된 추천을 확인하세요.")
            if payload.game_round_id is not None:
                await self._validate_game(meeting, payload, payload.game_round_id)
            elif run.meeting_version != meeting.version:
                raise DomainError(
                    409, "meeting_version_conflict", "현재 모임 상태에서 다시 추천받으세요."
                )
            candidate = await self.repository.candidate(run.id, payload.candidate_id)
            if candidate is None:
                raise DomainError(404, "candidate_not_found", "추천에서 후보를 찾을 수 없습니다.")

            await self.games.invalidate_open(meeting_id)
            trip = await self.meetings.repository.trip(meeting_id)
            now = datetime.now(UTC)
            decision = Decision(
                id=uuid4(),
                meeting_id=meeting_id,
                trip_id=trip.id,
                run_id=run.id,
                candidate_id=candidate.id,
                game_round_id=payload.game_round_id,
                decided_by=principal.user_id,
                purpose=run.purpose,
                title=candidate.title,
                source_url=candidate.source_url,
                retrieved_at=candidate.retrieved_at,
                decided_at=now,
            )
            self.session.add(decision)
            await self.session.flush()
            self.session.add(
                TimelineEvent(
                    trip_id=trip.id,
                    decision_id=decision.id,
                    occurred_at=now,
                    created_at=now,
                )
            )
            return DecisionView.model_validate(decision)

    async def _validate_game(
        self, meeting: Meeting, payload: ConfirmDecision, round_id: UUID
    ) -> None:
        game = await self.games.by_id(round_id)
        if game is None or game.meeting_id != meeting.id:
            raise DomainError(404, "game_round_not_found", "게임 라운드를 찾을 수 없습니다.")
        if game.status != GameRoundStatus.COMPLETED or game.recommendation_id != payload.run_id:
            raise DomainError(
                409, "game_round_not_selectable", "해당 추천의 완료된 라운드를 확인하세요."
            )
        snapshot = RoundSnapshot.model_validate(game.snapshot)
        if payload.candidate_id not in {choice.candidate_id for choice in snapshot.candidates}:
            raise DomainError(409, "game_candidate_not_selectable", "라운드의 후보를 확인하세요.")
        members = await self.meetings.repository.members(meeting.id)
        if not snapshot.matches_context(
            Context.model_validate(meeting, from_attributes=True),
            {member.user_id for member, _ in members},
        ):
            raise DomainError(
                409, "meeting_version_conflict", "현재 모임 상태에서 다시 추천받으세요."
            )

    async def get(self, meeting_id: UUID, decision_id: UUID, principal: Principal) -> DecisionView:
        async with self.session.begin():
            await self.meetings.authorize(meeting_id, principal, lock=True)
            decision = await self.repository.by_id(meeting_id, decision_id)
            if decision is None:
                raise DomainError(404, "decision_not_found", "결정을 찾을 수 없습니다.")
            return DecisionView.model_validate(decision)
