"""message usage

Revision ID: 8861b53e25af
Revises: 3fd34b830f44
"""
from alembic import op
import sqlalchemy as sa


revision = '8861b53e25af'
down_revision = '3fd34b830f44'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('tenant_message_usage',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('tenant_id', sa.UUID(), nullable=False),
    sa.Column('channel', sa.String(length=10), nullable=False),
    sa.Column('period_key', sa.String(length=7), nullable=False),
    sa.Column('messages_limit', sa.Integer(), server_default='0', nullable=False),
    sa.Column('messages_reserved', sa.Integer(), server_default='0', nullable=False),
    sa.Column('messages_consumed', sa.Integer(), server_default='0', nullable=False),
    sa.Column('messages_failed', sa.Integer(), server_default='0', nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('clock_timestamp()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('clock_timestamp()'), nullable=False),
    sa.CheckConstraint("channel IN ('EMAIL','WHATSAPP')", name='ck_tenant_message_usage_channel'),
    sa.CheckConstraint('messages_reserved >= 0 AND messages_consumed >= 0 AND messages_failed >= 0', name='ck_tenant_message_usage_non_negative'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('tenant_id', 'channel', 'period_key', name='uq_tenant_message_usage')
    )


def downgrade() -> None:
    op.drop_table('tenant_message_usage')
