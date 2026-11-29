"""leads

Revision ID: s0003
Revises: s0002
"""
from alembic import context, op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = 's0003'
down_revision = 's0002'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('leads',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('customer_id', sa.UUID(), nullable=False),
    sa.Column('created_by_membership_id', sa.UUID(), nullable=False),
    sa.Column('assigned_to_membership_id', sa.UUID(), nullable=True),
    sa.Column('status', sa.String(length=20), server_default='NEW', nullable=False),
    sa.Column('source', sa.String(length=60), nullable=True),
    sa.Column('interested_variant_id', sa.UUID(), nullable=True),
    sa.Column('notes', sa.Text(), nullable=True),
    sa.Column('lost_reason', sa.Text(), nullable=True),
    sa.Column('closed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('last_activity_at', sa.DateTime(timezone=True), server_default=sa.text('clock_timestamp()'), nullable=False),
    sa.Column('version', sa.Integer(), server_default='1', nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('clock_timestamp()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('clock_timestamp()'), nullable=False),
    sa.CheckConstraint("status IN ('NEW', 'CONTACTED', 'INTERESTED', 'TEST_RIDE', 'NEGOTIATION', 'BOOKED', 'PURCHASED', 'LOST')", name='ck_leads_status'),
    sa.ForeignKeyConstraint(['customer_id'], ['customers.id'], ),
    sa.ForeignKeyConstraint(['interested_variant_id'], ['variants.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('idx_leads_assignee_status', 'leads', ['assigned_to_membership_id', 'status'], unique=False)
    op.create_index('idx_leads_customer', 'leads', ['customer_id'], unique=False)
    op.create_index('idx_leads_status_activity', 'leads', ['status', 'last_activity_at'], unique=False)
    op.create_table('crm_activity',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('lead_id', sa.UUID(), nullable=True),
    sa.Column('subject_type', sa.String(length=12), nullable=False),
    sa.Column('subject_id', sa.UUID(), nullable=False),
    sa.Column('action', sa.String(length=40), nullable=False),
    sa.Column('actor_membership_id', sa.UUID(), nullable=True),
    sa.Column('details', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('clock_timestamp()'), nullable=False),
    sa.CheckConstraint("subject_type IN ('LEAD','FOLLOW_UP','TEST_RIDE')", name='ck_crm_activity_subject'),
    sa.ForeignKeyConstraint(['lead_id'], ['leads.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('idx_crm_activity_lead', 'crm_activity', ['lead_id', 'created_at'], unique=False)
    op.create_index('idx_crm_activity_subject', 'crm_activity', ['subject_type', 'subject_id', 'created_at'], unique=False)
    op.create_table('lead_quotations',
    sa.Column('lead_id', sa.UUID(), nullable=False),
    sa.Column('quotation_id', sa.UUID(), nullable=False),
    sa.Column('linked_by_membership_id', sa.UUID(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('clock_timestamp()'), nullable=False),
    sa.ForeignKeyConstraint(['lead_id'], ['leads.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['quotation_id'], ['quotations.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('lead_id', 'quotation_id')
    )
    op.create_index(op.f('ix_lead_quotations_quotation_id'), 'lead_quotations', ['quotation_id'], unique=False)

    role = context.config.attributes["runtime_role"]
    assert role.replace("_", "").isalnum()
    for table in ['crm_activity']:
        op.execute(f'REVOKE UPDATE, DELETE, TRUNCATE ON {table} FROM "{role}"')


def downgrade() -> None:
    op.drop_index(op.f('ix_lead_quotations_quotation_id'), table_name='lead_quotations')
    op.drop_table('lead_quotations')
    op.drop_index('idx_crm_activity_subject', table_name='crm_activity')
    op.drop_index('idx_crm_activity_lead', table_name='crm_activity')
    op.drop_table('crm_activity')
    op.drop_index('idx_leads_status_activity', table_name='leads')
    op.drop_index('idx_leads_customer', table_name='leads')
    op.drop_index('idx_leads_assignee_status', table_name='leads')
    op.drop_table('leads')
