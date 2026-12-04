"""최종 선택과 확정 당시 후보 스냅샷."""

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import DateTime, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from trip_app.core.models import Base


class Decision(Base):
    __tablename__ = "decisions"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    meeting_id: Mapped[UUID] = mapped_column(ForeignKey("app.meetings.id"))
    trip_id: Mapped[UUID] = mapped_column(ForeignKey("app.trips.id"))
    run_id: Mapped[UUID] = mapped_column(ForeignKey("app.recommendation_runs.id"), unique=True)
    candidate_id: Mapped[UUID] = mapped_column(ForeignKey("app.recommendation_candidates.id"))
    game_round_id: Mapped[UUID | None] = mapped_column(ForeignKey("app.game_rounds.id"))
    decided_by: Mapped[UUID] = mapped_column(ForeignKey("app.users.id"))
    purpose: Mapped[str] = mapped_column(String(24))
    title: Mapped[str] = mapped_column(Text)
    source_url: Mapped[str] = mapped_column(Text)
    retrieved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
