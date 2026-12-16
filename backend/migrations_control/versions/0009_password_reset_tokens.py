"""Add password_reset_tokens and login_throttle.window_started_at.

Revision ID: 9e5a4cbc0009
Revises: 8d4f3bab0008
Create Date: 2026-12-16
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "9e5a4cbc0009"
down_revision = "8d4f3bab0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("login_throttle", sa.Column("window_started_at", sa.DateTime(timezone=True), nullable=True))
    op.create_table(
        "password_reset_tokens",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("requested_ip", sa.String(length=64), nullable=True),
        sa.Column("used_ip", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.clock_timestamp(), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["user_accounts.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("token_hash"),
        sa.CheckConstraint("NOT (used_at IS NOT NULL AND revoked_at IS NOT NULL)",
                           name="ck_password_reset_not_both_used_revoked"),
        sa.CheckConstraint("expires_at > created_at", name="ck_password_reset_expiry"),
    )
    op.create_index(
        "ix_password_reset_tokens_active_user",
        "password_reset_tokens",
        ["user_id"],
        postgresql_where=sa.text("used_at IS NULL AND revoked_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_password_reset_tokens_active_user", table_name="password_reset_tokens")
    op.drop_table("password_reset_tokens")
    op.drop_column("login_throttle", "window_started_at")
