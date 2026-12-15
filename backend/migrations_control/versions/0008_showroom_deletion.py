"""closing a showroom and deleting its data

Revision ID: 8d4f3bab0008
Revises: 7c3e2a9f0007
"""
from alembic import op
import sqlalchemy as sa


revision = '8d4f3bab0008'
down_revision = '7c3e2a9f0007'
branch_labels = None
depends_on = None

STATES = ("'REQUESTED','SECRETS_STORED','ROLES_CREATED','DATABASE_CREATED','PRIVILEGES_SET',"
          "'MIGRATED','READY','FAILED'")


def _states(allowed: str) -> None:
    op.drop_constraint('ck_tenant_databases_state', 'tenant_databases', type_='check')
    op.create_check_constraint('ck_tenant_databases_state', 'tenant_databases', f"state IN ({allowed})")


def upgrade() -> None:
    for name in ('closed_at', 'delete_after', 'deleted_at'):
        op.add_column('tenants', sa.Column(name, sa.DateTime(timezone=True), nullable=True))
    op.add_column('tenants', sa.Column('closed_reason', sa.Text(), nullable=True))
    op.create_check_constraint('ck_tenants_deletion', 'tenants',
                               "delete_after IS NULL OR (status = 'CLOSED' AND closed_at IS NOT NULL)")
    _states(f"{STATES},'DELETING','DELETED'")


def downgrade() -> None:
    op.execute("UPDATE tenant_databases SET state = 'FAILED' WHERE state IN ('DELETING','DELETED')")
    _states(STATES)
    op.drop_constraint('ck_tenants_deletion', 'tenants', type_='check')
    for name in ('closed_reason', 'deleted_at', 'delete_after', 'closed_at'):
        op.drop_column('tenants', name)
