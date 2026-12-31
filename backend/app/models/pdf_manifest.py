"""Persisted output of the PDF page-detection pipeline (app/pdfpipeline).

The manifest holds only derived, non-identifying signals: no OCR text and no
original filename. Page images/previews live in object storage and are PHI.
`rule_score` is a heuristic evidence ratio, NOT a calibrated probability.
"""
import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean, DateTime, Enum, Float, ForeignKey, Integer, String, Text, UniqueConstraint, func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base
from app.models.enums import PdfExtractionStatus, PdfPageType, PdfProcessingStatus, PdfReviewStatus


class PdfProcessingJob(Base):
    __tablename__ = "pdf_processing_jobs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    upload_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("uploads.id"), nullable=False, index=True
    )
    file_index: Mapped[int] = mapped_column(Integer, nullable=False)  # position of the PDF within the upload
    source_storage_uri: Mapped[str] = mapped_column(Text, nullable=False)
    page_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[PdfProcessingStatus] = mapped_column(
        Enum(PdfProcessingStatus, name="pdf_processing_status"), default=PdfProcessingStatus.queued
    )
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    source_doc_id: Mapped[str | None] = mapped_column(String(32), nullable=True)  # content-hash prefix
    pipeline_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    document_flags: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    groups: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    config_snapshot: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)  # never free text from the file
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        UniqueConstraint("upload_id", "file_index", name="uq_pdf_job_upload_file"),
        UniqueConstraint("id", "upload_id", name="uq_pdf_job_id_upload"),
    )


class PdfManifestPage(Base):
    __tablename__ = "pdf_manifest_pages"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    job_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("pdf_processing_jobs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    page_number: Mapped[int] = mapped_column(Integer, nullable=False)  # 1-based, original position in the PDF
    page_type: Mapped[PdfPageType] = mapped_column(Enum(PdfPageType, name="pdf_page_type"))
    ctmt_subtype: Mapped[str | None] = mapped_column(String(32), nullable=True)
    phase_name: Mapped[str | None] = mapped_column(String(32), nullable=True)
    phase_order: Mapped[int | None] = mapped_column(Integer, nullable=True)
    rule_score: Mapped[float] = mapped_column(Float, default=0.0)
    confidence_calibrated: Mapped[bool] = mapped_column(Boolean, default=False)
    text_source: Mapped[str] = mapped_column(String(16), default="none")
    rotation_cw_deg: Mapped[int] = mapped_column(Integer, default=0)
    orientation_reliable: Mapped[bool] = mapped_column(Boolean, default=False)
    extraction_status: Mapped[PdfExtractionStatus] = mapped_column(
        Enum(PdfExtractionStatus, name="pdf_extraction_status")
    )
    review_status: Mapped[PdfReviewStatus] = mapped_column(Enum(PdfReviewStatus, name="pdf_review_status"))
    review_reasons: Mapped[list] = mapped_column(JSONB, default=list)
    signals: Mapped[list] = mapped_column(JSONB, default=list)
    quality: Mapped[dict] = mapped_column(JSONB, default=dict)
    # Numeric readings from the PDF text/OCR pass, visible only in the clinician read API.
    printed_ecg: Mapped[dict[str, float] | None] = mapped_column(JSONB, nullable=True)
    image_uri: Mapped[str | None] = mapped_column(Text, nullable=True)     # upright full-res page (routed pages)
    preview_uri: Mapped[str | None] = mapped_column(Text, nullable=True)   # low-res preview (all pages)
    # Link to the legacy per-page row when this page was fed to the downstream chain.
    upload_document_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("upload_documents.id"), nullable=True
    )

    __table_args__ = (
        UniqueConstraint("job_id", "page_number", name="uq_pdf_page_job_number"),
        UniqueConstraint("id", "job_id", name="uq_pdf_page_id_job"),
    )
