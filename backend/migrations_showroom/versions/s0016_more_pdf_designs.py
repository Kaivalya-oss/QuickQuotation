"""two more quotation designs: price first, and phone-friendly

Revision ID: s0016
Revises: s0015
"""
from alembic import op

revision = 's0016'
down_revision = 's0015'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint('ck_showroom_branding_preset', 'showroom_branding', type_='check')
    op.create_check_constraint('ck_showroom_branding_preset', 'showroom_branding',
                               "preset IN ('STANDARD', 'MINIMAL', 'BOLD', 'PRICE_FIRST', 'PHONE')")


def downgrade() -> None:
    op.execute("UPDATE showroom_branding SET preset = 'STANDARD' WHERE preset IN ('PRICE_FIRST', 'PHONE')")
    op.drop_constraint('ck_showroom_branding_preset', 'showroom_branding', type_='check')
    op.create_check_constraint('ck_showroom_branding_preset', 'showroom_branding',
                               "preset IN ('STANDARD', 'MINIMAL', 'BOLD')")
