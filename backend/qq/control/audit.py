"""Platform audit entries. Callers pass summaries and ids only: no secrets, no customer data."""
import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from qq.control.models import PlatformAuditLog


def audit(session: AsyncSession, *, actor_type: str, action: str, actor_id: uuid.UUID | None = None,
          tenant_id: uuid.UUID | None = None, target_type: str | None = None, target_id: object = None,
          summary: str | None = None, details: dict | None = None, ip: str | None = None) -> None:
    session.add(PlatformAuditLog(
        actor_type=actor_type, actor_id=actor_id, tenant_id=tenant_id, action=action, target_type=target_type,
        target_id=str(target_id) if target_id is not None else None, summary=summary, details=details,
        ip_address=ip,
    ))
