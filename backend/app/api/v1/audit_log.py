import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import require_role
from app.models.audit_and_registry import AuditLog
from app.models.base import get_db
from app.schemas.workflow import AuditLogRead

router = APIRouter(prefix="/audit-log", tags=["audit"])


@router.get("", response_model=list[AuditLogRead])
async def list_audit_log(
    db: AsyncSession = Depends(get_db),
    _=Depends(require_role("admin")),
    resource_type: str | None = Query(None, max_length=64),
    resource_id: str | None = Query(None, max_length=128),
    action: str | None = Query(None, max_length=128),
    actor_id: uuid.UUID | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
    limit: int = Query(100, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    """Newest first. Page size is capped (an unbounded read of the audit trail would be a data-exposure risk)."""
    stmt = select(AuditLog).order_by(AuditLog.timestamp.desc()).limit(limit).offset(offset)
    for col, val in ((AuditLog.resource_type, resource_type), (AuditLog.resource_id, resource_id), (AuditLog.action, action),
                     (AuditLog.actor_id, actor_id)):
        if val is not None:
            stmt = stmt.where(col == val)
    if since is not None:
        stmt = stmt.where(AuditLog.timestamp >= since)
    if until is not None:
        stmt = stmt.where(AuditLog.timestamp <= until)
    return (await db.execute(stmt)).scalars().all()
