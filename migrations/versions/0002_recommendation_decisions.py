"""추천 실행, 최종 결정과 타임라인

Revision ID: 0002_recommendation_decisions
Revises: 0001_participation
Create Date: 2026-12-04 17:24:05.392560
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002_recommendation_decisions"
down_revision: str | Sequence[str] | None = "0001_participation"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 생성된 DDL·대상 업무 스키마를 검토한 뒤 별도 배포 단계에서 적용한다.
    schema = op.get_context().version_table_schema
    op.create_table(
        "recommendation_runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("meeting_id", sa.Uuid(), nullable=False),
        sa.Column("requested_by", sa.Uuid(), nullable=False),
        sa.Column("request_key", sa.Uuid(), nullable=False),
        sa.Column("meeting_version", sa.Integer(), nullable=False),
        sa.Column("purpose", sa.String(length=24), nullable=False),
        sa.Column("custom_purpose", sa.String(length=100), nullable=True),
        sa.Column("constraints", sa.String(length=500), nullable=True),
        sa.Column("base_latitude", sa.Float(), nullable=False),
        sa.Column("base_longitude", sa.Float(), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("failed_sources", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('running', 'succeeded', 'insufficient_candidates', 'tool_failed', 'stale')",
            name=op.f("ck_recommendation_runs_status"),
        ),
        sa.ForeignKeyConstraint(
            ["meeting_id"],
            [f"{schema}.meetings.id"],
            name=op.f("fk_recommendation_runs_meeting_id_meetings"),
        ),
        sa.ForeignKeyConstraint(
            ["requested_by"],
            [f"{schema}.users.id"],
            name=op.f("fk_recommendation_runs_requested_by_users"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_recommendation_runs")),
        sa.UniqueConstraint(
            "meeting_id",
            "requested_by",
            "request_key",
            name=op.f("uq_recommendation_runs_meeting_id"),
        ),
        schema=schema,
    )
    op.create_index(
        "ix_recommendation_runs_active_meeting",
        "recommendation_runs",
        ["meeting_id"],
        unique=True,
        schema=schema,
        postgresql_where=sa.text("status = 'running'"),
    )
    op.create_table(
        "recommendation_candidates",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=240), nullable=False),
        sa.Column("source_url", sa.String(length=2048), nullable=False),
        sa.Column("source", sa.String(length=12), nullable=False),
        sa.Column("retrieved_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["run_id"],
            [f"{schema}.recommendation_runs.id"],
            name=op.f("fk_recommendation_candidates_run_id_recommendation_runs"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_recommendation_candidates")),
        sa.UniqueConstraint("run_id", "position", name=op.f("uq_recommendation_candidates_run_id")),
        schema=schema,
    )
    op.create_table(
        "decisions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("meeting_id", sa.Uuid(), nullable=False),
        sa.Column("trip_id", sa.Uuid(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("candidate_id", sa.Uuid(), nullable=False),
        sa.Column("decided_by", sa.Uuid(), nullable=False),
        sa.Column("purpose", sa.String(length=24), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("source_url", sa.Text(), nullable=False),
        sa.Column("retrieved_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["candidate_id"],
            [f"{schema}.recommendation_candidates.id"],
            name=op.f("fk_decisions_candidate_id_recommendation_candidates"),
        ),
        sa.ForeignKeyConstraint(
            ["decided_by"], [f"{schema}.users.id"], name=op.f("fk_decisions_decided_by_users")
        ),
        sa.ForeignKeyConstraint(
            ["meeting_id"], [f"{schema}.meetings.id"], name=op.f("fk_decisions_meeting_id_meetings")
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            [f"{schema}.recommendation_runs.id"],
            name=op.f("fk_decisions_run_id_recommendation_runs"),
        ),
        sa.ForeignKeyConstraint(
            ["trip_id"], [f"{schema}.trips.id"], name=op.f("fk_decisions_trip_id_trips")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_decisions")),
        sa.UniqueConstraint("run_id", name=op.f("uq_decisions_run_id")),
        schema=schema,
    )
    op.create_table(
        "timeline_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("trip_id", sa.Uuid(), nullable=False),
        sa.Column("decision_id", sa.Uuid(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["decision_id"],
            [f"{schema}.decisions.id"],
            name=op.f("fk_timeline_events_decision_id_decisions"),
        ),
        sa.ForeignKeyConstraint(
            ["trip_id"], [f"{schema}.trips.id"], name=op.f("fk_timeline_events_trip_id_trips")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_timeline_events")),
        sa.UniqueConstraint("decision_id", name=op.f("uq_timeline_events_decision_id")),
        schema=schema,
    )
    op.create_index(
        "ix_timeline_events_trip_order",
        "timeline_events",
        ["trip_id", "occurred_at", "created_at", "id"],
        unique=False,
        schema=schema,
    )


def downgrade() -> None:
    schema = op.get_context().version_table_schema
    op.drop_index("ix_timeline_events_trip_order", table_name="timeline_events", schema=schema)
    op.drop_table("timeline_events", schema=schema)
    op.drop_table("decisions", schema=schema)
    op.drop_table("recommendation_candidates", schema=schema)
    op.drop_index(
        "ix_recommendation_runs_active_meeting",
        table_name="recommendation_runs",
        schema=schema,
        postgresql_where=sa.text("status = 'running'"),
    )
    op.drop_table("recommendation_runs", schema=schema)
