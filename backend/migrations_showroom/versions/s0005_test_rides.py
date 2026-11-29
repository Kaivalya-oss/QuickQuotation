"""test rides

Revision ID: s0005
Revises: s0004
"""
from alembic import op
import sqlalchemy as sa


revision = 's0005'
down_revision = 's0004'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('test_rides',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('customer_id', sa.UUID(), nullable=False),
    sa.Column('lead_id', sa.UUID(), nullable=True),
    sa.Column('variant_id', sa.UUID(), nullable=False),
    sa.Column('assigned_to_membership_id', sa.UUID(), nullable=False),
    sa.Column('created_by_membership_id', sa.UUID(), nullable=False),
    sa.Column('scheduled_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('status', sa.String(length=12), server_default='REQUESTED', nullable=False),
    sa.Column('notes', sa.Text(), nullable=True),
    sa.Column('outcome', sa.Text(), nullable=True),
    sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('cancelled_reason', sa.Text(), nullable=True),
    sa.Column('version', sa.Integer(), server_default='1', nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('clock_timestamp()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('clock_timestamp()'), nullable=False),
    sa.CheckConstraint("status <> 'COMPLETED' OR (completed_at IS NOT NULL AND outcome IS NOT NULL)", name='ck_test_rides_completed'),
    sa.CheckConstraint("status IN ('REQUESTED', 'CONFIRMED', 'COMPLETED', 'CANCELLED')", name='ck_test_rides_status'),
    sa.ForeignKeyConstraint(['customer_id'], ['customers.id'], ),
    sa.ForeignKeyConstraint(['lead_id'], ['leads.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['variant_id'], ['variants.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('idx_test_rides_customer', 'test_rides', ['customer_id'], unique=False)
    op.create_index('idx_test_rides_due', 'test_rides', ['assigned_to_membership_id', 'scheduled_at'], unique=False, postgresql_where=sa.text("status IN ('REQUESTED','CONFIRMED')"))
    op.create_index('idx_test_rides_lead', 'test_rides', ['lead_id'], unique=False)
    op.create_index('idx_test_rides_variant_time', 'test_rides', ['variant_id', 'scheduled_at'], unique=False)


def downgrade() -> None:
    op.drop_index('idx_test_rides_variant_time', table_name='test_rides')
    op.drop_index('idx_test_rides_lead', table_name='test_rides')
    op.drop_index('idx_test_rides_due', table_name='test_rides', postgresql_where=sa.text("status IN ('REQUESTED','CONFIRMED')"))
    op.drop_index('idx_test_rides_customer', table_name='test_rides')
    op.drop_table('test_rides')
