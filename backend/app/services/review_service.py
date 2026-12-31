"""
Review / approval service — implements the §8.3 hard gate.

This module is the ONLY permitted code path for setting
`draft_reports.status` to `approved` or `edited_and_approved`. No other
service, task, or router should import DraftReport and set `.status`
directly — that would violate §8.3 and §20.7 (never bypass the state
machine). The DB CHECK constraint on `draft_reports`
(ck_draft_reports_approval_requires_approver, see app/models/review.py)
is the backstop in case this rule is ever violated by a future change.
"""
import uuid
from datetime import UTC, datetime

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import DraftReportStatus
from app.models.enums import ReviewAction as ReviewActionEnum
from app.models.review import DraftReport, ReviewActionRecord
from app.models.stage_d_extractions import StageBEcgExtraction, StageCCtmtExtraction
from app.models.uploads import Upload
from app.services.audit_service import write_audit_log
from app.services.extraction_persistence import (
    compute_extraction_snapshot_id,
    lock_extractions_for_review,
)


class InvalidReviewTransitionError(Exception):
    pass


_ACTION_TO_STATUS = {
    ReviewActionEnum.approve: DraftReportStatus.approved,
    ReviewActionEnum.reject: DraftReportStatus.rejected,
    ReviewActionEnum.edit_and_approve: DraftReportStatus.edited_and_approved,
}


async def submit_review(
    db: AsyncSession,
    *,
    draft_report_id: uuid.UUID,
    reviewer_id: uuid.UUID,
    action: ReviewActionEnum,
    edited_text: str | None,
    comment: str | None,
    ip_address: str | None = None,
    expected_snapshot_id: str | None = None,
    expected_stage_b_extraction_ids: list[uuid.UUID] | None = None,
    expected_stage_c_extraction_ids: list[uuid.UUID] | None = None,
) -> DraftReport:
    """
    Apply a clinician review decision. Runs as a single DB transaction:
    review_actions insert + draft_reports status update + audit_log insert
    + Stage B/C extraction lock all succeed together or all roll back (§8.3 point 3).
    """
    upload_row = (
        await db.execute(select(DraftReport.upload_id).where(DraftReport.id == draft_report_id))
    ).scalar_one_or_none()
    if upload_row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Draft report not found")

    # Lock Upload first (compatible with Stage D/E extraction_persistence lock order), then DraftReport.
    await db.execute(select(Upload.id).where(Upload.id == upload_row).with_for_update())
    result = await db.execute(select(DraftReport).where(DraftReport.id == draft_report_id).with_for_update())
    draft = result.scalar_one()

    if draft.status not in (DraftReportStatus.pending_review,):
        # Only pending_review drafts may receive a new review action — this
        # is part of not bypassing the state machine (§8.1, §20.7).
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Draft report is in status '{draft.status.value}', not pending_review; cannot re-review.",
        )

    current_b_ids = list(
        (
            await db.execute(
                select(StageBEcgExtraction.id).where(
                    StageBEcgExtraction.upload_id == draft.upload_id,
                    StageBEcgExtraction.is_current.is_(True),
                )
            )
        )
        .scalars()
        .all()
    )
    current_c_ids = list(
        (
            await db.execute(
                select(StageCCtmtExtraction.id).where(
                    StageCCtmtExtraction.upload_id == draft.upload_id,
                    StageCCtmtExtraction.is_current.is_(True),
                )
            )
        )
        .scalars()
        .all()
    )
    current_snapshot = compute_extraction_snapshot_id(current_b_ids, current_c_ids)

    # Reject any explicitly submitted run IDs that do not belong to this draft's upload.
    if expected_stage_b_extraction_ids:
        owned_b = set(
            (
                await db.execute(
                    select(StageBEcgExtraction.id).where(
                        StageBEcgExtraction.id.in_(expected_stage_b_extraction_ids),
                        StageBEcgExtraction.upload_id == draft.upload_id,
                    )
                )
            )
            .scalars()
            .all()
        )
        if owned_b != set(expected_stage_b_extraction_ids):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Submitted Stage B extraction run does not belong to this upload.",
            )
    if expected_stage_c_extraction_ids:
        owned_c = set(
            (
                await db.execute(
                    select(StageCCtmtExtraction.id).where(
                        StageCCtmtExtraction.id.in_(expected_stage_c_extraction_ids),
                        StageCCtmtExtraction.upload_id == draft.upload_id,
                    )
                )
            )
            .scalars()
            .all()
        )
        if owned_c != set(expected_stage_c_extraction_ids):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Submitted Stage C extraction run does not belong to this upload.",
            )

    new_status = _ACTION_TO_STATUS[action]
    if new_status in (DraftReportStatus.approved, DraftReportStatus.edited_and_approved):
        if current_snapshot is not None:
            if expected_snapshot_id != current_snapshot:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Displayed extraction snapshot has been superseded; reload before approving.",
                )
        elif expected_snapshot_id is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Extraction snapshot mismatch for legacy draft.",
            )

    review_record = ReviewActionRecord(
        draft_report_id=draft.id,
        reviewer_id=reviewer_id,
        action=action,
        comment=comment,
    )
    db.add(review_record)

    draft.status = new_status
    if action == ReviewActionEnum.edit_and_approve:
        draft.clinician_edits = {"edited_text": edited_text}
        draft.narrative_text = edited_text  # type: ignore[assignment]

    if new_status in (DraftReportStatus.approved, DraftReportStatus.edited_and_approved):
        draft.approved_by = reviewer_id
        draft.approved_at = datetime.now(UTC)
        draft.extraction_snapshot_id = current_snapshot
        draft.stage_b_extraction_ids = [str(x) for x in current_b_ids]
        draft.stage_c_extraction_ids = [str(x) for x in current_c_ids]
        await lock_extractions_for_review(
            db,
            draft_report_id=draft.id,
            stage_b_extraction_ids=current_b_ids,
            stage_c_extraction_ids=current_c_ids,
        )

    await write_audit_log(
        db,
        actor_id=reviewer_id,
        action=f"draft_report.{action.value}",
        resource_type="draft_report",
        resource_id=str(draft.id),
        ip_address=ip_address,
        details={
            "new_status": new_status.value,
            "extraction_snapshot_id": current_snapshot,
        },
    )

    # Single commit: review_actions + draft_reports + audit_log together.
    # If any statement fails (including the CHECK constraint), everything
    # rolls back — satisfying §8.3 point 3.
    await db.commit()
    await db.refresh(draft)
    return draft
