"""Showroom foundation: staff profiles and the append-only activity log.

Revision ID: s0001
Revises:
"""
from alembic import context, op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "s0001"
down_revision = None
branch_labels = None
depends_on = None


def runtime_role() -> str:
    role = context.config.attributes["runtime_role"]
    assert role.replace("_", "").isalnum()
    return role


def upgrade() -> None:
    op.create_table(
        "staff_profiles",
        sa.Column("membership_id", sa.UUID(), primary_key=True),
        sa.Column("user_id", sa.UUID(), nullable=True),
        sa.Column("display_name", sa.Text(), nullable=False),
        sa.Column("email", sa.Text(), nullable=False),
        sa.Column("role", sa.String(30), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("TRUE"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("clock_timestamp()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("clock_timestamp()"), nullable=False),
    )
    op.create_table(
        "activity_log",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), primary_key=True),
        sa.Column("actor_membership_id", sa.UUID(), nullable=True),
        sa.Column("action", sa.String(60), nullable=False),
        sa.Column("entity_type", sa.String(40), nullable=True),
        sa.Column("entity_id", sa.String(64), nullable=True),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("details", postgresql.JSONB(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("clock_timestamp()"), nullable=False),
    )
    op.create_index("ix_activity_log_created", "activity_log", ["created_at"])
    op.execute(f'REVOKE UPDATE, DELETE, TRUNCATE ON activity_log FROM "{runtime_role()}"')


def downgrade() -> None:
    op.drop_table("activity_log")
    op.drop_table("staff_profiles")
