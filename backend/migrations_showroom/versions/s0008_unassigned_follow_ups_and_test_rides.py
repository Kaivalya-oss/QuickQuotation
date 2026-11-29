"""unassigned follow-ups and test rides

Revision ID: s0008
Revises: s0007
"""
from alembic import op
import sqlalchemy as sa


revision = 's0008'
down_revision = 's0007'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column('follow_ups', 'assigned_to_membership_id',
               existing_type=sa.UUID(),
               nullable=True)
    op.alter_column('test_rides', 'assigned_to_membership_id',
               existing_type=sa.UUID(),
               nullable=True)


def downgrade() -> None:
    op.alter_column('test_rides', 'assigned_to_membership_id',
               existing_type=sa.UUID(),
               nullable=False)
    op.alter_column('follow_ups', 'assigned_to_membership_id',
               existing_type=sa.UUID(),
               nullable=False)
