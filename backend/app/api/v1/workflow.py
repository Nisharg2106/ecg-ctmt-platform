"""Processing status, review queue (enriched) and draft detail: the read side of the Phase 6 integration."""
import json
import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.security import CurrentUser, get_current_user, require_role
from app.models.base import get_db
from app.models.draft_context import DraftReportContext
from app.models.enums import DraftReportStatus
from app.models.pdf_manifest import PdfProcessingJob
from app.models.review import DraftReport
from app.models.stage_d_extractions import (
    StageBEcgExtraction,
    StageBEcgLead,
    StageCCtmtExtraction,
    StageCCtmtMeasurement,
)
from app.models.uploads import Upload, UploadDocument
from app.orchestration import state
from app.schemas.workflow import (
    ApprovedReportItem,
    ApprovedReportPage,
    DraftReportDetail,
    PdfJobBrief,
    ProcessingStatusRead,
    ReviewQueueItem,
    ReviewQueuePage,
)
from app.services.audit_service import write_audit_log
from app.services.extraction_persistence import compute_extraction_snapshot_id
from app.services.report_export_service import (
    build_approved_report_export,
    fetch_approved_draft_for_export,
    render_approved_report_pdf,
)

router = APIRouter(tags=["workflow"])


@router.get("/uploads/{upload_id}/processing-status", response_model=ProcessingStatusRead)
async def processing_status(upload_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: CurrentUser = Depends(get_current_user)):
    """One user-facing state for the upload plus per-stage counts. Statuses and counts only: no content."""
    if (await db.execute(select(Upload.id).where(Upload.id == upload_id))).scalar_one_or_none() is None:
        raise HTTPException(status_code=404, detail="Upload not found")
    jobs = (await db.execute(select(PdfProcessingJob).where(PdfProcessingJob.upload_id == upload_id)
                             .order_by(PdfProcessingJob.file_index))).scalars().all()
    docs = (await db.execute(select(UploadDocument.status).where(UploadDocument.upload_id == upload_id))).scalars().all()
    draft = (await db.execute(select(DraftReport).where(DraftReport.upload_id == upload_id)
                              .order_by(DraftReport.created_at.desc()).limit(1))).scalar_one_or_none()
    doc_statuses, job_statuses = [s.value for s in docs], [j.status.value for j in jobs]
    by_status: dict[str, int] = {}
    for s in doc_statuses:
        by_status[s] = by_status.get(s, 0) + 1
    return ProcessingStatusRead(
        upload_id=upload_id,
        overall_state=state.overall_state(doc_statuses, job_statuses, draft.status.value if draft else None),
        pdf_jobs=[PdfJobBrief(job_id=j.id, file_index=j.file_index, status=j.status.value, attempts=j.attempts or 0,
                              page_count=j.page_count, error_code=j.error_code) for j in jobs],
        documents_total=len(doc_statuses), documents_by_status=by_status,
        draft_report_id=draft.id if draft else None, draft_status=draft.status.value if draft else None,
        requires_manual_review=draft.requires_manual_review if draft else None,
        clinical_predictions_enabled=get_settings().clinical_predictions_enabled, notices=list(state.NOTICES),
    )


@router.get("/review-queue/items", response_model=ReviewQueuePage)
async def review_queue_items(
    sort: Literal["manual_review_first", "oldest", "newest"] = "manual_review_first",
    requires_manual_review: bool | None = None,
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
    _: CurrentUser = Depends(require_role("clinician")),
):
    """Pending drafts with the reasons and page counts a reviewer needs to prioritise. Manual-review items first by default."""
    where = [DraftReport.status == DraftReportStatus.pending_review]
    if requires_manual_review is not None:
        where.append(DraftReport.requires_manual_review == requires_manual_review)
    order = {"oldest": [DraftReport.created_at.asc()], "newest": [DraftReport.created_at.desc()],
             "manual_review_first": [DraftReport.requires_manual_review.desc(), DraftReport.created_at.asc()]}[sort]
    total = (await db.execute(select(func.count()).select_from(DraftReport).where(*where))).scalar_one()
    rows = (await db.execute(select(DraftReport, DraftReportContext)
                             .outerjoin(DraftReportContext, DraftReportContext.draft_report_id == DraftReport.id)
                             .where(*where).order_by(*order).limit(limit).offset(offset))).all()
    items = []
    for d, c in rows:
        s = (c.summary if c else {}) or {}
        items.append(ReviewQueueItem(
            draft_report_id=d.id, upload_id=d.upload_id, created_at=d.created_at, requires_manual_review=d.requires_manual_review,
            review_reasons=list(c.review_reasons) if c else [], pages_total=s.get("pages_total"), pages_ecg=s.get("pages_ecg"),
            pages_ctmt=s.get("pages_ctmt"), pages_uncertain=s.get("pages_uncertain"),
            pages_review_required=s.get("pages_review_required"), ctmt_stage_pages=s.get("ctmt_stage_pages")))
    return ReviewQueuePage(items=items, total=total)


@router.get("/draft-reports/{draft_report_id}", response_model=DraftReportDetail)
async def draft_report_detail(draft_report_id: uuid.UUID, db: AsyncSession = Depends(get_db),
                              _: CurrentUser = Depends(require_role("clinician"))):
    row = (await db.execute(select(DraftReport, DraftReportContext).outerjoin(
        DraftReportContext, DraftReportContext.draft_report_id == DraftReport.id).where(DraftReport.id == draft_report_id))).first()
    if row is None:
        raise HTTPException(status_code=404, detail="Draft report not found")
    d, c = row
    summary = (c.summary if c else {}) or {}

    if d.status == DraftReportStatus.pending_review:
        b_runs = list(
            (
                await db.execute(
                    select(StageBEcgExtraction).where(
                        StageBEcgExtraction.upload_id == d.upload_id,
                        StageBEcgExtraction.is_current.is_(True),
                    )
                )
            )
            .scalars()
            .all()
        )
        c_runs = list(
            (
                await db.execute(
                    select(StageCCtmtExtraction).where(
                        StageCCtmtExtraction.upload_id == d.upload_id,
                        StageCCtmtExtraction.is_current.is_(True),
                    )
                )
            )
            .scalars()
            .all()
        )
        b_ids = [str(r.id) for r in b_runs]
        c_ids = [str(r.id) for r in c_runs]
        snapshot_id = compute_extraction_snapshot_id(b_ids, c_ids)
    else:
        b_ids = list(d.stage_b_extraction_ids or [])
        c_ids = list(d.stage_c_extraction_ids or [])
        snapshot_id = d.extraction_snapshot_id
        b_uuids = [uuid.UUID(x) for x in b_ids]
        c_uuids = [uuid.UUID(x) for x in c_ids]
        b_runs = (
            list((await db.execute(select(StageBEcgExtraction).where(StageBEcgExtraction.id.in_(b_uuids)))).scalars().all())
            if b_uuids
            else []
        )
        c_runs = (
            list((await db.execute(select(StageCCtmtExtraction).where(StageCCtmtExtraction.id.in_(c_uuids)))).scalars().all())
            if c_uuids
            else []
        )

    extraction_runs: list[dict] = []
    for sb in b_runs:
        leads = list((await db.execute(select(StageBEcgLead).where(StageBEcgLead.extraction_id == sb.id))).scalars().all())
        extraction_runs.append(
            {
                "stage": "stage_b",
                "extraction_id": str(sb.id),
                "page_index": sb.page_index,
                "layout_type": sb.layout_type,
                "calibration_state": sb.calibration_state,
                "extraction_status": sb.extraction_status,
                "review_required": sb.review_required,
                "lead_count": len(leads),
            }
        )
    for sc in c_runs:
        meas = list(
            (
                await db.execute(
                    select(StageCCtmtMeasurement).where(
                        StageCCtmtMeasurement.extraction_id == sc.id,
                        StageCCtmtMeasurement.scope == "summary",
                    )
                )
            )
            .scalars()
            .all()
        )
        extraction_runs.append(
            {
                "stage": "stage_c",
                "extraction_id": str(sc.id),
                "template_name": sc.template_name,
                "extraction_status": sc.extraction_status,
                "review_required": sc.review_required,
                "summary_measurements": {
                    m.field_name: {
                        "value": m.value_text,
                        "unit": m.unit,
                        "status": m.status,
                        "source_page": m.source_page,
                        "source_region": list(m.source_region) if m.source_region is not None else None,
                    }
                    for m in meas
                },
            }
        )

    return DraftReportDetail(
        id=d.id, upload_id=d.upload_id, status=d.status, narrative_text=d.narrative_text,
        requires_manual_review=d.requires_manual_review, review_reasons=list(c.review_reasons) if c else [], summary=summary,
        notices=list(summary.get("notices") or state.NOTICES), created_at=d.created_at, approved_by=d.approved_by,
        approved_at=d.approved_at, clinical_predictions_enabled=get_settings().clinical_predictions_enabled,
        extraction_snapshot_id=snapshot_id, stage_b_extraction_ids=b_ids, stage_c_extraction_ids=c_ids,
        extraction_runs=extraction_runs)


@router.get("/draft-reports", response_model=ApprovedReportPage)
async def list_draft_reports(
    status: Literal["all_approved", "approved", "edited_and_approved", "rejected", "pending_review"] = "all_approved",
    limit: int = Query(25, ge=1, le=100),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
    _: CurrentUser = Depends(require_role("clinician", "admin")),
):
    """Paginated retrieval of approved (or filtered) reports for clinicians and admins."""
    status_filter = (
        [DraftReportStatus.approved, DraftReportStatus.edited_and_approved]
        if status == "all_approved"
        else [DraftReportStatus(status)]
    )
    where = [DraftReport.status.in_(status_filter)]
    total = (await db.execute(select(func.count()).select_from(DraftReport).where(*where))).scalar_one()
    rows = (
        await db.execute(
            select(DraftReport, Upload.hospital_reference_key)
            .join(Upload, Upload.id == DraftReport.upload_id)
            .where(*where)
            .order_by(func.coalesce(DraftReport.approved_at, DraftReport.created_at).desc())
            .limit(limit)
            .offset(offset)
        )
    ).all()
    preds = get_settings().clinical_predictions_enabled
    items = [
        ApprovedReportItem(
            draft_report_id=d.id,
            upload_id=d.upload_id,
            hospital_reference_key=ref_key,
            status=d.status,
            requires_manual_review=d.requires_manual_review,
            extraction_snapshot_id=d.extraction_snapshot_id,
            created_at=d.created_at,
            approved_by=d.approved_by,
            approved_at=d.approved_at,
            clinical_predictions_enabled=preds,
        )
        for d, ref_key in rows
    ]
    return ApprovedReportPage(items=items, total=int(total))


@router.get("/draft-reports/{draft_report_id}/export")
async def export_approved_report(
    draft_report_id: uuid.UUID,
    request: Request,
    format: Literal["json", "pdf"] = Query("json"),
    db: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(require_role("clinician", "admin")),
):
    """Export the exact approved snapshot of a clinician-approved report as JSON or PDF."""
    draft = await fetch_approved_draft_for_export(db, draft_report_id)
    payload = await build_approved_report_export(db, draft)

    await write_audit_log(
        db,
        actor_id=user.id,
        action="draft_report.exported",
        resource_type="draft_report",
        resource_id=str(draft.id),
        ip_address=request.client.host if request.client else None,
        details={"format": format, "snapshot_id": draft.extraction_snapshot_id},
    )
    await db.commit()

    if format == "pdf":
        pdf_bytes = render_approved_report_pdf(payload)
        return Response(
            content=pdf_bytes,
            media_type="application/pdf",
            headers={
                "Content-Disposition": f'attachment; filename="report-{draft.id}.pdf"',
                "Cache-Control": "private, no-store",
            },
        )

    return Response(
        content=json.dumps(payload, indent=2),
        media_type="application/json",
        headers={
            "Content-Disposition": f'attachment; filename="report-{draft.id}.json"',
            "Cache-Control": "private, no-store",
        },
    )
