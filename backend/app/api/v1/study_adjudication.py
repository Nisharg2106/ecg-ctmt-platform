"""Phase 13B Milestone 2 API routes: opaque study visits and secure upload linkage."""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import CurrentUser, require_role
from app.models.base import get_db
from app.schemas.study_adjudication import (
    AdjudicationReviewRead,
    AdjudicationSubmitRequest,
    AdjudicationSubmitResponse,
    BlindedAdjudicationQueueItem,
    ClinicalAdjudicationRead,
    StudyVisitCreateRequest,
    StudyVisitDeactivateLinkRequest,
    StudyVisitLinkRequest,
    StudyVisitLockCutoffRequest,
    StudyVisitRead,
    StudyVisitUploadRead,
)
from app.services.study_adjudication_service import (
    create_study_visit,
    deactivate_visit_link,
    get_blinded_adjudication_queue,
    get_study_visit,
    link_upload_to_visit,
    lock_visit_cutoff,
    submit_blinded_adjudication,
)

router = APIRouter(prefix="/study-visits", tags=["study-visits"])
adjudication_router = APIRouter(prefix="/adjudication", tags=["adjudication"])
_LINKAGE_ROLES = require_role("clinician", "admin")
_ADJUDICATOR_ROLE = require_role("clinician")


def _to_visit_read(visit, links) -> StudyVisitRead:
    return StudyVisitRead(
        id=visit.id,
        study_visit_id=visit.study_visit_id,
        patient_group_token=visit.patient_group_token,
        data_origin=visit.data_origin,
        earliest_eligible_prediction_time=visit.earliest_eligible_prediction_time,
        cutoff_locked_at=visit.cutoff_locked_at,
        verification_completed_at=visit.verification_completed_at,
        is_active=visit.is_active,
        created_by=visit.created_by,
        created_at=visit.created_at,
        links=[StudyVisitUploadRead.model_validate(lk) for lk in links],
    )


@router.post("", response_model=StudyVisitRead, status_code=status.HTTP_201_CREATED)
async def create_visit_endpoint(
    body: StudyVisitCreateRequest,
    request: Request,
    user: CurrentUser = Depends(_LINKAGE_ROLES),
    db: AsyncSession = Depends(get_db),
):
    visit, links = await create_study_visit(
        db,
        payload=body,
        actor_id=user.id,
        ip_address=request.client.host if request.client else None,
    )
    return _to_visit_read(visit, links)


@router.get("/{study_visit_id}", response_model=StudyVisitRead)
async def get_visit_endpoint(
    study_visit_id: str,
    _: CurrentUser = Depends(_LINKAGE_ROLES),
    db: AsyncSession = Depends(get_db),
):
    visit, links = await get_study_visit(db, study_visit_id=study_visit_id)
    return _to_visit_read(visit, links)


@router.post("/{study_visit_id}/adjudicate", response_model=AdjudicationSubmitResponse)
async def submit_adjudication_endpoint(
    study_visit_id: str,
    body: AdjudicationSubmitRequest,
    request: Request,
    user: CurrentUser = Depends(_ADJUDICATOR_ROLE),
    db: AsyncSession = Depends(get_db),
):
    visit, review, adj = await submit_blinded_adjudication(
        db,
        study_visit_id=study_visit_id,
        payload=body,
        reviewer_id=user.id,
        ip_address=request.client.host if request.client else None,
    )
    return AdjudicationSubmitResponse(
        study_visit_id=visit.study_visit_id,
        review=AdjudicationReviewRead.model_validate(review),
        adjudication=ClinicalAdjudicationRead.model_validate(adj),
    )


@adjudication_router.get("/queue", response_model=list[BlindedAdjudicationQueueItem])
async def blinded_adjudication_queue_endpoint(
    target_name: str = "post_test_ischemia_v1",
    user: CurrentUser = Depends(_ADJUDICATOR_ROLE),
    db: AsyncSession = Depends(get_db),
):
    """Blinded adjudication queue: never exposes model predictions, DraftReport text, or ValidatedCase labels."""
    return await get_blinded_adjudication_queue(
        db,
        reviewer_id=user.id,
        target_name=target_name,
    )


@router.post("/{study_visit_id}/links", response_model=StudyVisitUploadRead, status_code=status.HTTP_201_CREATED)
async def link_upload_endpoint(
    study_visit_id: str,
    body: StudyVisitLinkRequest,
    request: Request,
    user: CurrentUser = Depends(_LINKAGE_ROLES),
    db: AsyncSession = Depends(get_db),
):
    link = await link_upload_to_visit(
        db,
        study_visit_id=study_visit_id,
        payload=body,
        actor_id=user.id,
        ip_address=request.client.host if request.client else None,
    )
    return StudyVisitUploadRead.model_validate(link)


@router.post("/{study_visit_id}/links/{link_id}/deactivate", response_model=StudyVisitUploadRead)
async def deactivate_link_endpoint(
    study_visit_id: str,
    link_id: uuid.UUID,
    body: StudyVisitDeactivateLinkRequest,
    request: Request,
    user: CurrentUser = Depends(_LINKAGE_ROLES),
    db: AsyncSession = Depends(get_db),
):
    link = await deactivate_visit_link(
        db,
        study_visit_id=study_visit_id,
        link_id=link_id,
        payload=body,
        actor_id=user.id,
        ip_address=request.client.host if request.client else None,
    )
    return StudyVisitUploadRead.model_validate(link)


@router.post("/{study_visit_id}/cutoff", response_model=StudyVisitRead)
async def lock_cutoff_endpoint(
    study_visit_id: str,
    body: StudyVisitLockCutoffRequest,
    request: Request,
    user: CurrentUser = Depends(_LINKAGE_ROLES),
    db: AsyncSession = Depends(get_db),
):
    await lock_visit_cutoff(
        db,
        study_visit_id=study_visit_id,
        payload=body,
        actor_id=user.id,
        ip_address=request.client.host if request.client else None,
    )
    visit, links = await get_study_visit(db, study_visit_id=study_visit_id)
    return _to_visit_read(visit, links)


@router.post("/{study_visit_id}/adjudicate", response_model=AdjudicationSubmitResponse)
async def submit_adjudication_endpoint(
    study_visit_id: str,
    body: AdjudicationSubmitRequest,
    request: Request,
    user: CurrentUser = Depends(_ADJUDICATOR_ROLE),
    db: AsyncSession = Depends(get_db),
):
    visit, review, adj = await submit_blinded_adjudication(
        db,
        study_visit_id=study_visit_id,
        payload=body,
        reviewer_id=user.id,
        ip_address=request.client.host if request.client else None,
    )
    return AdjudicationSubmitResponse(
        study_visit_id=visit.study_visit_id,
        review=AdjudicationReviewRead.model_validate(review),
        adjudication=ClinicalAdjudicationRead.model_validate(adj),
    )


@adjudication_router.get("/queue", response_model=list[BlindedAdjudicationQueueItem])
async def blinded_adjudication_queue_endpoint(
    target_name: str = "post_test_ischemia_v1",
    user: CurrentUser = Depends(_ADJUDICATOR_ROLE),
    db: AsyncSession = Depends(get_db),
):
    """Blinded adjudication queue: never exposes model predictions, DraftReport text, or ValidatedCase labels."""
    return await get_blinded_adjudication_queue(
        db,
        reviewer_id=user.id,
        target_name=target_name,
    )
