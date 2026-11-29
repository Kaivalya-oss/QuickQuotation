"""Moving open work between people (approved 2026-11-30).

- Reassigning a lead moves its open follow-ups and test rides with it: the ones held by the previous assignee
  or by nobody. Work deliberately given to a third person stays with them. Finished items keep their assignee,
  so history still shows who did the work.
- A deactivated member's open leads, follow-ups and test rides become unassigned, for managers to hand out.

Each move is recorded in crm_activity. actor=None records a system action (e.g. the reminder job's repair pass).
"""
import uuid

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from qq.showroom_db.crm import CrmActivity, FollowUp, Lead, TestRide

OPEN_FOLLOW_UP = ("SCHEDULED",)
OPEN_RIDE = ("REQUESTED", "CONFIRMED")
OPEN_LEAD = ("NEW", "CONTACTED", "TEST_RIDE")


def _s(v) -> str | None:
    return str(v) if v else None


def _log(db: AsyncSession, actor: uuid.UUID | None, subject_type: str, subject_id, lead_id, action: str,
         details: dict) -> None:
    db.add(CrmActivity(lead_id=lead_id, subject_type=subject_type, subject_id=subject_id, action=action,
                       actor_membership_id=actor, details=details))


async def move_open_work_with_lead(db: AsyncSession, lead: Lead, previous: uuid.UUID | None, new: uuid.UUID | None,
                                   actor: uuid.UUID | None) -> dict:
    """Call with the lead row locked, after changing its assignee. Returns how many items moved."""
    holder = or_(FollowUp.assigned_to_membership_id.is_(None), FollowUp.assigned_to_membership_id == previous) \
        if previous else FollowUp.assigned_to_membership_id.is_(None)
    follow_ups = (await db.execute(select(FollowUp).where(FollowUp.lead_id == lead.id,
                                                          FollowUp.status.in_(OPEN_FOLLOW_UP), holder)
                                   .with_for_update())).scalars().all()
    ride_holder = or_(TestRide.assigned_to_membership_id.is_(None), TestRide.assigned_to_membership_id == previous) \
        if previous else TestRide.assigned_to_membership_id.is_(None)
    rides = (await db.execute(select(TestRide).where(TestRide.lead_id == lead.id, TestRide.status.in_(OPEN_RIDE),
                                                     ride_holder).with_for_update())).scalars().all()
    for item, kind in [(f, "FOLLOW_UP") for f in follow_ups] + [(t, "TEST_RIDE") for t in rides]:
        old = item.assigned_to_membership_id
        if old == new:
            continue
        item.assigned_to_membership_id = new
        item.version += 1
        _log(db, actor, kind, item.id, lead.id, f"{kind}_REASSIGNED",
             {"from": _s(old), "to": _s(new), "because": "LEAD_REASSIGNED"})
    return {"follow_ups": len(follow_ups), "test_rides": len(rides)}


async def release_and_tell_managers(db: AsyncSession, membership_id: uuid.UUID, actor: uuid.UUID | None,
                                    managers: set[uuid.UUID], stamp: str) -> dict:
    """Releases a former member's open work and tells the showroom's active managers (not the one who did it).
    `stamp` identifies the deactivation, so the route and the job's repair pass notify only once between them."""
    from qq.showroom.notifications import push
    from qq.showroom_db.models import StaffProfile

    counts = await release_member_work(db, membership_id, actor)
    if any(counts.values()):
        profile = await db.get(StaffProfile, membership_id)
        who = profile.display_name if profile else "a deactivated member"
        body = (f"From {who}: {counts['leads']} leads, {counts['follow_ups']} follow-ups and "
                f"{counts['test_rides']} test rides are now unassigned.")
        for manager in managers - {actor}:
            await push(db, recipient=manager, type_="WORK_UNASSIGNED", title="Open work needs a new owner",
                       body=body, link="/leads?unassigned=true", dedupe_key=f"work-released:{membership_id}:{stamp}")
    return counts


async def release_member_work(db: AsyncSession, membership_id: uuid.UUID, actor: uuid.UUID | None) -> dict:
    """Unassigns everything open held by a member who is no longer active. Idempotent."""
    counts = {"leads": 0, "follow_ups": 0, "test_rides": 0}
    leads = (await db.execute(select(Lead).where(Lead.assigned_to_membership_id == membership_id,
                                                 Lead.status.in_(OPEN_LEAD)).with_for_update())).scalars().all()
    for lead in leads:
        lead.assigned_to_membership_id = None
        lead.version += 1
        _log(db, actor, "LEAD", lead.id, lead.id, "LEAD_ASSIGNED",
             {"from": _s(membership_id), "to": None, "because": "MEMBER_DEACTIVATED"})
        counts["leads"] += 1
    for model, kind, open_states in ((FollowUp, "FOLLOW_UP", OPEN_FOLLOW_UP), (TestRide, "TEST_RIDE", OPEN_RIDE)):
        items = (await db.execute(select(model).where(model.assigned_to_membership_id == membership_id,
                                                      model.status.in_(open_states)).with_for_update())).scalars()
        for item in items.all():
            item.assigned_to_membership_id = None
            item.version += 1
            _log(db, actor, kind, item.id, item.lead_id, f"{kind}_REASSIGNED",
                 {"from": _s(membership_id), "to": None, "because": "MEMBER_DEACTIVATED"})
            counts["follow_ups" if kind == "FOLLOW_UP" else "test_rides"] += 1
    return counts
