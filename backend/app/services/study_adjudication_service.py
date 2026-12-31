"""Phase 13B Milestone 2 service: opaque study-visit linkage and immutable prediction cutoffs."""
from __future__ import annotations

import hashlib
import hmac
import secrets
import uuid
from datetime import UTC, datetime

from fastapi import HTTPException, status
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.secret_policy import MIN_DISTINCT_CHARS, MIN_JWT_CHARS, looks_like_placeholder
from app.models.enums import DataOrigin
from app.models.review import DraftReport
from app.models.study_adjudication import (
    AdjudicationReview,
    ClinicalAdjudication,
    StudyVisit,
    StudyVisitUpload,
)
from app.models.uploads import Upload
from app.schemas.study_adjudication import (
    AdjudicationSubmitRequest,
    StudyVisitCreateRequest,
    StudyVisitDeactivateLinkRequest,
    StudyVisitLinkRequest,
    StudyVisitLockCutoffRequest,
)
from app.services.audit_service import write_audit_log

_DEV_ONLY_HMAC_KEY = "dev-only-patient-token-hmac-key-not-for-prod"


def _resolve_hmac_key() -> bytes:
    settings = get_settings()
    key = settings.patient_token_hmac_key or ""
    if settings.environment != "dev":
        if (
            len(key) < MIN_JWT_CHARS
            or looks_like_placeholder(key)
            or len(set(key)) < MIN_DISTINCT_CHARS
        ):
            raise RuntimeError(
                "PATIENT_TOKEN_HMAC_KEY must be explicitly configured outside dev"
            )
        return key.encode("utf-8")
    return (key or _DEV_ONLY_HMAC_KEY).encode("utf-8")


def compute_patient_group_token(hospital_reference_key: str) -> str:
    """Compute keyed HMAC-SHA256 digest of normalized hospital_reference_key (never stored raw)."""
    norm = hospital_reference_key.strip().upper()
    if not norm:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="hospital_reference_key is required to compute patient_group_token",
        )
    return hmac.new(_resolve_hmac_key(), norm.encode("utf-8"), hashlib.sha256).hexdigest()


def _generate_study_visit_id() -> str:
    return f"SV_{secrets.token_urlsafe(12)}"


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


async def _load_visit_for_update(db: AsyncSession, study_visit_id: str) -> StudyVisit:
    visit = (
        await db.execute(
            select(StudyVisit).where(StudyVisit.study_visit_id == study_visit_id).with_for_update()
        )
    ).scalar_one_or_none()
    if visit is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Study visit not found")
    return visit


async def _validate_real_clinical_upload(
    db: AsyncSession,
    upload_id: uuid.UUID,
) -> Upload:
    upload = (await db.execute(select(Upload).where(Upload.id == upload_id))).scalar_one_or_none()
    if upload is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Upload {upload_id} not found")
    if upload.data_origin != DataOrigin.real_clinical.value:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Upload {upload_id} has data_origin={upload.data_origin!r}; only 'real_clinical' is permitted",
        )
    existing_active = (
        await db.execute(
            select(StudyVisitUpload.id).where(
                StudyVisitUpload.upload_id == upload_id,
                StudyVisitUpload.is_active.is_(True),
            )
        )
    ).scalar_one_or_none()
    if existing_active is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Upload {upload_id} is already actively linked to a study visit",
        )
    return upload


async def create_study_visit(
    db: AsyncSession,
    *,
    payload: StudyVisitCreateRequest,
    actor_id: uuid.UUID,
    ip_address: str | None = None,
) -> tuple[StudyVisit, list[StudyVisitUpload]]:
    if not payload.uploads and not payload.hospital_reference_key:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Either hospital_reference_key or at least one upload is required",
        )

    loaded_uploads: list[tuple[Upload, str, str]] = []
    tokens: set[str] = set()
    if payload.hospital_reference_key:
        tokens.add(compute_patient_group_token(payload.hospital_reference_key))

    seen_upload_ids: set[uuid.UUID] = set()
    for item in payload.uploads:
        if item.upload_id in seen_upload_ids:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Duplicate upload_id {item.upload_id} in request",
            )
        seen_upload_ids.add(item.upload_id)
        up = await _validate_real_clinical_upload(db, item.upload_id)
        tokens.add(compute_patient_group_token(up.hospital_reference_key))
        loaded_uploads.append((up, item.modality_role, item.linkage_source))

    if len(tokens) != 1:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="All linked uploads must belong to the same patient reference key",
        )

    patient_group_token = next(iter(tokens))
    visit = StudyVisit(
        id=uuid.uuid4(),
        study_visit_id=_generate_study_visit_id(),
        patient_group_token=patient_group_token,
        data_origin=DataOrigin.real_clinical.value,
        is_active=True,
        created_by=actor_id,
    )
    db.add(visit)
    await db.flush()

    links: list[StudyVisitUpload] = []
    now = datetime.now(UTC)
    for up, modality_role, linkage_source in loaded_uploads:
        link = StudyVisitUpload(
            id=uuid.uuid4(),
            study_visit_pk=visit.id,
            upload_id=up.id,
            modality_role=modality_role,
            linkage_source=linkage_source,
            linked_by=actor_id,
            linked_at=now,
            is_active=True,
        )
        db.add(link)
        links.append(link)

    await write_audit_log(
        db,
        actor_id=actor_id,
        action="study_visit.create",
        resource_type="study_visit",
        resource_id=visit.study_visit_id,
        ip_address=ip_address,
        details={
            "data_origin": visit.data_origin,
            "linked_upload_ids": [str(l.upload_id) for l in links],
        },
    )
    await db.commit()
    await db.refresh(visit)
    return visit, links


async def _collect_coi_user_ids(db: AsyncSession, visit: StudyVisit) -> set[uuid.UUID]:
    """Return user IDs disqualified from adjudicating this visit due to conflict of interest."""
    coi: set[uuid.UUID] = {visit.created_by}
    links = list(
        (
            await db.execute(
                select(StudyVisitUpload).where(StudyVisitUpload.study_visit_pk == visit.id)
            )
        )
        .scalars()
        .all()
    )
    upload_ids = [lk.upload_id for lk in links]
    for lk in links:
        coi.add(lk.linked_by)

    if upload_ids:
        uploaders = (
            await db.execute(select(Upload.uploaded_by).where(Upload.id.in_(upload_ids)))
        ).scalars().all()
        coi.update(u for u in uploaders if u is not None)

        approvers = (
            await db.execute(
                select(DraftReport.approved_by).where(
                    DraftReport.upload_id.in_(upload_ids),
                    DraftReport.approved_by.is_not(None),
                )
            )
        ).scalars().all()
        coi.update(a for a in approvers if a is not None)
    return coi


async def get_blinded_adjudication_queue(
    db: AsyncSession,
    *,
    reviewer_id: uuid.UUID,
    target_name: str = "post_test_ischemia_v1",
) -> list[dict]:
    """Return active real_clinical cutoff-locked visits awaiting this clinician's blinded review."""
    visits = list(
        (
            await db.execute(
                select(StudyVisit)
                .where(
                    StudyVisit.is_active.is_(True),
                    StudyVisit.data_origin == DataOrigin.real_clinical.value,
                    StudyVisit.earliest_eligible_prediction_time.is_not(None),
                )
                .order_by(StudyVisit.earliest_eligible_prediction_time.asc())
            )
        )
        .scalars()
        .all()
    )

    queue: list[dict] = []
    for v in visits:
        cur_adj = (
            await db.execute(
                select(ClinicalAdjudication).where(
                    ClinicalAdjudication.study_visit_pk == v.id,
                    ClinicalAdjudication.target_name == target_name,
                    ClinicalAdjudication.is_current.is_(True),
                )
            )
        ).scalar_one_or_none()
        wf_status = cur_adj.workflow_status if cur_adj is not None else "pending"
        if wf_status != "pending":
            continue

        coi = await _collect_coi_user_ids(db, v)
        if reviewer_id in coi:
            continue

        active_reviews = list(
            (
                await db.execute(
                    select(AdjudicationReview).where(
                        AdjudicationReview.study_visit_pk == v.id,
                        AdjudicationReview.target_name == target_name,
                        AdjudicationReview.is_active.is_(True),
                    )
                )
            )
            .scalars()
            .all()
        )
        if any(r.reviewer_id == reviewer_id for r in active_reviews):
            continue

        n_rev = len(active_reviews)
        conflict = bool(cur_adj.conflict_detected) if cur_adj is not None else False
        if n_rev == 0:
            role = "reviewer_1"
        elif n_rev == 1:
            role = "reviewer_2"
        elif n_rev == 2 and conflict:
            role = "consensus_tiebreak"
        else:
            continue

        queue.append(
            {
                "study_visit_id": v.study_visit_id,
                "target_name": target_name,
                "workflow_status": wf_status,
                "conflict_detected": conflict,
                "earliest_eligible_prediction_time": v.earliest_eligible_prediction_time,
                "active_review_count": n_rev,
                "eligible_review_role": role,
            }
        )
    return queue


async def submit_blinded_adjudication(
    db: AsyncSession,
    *,
    study_visit_id: str,
    payload: AdjudicationSubmitRequest,
    reviewer_id: uuid.UUID,
    ip_address: str | None = None,
) -> tuple[StudyVisit, AdjudicationReview, ClinicalAdjudication]:
    """Record an independent blinded clinician review and advance dual-review/consensus state."""
    if payload.review_status == "submitted" and payload.proposed_outcome is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="proposed_outcome is required when review_status is 'submitted'",
        )
    if payload.review_status == "insufficient_evidence" and payload.proposed_outcome is not None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="proposed_outcome must be null when review_status is 'insufficient_evidence'",
        )

    visit = await _load_visit_for_update(db, study_visit_id)
    if not visit.is_active:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Archived study visit cannot be adjudicated")
    if visit.data_origin != DataOrigin.real_clinical.value:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Only real_clinical study visits may be adjudicated",
        )
    if visit.earliest_eligible_prediction_time is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Prediction cutoff must be locked before clinical adjudication",
        )

    coi = await _collect_coi_user_ids(db, visit)
    if reviewer_id in coi:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Conflict of interest: visit creators, uploaders, linkers, and DraftReport approvers cannot adjudicate",
        )

    cur_adj = (
        await db.execute(
            select(ClinicalAdjudication)
            .where(
                ClinicalAdjudication.study_visit_pk == visit.id,
                ClinicalAdjudication.target_name == payload.target_name,
                ClinicalAdjudication.is_current.is_(True),
            )
            .with_for_update()
        )
    ).scalar_one_or_none()

    active_reviews = list(
        (
            await db.execute(
                select(AdjudicationReview)
                .where(
                    AdjudicationReview.study_visit_pk == visit.id,
                    AdjudicationReview.target_name == payload.target_name,
                    AdjudicationReview.is_active.is_(True),
                )
                .order_by(AdjudicationReview.submitted_at.asc())
            )
        )
        .scalars()
        .all()
    )

    if any(r.reviewer_id == reviewer_id for r in active_reviews):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Clinician has already submitted an active review for this visit and target",
        )

    n_rev = len(active_reviews)
    if cur_adj is not None and cur_adj.workflow_status != "pending":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Adjudication is already terminal ({cur_adj.workflow_status})",
        )

    if n_rev == 0:
        review_role = "reviewer_1"
    elif n_rev == 1:
        review_role = "reviewer_2"
    elif n_rev == 2 and cur_adj is not None and cur_adj.conflict_detected:
        review_role = "consensus_tiebreak"
    else:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Adjudication review slots are already filled",
        )

    now = datetime.now(UTC)
    ev_date = _ensure_utc(payload.evidence_date) if payload.evidence_date else None

    review = AdjudicationReview(
        id=uuid.uuid4(),
        study_visit_pk=visit.id,
        target_name=payload.target_name,
        review_role=review_role,
        reviewer_id=reviewer_id,
        review_status=payload.review_status,
        proposed_outcome=payload.proposed_outcome,
        outcome_provenance=payload.outcome_provenance.strip(),
        evidence_reference_id=payload.evidence_reference_id.strip(),
        evidence_date=ev_date,
        criteria_version=payload.criteria_version.strip(),
        blinded_to_model_outputs=True,
        blinded_to_index_interpretation=True,
        submitted_at=now,
        is_active=True,
    )
    db.add(review)
    await db.flush()

    # Determine next visit-level ClinicalAdjudication state
    if review_role == "reviewer_1":
        new_wf = "pending"
        new_outcome = None
        res_method = None
        conflict = False
        prov = None
        ev_d = None
        crit = None
        res_rev = None
        adj_at = None
    elif review_role == "reviewer_2":
        r1 = active_reviews[0]
        if r1.review_status == "submitted" and review.review_status == "submitted" and r1.proposed_outcome == review.proposed_outcome:
            new_wf = "completed"
            new_outcome = review.proposed_outcome
            res_method = "dual_concordant"
            conflict = False
            prov = review.outcome_provenance
            ev_d = ev_date or r1.evidence_date
            crit = review.criteria_version
            res_rev = reviewer_id
            adj_at = now
        elif r1.review_status == "insufficient_evidence" and review.review_status == "insufficient_evidence":
            new_wf = "insufficient_evidence"
            new_outcome = None
            res_method = "dual_concordant"
            conflict = False
            prov = review.outcome_provenance
            ev_d = None
            crit = review.criteria_version
            res_rev = reviewer_id
            adj_at = now
        else:
            new_wf = "pending"
            new_outcome = None
            res_method = None
            conflict = True
            prov = None
            ev_d = None
            crit = None
            res_rev = None
            adj_at = None
    else:  # consensus_tiebreak
        if review.review_status == "submitted":
            new_wf = "completed"
            new_outcome = review.proposed_outcome
        else:
            new_wf = "insufficient_evidence"
            new_outcome = None
        res_method = "consensus_tiebreak"
        conflict = True
        prov = review.outcome_provenance
        ev_d = ev_date
        crit = review.criteria_version
        res_rev = reviewer_id
        adj_at = now

    supersedes_id = cur_adj.id if cur_adj is not None else None
    if cur_adj is not None:
        await db.execute(
            update(ClinicalAdjudication)
            .where(ClinicalAdjudication.id == cur_adj.id)
            .values(is_current=False)
        )
        await db.flush()

    new_adj = ClinicalAdjudication(
        id=uuid.uuid4(),
        study_visit_pk=visit.id,
        target_name=payload.target_name,
        workflow_status=new_wf,
        clinical_outcome=new_outcome,
        resolution_method=res_method,
        conflict_detected=conflict,
        outcome_provenance=prov,
        evidence_date=ev_d,
        criteria_version=crit,
        reviewer_id=res_rev,
        blinded_to_model_outputs=True,
        blinded_to_index_interpretation=True,
        adjudicated_at=adj_at,
        is_current=True,
        supersedes_id=supersedes_id,
    )
    db.add(new_adj)
    await db.flush()

    await write_audit_log(
        db,
        actor_id=reviewer_id,
        action="adjudication.review_submitted",
        resource_type="study_visit",
        resource_id=visit.study_visit_id,
        ip_address=ip_address,
        details={
            "review_id": str(review.id),
            "target_name": payload.target_name,
            "review_role": review_role,
            "review_status": payload.review_status,
            "criteria_version": review.criteria_version,
            "workflow_status": new_wf,
            "conflict_detected": conflict,
            "resolution_method": res_method,
        },
    )
    await db.commit()
    await db.refresh(review)
    await db.refresh(new_adj)
    return visit, review, new_adj


async def link_upload_to_visit(
    db: AsyncSession,
    *,
    study_visit_id: str,
    payload: StudyVisitLinkRequest,
    actor_id: uuid.UUID,
    ip_address: str | None = None,
) -> StudyVisitUpload:
    visit = await _load_visit_for_update(db, study_visit_id)
    if not visit.is_active:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Archived study visit cannot be modified")
    if visit.earliest_eligible_prediction_time is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cutoff-locked study visit cannot accept new upload links",
        )
    if visit.data_origin != DataOrigin.real_clinical.value:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Only real_clinical study visits may be linked",
        )

    up = await _validate_real_clinical_upload(db, payload.upload_id)
    up_token = compute_patient_group_token(up.hospital_reference_key)
    if up_token != visit.patient_group_token:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Upload patient_group_token does not match study visit",
        )

    link = StudyVisitUpload(
        id=uuid.uuid4(),
        study_visit_pk=visit.id,
        upload_id=up.id,
        modality_role=payload.modality_role,
        linkage_source=payload.linkage_source,
        linked_by=actor_id,
        linked_at=datetime.now(UTC),
        is_active=True,
    )
    db.add(link)
    await db.flush()
    await write_audit_log(
        db,
        actor_id=actor_id,
        action="study_visit.link_upload",
        resource_type="study_visit",
        resource_id=visit.study_visit_id,
        ip_address=ip_address,
        details={
            "link_id": str(link.id),
            "upload_id": str(up.id),
            "modality_role": payload.modality_role,
            "linkage_source": payload.linkage_source,
        },
    )
    await db.commit()
    await db.refresh(link)
    return link


async def deactivate_visit_link(
    db: AsyncSession,
    *,
    study_visit_id: str,
    link_id: uuid.UUID,
    payload: StudyVisitDeactivateLinkRequest,
    actor_id: uuid.UUID,
    ip_address: str | None = None,
) -> StudyVisitUpload:
    visit = await _load_visit_for_update(db, study_visit_id)
    if not visit.is_active:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Archived study visit cannot be modified")
    if visit.earliest_eligible_prediction_time is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cutoff-locked study visit links cannot be deactivated",
        )

    link = (
        await db.execute(
            select(StudyVisitUpload)
            .where(StudyVisitUpload.id == link_id, StudyVisitUpload.study_visit_pk == visit.id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if link is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Study visit link not found")
    if not link.is_active:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Study visit link is already deactivated")

    link.is_active = False
    link.deactivated_at = datetime.now(UTC)
    link.deactivated_by = actor_id
    link.deactivation_reason = payload.deactivation_reason

    await write_audit_log(
        db,
        actor_id=actor_id,
        action="study_visit.deactivate_link",
        resource_type="study_visit",
        resource_id=visit.study_visit_id,
        ip_address=ip_address,
        details={
            "link_id": str(link.id),
            "upload_id": str(link.upload_id),
            "reason": payload.deactivation_reason,
        },
    )
    await db.commit()
    await db.refresh(link)
    return link


async def lock_visit_cutoff(
    db: AsyncSession,
    *,
    study_visit_id: str,
    payload: StudyVisitLockCutoffRequest,
    actor_id: uuid.UUID,
    ip_address: str | None = None,
) -> StudyVisit:
    visit = await _load_visit_for_update(db, study_visit_id)
    if not visit.is_active:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Archived study visit cannot be locked")
    if visit.earliest_eligible_prediction_time is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="earliest_eligible_prediction_time is already locked and immutable",
        )

    active_links = list(
        (
            await db.execute(
                select(StudyVisitUpload).where(
                    StudyVisitUpload.study_visit_pk == visit.id,
                    StudyVisitUpload.is_active.is_(True),
                )
            )
        )
        .scalars()
        .all()
    )
    if not active_links:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Cannot lock prediction cutoff without at least one active linked upload",
        )

    now = datetime.now(UTC)
    ver_at = _ensure_utc(payload.verification_completed_at) if payload.verification_completed_at else now
    cutoff = _ensure_utc(payload.earliest_eligible_prediction_time) if payload.earliest_eligible_prediction_time else ver_at
    if cutoff < ver_at:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="earliest_eligible_prediction_time cannot precede verification_completed_at",
        )
    latest_link = max(_ensure_utc(lk.linked_at) for lk in active_links)
    if cutoff < latest_link:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="earliest_eligible_prediction_time cannot precede active upload linkage timestamps",
        )

    visit.verification_completed_at = ver_at
    visit.earliest_eligible_prediction_time = cutoff
    visit.cutoff_locked_at = now

    await write_audit_log(
        db,
        actor_id=actor_id,
        action="study_visit.lock_cutoff",
        resource_type="study_visit",
        resource_id=visit.study_visit_id,
        ip_address=ip_address,
        details={
            "earliest_eligible_prediction_time": cutoff.isoformat(),
            "verification_completed_at": ver_at.isoformat(),
            "active_upload_count": len(active_links),
        },
    )
    await db.commit()
    await db.refresh(visit)
    return visit


async def get_study_visit(
    db: AsyncSession,
    *,
    study_visit_id: str,
) -> tuple[StudyVisit, list[StudyVisitUpload]]:
    visit = (
        await db.execute(select(StudyVisit).where(StudyVisit.study_visit_id == study_visit_id))
    ).scalar_one_or_none()
    if visit is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Study visit not found")
    links = list(
        (
            await db.execute(
                select(StudyVisitUpload)
                .where(StudyVisitUpload.study_visit_pk == visit.id)
                .order_by(StudyVisitUpload.linked_at.asc())
            )
        )
        .scalars()
        .all()
    )
    return visit, links


async def _collect_coi_user_ids(db: AsyncSession, visit: StudyVisit) -> set[uuid.UUID]:
    """Return user IDs disqualified from adjudicating this visit due to conflict of interest."""
    coi: set[uuid.UUID] = {visit.created_by}
    links = list(
        (
            await db.execute(
                select(StudyVisitUpload).where(StudyVisitUpload.study_visit_pk == visit.id)
            )
        )
        .scalars()
        .all()
    )
    upload_ids = [lk.upload_id for lk in links]
    for lk in links:
        coi.add(lk.linked_by)

    if upload_ids:
        uploaders = (
            await db.execute(select(Upload.uploaded_by).where(Upload.id.in_(upload_ids)))
        ).scalars().all()
        coi.update(u for u in uploaders if u is not None)

        approvers = (
            await db.execute(
                select(DraftReport.approved_by).where(
                    DraftReport.upload_id.in_(upload_ids),
                    DraftReport.approved_by.is_not(None),
                )
            )
        ).scalars().all()
        coi.update(a for a in approvers if a is not None)
    return coi


async def get_blinded_adjudication_queue(
    db: AsyncSession,
    *,
    reviewer_id: uuid.UUID,
    target_name: str = "post_test_ischemia_v1",
) -> list[dict]:
    """Return active real_clinical cutoff-locked visits awaiting this clinician's blinded review."""
    visits = list(
        (
            await db.execute(
                select(StudyVisit)
                .where(
                    StudyVisit.is_active.is_(True),
                    StudyVisit.data_origin == DataOrigin.real_clinical.value,
                    StudyVisit.earliest_eligible_prediction_time.is_not(None),
                )
                .order_by(StudyVisit.earliest_eligible_prediction_time.asc())
            )
        )
        .scalars()
        .all()
    )

    queue: list[dict] = []
    for v in visits:
        cur_adj = (
            await db.execute(
                select(ClinicalAdjudication).where(
                    ClinicalAdjudication.study_visit_pk == v.id,
                    ClinicalAdjudication.target_name == target_name,
                    ClinicalAdjudication.is_current.is_(True),
                )
            )
        ).scalar_one_or_none()
        wf_status = cur_adj.workflow_status if cur_adj is not None else "pending"
        if wf_status != "pending":
            continue

        coi = await _collect_coi_user_ids(db, v)
        if reviewer_id in coi:
            continue

        active_reviews = list(
            (
                await db.execute(
                    select(AdjudicationReview).where(
                        AdjudicationReview.study_visit_pk == v.id,
                        AdjudicationReview.target_name == target_name,
                        AdjudicationReview.is_active.is_(True),
                    )
                )
            )
            .scalars()
            .all()
        )
        if any(r.reviewer_id == reviewer_id for r in active_reviews):
            continue

        n_rev = len(active_reviews)
        conflict = bool(cur_adj.conflict_detected) if cur_adj is not None else False
        if n_rev == 0:
            role = "reviewer_1"
        elif n_rev == 1:
            role = "reviewer_2"
        elif n_rev == 2 and conflict:
            role = "consensus_tiebreak"
        else:
            continue

        queue.append(
            {
                "study_visit_id": v.study_visit_id,
                "target_name": target_name,
                "workflow_status": wf_status,
                "conflict_detected": conflict,
                "earliest_eligible_prediction_time": v.earliest_eligible_prediction_time,
                "active_review_count": n_rev,
                "eligible_review_role": role,
            }
        )
    return queue


async def submit_blinded_adjudication(
    db: AsyncSession,
    *,
    study_visit_id: str,
    payload: AdjudicationSubmitRequest,
    reviewer_id: uuid.UUID,
    ip_address: str | None = None,
) -> tuple[StudyVisit, AdjudicationReview, ClinicalAdjudication]:
    """Record an independent blinded clinician review and advance dual-review/consensus state."""
    if payload.review_status == "submitted" and payload.proposed_outcome is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="proposed_outcome is required when review_status is 'submitted'",
        )
    if payload.review_status == "insufficient_evidence" and payload.proposed_outcome is not None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="proposed_outcome must be null when review_status is 'insufficient_evidence'",
        )

    visit = await _load_visit_for_update(db, study_visit_id)
    if not visit.is_active:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Archived study visit cannot be adjudicated")
    if visit.data_origin != DataOrigin.real_clinical.value:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Only real_clinical study visits may be adjudicated",
        )
    if visit.earliest_eligible_prediction_time is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Prediction cutoff must be locked before clinical adjudication",
        )

    coi = await _collect_coi_user_ids(db, visit)
    if reviewer_id in coi:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Conflict of interest: visit creators, uploaders, linkers, and DraftReport approvers cannot adjudicate",
        )

    cur_adj = (
        await db.execute(
            select(ClinicalAdjudication)
            .where(
                ClinicalAdjudication.study_visit_pk == visit.id,
                ClinicalAdjudication.target_name == payload.target_name,
                ClinicalAdjudication.is_current.is_(True),
            )
            .with_for_update()
        )
    ).scalar_one_or_none()

    active_reviews = list(
        (
            await db.execute(
                select(AdjudicationReview)
                .where(
                    AdjudicationReview.study_visit_pk == visit.id,
                    AdjudicationReview.target_name == payload.target_name,
                    AdjudicationReview.is_active.is_(True),
                )
                .order_by(AdjudicationReview.submitted_at.asc())
            )
        )
        .scalars()
        .all()
    )

    if any(r.reviewer_id == reviewer_id for r in active_reviews):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Clinician has already submitted an active review for this visit and target",
        )

    n_rev = len(active_reviews)
    if cur_adj is not None and cur_adj.workflow_status != "pending":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Adjudication is already terminal ({cur_adj.workflow_status})",
        )

    if n_rev == 0:
        review_role = "reviewer_1"
    elif n_rev == 1:
        review_role = "reviewer_2"
    elif n_rev == 2 and cur_adj is not None and cur_adj.conflict_detected:
        review_role = "consensus_tiebreak"
    else:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Adjudication review slots are already filled",
        )

    now = datetime.now(UTC)
    ev_date = _ensure_utc(payload.evidence_date) if payload.evidence_date else None

    review = AdjudicationReview(
        id=uuid.uuid4(),
        study_visit_pk=visit.id,
        target_name=payload.target_name,
        review_role=review_role,
        reviewer_id=reviewer_id,
        review_status=payload.review_status,
        proposed_outcome=payload.proposed_outcome,
        outcome_provenance=payload.outcome_provenance.strip(),
        evidence_reference_id=payload.evidence_reference_id.strip(),
        evidence_date=ev_date,
        criteria_version=payload.criteria_version.strip(),
        blinded_to_model_outputs=True,
        blinded_to_index_interpretation=True,
        submitted_at=now,
        is_active=True,
    )
    db.add(review)
    await db.flush()

    # Determine next visit-level ClinicalAdjudication state
    if review_role == "reviewer_1":
        new_wf = "pending"
        new_outcome = None
        res_method = None
        conflict = False
        prov = None
        ev_d = None
        crit = None
        res_rev = None
        adj_at = None
    elif review_role == "reviewer_2":
        r1 = active_reviews[0]
        if r1.review_status == "submitted" and review.review_status == "submitted" and r1.proposed_outcome == review.proposed_outcome:
            new_wf = "completed"
            new_outcome = review.proposed_outcome
            res_method = "dual_concordant"
            conflict = False
            prov = review.outcome_provenance
            ev_d = ev_date or r1.evidence_date
            crit = review.criteria_version
            res_rev = reviewer_id
            adj_at = now
        elif r1.review_status == "insufficient_evidence" and review.review_status == "insufficient_evidence":
            new_wf = "insufficient_evidence"
            new_outcome = None
            res_method = "dual_concordant"
            conflict = False
            prov = review.outcome_provenance
            ev_d = None
            crit = review.criteria_version
            res_rev = reviewer_id
            adj_at = now
        else:
            new_wf = "pending"
            new_outcome = None
            res_method = None
            conflict = True
            prov = None
            ev_d = None
            crit = None
            res_rev = None
            adj_at = None
    else:  # consensus_tiebreak
        if review.review_status == "submitted":
            new_wf = "completed"
            new_outcome = review.proposed_outcome
        else:
            new_wf = "insufficient_evidence"
            new_outcome = None
        res_method = "consensus_tiebreak"
        conflict = True
        prov = review.outcome_provenance
        ev_d = ev_date
        crit = review.criteria_version
        res_rev = reviewer_id
        adj_at = now

    supersedes_id = cur_adj.id if cur_adj is not None else None
    if cur_adj is not None:
        await db.execute(
            update(ClinicalAdjudication)
            .where(ClinicalAdjudication.id == cur_adj.id)
            .values(is_current=False)
        )
        await db.flush()

    new_adj = ClinicalAdjudication(
        id=uuid.uuid4(),
        study_visit_pk=visit.id,
        target_name=payload.target_name,
        workflow_status=new_wf,
        clinical_outcome=new_outcome,
        resolution_method=res_method,
        conflict_detected=conflict,
        outcome_provenance=prov,
        evidence_date=ev_d,
        criteria_version=crit,
        reviewer_id=res_rev,
        blinded_to_model_outputs=True,
        blinded_to_index_interpretation=True,
        adjudicated_at=adj_at,
        is_current=True,
        supersedes_id=supersedes_id,
    )
    db.add(new_adj)
    await db.flush()

    await write_audit_log(
        db,
        actor_id=reviewer_id,
        action="adjudication.review_submitted",
        resource_type="study_visit",
        resource_id=visit.study_visit_id,
        ip_address=ip_address,
        details={
            "review_id": str(review.id),
            "target_name": payload.target_name,
            "review_role": review_role,
            "review_status": payload.review_status,
            "criteria_version": review.criteria_version,
            "workflow_status": new_wf,
            "conflict_detected": conflict,
            "resolution_method": res_method,
        },
    )
    await db.commit()
    await db.refresh(review)
    await db.refresh(new_adj)
    return visit, review, new_adj
