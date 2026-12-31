"""Operational metrics computed from real rows. Nothing here is estimated or invented.

There are deliberately NO confidence distributions or model-performance figures: no model emits predictions, and a
performance number may only come from a validation run (spec 20.6)."""
from fastapi import APIRouter, Depends
from sqlalchemy import extract, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.security import require_role
from app.models.base import get_db
from app.models.draft_context import DraftReportContext
from app.models.enums import DraftReportStatus, PdfReviewStatus
from app.models.pdf_manifest import PdfManifestPage, PdfProcessingJob
from app.models.review import DraftReport, ReviewActionRecord
from app.models.uploads import Upload

router = APIRouter(prefix="/dashboard", tags=["dashboard"])


async def _counts(db: AsyncSession, column) -> dict[str, int]:
    rows = (await db.execute(select(column, func.count()).group_by(column))).all()
    return {(k.value if hasattr(k, "value") else str(k)): int(n) for k, n in rows}


@router.get("/metrics")
async def get_metrics(db: AsyncSession = Depends(get_db), _=Depends(require_role("clinician", "admin"))):
    total_uploads = (await db.execute(select(func.count()).select_from(Upload))).scalar_one()
    drafts = await _counts(db, DraftReport.status)
    pending_manual = (await db.execute(select(func.count()).select_from(DraftReport).where(
        DraftReport.status == DraftReportStatus.pending_review, DraftReport.requires_manual_review.is_(True)))).scalar_one()
    # turnaround = upload time -> time of the clinician's decision (latest review action per draft)
    last_action = select(ReviewActionRecord.draft_report_id.label("draft_id"), func.max(ReviewActionRecord.timestamp).label("decided_at")
                         ).group_by(ReviewActionRecord.draft_report_id).subquery()
    seconds = extract("epoch", last_action.c.decided_at - Upload.uploaded_at)
    n_reviewed, median_s, p90_s = (await db.execute(
        select(func.count(), func.percentile_cont(0.5).within_group(seconds), func.percentile_cont(0.9).within_group(seconds))
        .select_from(last_action).join(DraftReport, DraftReport.id == last_action.c.draft_id)
        .join(Upload, Upload.id == DraftReport.upload_id))).one()
    reasons_rows = (await db.execute(select(DraftReportContext.review_reasons).join(
        DraftReport, DraftReport.id == DraftReportContext.draft_report_id).where(DraftReport.status == DraftReportStatus.pending_review))).scalars().all()
    reasons: dict[str, int] = {}
    for rs in reasons_rows:
        for r in rs or []:
            reasons[r] = reasons.get(r, 0) + 1
    return {
        "total_uploads": total_uploads,
        "pending_review_count": drafts.get("pending_review", 0),
        "pending_manual_review_count": pending_manual,
        "drafts_by_status": drafts,
        "pending_review_reasons": reasons,
        "pdf_jobs_by_status": await _counts(db, PdfProcessingJob.status),
        "pages_by_type": await _counts(db, PdfManifestPage.page_type),
        "pages_by_routing": await _counts(db, PdfManifestPage.extraction_status),
        "pages_needing_review": (await db.execute(select(func.count()).select_from(PdfManifestPage).where(
            PdfManifestPage.review_status == PdfReviewStatus.required))).scalar_one(),
        "turnaround": {"reviewed_reports": int(n_reviewed), "median_seconds": None if median_s is None else float(median_s),
                       "p90_seconds": None if p90_s is None else float(p90_s),
                       "note": "upload to latest clinician decision; no target is implied"},
        "confidence_distributions": None,
        "confidence_note": "No model emits predictions (clinical predictions disabled), so there is nothing to report.",
        "clinical_predictions_enabled": get_settings().clinical_predictions_enabled,
    }
