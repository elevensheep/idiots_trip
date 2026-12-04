"""게임 서비스의 트랜잭션에서 라운드와 제출을 저장한다."""

from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from trip_app.games.models import GameRound, GameSubmission
from trip_app.games.rounds import GameRoundStatus
from trip_app.games.schemas import RoundSnapshot


class GameRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def by_id(self, round_id: UUID) -> GameRound | None:
        return await self.session.get(GameRound, round_id)

    async def current(self, meeting_id: UUID) -> GameRound | None:
        query = select(GameRound).where(
            GameRound.meeting_id == meeting_id,
            GameRound.status == GameRoundStatus.OPEN.value,
        )
        return (await self.session.scalars(query)).one_or_none()

    async def add_round(self, round_snapshot: RoundSnapshot) -> None:
        query = (
            insert(GameRound)
            .values(
                id=round_snapshot.round_id,
                meeting_id=round_snapshot.meeting_id,
                trip_id=round_snapshot.trip_id,
                recommendation_id=round_snapshot.recommendation_id,
                context_version=round_snapshot.context_version,
                snapshot=round_snapshot.model_dump(mode="json"),
                status=GameRoundStatus.OPEN.value,
            )
            .on_conflict_do_nothing(index_elements=[GameRound.id])
        )
        await self.session.execute(query)

    async def submissions(self, round_id: UUID) -> Sequence[GameSubmission]:
        return (
            await self.session.scalars(
                select(GameSubmission).where(GameSubmission.round_id == round_id)
            )
        ).all()

    async def invalidate_open(self, meeting_id: UUID) -> None:
        query = (
            update(GameRound)
            .where(
                GameRound.meeting_id == meeting_id,
                GameRound.status == GameRoundStatus.OPEN.value,
            )
            .values(status=GameRoundStatus.INVALIDATED.value)
        )
        await self.session.execute(query)
