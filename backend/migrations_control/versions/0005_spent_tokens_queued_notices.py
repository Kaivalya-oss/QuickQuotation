"""spent refresh tokens; queued billing notices

Revision ID: 5a1c0de70005
Revises: 215265927921
"""
from alembic import op
import sqlalchemy as sa


revision = '5a1c0de70005'
down_revision = '215265927921'
branch_labels = None
depends_on = None


def upgrade() -> None:
    for table, sessions in (('user_spent_tokens', 'user_sessions'), ('admin_spent_tokens', 'admin_sessions')):
        op.create_table(table,
        sa.Column('token_hash', sa.String(length=64), nullable=False),
        sa.Column('session_id', sa.UUID(), nullable=False),
        sa.ForeignKeyConstraint(['session_id'], [f'{sessions}.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('token_hash')
        )
        op.create_index(op.f(f'ix_{table}_session_id'), table, ['session_id'], unique=False)
        # Sessions already open keep their reload grace and reuse detection.
        op.execute(f'INSERT INTO {table} (token_hash, session_id) SELECT DISTINCT ON (previous_refresh_hash) '
                   f'previous_refresh_hash, id FROM {sessions} WHERE previous_refresh_hash IS NOT NULL')
    op.add_column('subscription_notices', sa.Column('sent_at', sa.DateTime(timezone=True), nullable=True))
    op.execute('UPDATE subscription_notices SET sent_at = created_at')  # all of these were sent when recorded


def downgrade() -> None:
    op.drop_column('subscription_notices', 'sent_at')
    for table in ('admin_spent_tokens', 'user_spent_tokens'):
        op.drop_table(table)
