"""erase a customer's personal details

Revision ID: s0012
Revises: s0011

The showroom's runtime role can't change history tables. erase_customer_history is the one exception, and all it can
do is remove a deleted customer's details from them. Events and snapshots whose notes are removed get a new
fingerprint (redacted_hash), so their figures are still protected against later changes.
"""
from alembic import context, op
import sqlalchemy as sa

revision = 's0012'
down_revision = 's0011'
branch_labels = None
depends_on = None

FUNCTION = """
CREATE FUNCTION erase_customer_history(p_customer uuid) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM customers WHERE id = p_customer AND erased_at IS NOT NULL) THEN
    RAISE EXCEPTION 'customer is not deleted';
  END IF;

  UPDATE quotation_audit_events SET identifying_data = NULL, change_reason = NULL WHERE customer_id = p_customer;
  UPDATE quotation_audit_events e
     SET commercial_data = r.data,
         redacted_hash = encode(sha256(convert_to(e.event_hash || r.data::text, 'UTF8')), 'hex')
    FROM (SELECT id, CASE WHEN commercial_data ? 'changes'
                          THEN jsonb_set(d, '{changes}', (
                            SELECT coalesce(jsonb_agg(CASE WHEN c->>'field' = 'notes'
                                                      THEN jsonb_build_object('field', 'notes', 'old', NULL, 'new', NULL)
                                                      ELSE c END ORDER BY n), '[]'::jsonb)
                              FROM jsonb_array_elements(commercial_data->'changes') WITH ORDINALITY AS x(c, n)))
                          ELSE d END AS data
            FROM (SELECT id, commercial_data, jsonb_set(commercial_data, '{state,notes}', 'null'::jsonb) AS d
                    FROM quotation_audit_events
                   WHERE customer_id = p_customer
                     AND (commercial_data->'state'->>'notes' IS NOT NULL
                          OR commercial_data->'changes' @> '[{"field": "notes"}]'::jsonb)) s) r
   WHERE e.id = r.id;

  UPDATE quotation_state_snapshots SET identifying_snapshot = NULL WHERE customer_id = p_customer;
  UPDATE quotation_state_snapshots s
     SET commercial_snapshot = r.data,
         redacted_hash = encode(sha256(convert_to(s.snapshot_hash || r.data::text, 'UTF8')), 'hex')
    FROM (SELECT id, jsonb_set(commercial_snapshot, '{notes}', 'null'::jsonb) AS data FROM quotation_state_snapshots
           WHERE customer_id = p_customer AND commercial_snapshot->>'notes' IS NOT NULL) r
   WHERE s.id = r.id;

  -- Keep what happened and when; drop everything people typed.
  UPDATE crm_activity a
     SET details = (SELECT jsonb_object_agg(key, value) FROM jsonb_each(a.details)
                     WHERE key = ANY (ARRAY['from', 'to', 'because', 'scheduled_at', 'type', 'assigned_to', 'number',
                                            'rescheduled_from', 'new_follow_up_id', 'quotation_id', 'variant_id',
                                            'interested_variant_id', 'by']))
   WHERE jsonb_typeof(a.details) = 'object'
     AND (a.lead_id IN (SELECT id FROM leads WHERE customer_id = p_customer)
          OR a.subject_id IN (SELECT id FROM test_rides WHERE customer_id = p_customer));

  UPDATE message_status_history SET raw_payload = NULL
   WHERE message_id IN (SELECT id FROM outbound_messages WHERE customer_id = p_customer);
END $$
"""


def upgrade() -> None:
    op.add_column('customers', sa.Column('erased_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('customers', sa.Column('files_erased_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('quotation_audit_events', sa.Column('redacted_hash', sa.String(length=64), nullable=True))
    op.add_column('quotation_state_snapshots', sa.Column('redacted_hash', sa.String(length=64), nullable=True))
    role = context.config.attributes["runtime_role"]
    assert role.replace("_", "").isalnum()
    connection = op.get_bind()
    connection.exec_driver_sql(FUNCTION)
    connection.exec_driver_sql("REVOKE ALL ON FUNCTION erase_customer_history(uuid) FROM PUBLIC")
    connection.exec_driver_sql(f'GRANT EXECUTE ON FUNCTION erase_customer_history(uuid) TO "{role}"')


def downgrade() -> None:
    op.execute("DROP FUNCTION erase_customer_history(uuid)")
    op.drop_column('quotation_state_snapshots', 'redacted_hash')
    op.drop_column('quotation_audit_events', 'redacted_hash')
    op.drop_column('customers', 'files_erased_at')
    op.drop_column('customers', 'erased_at')
