"""which messages were paid for with a credit, not the monthly allowance

Revision ID: s0015
Revises: s0014
"""
from alembic import op
import sqlalchemy as sa

revision = 's0015'
down_revision = 's0014'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('outbound_messages', sa.Column('uses_credit', sa.Boolean(), server_default=sa.text('FALSE'),
                                                 nullable=False))
    op.create_index('idx_outbound_credit', 'outbound_messages', ['status'], postgresql_where=sa.text('uses_credit'))


def downgrade() -> None:
    op.drop_index('idx_outbound_credit', table_name='outbound_messages')
    op.drop_column('outbound_messages', 'uses_credit')
