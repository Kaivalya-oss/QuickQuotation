"""the Dealer quotation design: banner, social links, and the showroom's own bank and UPI details

Revision ID: s0017
Revises: s0016
"""
from alembic import op
import sqlalchemy as sa

revision = 's0017'
down_revision = 's0016'
branch_labels = None
depends_on = None

TEXTS = (('social_instagram', 30), ('social_facebook', 60), ('bank_name', 80), ('bank_account_name', 120),
         ('bank_account_number', 18), ('bank_ifsc', 11), ('upi_id', 100))


def _checks(presets: str, kinds: str) -> None:
    op.drop_constraint('ck_showroom_branding_preset', 'showroom_branding', type_='check')
    op.create_check_constraint('ck_showroom_branding_preset', 'showroom_branding', f"preset IN ({presets})")
    op.drop_constraint('ck_uploaded_files_kind', 'uploaded_files', type_='check')
    op.create_check_constraint('ck_uploaded_files_kind', 'uploaded_files', f"kind IN ({kinds})")


def upgrade() -> None:
    _checks("'STANDARD', 'MINIMAL', 'BOLD', 'PRICE_FIRST', 'PHONE', 'DEALER'", "'LOGO', 'BANNER'")
    op.add_column('showroom_branding', sa.Column('banner_file_id', sa.UUID(), nullable=True))
    op.create_foreign_key('fk_showroom_branding_banner', 'showroom_branding', 'uploaded_files', ['banner_file_id'],
                          ['id'], ondelete='SET NULL')
    for name, length in TEXTS:
        op.add_column('showroom_branding', sa.Column(name, sa.String(length=length), nullable=True))
    op.add_column('showroom_branding', sa.Column('booking_amount', sa.Numeric(precision=12, scale=2), nullable=True))
    op.create_check_constraint('ck_showroom_branding_booking', 'showroom_branding', 'booking_amount > 0')


def downgrade() -> None:
    op.drop_constraint('ck_showroom_branding_booking', 'showroom_branding', type_='check')
    op.drop_column('showroom_branding', 'booking_amount')
    for name, _ in reversed(TEXTS):
        op.drop_column('showroom_branding', name)
    op.drop_constraint('fk_showroom_branding_banner', 'showroom_branding', type_='foreignkey')
    op.drop_column('showroom_branding', 'banner_file_id')
    op.execute("DELETE FROM uploaded_files WHERE kind = 'BANNER'")
    op.execute("UPDATE showroom_branding SET preset = 'STANDARD' WHERE preset = 'DEALER'")
    _checks("'STANDARD', 'MINIMAL', 'BOLD', 'PRICE_FIRST', 'PHONE'", "'LOGO'")
