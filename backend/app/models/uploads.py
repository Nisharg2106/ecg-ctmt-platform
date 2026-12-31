import uuid
from datetime import datetime

from sqlalchemy import DateTime, Enum, ForeignKey, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base
from app.models.enums import DataOrigin, DocumentType, PhaseName, SourceFormat, UploadDocumentStatus


class Upload(Base):
    """One patient-visit upload *event* — may bundle several physical pages/photos.

    NOTE: `hospital_reference_key` is the only patient-linking value stored
    anywhere in this system (§5, §9.1, §20.2) — opaque, never a name/DOB.
    """

    __tablename__ = "uploads"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    hospital_reference_key: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    source_format: Mapped[SourceFormat] = mapped_column(Enum(SourceFormat, name="source_format"))
    # Original, immutable, as-submitted file (multi-page PDF or zip of photos).
    storage_uri: Mapped[str] = mapped_column(Text, nullable=False)
    uploaded_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"))
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # Links separate upload events belonging to the same clinical episode.
    bundle_group_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    # Explicit data-origin provenance (never inferred from patient names or PDF text).
    data_origin: Mapped[str] = mapped_column(
        String(24), nullable=False, default=DataOrigin.unknown.value, server_default=DataOrigin.unknown.value
    )


class UploadDocument(Base):
    """One physically distinct page/photo within an upload, triaged and tracked
    independently (§7.0). E.g. a 14-page bundle yields 14 rows here."""

    __tablename__ = "upload_documents"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    upload_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("uploads.id"), nullable=False)
    page_index: Mapped[int] = mapped_column(Integer, nullable=False)
    # This page's own working-copy image file.
    storage_uri: Mapped[str] = mapped_column(Text, nullable=False)
    document_type: Mapped[DocumentType] = mapped_column(Enum(DocumentType, name="document_type"))
    phase_name: Mapped[PhaseName | None] = mapped_column(
        Enum(PhaseName, name="phase_name"), nullable=True
    )  # only for tmt_stage_median_capture
    status: Mapped[UploadDocumentStatus] = mapped_column(
        Enum(UploadDocumentStatus, name="upload_document_status"),
        default=UploadDocumentStatus.uploaded,
    )
    rejection_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
