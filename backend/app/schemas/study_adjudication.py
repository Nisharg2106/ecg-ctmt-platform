"""Pydantic schemas for Phase 13B Milestone 2 (Study Visits & Secure Linkage)."""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


ModalityRole = Literal["ecg", "ctmt", "paired_bundle"]


class StudyVisitUploadItem(BaseModel):
    upload_id: uuid.UUID
    modality_role: ModalityRole
    linkage_source: str = Field(min_length=1, max_length=64)


class StudyVisitCreateRequest(BaseModel):
    hospital_reference_key: str | None = Field(default=None, min_length=1, max_length=128)
    uploads: list[StudyVisitUploadItem] = Field(default_factory=list)


class StudyVisitLinkRequest(BaseModel):
    upload_id: uuid.UUID
    modality_role: ModalityRole
    linkage_source: str = Field(min_length=1, max_length=64)


class StudyVisitDeactivateLinkRequest(BaseModel):
    deactivation_reason: str = Field(min_length=3, max_length=256)


class StudyVisitLockCutoffRequest(BaseModel):
    verification_completed_at: datetime | None = None
    earliest_eligible_prediction_time: datetime | None = None


class StudyVisitUploadRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    upload_id: uuid.UUID
    modality_role: str
    linkage_source: str
    linked_by: uuid.UUID
    linked_at: datetime
    is_active: bool
    deactivated_at: datetime | None = None
    deactivation_reason: str | None = None


class StudyVisitRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    study_visit_id: str
    patient_group_token: str
    data_origin: str
    earliest_eligible_prediction_time: datetime | None = None
    cutoff_locked_at: datetime | None = None
    verification_completed_at: datetime | None = None
    is_active: bool
    created_by: uuid.UUID
    created_at: datetime
    links: list[StudyVisitUploadRead] = Field(default_factory=list)


AdjudicationReviewStatus = Literal["submitted", "insufficient_evidence"]
ClinicalOutcomeValue = Literal["positive", "negative", "indeterminate"]


class AdjudicationSubmitRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_name: str = Field(default="post_test_ischemia_v1", min_length=1, max_length=64)
    review_status: AdjudicationReviewStatus
    proposed_outcome: ClinicalOutcomeValue | None = None
    outcome_provenance: str = Field(min_length=2, max_length=64)
    evidence_reference_id: str = Field(min_length=2, max_length=128)
    evidence_date: datetime | None = None
    criteria_version: str = Field(min_length=1, max_length=32)


class AdjudicationReviewRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    target_name: str
    review_role: str
    reviewer_id: uuid.UUID
    review_status: str
    proposed_outcome: str | None = None
    outcome_provenance: str
    evidence_reference_id: str
    evidence_date: datetime | None = None
    criteria_version: str
    blinded_to_model_outputs: bool
    blinded_to_index_interpretation: bool
    submitted_at: datetime
    is_active: bool


class ClinicalAdjudicationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    target_name: str
    workflow_status: str
    clinical_outcome: str | None = None
    resolution_method: str | None = None
    conflict_detected: bool
    outcome_provenance: str | None = None
    evidence_date: datetime | None = None
    criteria_version: str | None = None
    reviewer_id: uuid.UUID | None = None
    blinded_to_model_outputs: bool
    blinded_to_index_interpretation: bool
    adjudicated_at: datetime | None = None
    is_current: bool
    supersedes_id: uuid.UUID | None = None


class BlindedAdjudicationQueueItem(BaseModel):
    study_visit_id: str
    target_name: str
    workflow_status: str
    conflict_detected: bool
    earliest_eligible_prediction_time: datetime
    active_review_count: int
    eligible_review_role: str


class AdjudicationSubmitResponse(BaseModel):
    study_visit_id: str
    review: AdjudicationReviewRead
    adjudication: ClinicalAdjudicationRead
