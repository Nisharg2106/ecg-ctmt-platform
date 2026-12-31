"""Phase 11 Stage D extraction persistence models (separate from legacy Phase 8 tables).

Ownership invariants enforced at the database level:
- Stage B ECG extraction runs are per `pdf_manifest_page_id` and bind `(job_id, upload_id)`
  and `(pdf_manifest_page_id, job_id)` via composite foreign keys.
- Stage C CTMT extraction runs are per `job_id` (`PdfProcessingJob`) and bind `(job_id, upload_id)`.
- Stage C measurements bind `(extraction_id, job_id)` to `stage_c_ctmt_extractions(id, job_id)`
  and optional `(source_manifest_page_id, job_id)` to `pdf_manifest_pages(id, job_id)`.
"""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class StageBEcgExtraction(Base):
    __tablename__ = "stage_b_ecg_extractions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["job_id", "upload_id"],
            ["pdf_processing_jobs.id", "pdf_processing_jobs.upload_id"],
            name="fk_stage_b_job_upload",
        ),
        ForeignKeyConstraint(
            ["pdf_manifest_page_id", "job_id"],
            ["pdf_manifest_pages.id", "pdf_manifest_pages.job_id"],
            name="fk_stage_b_page_job",
        ),
        Index(
            "uq_stage_b_current_page",
            "pdf_manifest_page_id",
            unique=True,
            postgresql_where=text("is_current"),
        ),
        Index(
            "uq_stage_b_page_op",
            "pdf_manifest_page_id",
            "operation_id",
            unique=True,
            postgresql_where=text("operation_id IS NOT NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    upload_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    job_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    pdf_manifest_page_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    operation_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    page_index: Mapped[int] = mapped_column(Integer, nullable=False)
    extractor_version: Mapped[str] = mapped_column(String(32), nullable=False)
    layout_type: Mapped[str] = mapped_column(String(32), nullable=False)
    has_grid: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    grid_style: Mapped[str] = mapped_column(String(24), nullable=False, default="unknown")
    grid_px_per_mm: Mapped[float | None] = mapped_column(Float, nullable=True)
    calibration_state: Mapped[str] = mapped_column(String(24), nullable=False)
    paper_speed_mm_s: Mapped[float | None] = mapped_column(Float, nullable=True)
    voltage_gain_mm_mv: Mapped[float | None] = mapped_column(Float, nullable=True)
    px_per_mm: Mapped[float | None] = mapped_column(Float, nullable=True)
    report_json_uri: Mapped[str | None] = mapped_column(Text, nullable=True)
    extraction_status: Mapped[str] = mapped_column(String(32), nullable=False)
    review_required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    review_reasons: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    warnings: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    errors: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    is_current: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    locked_by_review_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("draft_reports.id"), nullable=True
    )
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class StageBEcgLead(Base):
    __tablename__ = "stage_b_ecg_leads"
    __table_args__ = (
        UniqueConstraint("extraction_id", "lead_name", name="uq_stage_b_lead_extraction_name"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    extraction_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("stage_b_ecg_extractions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    lead_name: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    is_calibrated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    sampling_rate_hz: Mapped[float | None] = mapped_column(Float, nullable=True)
    duration_s: Mapped[float | None] = mapped_column(Float, nullable=True)
    calibration_mv_per_px: Mapped[float | None] = mapped_column(Float, nullable=True)
    calibration_ms_per_px: Mapped[float | None] = mapped_column(Float, nullable=True)
    signal_quality_snr: Mapped[float | None] = mapped_column(Float, nullable=True)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    waveforms_npz_uri: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_page_box: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)


class StageCCtmtExtraction(Base):
    __tablename__ = "stage_c_ctmt_extractions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["job_id", "upload_id"],
            ["pdf_processing_jobs.id", "pdf_processing_jobs.upload_id"],
            name="fk_stage_c_job_upload",
        ),
        UniqueConstraint("id", "job_id", name="uq_stage_c_extraction_id_job"),
        Index(
            "uq_stage_c_current_job",
            "job_id",
            unique=True,
            postgresql_where=text("is_current"),
        ),
        Index(
            "uq_stage_c_job_op",
            "job_id",
            "operation_id",
            unique=True,
            postgresql_where=text("operation_id IS NOT NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    upload_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    job_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    operation_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    template_name: Mapped[str] = mapped_column(String(32), nullable=False)
    extractor_version: Mapped[str] = mapped_column(String(32), nullable=False)
    extraction_methods_used: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    report_json_uri: Mapped[str | None] = mapped_column(Text, nullable=True)
    extraction_status: Mapped[str] = mapped_column(String(32), nullable=False)
    review_required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    review_reasons: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    warnings: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    errors: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    is_current: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    locked_by_review_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("draft_reports.id"), nullable=True
    )
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class StageCCtmtMeasurement(Base):
    __tablename__ = "stage_c_ctmt_measurements"
    __table_args__ = (
        ForeignKeyConstraint(
            ["extraction_id", "job_id"],
            ["stage_c_ctmt_extractions.id", "stage_c_ctmt_extractions.job_id"],
            name="fk_stage_c_meas_extraction_job",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["source_manifest_page_id", "job_id"],
            ["pdf_manifest_pages.id", "pdf_manifest_pages.job_id"],
            name="fk_stage_c_meas_source_page_job",
        ),
        UniqueConstraint("extraction_id", "scope", "phase", "field_name", name="uq_stage_c_meas_key"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    extraction_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    job_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    scope: Mapped[str] = mapped_column(String(16), nullable=False)
    phase: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    field_name: Mapped[str] = mapped_column(String(48), nullable=False)
    value_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    numeric_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    systolic: Mapped[float | None] = mapped_column(Float, nullable=True)
    diastolic: Mapped[float | None] = mapped_column(Float, nullable=True)
    unit: Mapped[str | None] = mapped_column(String(32), nullable=True)
    source_manifest_page_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    source_page: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_region: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    original_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    extraction_method: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False)


class StageDExtractionTask(Base):
    """Durable pending-work tracker for Stage B (per page) and Stage C (per job)."""

    __tablename__ = "stage_d_extraction_tasks"
    __table_args__ = (
        Index(
            "uq_stage_d_task_b",
            "pdf_manifest_page_id",
            "stage_kind",
            unique=True,
            postgresql_where=text("pdf_manifest_page_id IS NOT NULL"),
        ),
        Index(
            "uq_stage_d_task_c",
            "job_id",
            "stage_kind",
            unique=True,
            postgresql_where=text("pdf_manifest_page_id IS NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    upload_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("uploads.id"), nullable=False, index=True
    )
    job_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("pdf_processing_jobs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    pdf_manifest_page_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("pdf_manifest_pages.id", ondelete="CASCADE"), nullable=True, index=True
    )
    stage_kind: Mapped[str] = mapped_column(String(16), nullable=False)  # "stage_b" | "stage_c"
    operation_id: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="pending")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )
