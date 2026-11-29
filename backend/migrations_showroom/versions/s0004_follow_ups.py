"""follow ups

Revision ID: s0004
Revises: s0003
"""
from alembic import op
import sqlalchemy as sa


revision = 's0004'
down_revision = 's0003'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('follow_ups',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('lead_id', sa.UUID(), nullable=False),
    sa.Column('assigned_to_membership_id', sa.UUID(), nullable=False),
    sa.Column('created_by_membership_id', sa.UUID(), nullable=False),
    sa.Column('type', sa.String(length=12), nullable=False),
    sa.Column('scheduled_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('status', sa.String(length=12), server_default='SCHEDULED', nullable=False),
    sa.Column('notes', sa.Text(), nullable=True),
    sa.Column('outcome', sa.Text(), nullable=True),
    sa.Column('next_action', sa.Text(), nullable=True),
    sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('closed_reason', sa.Text(), nullable=True),
    sa.Column('rescheduled_from_id', sa.UUID(), nullable=True),
    sa.Column('rescheduled_to_id', sa.UUID(), nullable=True),
    sa.Column('version', sa.Integer(), server_default='1', nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('clock_timestamp()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('clock_timestamp()'), nullable=False),
    sa.CheckConstraint("status <> 'COMPLETED' OR (completed_at IS NOT NULL AND outcome IS NOT NULL)", name='ck_follow_ups_completed'),
    sa.CheckConstraint("status <> 'RESCHEDULED' OR rescheduled_to_id IS NOT NULL", name='ck_follow_ups_rescheduled'),
    sa.CheckConstraint("status IN ('SCHEDULED', 'COMPLETED', 'CANCELLED', 'MISSED', 'RESCHEDULED')", name='ck_follow_ups_status'),
    sa.CheckConstraint("type IN ('CALL', 'VISIT', 'WHATSAPP', 'EMAIL')", name='ck_follow_ups_type'),
    sa.ForeignKeyConstraint(['lead_id'], ['leads.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['rescheduled_from_id'], ['follow_ups.id'], ),
    sa.ForeignKeyConstraint(['rescheduled_to_id'], ['follow_ups.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('rescheduled_from_id'),
    sa.UniqueConstraint('rescheduled_to_id')
    )
    op.create_index('idx_follow_ups_due', 'follow_ups', ['assigned_to_membership_id', 'scheduled_at'], unique=False, postgresql_where=sa.text("status = 'SCHEDULED'"))
    op.create_index('idx_follow_ups_lead', 'follow_ups', ['lead_id', 'scheduled_at'], unique=False)


def downgrade() -> None:
    op.drop_index('idx_follow_ups_lead', table_name='follow_ups')
    op.drop_index('idx_follow_ups_due', table_name='follow_ups', postgresql_where=sa.text("status = 'SCHEDULED'"))
    op.drop_table('follow_ups')
