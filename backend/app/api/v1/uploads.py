import uuid

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.core.security import CurrentUser, require_role
from app.models.base import get_db
from app.models.enums import DataOrigin
from app.models.review import DraftReport
from app.models.uploads import Upload, UploadDocument
from app.schemas.uploads import UploadCreateResponse, UploadDocumentRead, UploadRead
from app.schemas.workflow import UploadHistoryItem, UploadHistoryPage
from app.services.audit_service import write_audit_log
from app.services.ingestion_service import (
    UploadRejected,
    ingest_pdf_upload,
    sniff_is_pdf,
)

router = APIRouter(prefix="/uploads", tags=["uploads"])
logger = get_logger(__name__)

# Uploads carry PHI and the patient-linking key: clinicians/admins only (a `viewer` must not upload or read them).
_CLINICAL = require_role("clinician", "admin")


def _clean_reference_key(raw: str) -> str:
    key = raw.strip()
    if not key or len(key) > 128 or any(ord(c) < 32 or ord(c) == 127 for c in key):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="hospital_reference_key must be 1-128 printable characters",
        )
    return key


@router.post("", response_model=UploadCreateResponse, status_code=status.HTTP_201_CREATED)
async def create_upload(
    # Form field, NOT a query parameter: the patient-linking key must not appear in URLs / access logs.
    hospital_reference_key: str = Form(...),
    files: list[UploadFile] = File(...),
    data_origin: DataOrigin = Form(DataOrigin.unknown),
    user: CurrentUser = Depends(_CLINICAL),
    db: AsyncSession = Depends(get_db),
):
    """
    Accepts one or more PDF files as a single patient-visit bundle (§6.1).
    File type is decided by content, not by file name.
    """
    hospital_reference_key = _clean_reference_key(hospital_reference_key)
    kinds = [await sniff_is_pdf(f) for f in files]
    if not files or not all(kinds):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Only PDF files are accepted on this upload route.",
        )

    try:
        upload, jobs = await ingest_pdf_upload(
            db,
            hospital_reference_key=hospital_reference_key,
            files=files,
            uploaded_by=user.id,
            data_origin=data_origin,
        )
    except UploadRejected as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    await write_audit_log(
        db,
        actor_id=user.id,
        action="upload.create",
        resource_type="upload",
        resource_id=str(upload.id),
        details={"document_count": len(files), "pdf_job_count": len(jobs), "data_origin": upload.data_origin},
    )
    await db.commit()
    # Enqueue only AFTER commit so the worker can never race the transaction.
    from app.workers.pdf_pipeline_worker import process_pdf_job_task

    enqueued = 0
    for job in jobs:
        try:
            process_pdf_job_task.delay(str(job.id))
            enqueued += 1
        except Exception as exc:  # broker outage: job stays 'queued' and is visible via the API
            logger.error("upload.pdf_enqueue_failed", job_id=str(job.id), error_type=type(exc).__name__)
    return UploadCreateResponse(upload_id=upload.id, documents_enqueued=0, pdf_jobs_enqueued=enqueued)


@router.get("", response_model=UploadHistoryPage)
async def list_uploads(
    limit: int = Query(25, ge=1, le=100),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
    _: CurrentUser = Depends(_CLINICAL),
):
    """Paginated upload history for clinicians and admins (ordered newest first)."""
    total = (await db.execute(select(func.count()).select_from(Upload))).scalar_one()
    uploads = (
        await db.execute(
            select(Upload).order_by(Upload.uploaded_at.desc()).limit(limit).offset(offset)
        )
    ).scalars().all()
    upload_ids = [u.id for u in uploads]
    drafts_by_upload: dict[uuid.UUID, DraftReport] = {}
    if upload_ids:
        draft_rows = (
            await db.execute(
                select(DraftReport)
                .where(DraftReport.upload_id.in_(upload_ids))
                .order_by(DraftReport.created_at.desc())
            )
        ).scalars().all()
        for d in draft_rows:
            drafts_by_upload.setdefault(d.upload_id, d)

    items = [
        UploadHistoryItem(
            upload_id=u.id,
            hospital_reference_key=u.hospital_reference_key,
            source_format=u.source_format.value if hasattr(u.source_format, "value") else str(u.source_format),
            data_origin=u.data_origin.value if hasattr(u.data_origin, "value") else str(u.data_origin),
            uploaded_at=u.uploaded_at,
            uploaded_by=u.uploaded_by,
            draft_report_id=drafts_by_upload[u.id].id if u.id in drafts_by_upload else None,
            draft_status=drafts_by_upload[u.id].status.value if u.id in drafts_by_upload else None,
            approved_at=drafts_by_upload[u.id].approved_at if u.id in drafts_by_upload else None,
            requires_manual_review=drafts_by_upload[u.id].requires_manual_review if u.id in drafts_by_upload else None,
        )
        for u in uploads
    ]
    return UploadHistoryPage(items=items, total=int(total))


@router.get("/{upload_id}", response_model=UploadRead)
async def get_upload(upload_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: CurrentUser = Depends(_CLINICAL)):
    result = await db.execute(select(Upload).where(Upload.id == upload_id))
    upload = result.scalar_one_or_none()
    if upload is None:
        raise HTTPException(status_code=404, detail="Upload not found")
    docs_result = await db.execute(select(UploadDocument).where(UploadDocument.upload_id == upload_id))
    documents = docs_result.scalars().all()
    return UploadRead.model_validate({**upload.__dict__, "documents": documents})


@router.get("/{upload_id}/documents", response_model=list[UploadDocumentRead])
async def list_upload_documents(
    upload_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: CurrentUser = Depends(_CLINICAL)
):
    """Lets the review UI show e.g. '3 of 4 pages accepted, 1 rejected (out of scope: X-ray)'."""
    result = await db.execute(select(UploadDocument).where(UploadDocument.upload_id == upload_id))
    return result.scalars().all()
