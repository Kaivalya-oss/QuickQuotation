"""customer reminders

Revision ID: s0011
Revises: s0010
"""
from alembic import op
import sqlalchemy as sa

revision = 's0011'
down_revision = 's0010'
branch_labels = None
depends_on = None

OLD = "'PENDING', 'PROCESSING', 'COMPLETED', 'RETRYABLE', 'UNKNOWN_OUTCOME', 'DEAD_LETTER'"


def upgrade() -> None:
    op.create_table('customer_reminder_settings',
    sa.Column('id', sa.SmallInteger(), server_default=sa.text('1'), nullable=False),
    sa.Column('quotations', sa.Boolean(), server_default=sa.text('FALSE'), nullable=False),
    sa.Column('quotation_days', sa.SmallInteger(), server_default=sa.text('2'), nullable=False),
    sa.Column('test_rides', sa.Boolean(), server_default=sa.text('FALSE'), nullable=False),
    sa.Column('updated_by_membership_id', sa.UUID(), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('clock_timestamp()'), nullable=False),
    sa.CheckConstraint('id = 1', name='ck_customer_reminders_single_row'),
    sa.CheckConstraint('quotation_days BETWEEN 1 AND 7', name='ck_customer_reminders_days'),
    sa.PrimaryKeyConstraint('id')
    )
    op.add_column('customers', sa.Column('reminders_token', sa.UUID(), server_default=sa.text('gen_random_uuid()'),
                                         nullable=False))
    op.add_column('customers', sa.Column('reminders_off_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('customers', sa.Column('reminders_off_by', sa.String(length=10), nullable=True))
    op.create_unique_constraint('uq_customers_reminders_token', 'customers', ['reminders_token'])

    op.add_column('outbound_messages', sa.Column('kind', sa.String(length=20), server_default='QUOTATION',
                                                 nullable=False))
    op.add_column('outbound_messages', sa.Column('test_ride_id', sa.UUID(), nullable=True))
    op.create_foreign_key('fk_outbound_test_ride', 'outbound_messages', 'test_rides', ['test_ride_id'], ['id'],
                          ondelete='CASCADE')
    for column in ('quotation_id', 'quotation_version', 'sent_by_membership_id'):
        op.alter_column('outbound_messages', column, nullable=True)
    op.create_check_constraint('ck_outbound_kind', 'outbound_messages', """
        (kind = 'QUOTATION' AND quotation_id IS NOT NULL AND quotation_version IS NOT NULL
         AND sent_by_membership_id IS NOT NULL)
        OR (kind = 'QUOTATION_EXPIRING' AND quotation_id IS NOT NULL)
        OR (kind = 'TEST_RIDE' AND test_ride_id IS NOT NULL)""")
    op.drop_constraint('ck_outbound_status', 'outbound_messages')
    op.create_check_constraint('ck_outbound_status', 'outbound_messages', f"status IN ({OLD}, 'CANCELLED')")
    op.create_index('uq_outbound_reminder', 'outbound_messages', ['idempotency_key'], unique=True,
                    postgresql_where=sa.text("kind <> 'QUOTATION'"))


def downgrade() -> None:
    op.execute("DELETE FROM outbound_messages WHERE kind <> 'QUOTATION'")
    op.drop_index('uq_outbound_reminder', 'outbound_messages')
    op.drop_constraint('ck_outbound_status', 'outbound_messages')
    op.create_check_constraint('ck_outbound_status', 'outbound_messages', f"status IN ({OLD})")
    op.drop_constraint('ck_outbound_kind', 'outbound_messages')
    for column in ('quotation_id', 'quotation_version', 'sent_by_membership_id'):
        op.alter_column('outbound_messages', column, nullable=False)
    op.drop_column('outbound_messages', 'test_ride_id')
    op.drop_column('outbound_messages', 'kind')
    for column in ('reminders_off_by', 'reminders_off_at', 'reminders_token'):
        op.drop_column('customers', column)
    op.drop_table('customer_reminder_settings')
