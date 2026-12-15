"""14-day free trial

Revision ID: 6b2d1fe80006
Revises: 5a1c0de70005
"""
from alembic import op
import sqlalchemy as sa


revision = '6b2d1fe80006'
down_revision = '5a1c0de70005'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('tenants', sa.Column('trial_ends_at', sa.DateTime(timezone=True), nullable=True))
    # Showrooms already open: the ones that never paid get their 14 days from today; for the rest it's in the past.
    op.execute("""
        UPDATE tenants t SET trial_ends_at = CASE
            WHEN EXISTS (SELECT 1 FROM subscriptions s WHERE s.tenant_id = t.id AND s.status <> 'PENDING')
            THEN t.activated_at ELSE now() END + interval '14 days'
        WHERE t.activated_at IS NOT NULL""")


def downgrade() -> None:
    op.drop_column('tenants', 'trial_ends_at')
