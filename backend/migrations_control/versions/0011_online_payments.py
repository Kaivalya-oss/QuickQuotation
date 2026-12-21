"""online payments, message credits and scheduled plan switches

Revision ID: 9c4a7f210011
Revises: 2e6a9c750010
"""
from alembic import op
import sqlalchemy as sa


revision = '9c4a7f210011'
down_revision = '2e6a9c750010'
branch_labels = None
depends_on = None

NOW = sa.text('clock_timestamp()')


def _tenant(**kw):
    return sa.Column('tenant_id', sa.UUID(), sa.ForeignKey('tenants.id', ondelete='CASCADE'), nullable=False, **kw)


def upgrade() -> None:
    op.create_table(
        'billing_settings',
        sa.Column('id', sa.SmallInteger(), server_default='1', primary_key=True),
        sa.Column('credit_price', sa.Numeric(12, 2), nullable=True),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.CheckConstraint('id = 1', name='ck_billing_settings_single_row'),
        sa.CheckConstraint('credit_price > 0', name='ck_billing_settings_credit_price'))
    op.create_table(
        'online_orders',
        sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), primary_key=True),
        _tenant(index=True),
        sa.Column('kind', sa.String(10), nullable=False),
        sa.Column('plan_code', sa.String(40), nullable=True),
        sa.Column('from_plan', sa.String(40), nullable=True),
        sa.Column('from_period_end', sa.DateTime(timezone=True), nullable=True),
        sa.Column('months', sa.Integer(), nullable=True),
        sa.Column('credits', sa.Integer(), nullable=True),
        sa.Column('amount', sa.Numeric(12, 2), nullable=False),
        sa.Column('currency', sa.String(3), server_default='INR', nullable=False),
        sa.Column('status', sa.String(10), server_default='CREATED', nullable=False),
        sa.Column('provider', sa.String(10), nullable=False),
        sa.Column('provider_order_id', sa.String(60), nullable=False, unique=True),
        sa.Column('provider_payment_id', sa.String(60), nullable=True, unique=True),
        sa.Column('requested_by', sa.UUID(), nullable=False),
        sa.Column('next_check_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('paid_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('problem', sa.Text(), nullable=True),
        sa.Column('resolution', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.CheckConstraint('amount >= 1', name='ck_online_orders_amount'),
        sa.CheckConstraint("status IN ('CREATED','DONE','EXPIRED','ATTENTION','RESOLVED')", name='ck_online_orders_status'),
        sa.CheckConstraint("(kind = 'CREDITS' AND credits > 0) OR (kind = 'PLAN' AND plan_code IS NOT NULL AND "
                           "months BETWEEN 1 AND 12) OR (kind = 'UPGRADE' AND plan_code IS NOT NULL AND from_plan IS "
                           "NOT NULL AND from_period_end IS NOT NULL)", name='ck_online_orders_kind'))
    op.create_index('idx_online_orders_check', 'online_orders', ['next_check_at'],
                    postgresql_where=sa.text("status = 'CREATED'"))
    op.create_table(
        'credit_entries',
        sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), primary_key=True),
        _tenant(index=True),
        sa.Column('credits', sa.Integer(), nullable=False),
        sa.Column('order_id', sa.UUID(), sa.ForeignKey('online_orders.id'), nullable=True, unique=True),
        sa.Column('added_by', sa.UUID(), nullable=True),
        sa.Column('reason', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.CheckConstraint('credits > 0', name='ck_credit_entries_positive'),
        sa.CheckConstraint('order_id IS NOT NULL OR (added_by IS NOT NULL AND reason IS NOT NULL)',
                           name='ck_credit_entries_origin'))
    op.create_table(
        'tenant_credit_usage',
        sa.Column('tenant_id', sa.UUID(), sa.ForeignKey('tenants.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('credits_used', sa.Integer(), server_default='0', nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.CheckConstraint('credits_used >= 0', name='ck_tenant_credit_usage'))
    op.create_table(
        'plan_switches',
        sa.Column('tenant_id', sa.UUID(), sa.ForeignKey('tenants.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('plan_code', sa.String(40), sa.ForeignKey('plans.code', onupdate='CASCADE'), nullable=False),
        sa.Column('effective_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('requested_by', sa.UUID(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=NOW, nullable=False))
    op.add_column('tenant_message_usage', sa.Column('messages_on_credit', sa.Integer(), server_default='0', nullable=False))
    # Payments made online have no admin behind them; an upgrade pays for the rest of a period, not whole months.
    op.alter_column('subscription_payments', 'recorded_by', nullable=True)
    op.drop_constraint('ck_subscription_payments_method', 'subscription_payments', type_='check')
    op.create_check_constraint('ck_subscription_payments_method', 'subscription_payments',
                               "method IN ('UPI','BANK_TRANSFER','CASH','CHEQUE','CARD','OTHER','ONLINE')")
    op.drop_constraint('ck_subscription_payments_months', 'subscription_payments', type_='check')
    op.create_check_constraint('ck_subscription_payments_months', 'subscription_payments', "months BETWEEN 0 AND 12")


def downgrade() -> None:
    op.execute("DELETE FROM subscription_payments WHERE method = 'ONLINE'")
    op.drop_constraint('ck_subscription_payments_months', 'subscription_payments', type_='check')
    op.create_check_constraint('ck_subscription_payments_months', 'subscription_payments', "months BETWEEN 1 AND 12")
    op.drop_constraint('ck_subscription_payments_method', 'subscription_payments', type_='check')
    op.create_check_constraint('ck_subscription_payments_method', 'subscription_payments',
                               "method IN ('UPI','BANK_TRANSFER','CASH','CHEQUE','CARD','OTHER')")
    op.alter_column('subscription_payments', 'recorded_by', nullable=False)
    op.drop_column('tenant_message_usage', 'messages_on_credit')
    for table in ('plan_switches', 'tenant_credit_usage', 'credit_entries', 'online_orders', 'billing_settings'):
        op.drop_table(table)
