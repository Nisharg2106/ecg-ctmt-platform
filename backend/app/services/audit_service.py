"""
Audit logging service.

HARD CONSTRAINT (§20.3): `details` must contain references (IDs, enum
values, counts) — never raw extracted field values or narrative text.
Callers are responsible for this; this function does not attempt to
sanitize arbitrary content, since guessing what is/isn't PHI-adjacent is
unreliable — the discipline has to be at the call site.
"""
import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.audit_and_registry import AuditLog


async def write_audit_log(
    db: AsyncSession,
    *,
    actor_id: uuid.UUID | None,
    action: str,
    resource_type: str,
    resource_id: str,
    ip_address: str | None = None,
    details: dict | None = None,
) -> AuditLog:
    """
    Write an audit row using the *caller's* transaction (no commit here).
    Callers that need the audit write to be atomic with a state change
    (e.g. approval, FHIR push — §8.3) must call this inside the same
    `async with db.begin():` block and let the caller commit, so that a
    failed audit write rolls back the state change too.
    """
    entry = AuditLog(
        actor_id=actor_id,
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        ip_address=ip_address,
        details=details or {},
    )
    db.add(entry)
    await db.flush()
    return entry
