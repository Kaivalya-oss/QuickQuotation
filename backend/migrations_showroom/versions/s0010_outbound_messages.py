"""outbound messages

Revision ID: s0010
Revises: s0009
"""
from alembic import context, op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = 's0010'
down_revision = 's0009'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('outbound_messages',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('channel', sa.String(length=10), nullable=False),
    sa.Column('quotation_id', sa.UUID(), nullable=False),
    sa.Column('document_id', sa.UUID(), nullable=True),
    sa.Column('quotation_version', sa.Integer(), nullable=False),
    sa.Column('customer_id', sa.UUID(), nullable=False),
    sa.Column('sent_by_membership_id', sa.UUID(), nullable=False),
    sa.Column('recipient', sa.String(length=255), nullable=False),
    sa.Column('recipient_name', sa.String(length=150), nullable=False),
    sa.Column('idempotency_key', sa.String(length=64), nullable=False),
    sa.Column('template', sa.String(length=100), nullable=False),
    sa.Column('parameters', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('period_key', sa.String(length=7), nullable=False),
    sa.Column('status', sa.String(length=20), server_default='PENDING', nullable=False),
    sa.Column('attempts', sa.Integer(), server_default='0', nullable=False),
    sa.Column('max_attempts', sa.Integer(), server_default='5', nullable=False),
    sa.Column('lease_token', sa.UUID(), nullable=True),
    sa.Column('leased_until', sa.DateTime(timezone=True), nullable=True),
    sa.Column('next_retry_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('unknown_since', sa.DateTime(timezone=True), nullable=True),
    sa.Column('provider_message_id', sa.String(length=200), nullable=True),
    sa.Column('dispatched_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('error_code', sa.String(length=60), nullable=True),
    sa.Column('error_message', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('clock_timestamp()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('clock_timestamp()'), nullable=False),
    sa.CheckConstraint("channel IN ('EMAIL', 'WHATSAPP')", name='ck_outbound_channel'),
    sa.CheckConstraint("status <> 'COMPLETED' OR dispatched_at IS NOT NULL", name='ck_outbound_completed'),
    sa.CheckConstraint("status IN ('PENDING', 'PROCESSING', 'COMPLETED', 'RETRYABLE', 'UNKNOWN_OUTCOME', 'DEAD_LETTER')", name='ck_outbound_status'),
    sa.ForeignKeyConstraint(['customer_id'], ['customers.id'], ),
    sa.ForeignKeyConstraint(['document_id'], ['quotation_documents.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['quotation_id'], ['quotations.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('provider_message_id'),
    sa.UniqueConstraint('quotation_id', 'channel', 'idempotency_key', name='uq_outbound_idempotency')
    )
    op.create_index('idx_outbound_queue', 'outbound_messages', ['status', 'next_retry_at'], unique=False, postgresql_where=sa.text("status IN ('PENDING','RETRYABLE')"))
    op.create_index('idx_outbound_quotation', 'outbound_messages', ['quotation_id', 'created_at'], unique=False)
    op.create_index('idx_outbound_usage', 'outbound_messages', ['channel', 'period_key', 'status'], unique=False)
    op.create_table('message_status_history',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('message_id', sa.UUID(), nullable=False),
    sa.Column('status', sa.String(length=30), nullable=False),
    sa.Column('detail', sa.Text(), nullable=True),
    sa.Column('provider_timestamp', sa.DateTime(timezone=True), nullable=True),
    sa.Column('raw_payload', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('clock_timestamp()'), nullable=False),
    sa.ForeignKeyConstraint(['message_id'], ['outbound_messages.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_message_status_history_message_id'), 'message_status_history', ['message_id'], unique=False)

    role = context.config.attributes["runtime_role"]
    assert role.replace("_", "").isalnum()
    for table in ['message_status_history']:
        op.execute(f'REVOKE UPDATE, DELETE, TRUNCATE ON {table} FROM "{role}"')


def downgrade() -> None:
    op.drop_index(op.f('ix_message_status_history_message_id'), table_name='message_status_history')
    op.drop_table('message_status_history')
    op.drop_index('idx_outbound_usage', table_name='outbound_messages')
    op.drop_index('idx_outbound_quotation', table_name='outbound_messages')
    op.drop_index('idx_outbound_queue', table_name='outbound_messages', postgresql_where=sa.text("status IN ('PENDING','RETRYABLE')"))
    op.drop_table('outbound_messages')
