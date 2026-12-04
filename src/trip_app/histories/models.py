"""추천 실행과 공개 후보의 원본."""

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from trip_app.core.models import Base


class RecommendationRun(Base):
    __tablename__ = "recommendation_runs"
    __table_args__ = (
        UniqueConstraint("meeting_id", "requested_by", "request_key"),
        Index(
            "ix_recommendation_runs_active_meeting",
            "meeting_id",
            unique=True,
            postgresql_where=text("status = 'running'"),
        ),
        CheckConstraint(
            "status IN ('running', 'succeeded', 'insufficient_candidates', 'tool_failed', 'stale')",
            name="status",
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    meeting_id: Mapped[UUID] = mapped_column(ForeignKey("app.meetings.id"))
    requested_by: Mapped[UUID] = mapped_column(ForeignKey("app.users.id"))
    request_key: Mapped[UUID]
    meeting_version: Mapped[int]
    purpose: Mapped[str] = mapped_column(String(24))
    custom_purpose: Mapped[str | None] = mapped_column(String(100))
    constraints: Mapped[str | None] = mapped_column(String(500))
    base_latitude: Mapped[float] = mapped_column(Float)
    base_longitude: Mapped[float] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(24))
    failed_sources: Mapped[list[str]] = mapped_column(JSONB, default=list)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class RecommendationCandidate(Base):
    __tablename__ = "recommendation_candidates"
    __table_args__ = (UniqueConstraint("run_id", "position"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    run_id: Mapped[UUID] = mapped_column(ForeignKey("app.recommendation_runs.id"))
    position: Mapped[int]
    title: Mapped[str] = mapped_column(String(240))
    source_url: Mapped[str] = mapped_column(String(2048))
    source: Mapped[str] = mapped_column(String(12))
    retrieved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
