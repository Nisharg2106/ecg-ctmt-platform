import uuid

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import CurrentUser, require_role
from app.fhir.push_service import push_to_fhir
from app.models.base import get_db

router = APIRouter(prefix="/fhir", tags=["fhir"])


@router.post("/push/{draft_report_id}")
async def push(
    draft_report_id: uuid.UUID,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(require_role("admin", "system")),
):
    """
    Phase 1 (§16.1): stub implementation, validated only against the local
    HAPI FHIR test server logic — no live hospital connection. The 409
    gate itself (§8.3) is fully real and tested from Phase 1 onward.
    """
    return await push_to_fhir(
        db,
        draft_report_id=draft_report_id,
        pushed_by=user.id,
        ip_address=request.client.host if request.client else None,
    )
