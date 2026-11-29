"""catalogue customers quotations

Revision ID: 9203819f060f
Revises: s0001
"""
from alembic import context, op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = 's0002'
down_revision = 's0001'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute('CREATE SEQUENCE quotation_number_seq')
    op.create_table('accessories',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('name', sa.String(length=120), nullable=False),
    sa.Column('price', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('is_active', sa.Boolean(), server_default=sa.text('TRUE'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('clock_timestamp()'), nullable=False),
    sa.CheckConstraint('price >= 0', name='ck_accessories_price'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_table('brands',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('name', sa.String(length=100), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('clock_timestamp()'), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('uq_brands_name', 'brands', [sa.text('lower(name)')], unique=True)
    op.create_table('customers',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('name', sa.String(length=150), nullable=False),
    sa.Column('phone', sa.String(length=30), nullable=False),
    sa.Column('email', sa.String(length=255), nullable=True),
    sa.Column('address', sa.Text(), nullable=True),
    sa.Column('city', sa.String(length=100), nullable=True),
    sa.Column('notes', sa.Text(), nullable=True),
    sa.Column('created_by_membership_id', sa.UUID(), nullable=False),
    sa.Column('whatsapp_consent', sa.Boolean(), server_default=sa.text('FALSE'), nullable=False),
    sa.Column('consent_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('consent_source', sa.String(length=60), nullable=True),
    sa.Column('opted_out_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('clock_timestamp()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('clock_timestamp()'), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('idx_customers_creator', 'customers', ['created_by_membership_id'], unique=False)
    op.create_index('idx_customers_phone', 'customers', ['phone'], unique=False, postgresql_where=sa.text('deleted_at IS NULL'))
    op.create_table('offers',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('title', sa.String(length=150), nullable=False),
    sa.Column('type', sa.String(length=12), nullable=False),
    sa.Column('value', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('valid_from', sa.Date(), nullable=False),
    sa.Column('valid_to', sa.Date(), nullable=False),
    sa.Column('applies_to_all', sa.Boolean(), server_default=sa.text('FALSE'), nullable=False),
    sa.Column('is_active', sa.Boolean(), server_default=sa.text('TRUE'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('clock_timestamp()'), nullable=False),
    sa.CheckConstraint("type IN ('AMOUNT','PERCENTAGE')", name='ck_offers_type'),
    sa.CheckConstraint("value >= 0 AND (type = 'AMOUNT' OR value <= 100)", name='ck_offers_value'),
    sa.CheckConstraint('valid_to >= valid_from', name='ck_offers_dates'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_table('quotations',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('quotation_number', sa.String(length=30), nullable=False),
    sa.Column('customer_id', sa.UUID(), nullable=False),
    sa.Column('created_by_membership_id', sa.UUID(), nullable=False),
    sa.Column('status', sa.String(length=30), server_default='DRAFT', nullable=False),
    sa.Column('version', sa.Integer(), server_default='1', nullable=False),
    sa.Column('current_audit_sequence', sa.BigInteger(), server_default='0', nullable=False),
    sa.Column('payment_mode', sa.String(length=20), server_default='CASH', nullable=False),
    sa.Column('notes', sa.Text(), nullable=True),
    sa.Column('valid_until', sa.Date(), nullable=True),
    sa.Column('issued_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('sent_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('accepted_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('accepted_by_membership_id', sa.UUID(), nullable=True),
    sa.Column('accepted_at_version', sa.Integer(), nullable=True),
    sa.Column('accepted_document_id', sa.UUID(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('clock_timestamp()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('clock_timestamp()'), nullable=False),
    sa.CheckConstraint("payment_mode IN ('CASH','FINANCE')", name='ck_quotation_payment_mode'),
    sa.CheckConstraint("status IN ('DRAFT', 'ISSUED', 'SENT', 'ACCEPTED', 'REJECTED', 'EXPIRED', 'CANCELLED')", name='ck_quotation_status'),
    sa.ForeignKeyConstraint(['customer_id'], ['customers.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('quotation_number')
    )
    op.create_index('idx_quotations_creator', 'quotations', ['created_by_membership_id', 'created_at'], unique=False)
    op.create_index('idx_quotations_customer', 'quotations', ['customer_id'], unique=False)
    op.create_index('idx_quotations_status', 'quotations', ['status'], unique=False)
    op.create_table('vehicle_models',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('brand_id', sa.UUID(), nullable=False),
    sa.Column('name', sa.String(length=100), nullable=False),
    sa.Column('category', sa.String(length=50), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('clock_timestamp()'), nullable=False),
    sa.ForeignKeyConstraint(['brand_id'], ['brands.id'], ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('uq_models_brand_name', 'vehicle_models', ['brand_id', sa.text('lower(name)')], unique=True)
    op.create_table('quotation_audit_events',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('quotation_id', sa.UUID(), nullable=False),
    sa.Column('sequence_number', sa.BigInteger(), nullable=False),
    sa.Column('actor_membership_id', sa.UUID(), nullable=True),
    sa.Column('actor_role', sa.String(length=30), nullable=False),
    sa.Column('operation_type', sa.String(length=40), nullable=False),
    sa.Column('customer_id', sa.UUID(), nullable=False),
    sa.Column('commercial_data', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('identifying_data', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('change_reason', sa.Text(), nullable=True),
    sa.Column('is_post_acceptance', sa.Boolean(), nullable=False),
    sa.Column('source', sa.String(length=30), nullable=False),
    sa.Column('previous_event_hash', sa.String(length=64), nullable=False),
    sa.Column('event_hash', sa.String(length=64), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('clock_timestamp()'), nullable=False),
    sa.CheckConstraint("source IN ('WEB_UI','API','BACKGROUND_WORKER','INTEGRATION')", name='ck_audit_source'),
    sa.ForeignKeyConstraint(['customer_id'], ['customers.id'], ),
    sa.ForeignKeyConstraint(['quotation_id'], ['quotations.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('quotation_id', 'sequence_number', name='uq_quotation_audit_seq')
    )
    op.create_index('idx_quote_audit_quote', 'quotation_audit_events', ['quotation_id', 'created_at'], unique=False)
    op.create_table('quotation_state_snapshots',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('quotation_id', sa.UUID(), nullable=False),
    sa.Column('quotation_version', sa.Integer(), nullable=False),
    sa.Column('as_of_audit_sequence_number', sa.BigInteger(), nullable=False),
    sa.Column('trigger_event', sa.String(length=40), nullable=False),
    sa.Column('customer_id', sa.UUID(), nullable=False),
    sa.Column('commercial_snapshot', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('identifying_snapshot', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('snapshot_hash', sa.String(length=64), nullable=False),
    sa.Column('captured_by_membership_id', sa.UUID(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('clock_timestamp()'), nullable=False),
    sa.ForeignKeyConstraint(['customer_id'], ['customers.id'], ),
    sa.ForeignKeyConstraint(['quotation_id'], ['quotations.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('quotation_id', 'quotation_version', 'trigger_event', name='uq_quotation_snapshot_ver')
    )
    op.create_index('idx_quote_snapshots_quote', 'quotation_state_snapshots', ['quotation_id', 'created_at'], unique=False)
    op.create_table('variants',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('model_id', sa.UUID(), nullable=False),
    sa.Column('name', sa.String(length=100), nullable=False),
    sa.Column('fuel_type', sa.String(length=30), nullable=True),
    sa.Column('colour', sa.String(length=50), nullable=True),
    sa.Column('ex_showroom_price', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('insurance_price', sa.Numeric(precision=12, scale=2), server_default='0', nullable=False),
    sa.Column('rto_price', sa.Numeric(precision=12, scale=2), server_default='0', nullable=False),
    sa.Column('other_charges', sa.Numeric(precision=12, scale=2), server_default='0', nullable=False),
    sa.Column('is_active', sa.Boolean(), server_default=sa.text('TRUE'), nullable=False),
    sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('clock_timestamp()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('clock_timestamp()'), nullable=False),
    sa.CheckConstraint('ex_showroom_price >= 0 AND insurance_price >= 0 AND rto_price >= 0 AND other_charges >= 0', name='ck_variants_prices'),
    sa.ForeignKeyConstraint(['model_id'], ['vehicle_models.id'], ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('uq_variants_model_name', 'variants', ['model_id', sa.text('lower(name)')], unique=True, postgresql_where=sa.text('deleted_at IS NULL'))
    op.create_table('inventory_units',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('variant_id', sa.UUID(), nullable=False),
    sa.Column('chassis_number', sa.String(length=100), nullable=False),
    sa.Column('engine_number', sa.String(length=100), nullable=True),
    sa.Column('colour', sa.String(length=50), nullable=True),
    sa.Column('status', sa.String(length=30), server_default='AVAILABLE', nullable=False),
    sa.Column('reserved_for_quotation_id', sa.UUID(), nullable=True),
    sa.Column('reserved_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('reserved_by_membership_id', sa.UUID(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('clock_timestamp()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('clock_timestamp()'), nullable=False),
    sa.CheckConstraint("status IN ('AVAILABLE','RESERVED','SOLD')", name='ck_inventory_status'),
    sa.ForeignKeyConstraint(['variant_id'], ['variants.id'], ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('chassis_number')
    )
    op.create_index('idx_inventory_variant_status', 'inventory_units', ['variant_id', 'status'], unique=False)
    op.create_table('offer_variants',
    sa.Column('offer_id', sa.UUID(), nullable=False),
    sa.Column('variant_id', sa.UUID(), nullable=False),
    sa.ForeignKeyConstraint(['offer_id'], ['offers.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['variant_id'], ['variants.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('offer_id', 'variant_id')
    )
    op.create_table('quotation_documents',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('quotation_id', sa.UUID(), nullable=False),
    sa.Column('snapshot_id', sa.UUID(), nullable=True),
    sa.Column('quotation_version', sa.Integer(), nullable=False),
    sa.Column('pdf_object_key', sa.String(length=255), nullable=False),
    sa.Column('content_hash', sa.String(length=64), nullable=False),
    sa.Column('size_bytes', sa.Integer(), nullable=False),
    sa.Column('generated_at', sa.DateTime(timezone=True), server_default=sa.text('clock_timestamp()'), nullable=False),
    sa.Column('generated_by_membership_id', sa.UUID(), nullable=False),
    sa.Column('generation_source', sa.String(length=30), nullable=False),
    sa.CheckConstraint("generation_source IN ('MANUAL_PRINT','WHATSAPP_DISPATCH','EMAIL_DISPATCH')", name='ck_document_source'),
    sa.ForeignKeyConstraint(['quotation_id'], ['quotations.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['snapshot_id'], ['quotation_state_snapshots.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('pdf_object_key')
    )
    op.create_index('idx_quote_documents_quote', 'quotation_documents', ['quotation_id', 'generated_at'], unique=False)
    op.create_foreign_key('fk_quotations_accepted_doc', 'quotations', 'quotation_documents', ['accepted_document_id'], ['id'], ondelete='SET NULL')
    op.create_table('quotation_options',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('quotation_id', sa.UUID(), nullable=False),
    sa.Column('position', sa.SmallInteger(), nullable=False),
    sa.Column('variant_id', sa.UUID(), nullable=False),
    sa.Column('vehicle_label', sa.String(length=320), nullable=False),
    sa.Column('ex_showroom_price', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('insurance_price', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('rto_price', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('other_charges', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('accessories_total', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('custom_items_total', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('on_road_price', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('offer_id', sa.UUID(), nullable=True),
    sa.Column('offer_title', sa.String(length=150), nullable=True),
    sa.Column('offer_discount', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('government_discount_type', sa.String(length=12), server_default='AMOUNT', nullable=False),
    sa.Column('government_discount_value', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('government_discount', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('company_discount_type', sa.String(length=12), server_default='AMOUNT', nullable=False),
    sa.Column('company_discount_value', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('company_discount', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('total_discount', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('final_price', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.CheckConstraint("company_discount_type IN ('AMOUNT','PERCENTAGE')", name='ck_co_disc_type'),
    sa.CheckConstraint("government_discount_type IN ('AMOUNT','PERCENTAGE')", name='ck_gov_disc_type'),
    sa.CheckConstraint('position IN (1, 2)', name='ck_quotation_option_position'),
    sa.ForeignKeyConstraint(['quotation_id'], ['quotations.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['variant_id'], ['variants.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('quotation_id', 'position', name='uq_quotation_option_position')
    )
    op.create_table('variant_accessories',
    sa.Column('variant_id', sa.UUID(), nullable=False),
    sa.Column('accessory_id', sa.UUID(), nullable=False),
    sa.ForeignKeyConstraint(['accessory_id'], ['accessories.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['variant_id'], ['variants.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('variant_id', 'accessory_id')
    )
    op.create_table('quotation_option_items',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('option_id', sa.UUID(), nullable=False),
    sa.Column('kind', sa.String(length=12), nullable=False),
    sa.Column('accessory_id', sa.UUID(), nullable=True),
    sa.Column('label', sa.String(length=150), nullable=False),
    sa.Column('amount', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.CheckConstraint("kind IN ('ACCESSORY','CUSTOM')", name='ck_option_item_kind'),
    sa.CheckConstraint('amount >= 0', name='ck_option_item_amount'),
    sa.ForeignKeyConstraint(['option_id'], ['quotation_options.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_quotation_option_items_option_id'), 'quotation_option_items', ['option_id'], unique=False)

    from qq.showroom_db.quotations import APPEND_ONLY

    role = context.config.attributes["runtime_role"]
    assert role.replace("_", "").isalnum()
    for table in APPEND_ONLY:
        op.execute(f'REVOKE UPDATE, DELETE, TRUNCATE ON {table} FROM "{role}"')


def downgrade() -> None:
    op.drop_constraint('fk_quotations_accepted_doc', 'quotations', type_='foreignkey')
    op.drop_index(op.f('ix_quotation_option_items_option_id'), table_name='quotation_option_items')
    op.drop_table('quotation_option_items')
    op.drop_table('variant_accessories')
    op.drop_table('quotation_options')
    op.drop_index('idx_quote_documents_quote', table_name='quotation_documents')
    op.drop_table('quotation_documents')
    op.drop_table('offer_variants')
    op.drop_index('idx_inventory_variant_status', table_name='inventory_units')
    op.drop_table('inventory_units')
    op.drop_index('uq_variants_model_name', table_name='variants', postgresql_where=sa.text('deleted_at IS NULL'))
    op.drop_table('variants')
    op.drop_index('idx_quote_snapshots_quote', table_name='quotation_state_snapshots')
    op.drop_table('quotation_state_snapshots')
    op.drop_index('idx_quote_audit_quote', table_name='quotation_audit_events')
    op.drop_table('quotation_audit_events')
    op.drop_index('uq_models_brand_name', table_name='vehicle_models')
    op.drop_table('vehicle_models')
    op.drop_index('idx_quotations_status', table_name='quotations')
    op.drop_index('idx_quotations_customer', table_name='quotations')
    op.drop_index('idx_quotations_creator', table_name='quotations')
    op.drop_table('quotations')
    op.drop_table('offers')
    op.drop_index('idx_customers_phone', table_name='customers', postgresql_where=sa.text('deleted_at IS NULL'))
    op.drop_index('idx_customers_creator', table_name='customers')
    op.drop_table('customers')
    op.drop_index('uq_brands_name', table_name='brands')
    op.drop_table('brands')
    op.drop_table('accessories')
    op.execute('DROP SEQUENCE quotation_number_seq')
