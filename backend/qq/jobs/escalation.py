"""Lead escalation (approved 2026-12-16): a lead nobody is dealing with is reported to the Head of Sales after 2 days,
and to the Owner after 4. It only tells them: the lead isn't moved, reassigned or changed in any way.

Which leads: those "gone quiet" (showroom/insights.py), that is open, with nothing happening and nothing planned. The
time is 48 or 96 hours, and runs from the last thing anyone did for the lead or, if later, the last follow-up or test
ride planned for it. Otherwise a call planned ten days ahead and missed would reach the Owner within a minute. Marking
a follow-up missed doesn't start the time again: nobody has spoken to the customer.

Each step happens once per wait, and is kept in the lead's history with the moment that wait began. That is how the
job knows it was done: once someone acts, the wait begins later than any it has reported.

Leads are locked while their alerts are written, so a lead can't be worked on, or its customer deleted, in between. One
that somebody is changing at that moment is left for the next pass, a minute later.

Part of the reminder pass, from QUIET_DIGEST_HOUR (IST) to midnight.
"""
import uuid
from datetime import datetime, timedelta

from sqlalchemy import DateTime, func, select

from qq.security import now
from qq.showroom.crm_common import activity
from qq.showroom.insights import ESCALATION_DAYS, LEADS_RIDE, last_action, latest, quiet_where
from qq.showroom.notifications import push
from qq.showroom.ownership import OPEN_RIDE
from qq.showroom_db.catalogue import Customer
from qq.showroom_db.crm import CrmActivity, FollowUp, Lead, TestRide
from qq.showroom_db.models import StaffProfile

FEATURE = "leads.auto_escalation"
ACTION = "LEAD_ESCALATED"
NAMED = 5  # more leads than this at once (a first day, a holiday) make one alert, not one each
_LOCK = 0x9C41E5CA  # one showroom's escalations are worked out by one job at a time


async def _ignored(db, at: datetime) -> list[tuple]:
    """(lead, customer's name, assignee's name, ignored since, {role: the wait last reported}) for every lead past the
    first step that nobody is changing right now. Those leads stay locked until the caller commits."""
    since = func.greatest(
        last_action(),
        latest(CrmActivity.created_at, CrmActivity.lead_id == Lead.id, CrmActivity.actor_membership_id.is_not(None),
               CrmActivity.action != "FOLLOW_UP_MISSED"),
        latest(FollowUp.scheduled_at, FollowUp.lead_id == Lead.id, FollowUp.status.in_(("SCHEDULED", "MISSED")),
               FollowUp.scheduled_at <= at),
        latest(TestRide.scheduled_at, LEADS_RIDE, TestRide.status.in_(OPEN_RIDE), TestRide.scheduled_at <= at))
    reported = func.coalesce(CrmActivity.details["since"].astext.cast(DateTime(timezone=True)), CrmActivity.created_at)
    told = [latest(reported, CrmActivity.lead_id == Lead.id, CrmActivity.action == ACTION,
                   CrmActivity.details["to"].astext == role) for role, _ in ESCALATION_DAYS]
    first = min(days for _, days in ESCALATION_DAYS)
    ignored = (*quiet_where(at, first), since <= at - timedelta(days=first))
    # Recording anything on a lead holds its row, so a lead being worked on is skipped here. What the next query reads
    # about the locked ones can then no longer change.
    locked = set((await db.execute(select(Lead.id).where(*ignored).with_for_update(skip_locked=True))).scalars())
    rows = await db.execute(
        select(Lead, Customer.name, StaffProfile.display_name, since, *told)
        .join(Customer, Customer.id == Lead.customer_id)
        .outerjoin(StaffProfile, StaffProfile.membership_id == Lead.assigned_to_membership_id)
        .where(*ignored).order_by(since).execution_options(populate_existing=True))
    return [(lead, customer, person, began, dict(zip((r for r, _ in ESCALATION_DAYS), times)))
            for lead, customer, person, began, *times in rows.tuples() if lead.id in locked]


async def escalate(db, people: dict[str, set]) -> int:
    """people: the showroom's active members by role. Returns how many alerts were made. The caller commits."""
    if not (await db.execute(select(func.pg_try_advisory_xact_lock(_LOCK)))).scalar_one():
        return 0
    at, sent = now(), 0
    ignored = await _ignored(db, at)
    for role, days in ESCALATION_DAYS:
        if not people.get(role):
            continue  # nobody to tell; if someone takes the role while the lead still waits, they are told then
        due = [x for x in ignored if x[3] <= at - timedelta(days=days) and not (x[4][role] and x[4][role] >= x[3])]
        alerts, group = [], None
        if len(due) > NAMED:
            group = str(uuid.uuid4())
            alerts.append(dict(
                title=f"{len(due)} leads have been ignored for {days} days or more",
                body="Nobody has done anything on them, and nothing is planned.", link=f"/leads?alert={group}",
                dedupe_key=f"leads-escalated:{group}"))
        else:
            for lead, customer, person, began, _ in due:
                alerts.append(dict(
                    title=f"{customer} has been ignored for {(at - began).days} days",
                    body=(f"Assigned to {person or 'a former member'}." if lead.assigned_to_membership_id
                          else "Assigned to nobody.") + " Nobody has done anything since, and nothing is planned.",
                    link=f"/leads/{lead.id}", subject_type="LEAD", subject_id=lead.id,
                    dedupe_key=f"lead-escalated:{lead.id}:{role}:{began.isoformat()}"))
        for alert in alerts:
            for recipient in people[role]:
                sent += await push(db, recipient=recipient, type_="LEAD_ESCALATED", **alert)
        for lead, _, _, began, _ in due:
            activity(None, db=db, subject_type="LEAD", subject_id=lead.id, lead_id=lead.id, action=ACTION,
                     details={"to": role, "because": "IGNORED", "since": began.isoformat()}
                     | ({"alert": group} if group else {}))
    return sent
