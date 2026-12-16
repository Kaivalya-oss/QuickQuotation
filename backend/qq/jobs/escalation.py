"""Lead escalation (approved 2026-12-16): a lead nobody is dealing with is reported to the Head of Sales after 2 days,
and to the Owner after 4. It only tells them: the lead isn't moved, reassigned or changed in any way.

Which leads: those "gone quiet" (showroom/insights.py), that is open, with nothing happening and nothing planned. The
time runs from the last thing anyone did on the lead or, if later, the last follow-up or test ride planned on it.
Otherwise a call planned ten days ahead and missed would reach the Owner within a minute.

Each step happens once per wait, and is kept in the lead's history, which is also how the job knows it was done. Once
someone acts on the lead the time starts again. Part of the reminder pass, from QUIET_DIGEST_HOUR (IST) to midnight.
"""
from datetime import datetime, timedelta

from sqlalchemy import func, select

from qq.security import now
from qq.showroom.crm_common import activity
from qq.showroom.insights import ESCALATION_DAYS, quiet_where
from qq.showroom.notifications import push
from qq.showroom.ownership import OPEN_RIDE
from qq.showroom_db.catalogue import Customer
from qq.showroom_db.crm import CrmActivity, FollowUp, Lead, TestRide
from qq.showroom_db.models import StaffProfile

FEATURE = "leads.auto_escalation"
ACTION = "LEAD_ESCALATED"
NAMED = 5  # more leads than this at once (a first day, a holiday) make one alert, not one each
_LOCK = 0x9C41E5CA  # one showroom's escalations are worked out by one job at a time


def _last(column, *where):
    return select(func.max(column)).where(*where).correlate(Lead).scalar_subquery()


async def _ignored(db, at: datetime) -> list[tuple]:
    """(lead, customer's name, assignee's name, ignored since, {role: last told}) for every lead past the first step."""
    since = func.greatest(
        Lead.last_activity_at,
        _last(CrmActivity.created_at, CrmActivity.lead_id == Lead.id, CrmActivity.actor_membership_id.is_not(None)),
        _last(FollowUp.scheduled_at, FollowUp.lead_id == Lead.id, FollowUp.status.in_(("SCHEDULED", "MISSED")),
              FollowUp.scheduled_at <= at),
        _last(TestRide.scheduled_at, TestRide.lead_id == Lead.id, TestRide.status.in_(OPEN_RIDE),
              TestRide.scheduled_at <= at))
    told = [_last(CrmActivity.created_at, CrmActivity.lead_id == Lead.id, CrmActivity.action == ACTION,
                  CrmActivity.details["to"].astext == role) for role, _ in ESCALATION_DAYS]
    first = min(days for _, days in ESCALATION_DAYS)
    rows = await db.execute(
        select(Lead, Customer.name, StaffProfile.display_name, since, *told)
        .join(Customer, Customer.id == Lead.customer_id)
        .outerjoin(StaffProfile, StaffProfile.membership_id == Lead.assigned_to_membership_id)
        .where(*quiet_where(at, first), since <= at - timedelta(days=first)).order_by(since))
    return [(lead, customer, person, began, dict(zip((r for r, _ in ESCALATION_DAYS), times)))
            for lead, customer, person, began, *times in rows.tuples()]


async def escalate(db, people: dict[str, set]) -> int:
    """people: the showroom's active members by role. Returns how many alerts were made. The caller commits."""
    if not (await db.execute(select(func.pg_try_advisory_xact_lock(_LOCK)))).scalar_one():
        return 0
    at, sent = now(), 0
    ignored = await _ignored(db, at)
    for role, days in ESCALATION_DAYS:
        if not people.get(role):
            continue  # nobody to tell; if someone takes the role while the lead still waits, they are told then
        due = [x for x in ignored if x[3] <= at - timedelta(days=days) and not (x[4][role] and x[4][role] > x[3])]
        alerts = []
        if len(due) > NAMED:
            alerts.append(dict(
                title=f"{len(due)} leads have been ignored for {days} days or more",
                body="Nobody has done anything on them, and nothing is planned.", link="/insights",
                dedupe_key=f"leads-escalated:{role}:{at.isoformat()}"))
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
        for lead, *_ in due:
            activity(None, db=db, subject_type="LEAD", subject_id=lead.id, lead_id=lead.id, action=ACTION,
                     details={"to": role, "because": "IGNORED"})
    return sent
