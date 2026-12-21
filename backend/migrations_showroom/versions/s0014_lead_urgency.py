"""how soon a lead's customer needs the vehicle: hot, warm or cold

Revision ID: s0014
Revises: s0013
"""
from alembic import op
import sqlalchemy as sa

revision = 's0014'
down_revision = 's0013'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('leads', sa.Column('urgency', sa.String(length=4), nullable=True))
    op.create_check_constraint('ck_leads_urgency', 'leads', "urgency IN ('HOT', 'WARM', 'COLD')")


def downgrade() -> None:
    op.drop_constraint('ck_leads_urgency', 'leads', type_='check')
    op.drop_column('leads', 'urgency')
