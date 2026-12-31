import uuid

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import CurrentUser, require_role
from app.models.base import get_db
from app.models.enums import DraftReportStatus
from app.models.review import DraftReport
from app.schemas.review import DraftReportRead, DraftReportReviewRequest
from app.services.review_service import submit_review

router = APIRouter(tags=["review"])


@router.get("/review-queue", response_model=list[DraftReportRead])
async def review_queue(
    db: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(require_role("clinician")),
    limit: int = 50,
    offset: int = 0,
):
    stmt = (
        select(DraftReport)
        .where(DraftReport.status == DraftReportStatus.pending_review)
        .order_by(DraftReport.created_at)
        .limit(limit)
        .offset(offset)
    )
    result = await db.execute(stmt)
    return result.scalars().all()


@router.post("/draft-reports/{draft_report_id}/review", response_model=DraftReportRead)
async def review_draft_report(
    draft_report_id: uuid.UUID,
    body: DraftReportReviewRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(require_role("clinician")),
):
    """
    The ONLY endpoint permitted to move a draft report to approved /
    edited_and_approved / rejected (§8.3). Delegates to review_service,
    which performs the write inside a single transaction with the audit
    log entry.
    """
    return await submit_review(
        db,
        draft_report_id=draft_report_id,
        reviewer_id=user.id,
        action=body.action,
        edited_text=body.edited_text,
        comment=body.comment,
        ip_address=request.client.host if request.client else None,
        expected_snapshot_id=body.expected_snapshot_id,
        expected_stage_b_extraction_ids=body.expected_stage_b_extraction_ids,
        expected_stage_c_extraction_ids=body.expected_stage_c_extraction_ids,
    )
