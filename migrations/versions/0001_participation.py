"""게스트 세션과 모임 참여 기반

Revision ID: 0001_participation
Revises:
Create Date: 2026-12-04 16:37:08.421144
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0001_participation"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    schema = op.get_context().version_table_schema
    # 생성된 DDL·대상 업무 스키마를 검토한 뒤 별도 배포 단계에서 적용한다.
    op.create_table(
        "users",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("display_name", sa.String(length=50), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_users")),
        schema=schema,
    )
    op.create_table(
        "meetings",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("creation_key", sa.Uuid(), nullable=False),
        sa.Column("creation_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("purpose", sa.String(length=24), nullable=False),
        sa.Column("custom_purpose", sa.String(length=100), nullable=True),
        sa.Column("constraints", sa.String(length=500), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("base_latitude", sa.Float(), nullable=False),
        sa.Column("base_longitude", sa.Float(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["owner_id"], [f"{schema}.users.id"], name=op.f("fk_meetings_owner_id_users")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_meetings")),
        sa.UniqueConstraint("owner_id", "creation_key", name=op.f("uq_meetings_owner_id")),
        schema=schema,
    )
    op.create_table(
        "user_sessions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"], [f"{schema}.users.id"], name=op.f("fk_user_sessions_user_id_users")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_user_sessions")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_user_sessions_token_hash")),
        schema=schema,
    )
    op.create_index(
        op.f("ix_user_sessions_user_id"), "user_sessions", ["user_id"], unique=False, schema=schema
    )
    op.create_table(
        "meeting_invitations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("meeting_id", sa.Uuid(), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["meeting_id"],
            [f"{schema}.meetings.id"],
            name=op.f("fk_meeting_invitations_meeting_id_meetings"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_meeting_invitations")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_meeting_invitations_token_hash")),
        schema=schema,
    )
    op.create_index(
        op.f("ix_meeting_invitations_meeting_id"),
        "meeting_invitations",
        ["meeting_id"],
        unique=False,
        schema=schema,
    )
    op.create_table(
        "meeting_memberships",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("meeting_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("latitude", sa.Float(), nullable=False),
        sa.Column("longitude", sa.Float(), nullable=False),
        sa.Column("accuracy_meters", sa.Float(), nullable=False),
        sa.Column("measured_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("joined_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("left_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["meeting_id"],
            [f"{schema}.meetings.id"],
            name=op.f("fk_meeting_memberships_meeting_id_meetings"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], [f"{schema}.users.id"], name=op.f("fk_meeting_memberships_user_id_users")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_meeting_memberships")),
        sa.UniqueConstraint(
            "meeting_id", "user_id", name=op.f("uq_meeting_memberships_meeting_id")
        ),
        schema=schema,
    )
    op.create_table(
        "trips",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("meeting_id", sa.Uuid(), nullable=False),
        sa.Column("timezone", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["meeting_id"], [f"{schema}.meetings.id"], name=op.f("fk_trips_meeting_id_meetings")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_trips")),
        sa.UniqueConstraint("meeting_id", name=op.f("uq_trips_meeting_id")),
        schema=schema,
    )


def downgrade() -> None:
    schema = op.get_context().version_table_schema
    op.drop_table("trips", schema=schema)
    op.drop_table("meeting_memberships", schema=schema)
    op.drop_index(
        op.f("ix_meeting_invitations_meeting_id"), table_name="meeting_invitations", schema=schema
    )
    op.drop_table("meeting_invitations", schema=schema)
    op.drop_index(op.f("ix_user_sessions_user_id"), table_name="user_sessions", schema=schema)
    op.drop_table("user_sessions", schema=schema)
    op.drop_table("meetings", schema=schema)
    op.drop_table("users", schema=schema)
