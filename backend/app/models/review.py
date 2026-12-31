import uuid
from datetime import datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import ARRAY, CheckConstraint, DateTime, Enum, ForeignKey, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base
from app.models.enums import DraftReportStatus
from app.models.enums import ReviewAction as ReviewActionEnum

# Embedding dimensionality for the clinical sentence-transformer checkpoint (§13.1).
# Kept as a module constant so ml/rag code and this schema never drift apart.
EMBEDDING_DIM = 768


class DraftReport(Base):
    """
    The hard-gate table (§8.3). DB-level invariant: a row may only carry a
    non-null `approved_by`/`approved_at` pair when status is `approved` or
    `edited_and_approved` — enforced by CHECK constraint below, not just
    application logic. The *only* code path permitted to set these fields
    is the review service backing `POST /draft-reports/{id}/review`
    (see app/services/review_service.py).
    """

    __tablename__ = "draft_reports"
    __table_args__ = (
        CheckConstraint(
            "(status IN ('approved', 'edited_and_approved') AND approved_by IS NOT NULL "
            "AND approved_at IS NOT NULL) OR "
            "(status NOT IN ('approved', 'edited_and_approved'))",
            name="ck_draft_reports_approval_requires_approver",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    upload_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("uploads.id"), nullable=False)
    narrative_text: Mapped[str] = mapped_column(Text, nullable=False)
    retrieved_case_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(UUID(as_uuid=True)), default=list)
    generation_model_version_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("model_versions.id"), nullable=True
    )
    status: Mapped[DraftReportStatus] = mapped_column(
        Enum(DraftReportStatus, name="draft_report_status"), default=DraftReportStatus.pending_review
    )
    requires_manual_review: Mapped[bool] = mapped_column(default=False)  # §8.2
    extraction_snapshot_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    stage_b_extraction_ids: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    stage_c_extraction_ids: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    clinician_edits: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    approved_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ReviewActionRecord(Base):
    """Every approve/reject/edit_and_approve action, immutable once written."""

    __tablename__ = "review_actions"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    draft_report_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("draft_reports.id"), nullable=False
    )
    reviewer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    action: Mapped[ReviewActionEnum] = mapped_column(Enum(ReviewActionEnum, name="review_action"))
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)


class ValidatedCase(Base):
    """RAG retrieval corpus. Only clinician-approved reports ever enter this
    table (§13.1) — enforced in app/services/rag_service.py, which checks
    source_report_id.status before insert; never populated by a trigger
    that could be bypassed by direct writes elsewhere in the codebase."""

    __tablename__ = "validated_cases"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    source_report_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("draft_reports.id"), nullable=False, unique=True
    )
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_DIM))
    finding_labels: Mapped[list[str]] = mapped_column(ARRAY(String(128)), default=list)
    added_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
