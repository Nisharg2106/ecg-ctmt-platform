"""API routes for the offline-checkpoint ECG-only research model panel."""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import require_role
from app.models.base import get_db
from app.models.enums import UserRole
from app.models.uploads import Upload
from app.services.ecg_research_service import (
    list_demo_records,
    run_demo_record_inference,
    run_upload_pdf_research_inference,
)

router = APIRouter(prefix="/ecg-research", tags=["ecg-research"])


class RunDemoRequest(BaseModel):
    record_id: str


@router.get("/demo-records")
async def get_demo_records(_user=Depends(require_role(UserRole.clinician, UserRole.admin))):
    return {"records": list_demo_records(), "threshold": 0.56}


@router.post("/run-demo")
async def post_run_demo(
    body: RunDemoRequest,
    _user=Depends(require_role(UserRole.clinician, UserRole.admin)),
):
    try:
        return run_demo_record_inference(body.record_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/uploads")
async def list_recent_uploads(
    db: AsyncSession = Depends(get_db),
    _user=Depends(require_role(UserRole.clinician, UserRole.admin)),
):
    rows = (
        await db.execute(select(Upload).order_by(Upload.uploaded_at.desc()).limit(20))
    ).scalars().all()
    return {
        "uploads": [
            {
                "upload_id": str(u.id),
                "hospital_reference_key": u.hospital_reference_key,
                "created_at": u.uploaded_at.isoformat() if u.uploaded_at else None,
            }
            for u in rows
        ]
    }


@router.post("/run-upload/{upload_id}")
async def post_run_upload(
    upload_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    _user=Depends(require_role(UserRole.clinician, UserRole.admin)),
):
    return await run_upload_pdf_research_inference(db, upload_id)
