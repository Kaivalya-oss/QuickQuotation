"""when a stock unit arrived and when it was sold

Revision ID: s0013
Revises: s0012

Units already in stock have no arrival date: it isn't known, so it is left empty rather than guessed.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = 's0013'
down_revision = 's0012'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('inventory_units', sa.Column('arrived_on', sa.Date(), nullable=True))
    op.add_column('inventory_units', sa.Column('sold_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('inventory_units', sa.Column('sold_by_membership_id', postgresql.UUID(as_uuid=True), nullable=True))


def downgrade() -> None:
    op.drop_column('inventory_units', 'sold_by_membership_id')
    op.drop_column('inventory_units', 'sold_at')
    op.drop_column('inventory_units', 'arrived_on')
