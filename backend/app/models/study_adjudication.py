"""Phase 13B study visit linkage and blinded clinical outcome adjudication models.

All foreign keys use ON DELETE RESTRICT so linkage, adjudication, and audit history
cannot be cascade-deleted. `clinical_adjudications` and `adjudication_reviews` are
strictly separate from `draft_reports`, `validated_cases`, and Stage B/C extractions.
"""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class StudyVisit(Base):
    """Authorized research visit with opaque ID, HMAC patient grouping, and immutable cutoff."""

    __tablename__ = "study_visits"
    __table_args__ = (
        CheckConstraint(
            "data_origin IN ('real_clinical', 'synthetic', 'public_research', 'unknown')",
            name="ck_study_visits_data_origin",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    study_visit_id: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    patient_group_token: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    data_origin: Mapped[str] = mapped_column(
        String(24), nullable=False, default="unknown", server_default=text("'unknown'")
    )
    earliest_eligible_prediction_time: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    cutoff_locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    verification_completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=text("true"))
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    archived_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    archive_reason: Mapped[str | None] = mapped_column(String(256), nullable=True)
    created_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class StudyVisitUpload(Base):
    """Authorized link between a StudyVisit and an Upload (soft-deactivated, never deleted)."""

    __tablename__ = "study_visit_uploads"
    __table_args__ = (
        Index(
            "uq_study_visit_active_upload",
            "upload_id",
            unique=True,
            postgresql_where=text("is_active"),
        ),
        CheckConstraint(
            "modality_role IN ('ecg', 'ctmt', 'paired_bundle')",
            name="ck_study_visit_uploads_modality_role",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    study_visit_pk: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("study_visits.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    upload_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("uploads.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    modality_role: Mapped[str] = mapped_column(String(24), nullable=False)
    linkage_source: Mapped[str] = mapped_column(String(64), nullable=False)
    linked_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    linked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=text("true"))
    deactivated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    deactivated_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    deactivation_reason: Mapped[str | None] = mapped_column(String(256), nullable=True)


class AdjudicationReview(Base):
    """Independent, mandatory-blinded clinician review submission for a StudyVisit."""

    __tablename__ = "adjudication_reviews"
    __table_args__ = (
        Index(
            "uq_adjudication_reviews_active_reviewer",
            "study_visit_pk",
            "target_name",
            "reviewer_id",
            unique=True,
            postgresql_where=text("is_active"),
        ),
        CheckConstraint(
            "review_role IN ('reviewer_1', 'reviewer_2', 'consensus_tiebreak')",
            name="ck_adj_reviews_role",
        ),
        CheckConstraint(
            "(review_status = 'submitted' AND proposed_outcome IN ('positive', 'negative', 'indeterminate')) "
            "OR (review_status = 'insufficient_evidence' AND proposed_outcome IS NULL)",
            name="ck_adj_reviews_status_outcome",
        ),
        CheckConstraint(
            "blinded_to_model_outputs IS TRUE AND blinded_to_index_interpretation IS TRUE",
            name="ck_adj_reviews_mandatory_blinding",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    study_visit_pk: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("study_visits.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    target_name: Mapped[str] = mapped_column(String(64), nullable=False)
    review_role: Mapped[str] = mapped_column(String(24), nullable=False)
    reviewer_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    review_status: Mapped[str] = mapped_column(String(24), nullable=False)
    proposed_outcome: Mapped[str | None] = mapped_column(String(24), nullable=True)
    outcome_provenance: Mapped[str] = mapped_column(String(64), nullable=False)
    evidence_reference_id: Mapped[str] = mapped_column(String(128), nullable=False)
    evidence_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    criteria_version: Mapped[str] = mapped_column(String(32), nullable=False)
    blinded_to_model_outputs: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    blinded_to_index_interpretation: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    submitted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=text("true"))


class ClinicalAdjudication(Base):
    """Visit-level resolved adjudication workflow state and clinical outcome."""

    __tablename__ = "clinical_adjudications"
    __table_args__ = (
        Index(
            "uq_clinical_adj_current",
            "study_visit_pk",
            "target_name",
            unique=True,
            postgresql_where=text("is_current"),
        ),
        CheckConstraint(
            "workflow_status IN ('pending', 'completed', 'insufficient_evidence')",
            name="ck_clinical_adj_workflow_status",
        ),
        CheckConstraint(
            "resolution_method IS NULL OR resolution_method IN "
            "('single_reviewer', 'dual_concordant', 'consensus_tiebreak')",
            name="ck_clinical_adj_resolution_method",
        ),
        CheckConstraint(
            "blinded_to_model_outputs IS TRUE AND blinded_to_index_interpretation IS TRUE",
            name="ck_clinical_adj_mandatory_blinding",
        ),
        CheckConstraint(
            "(workflow_status = 'completed' "
            "AND clinical_outcome IN ('positive', 'negative', 'indeterminate') "
            "AND adjudicated_at IS NOT NULL "
            "AND reviewer_id IS NOT NULL "
            "AND COALESCE(outcome_provenance, '') <> '') "
            "OR (workflow_status IN ('pending', 'insufficient_evidence') AND clinical_outcome IS NULL)",
            name="ck_clinical_adj_status_outcome_consistency",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    study_visit_pk: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("study_visits.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    target_name: Mapped[str] = mapped_column(String(64), nullable=False)
    workflow_status: Mapped[str] = mapped_column(String(24), nullable=False)
    clinical_outcome: Mapped[str | None] = mapped_column(String(24), nullable=True)
    resolution_method: Mapped[str | None] = mapped_column(String(32), nullable=True)
    conflict_detected: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    outcome_provenance: Mapped[str | None] = mapped_column(String(64), nullable=True)
    evidence_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    criteria_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    reviewer_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    blinded_to_model_outputs: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    blinded_to_index_interpretation: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    adjudicated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    is_current: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=text("true"))
    supersedes_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("clinical_adjudications.id", ondelete="RESTRICT"), nullable=True
    )
