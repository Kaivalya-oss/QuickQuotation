"""subscription billing

Revision ID: 215265927921
Revises: 8861b53e25af
"""
from alembic import op
import sqlalchemy as sa


revision = '215265927921'
down_revision = '8861b53e25af'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('subscription_notices',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('tenant_id', sa.UUID(), nullable=False),
    sa.Column('kind', sa.String(length=30), nullable=False),
    sa.Column('period_end', sa.DateTime(timezone=True), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('clock_timestamp()'), nullable=False),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('tenant_id', 'kind', 'period_end', name='uq_subscription_notices')
    )
    op.create_table('subscription_payments',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('tenant_id', sa.UUID(), nullable=False),
    sa.Column('plan_code', sa.String(length=40), nullable=False),
    sa.Column('amount', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('currency', sa.String(length=3), server_default='INR', nullable=False),
    sa.Column('months', sa.Integer(), nullable=False),
    sa.Column('method', sa.String(length=20), nullable=False),
    sa.Column('reference', sa.String(length=100), nullable=False),
    sa.Column('paid_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('period_start', sa.DateTime(timezone=True), nullable=False),
    sa.Column('period_end', sa.DateTime(timezone=True), nullable=False),
    sa.Column('price_override_reason', sa.Text(), nullable=True),
    sa.Column('recorded_by', sa.UUID(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('clock_timestamp()'), nullable=False),
    sa.CheckConstraint("method IN ('UPI','BANK_TRANSFER','CASH','CHEQUE','CARD','OTHER')", name='ck_subscription_payments_method'),
    sa.CheckConstraint('amount >= 0', name='ck_subscription_payments_amount'),
    sa.CheckConstraint('months BETWEEN 1 AND 12', name='ck_subscription_payments_months'),
    sa.CheckConstraint('period_end > period_start', name='ck_subscription_payments_period'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('tenant_id', 'reference', name='uq_subscription_payments_reference')
    )
    op.create_index(op.f('ix_subscription_payments_tenant_id'), 'subscription_payments', ['tenant_id'], unique=False)
    op.add_column('subscriptions', sa.Column('cancel_at_period_end', sa.Boolean(), server_default=sa.text('FALSE'), nullable=False))


def downgrade() -> None:
    op.drop_column('subscriptions', 'cancel_at_period_end')
    op.drop_index(op.f('ix_subscription_payments_tenant_id'), table_name='subscription_payments')
    op.drop_table('subscription_payments')
    op.drop_table('subscription_notices')
