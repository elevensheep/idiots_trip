"""참여자별 제출과 게임 결과 확정의 트랜잭션 경계."""

from collections.abc import Sequence
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from trip_app.agents.graph.builder.luck import LuckGraph
from trip_app.core.config import Settings
from trip_app.core.exceptions import DomainError
from trip_app.decisions.repository import DecisionRepository
from trip_app.dependencies.auth import Principal
from trip_app.games.models import GameRound, GameSubmission
from trip_app.games.repository import GameRepository
from trip_app.games.rounds import (
    GameRoundProgress,
    GameRoundStatus,
    GameRoundView,
    StoredRoundGateway,
)
from trip_app.games.schemas import (
    CandidateScore,
    CandidateSnapshot,
    CreateGameRound,
    GameResultSnapshot,
    RoundSnapshot,
    SubmissionStatus,
    SubmitGameInput,
)
from trip_app.histories.models import RecommendationCandidate, RecommendationRun
from trip_app.meetings.models import Meeting
from trip_app.meetings.schemas import Context
from trip_app.meetings.service import MeetingService, gps_ready
from trip_app.timeline.models import TimelineEvent


class GameService:
    def __init__(self, session: AsyncSession, settings: Settings):
        self.session = session
        self.meetings = MeetingService(session, settings)
        self.repository = GameRepository(session)

    async def create(
        self, meeting_id: UUID, actor: Principal, payload: CreateGameRound
    ) -> GameRoundView:
        async with self.session.begin():
            meeting, _ = await self.meetings.authorize(meeting_id, actor, owner=True, lock=True)
            existing = await self.repository.by_id(payload.round_id)
            if existing is not None:
                snapshot = RoundSnapshot.model_validate(existing.snapshot)
                if (
                    snapshot.meeting_id != meeting_id
                    or snapshot.recommendation_id != payload.recommendation_id
                    or snapshot.parent_round_id != payload.parent_round_id
                ):
                    raise DomainError(409, "game_round_conflict", "다른 라운드 ID를 사용하세요.")
                return await self._view(existing, actor.user_id)

            snapshot = await self._prepare_round(meeting, payload)
            await self.repository.invalidate_open(meeting_id)
            await self.repository.add_round(snapshot)
            stored = await self.repository.by_id(snapshot.round_id)
            if stored is None or RoundSnapshot.model_validate(stored.snapshot) != snapshot:
                raise DomainError(409, "game_round_conflict", "다른 라운드 ID를 사용하세요.")
            return await self._view(stored, actor.user_id, initial=snapshot)

    async def _prepare_round(self, meeting: Meeting, payload: CreateGameRound) -> RoundSnapshot:
        run = await self.session.scalar(
            select(RecommendationRun).where(
                RecommendationRun.id == payload.recommendation_id,
                RecommendationRun.meeting_id == meeting.id,
            )
        )
        if run is None:
            raise DomainError(404, "recommendation_not_found", "추천을 찾을 수 없습니다.")
        if run.status != "succeeded" or (
            payload.parent_round_id is None and run.meeting_version != meeting.version
        ):
            raise DomainError(
                409, "recommendation_not_selectable", "현재 모임에서 다시 추천받으세요."
            )

        if await DecisionRepository(self.session).by_run(meeting.id, run.id) is not None:
            raise DomainError(409, "recommendation_already_decided", "이미 최종 결정이 있습니다.")

        members = await self.meetings.repository.members(meeting.id)
        participant_ids = tuple(member.user_id for member, _ in members)
        now = datetime.now(UTC)
        if any(not gps_ready(member, self.meetings.settings, now) for member, _ in members):
            raise DomainError(422, "game_gps_required", "모든 참여자의 현재 위치를 확인하세요.")

        candidates = await self.session.scalars(
            select(RecommendationCandidate)
            .where(RecommendationCandidate.run_id == run.id)
            .order_by(RecommendationCandidate.position)
        )
        choices = tuple(
            CandidateSnapshot(candidate_id=candidate.id, name=candidate.title)
            for candidate in candidates
        )
        if payload.parent_round_id is not None:
            parent = await self._authorized_round(meeting.id, payload.parent_round_id)
            result = GameResultSnapshot.model_validate(parent.result) if parent.result else None
            if parent.recommendation_id != run.id or result is None or not result.is_tie:
                raise DomainError(409, "game_rematch_unavailable", "동점 라운드를 확인하세요.")
            if not result.round.matches_context(
                Context.model_validate(meeting, from_attributes=True), set(participant_ids)
            ):
                raise DomainError(
                    409, "meeting_version_conflict", "현재 모임 상태에서 다시 추천받으세요."
                )
            choices = tuple(
                choice for choice in choices if choice.candidate_id in result.winning_candidate_ids
            )
        if len(choices) < 2:
            raise DomainError(
                409, "game_candidates_required", "게임에는 후보가 두 개 이상 필요합니다."
            )
        trip = await self.meetings.repository.trip(meeting.id)
        return RoundSnapshot(
            round_id=payload.round_id,
            meeting_id=meeting.id,
            trip_id=trip.id,
            recommendation_id=run.id,
            context_version=meeting.version,
            purpose=run.purpose,
            custom_purpose=run.custom_purpose,
            constraints=run.constraints,
            parent_round_id=payload.parent_round_id,
            game_type="candidate_score",
            rule_version="1",
            participant_ids=participant_ids,
            candidates=choices,
        )

    async def get(self, meeting_id: UUID, round_id: UUID, actor: Principal) -> GameRoundView:
        async with self.session.begin():
            await self.meetings.authorize(meeting_id, actor, lock=True)
            stored = await self._authorized_round(meeting_id, round_id)
            return await self._view(stored, actor.user_id)

    async def current(self, meeting_id: UUID, actor: Principal) -> GameRoundView | None:
        async with self.session.begin():
            await self.meetings.authorize(meeting_id, actor, lock=True)
            stored = await self.repository.current(meeting_id)
            if stored is None:
                return None
            return await self._view(stored, actor.user_id)

    async def cancel(self, meeting_id: UUID, round_id: UUID, actor: Principal) -> None:
        async with self.session.begin():
            await self.meetings.authorize(meeting_id, actor, owner=True, lock=True)
            stored = await self._authorized_round(meeting_id, round_id)
            if stored.status == GameRoundStatus.COMPLETED:
                raise DomainError(409, "game_round_closed", "완료된 라운드는 취소할 수 없습니다.")
            stored.status = GameRoundStatus.INVALIDATED

    async def submit(
        self, meeting_id: UUID, round_id: UUID, actor: Principal, payload: SubmitGameInput
    ) -> GameRoundView:
        async with self.session.begin():
            await self.meetings.authorize(meeting_id, actor, lock=True)
            stored = await self._authorized_round(meeting_id, round_id)
            snapshot = RoundSnapshot.model_validate(stored.snapshot)
            if actor.user_id not in snapshot.participant_ids:
                raise DomainError(
                    403, "game_participant_required", "라운드에 등록된 참여자가 아닙니다."
                )

            scores = payload.model_dump(mode="json")["scores"]
            submissions = list(await self.repository.submissions(round_id))
            previous = next(
                (entry for entry in submissions if entry.participant_id == actor.user_id), None
            )
            if previous is not None:
                if previous.scores != scores:
                    raise DomainError(
                        409, "game_submission_conflict", "이미 제출한 입력이 있습니다."
                    )
            else:
                if stored.status != GameRoundStatus.OPEN:
                    raise DomainError(409, "game_round_closed", "이미 마감된 라운드입니다.")
                expected = {choice.candidate_id for choice in snapshot.candidates}
                if payload.scores is not None and payload.scores.keys() != expected:
                    raise DomainError(
                        422, "game_scores_invalid", "모든 라운드 후보의 점수를 입력하세요."
                    )
                entry = GameSubmission(
                    round_id=round_id, participant_id=actor.user_id, scores=scores
                )
                self.session.add(entry)
                submissions.append(entry)
                if len(submissions) == len(snapshot.participant_ids):
                    self._finalize(stored, snapshot, submissions)
                await self.session.flush()
            return await self._view(stored, actor.user_id, submissions=submissions)

    def _finalize(
        self, stored: GameRound, snapshot: RoundSnapshot, submissions: Sequence[GameSubmission]
    ) -> None:
        ballots = [entry.scores for entry in submissions if entry.scores is not None]
        if not ballots:
            stored.status = GameRoundStatus.INVALIDATED
            return
        scores = tuple(
            CandidateScore(
                candidate_id=choice.candidate_id,
                score=sum(ballot[str(choice.candidate_id)] for ballot in ballots),
            )
            for choice in snapshot.candidates
        )
        highest = max(score.score for score in scores)
        now = datetime.now(UTC)
        result = GameResultSnapshot(
            round=snapshot,
            completed_at=now,
            scores=scores,
            winning_candidate_ids=tuple(
                score.candidate_id for score in scores if score.score == highest
            ),
            participant_count=len(ballots),
        )
        stored.status = GameRoundStatus.COMPLETED
        stored.result = result.model_dump(mode="json")
        self.session.add(
            TimelineEvent(
                trip_id=snapshot.trip_id,
                game_round_id=snapshot.round_id,
                occurred_at=now,
                created_at=now,
            )
        )

    async def _authorized_round(self, meeting_id: UUID, round_id: UUID) -> GameRound:
        stored = await self.repository.by_id(round_id)
        if stored is None or stored.meeting_id != meeting_id:
            raise DomainError(404, "game_round_not_found", "게임 라운드를 찾을 수 없습니다.")
        return stored

    async def _view(
        self,
        stored: GameRound,
        actor_id: UUID,
        *,
        initial: RoundSnapshot | None = None,
        submissions: Sequence[GameSubmission] | None = None,
    ) -> GameRoundView:
        progress = GameRoundProgress(
            round=stored.snapshot, status=stored.status, result=stored.result
        )
        graph = LuckGraph(StoredRoundGateway(progress))
        outcome = await graph.run(initial) if initial is not None else await graph.resume(stored.id)
        statuses = {
            participant: SubmissionStatus.PENDING for participant in progress.round.participant_ids
        }
        if submissions is None:
            submissions = await self.repository.submissions(stored.id)
        for entry in submissions:
            statuses[entry.participant_id] = (
                SubmissionStatus.ABSTAINED if entry.scores is None else SubmissionStatus.SUBMITTED
            )
        return GameRoundView(
            **progress.model_dump(),
            submission_status=statuses.get(actor_id),
            participant_statuses=statuses,
            outcome=outcome.status,
            selected_candidate_id=outcome.selected_candidate_id,
        )
