"""notifications

Revision ID: s0006
Revises: s0005
"""
from alembic import op
import sqlalchemy as sa


revision = 's0006'
down_revision = 's0005'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('notifications',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('recipient_membership_id', sa.UUID(), nullable=False),
    sa.Column('type', sa.String(length=40), nullable=False),
    sa.Column('title', sa.String(length=200), nullable=False),
    sa.Column('body', sa.Text(), nullable=True),
    sa.Column('link', sa.String(length=200), nullable=True),
    sa.Column('subject_type', sa.String(length=12), nullable=True),
    sa.Column('subject_id', sa.UUID(), nullable=True),
    sa.Column('dedupe_key', sa.String(length=200), nullable=False),
    sa.Column('read_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('clock_timestamp()'), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('recipient_membership_id', 'dedupe_key', name='uq_notifications_dedupe')
    )
    op.create_index('idx_notifications_inbox', 'notifications', ['recipient_membership_id', 'created_at'], unique=False)
    op.create_index('idx_notifications_unread', 'notifications', ['recipient_membership_id'], unique=False, postgresql_where=sa.text('read_at IS NULL'))


def downgrade() -> None:
    op.drop_index('idx_notifications_unread', table_name='notifications', postgresql_where=sa.text('read_at IS NULL'))
    op.drop_index('idx_notifications_inbox', table_name='notifications')
    op.drop_table('notifications')
