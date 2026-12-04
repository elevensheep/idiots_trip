"""참여형 게임 라운드, 제출과 타임라인 연결.

Revision ID: 0003_game_rounds
Revises: 0002_recommendation_decisions
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003_game_rounds"
down_revision: str | Sequence[str] | None = "0002_recommendation_decisions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    schema = op.get_context().version_table_schema
    op.create_table(
        "game_rounds",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("meeting_id", sa.Uuid(), nullable=False),
        sa.Column("trip_id", sa.Uuid(), nullable=False),
        sa.Column("recommendation_id", sa.Uuid(), nullable=False),
        sa.Column("context_version", sa.Integer(), nullable=False),
        sa.Column("snapshot", postgresql.JSONB(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("result", postgresql.JSONB(none_as_null=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_game_rounds")),
        sa.CheckConstraint(
            "status IN ('open', 'completed', 'invalidated')",
            name=op.f("ck_game_rounds_status"),
        ),
        sa.CheckConstraint(
            "(status = 'completed') = (result IS NOT NULL)",
            name=op.f("ck_game_rounds_completed_result"),
        ),
        sa.ForeignKeyConstraint(
            ["meeting_id"],
            [f"{schema}.meetings.id"],
            name=op.f("fk_game_rounds_meeting_id_meetings"),
        ),
        sa.ForeignKeyConstraint(
            ["trip_id"],
            [f"{schema}.trips.id"],
            name=op.f("fk_game_rounds_trip_id_trips"),
        ),
        sa.ForeignKeyConstraint(
            ["recommendation_id"],
            [f"{schema}.recommendation_runs.id"],
            name=op.f("fk_game_rounds_recommendation_id_recommendation_runs"),
        ),
        schema=schema,
    )
    op.create_index(
        "ix_game_rounds_open_meeting",
        "game_rounds",
        ["meeting_id"],
        unique=True,
        schema=schema,
        postgresql_where=sa.text("status = 'open'"),
    )
    op.create_table(
        "game_submissions",
        sa.Column("round_id", sa.Uuid(), nullable=False),
        sa.Column("participant_id", sa.Uuid(), nullable=False),
        sa.Column("scores", postgresql.JSONB(none_as_null=True), nullable=True),
        sa.PrimaryKeyConstraint("round_id", "participant_id", name=op.f("pk_game_submissions")),
        sa.ForeignKeyConstraint(
            ["round_id"],
            [f"{schema}.game_rounds.id"],
            name=op.f("fk_game_submissions_round_id_game_rounds"),
        ),
        sa.ForeignKeyConstraint(
            ["participant_id"],
            [f"{schema}.users.id"],
            name=op.f("fk_game_submissions_participant_id_users"),
        ),
        schema=schema,
    )

    op.add_column("decisions", sa.Column("game_round_id", sa.Uuid()), schema=schema)
    op.create_foreign_key(
        op.f("fk_decisions_game_round_id_game_rounds"),
        "decisions",
        "game_rounds",
        ["game_round_id"],
        ["id"],
        source_schema=schema,
        referent_schema=schema,
    )

    op.alter_column(
        "timeline_events", "decision_id", existing_type=sa.Uuid(), nullable=True, schema=schema
    )
    op.add_column("timeline_events", sa.Column("game_round_id", sa.Uuid()), schema=schema)
    op.create_foreign_key(
        op.f("fk_timeline_events_game_round_id_game_rounds"),
        "timeline_events",
        "game_rounds",
        ["game_round_id"],
        ["id"],
        source_schema=schema,
        referent_schema=schema,
    )
    op.create_unique_constraint(
        op.f("uq_timeline_events_game_round_id"),
        "timeline_events",
        ["game_round_id"],
        schema=schema,
    )
    op.create_check_constraint(
        op.f("ck_timeline_events_single_source"),
        "timeline_events",
        "(decision_id IS NULL) <> (game_round_id IS NULL)",
        schema=schema,
    )


def downgrade() -> None:
    schema = op.get_context().version_table_schema
    events = sa.table("timeline_events", sa.column("game_round_id", sa.Uuid()), schema=schema)
    op.execute(events.delete().where(events.c.game_round_id.is_not(None)))
    op.drop_constraint(
        op.f("ck_timeline_events_single_source"), "timeline_events", type_="check", schema=schema
    )
    op.drop_constraint(
        op.f("uq_timeline_events_game_round_id"), "timeline_events", type_="unique", schema=schema
    )
    op.drop_constraint(
        op.f("fk_timeline_events_game_round_id_game_rounds"),
        "timeline_events",
        type_="foreignkey",
        schema=schema,
    )
    op.drop_column("timeline_events", "game_round_id", schema=schema)
    op.alter_column(
        "timeline_events", "decision_id", existing_type=sa.Uuid(), nullable=False, schema=schema
    )
    op.drop_constraint(
        op.f("fk_decisions_game_round_id_game_rounds"),
        "decisions",
        type_="foreignkey",
        schema=schema,
    )
    op.drop_column("decisions", "game_round_id", schema=schema)
    op.drop_table("game_submissions", schema=schema)
    op.drop_index("ix_game_rounds_open_meeting", table_name="game_rounds", schema=schema)
    op.drop_table("game_rounds", schema=schema)
