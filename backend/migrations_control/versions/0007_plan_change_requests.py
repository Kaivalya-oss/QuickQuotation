"""plan change requests

Revision ID: 7c3e2a9f0007
Revises: 6b2d1fe80006
"""
from alembic import op
import sqlalchemy as sa


revision = '7c3e2a9f0007'
down_revision = '6b2d1fe80006'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('plan_change_requests',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('tenant_id', sa.UUID(), nullable=False),
    sa.Column('from_plan', sa.String(length=40), nullable=True),
    sa.Column('to_plan', sa.String(length=40), nullable=False),
    sa.Column('note', sa.Text(), nullable=True),
    sa.Column('status', sa.String(length=12), server_default='PENDING', nullable=False),
    sa.Column('requested_by', sa.UUID(), nullable=False),
    sa.Column('decided_by', sa.UUID(), nullable=True),
    sa.Column('decided_reason', sa.Text(), nullable=True),
    sa.Column('decided_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('clock_timestamp()'), nullable=False),
    sa.CheckConstraint("status IN ('PENDING','APPROVED','REJECTED','WITHDRAWN')", name='ck_plan_request_status'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['to_plan'], ['plans.code'], onupdate='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_plan_change_requests_tenant_id'), 'plan_change_requests', ['tenant_id'], unique=False)
    op.create_index('uq_plan_request_pending', 'plan_change_requests', ['tenant_id'], unique=True,
                    postgresql_where=sa.text("status = 'PENDING'"))


def downgrade() -> None:
    op.drop_table('plan_change_requests')
