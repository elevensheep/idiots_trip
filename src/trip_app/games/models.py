"""참여형 게임의 라운드 스냅샷, 제출과 확정 결과."""

from typing import Any
from uuid import UUID

from sqlalchemy import CheckConstraint, ForeignKey, Index, String, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from trip_app.core.models import Base


class GameRound(Base):
    __tablename__ = "game_rounds"
    __table_args__ = (
        CheckConstraint("status IN ('open', 'completed', 'invalidated')", name="status"),
        CheckConstraint("(status = 'completed') = (result IS NOT NULL)", name="completed_result"),
        Index(
            "ix_game_rounds_open_meeting",
            "meeting_id",
            unique=True,
            postgresql_where=text("status = 'open'"),
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    meeting_id: Mapped[UUID] = mapped_column(ForeignKey("app.meetings.id"))
    trip_id: Mapped[UUID] = mapped_column(ForeignKey("app.trips.id"))
    recommendation_id: Mapped[UUID] = mapped_column(ForeignKey("app.recommendation_runs.id"))
    context_version: Mapped[int]
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(16))
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))


class GameSubmission(Base):
    __tablename__ = "game_submissions"

    round_id: Mapped[UUID] = mapped_column(ForeignKey("app.game_rounds.id"), primary_key=True)
    participant_id: Mapped[UUID] = mapped_column(ForeignKey("app.users.id"), primary_key=True)
    scores: Mapped[dict[str, int] | None] = mapped_column(JSONB(none_as_null=True))
