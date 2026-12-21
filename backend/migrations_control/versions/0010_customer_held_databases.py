"""showroom databases kept by the customer, on their own server

Revision ID: 2e6a9c750010
Revises: 5b7d1e640009
"""
from alembic import op
import sqlalchemy as sa


revision = '2e6a9c750010'
down_revision = '5b7d1e640009'
branch_labels = None
depends_on = None

STATES = ("'REQUESTED','SECRETS_STORED','ROLES_CREATED','DATABASE_CREATED','PRIVILEGES_SET',"
          "'MIGRATED','READY','FAILED','DELETING','DELETED'")


def _states(allowed: str) -> None:
    op.drop_constraint('ck_tenant_databases_state', 'tenant_databases', type_='check')
    op.create_check_constraint('ck_tenant_databases_state', 'tenant_databases', f"state IN ({allowed})")


def upgrade() -> None:
    op.add_column('tenant_databases', sa.Column('held_by', sa.String(20), nullable=False, server_default='PLATFORM'))
    op.add_column('tenant_databases', sa.Column('host', sa.String(255), nullable=True))
    op.add_column('tenant_databases', sa.Column('port', sa.Integer(), nullable=True))
    _states(f"{STATES},'AWAITING_DETAILS'")
    op.create_check_constraint(
        'ck_tenant_databases_held_by', 'tenant_databases',
        "(held_by = 'PLATFORM' AND host IS NULL AND port IS NULL AND state <> 'AWAITING_DETAILS') OR "
        "(held_by = 'CUSTOMER' AND ((host IS NOT NULL AND port BETWEEN 1 AND 65535) "
        "OR state IN ('AWAITING_DETAILS','DELETING','DELETED')))")
    # Two customers may use the same database name, each on their own server.
    op.drop_constraint('tenant_databases_database_name_key', 'tenant_databases', type_='unique')
    op.create_index('uq_tenant_databases_place', 'tenant_databases',
                    [sa.text("COALESCE(host, '')"), sa.text('COALESCE(port, 0)'), 'database_name'], unique=True)


def downgrade() -> None:
    op.drop_index('uq_tenant_databases_place', 'tenant_databases')
    op.drop_constraint('ck_tenant_databases_held_by', 'tenant_databases', type_='check')
    # The older version can't reach these. Their data is safe with the customer.
    op.execute("UPDATE tenant_databases SET state = 'FAILED', database_name = 'held_' || replace(tenant_id::text, '-', '') "
               "WHERE held_by = 'CUSTOMER'")
    op.create_unique_constraint('tenant_databases_database_name_key', 'tenant_databases', ['database_name'])
    _states(STATES)
    for name in ('port', 'host', 'held_by'):
        op.drop_column('tenant_databases', name)
