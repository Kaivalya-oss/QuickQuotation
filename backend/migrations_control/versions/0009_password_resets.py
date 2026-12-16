"""password reset links

Revision ID: 5b7d1e640009
Revises: 8d4f3bab0008
"""
from alembic import op
import sqlalchemy as sa


revision = '5b7d1e640009'
down_revision = '8d4f3bab0008'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'password_resets',
        sa.Column('token_hash', sa.String(64), primary_key=True),
        sa.Column('user_id', sa.UUID(), sa.ForeignKey('user_accounts.id', ondelete='CASCADE'), nullable=False),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index('ix_password_resets_user_id', 'password_resets', ['user_id'])


def downgrade() -> None:
    op.drop_table('password_resets')
