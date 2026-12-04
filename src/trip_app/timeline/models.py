"""원본 결정 또는 게임 라운드와 연결된 여행 타임라인 사건."""

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index
from sqlalchemy.orm import Mapped, mapped_column

from trip_app.core.models import Base


class TimelineEvent(Base):
    __tablename__ = "timeline_events"
    __table_args__ = (
        Index("ix_timeline_events_trip_order", "trip_id", "occurred_at", "created_at", "id"),
        CheckConstraint(
            "(decision_id IS NULL) <> (game_round_id IS NULL)",
            name="single_source",
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    trip_id: Mapped[UUID] = mapped_column(ForeignKey("app.trips.id"))
    decision_id: Mapped[UUID | None] = mapped_column(ForeignKey("app.decisions.id"), unique=True)
    game_round_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("app.game_rounds.id"), unique=True
    )
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
