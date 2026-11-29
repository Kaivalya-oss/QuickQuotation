"""Five lead statuses (approved 2026-11-30): NEW, CONTACTED, TEST_RIDE, BOOKED, LOST.

Existing rows are mapped: INTERESTED -> CONTACTED, NEGOTIATION -> TEST_RIDE, PURCHASED -> BOOKED. BOOKED is now
final, so booked leads get a closed_at. Activity history keeps the status names that were current at the time.

Revision ID: s0007
Revises: s0006
"""
from alembic import op

revision = "s0007"
down_revision = "s0006"
branch_labels = None
depends_on = None

OLD = "('NEW','CONTACTED','INTERESTED','TEST_RIDE','NEGOTIATION','BOOKED','PURCHASED','LOST')"
NEW = "('NEW','CONTACTED','TEST_RIDE','BOOKED','LOST')"


def upgrade() -> None:
    op.execute("UPDATE leads SET status = 'CONTACTED' WHERE status = 'INTERESTED'")
    op.execute("UPDATE leads SET status = 'TEST_RIDE' WHERE status = 'NEGOTIATION'")
    op.execute("UPDATE leads SET status = 'BOOKED' WHERE status = 'PURCHASED'")
    op.execute("UPDATE leads SET closed_at = COALESCE(closed_at, clock_timestamp()) WHERE status = 'BOOKED'")
    op.drop_constraint("ck_leads_status", "leads", type_="check")
    op.create_check_constraint("ck_leads_status", "leads", f"status IN {NEW}")


def downgrade() -> None:
    # The mapping above can't be undone; the wider list is restored so old code can run.
    op.drop_constraint("ck_leads_status", "leads", type_="check")
    op.create_check_constraint("ck_leads_status", "leads", f"status IN {OLD}")
