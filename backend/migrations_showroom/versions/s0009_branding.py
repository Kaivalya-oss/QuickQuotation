"""branding

Revision ID: s0009
Revises: s0008
"""
from alembic import op
import sqlalchemy as sa


revision = 's0009'
down_revision = 's0008'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('uploaded_files',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('kind', sa.String(length=12), nullable=False),
    sa.Column('content_type', sa.String(length=60), nullable=False),
    sa.Column('size_bytes', sa.Integer(), nullable=False),
    sa.Column('sha256', sa.String(length=64), nullable=False),
    sa.Column('width', sa.Integer(), nullable=False),
    sa.Column('height', sa.Integer(), nullable=False),
    sa.Column('object_key', sa.String(length=255), nullable=False),
    sa.Column('uploaded_by_membership_id', sa.UUID(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('clock_timestamp()'), nullable=False),
    sa.CheckConstraint("kind IN ('LOGO')", name='ck_uploaded_files_kind'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('object_key')
    )
    op.create_table('showroom_branding',
    sa.Column('id', sa.SmallInteger(), server_default=sa.text('1'), nullable=False),
    sa.Column('preset', sa.String(length=12), server_default='STANDARD', nullable=False),
    sa.Column('display_name', sa.String(length=120), nullable=True),
    sa.Column('accent_color', sa.String(length=7), server_default='#1f4e79', nullable=False),
    sa.Column('logo_file_id', sa.UUID(), nullable=True),
    sa.Column('show_logo', sa.Boolean(), server_default=sa.text('TRUE'), nullable=False),
    sa.Column('contact_phone', sa.String(length=30), nullable=True),
    sa.Column('contact_email', sa.String(length=255), nullable=True),
    sa.Column('terms', sa.Text(), nullable=True),
    sa.Column('footer_text', sa.Text(), nullable=True),
    sa.Column('show_signature', sa.Boolean(), server_default=sa.text('FALSE'), nullable=False),
    sa.Column('signature_label', sa.String(length=80), nullable=True),
    sa.Column('version', sa.Integer(), server_default='1', nullable=False),
    sa.Column('updated_by_membership_id', sa.UUID(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('clock_timestamp()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('clock_timestamp()'), nullable=False),
    sa.CheckConstraint("accent_color ~ '^#[0-9a-f]{6}$'", name='ck_showroom_branding_colour'),
    sa.CheckConstraint("preset IN ('STANDARD', 'MINIMAL', 'BOLD')", name='ck_showroom_branding_preset'),
    sa.CheckConstraint('id = 1', name='ck_showroom_branding_single_row'),
    sa.ForeignKeyConstraint(['logo_file_id'], ['uploaded_files.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id')
    )


def downgrade() -> None:
    op.drop_table('showroom_branding')
    op.drop_table('uploaded_files')
