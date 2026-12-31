import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, Enum, Float, ForeignKey, String, Text, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base
from app.models.enums import CalibrationSource, FieldSource


class PreprocessingResult(Base):
    __tablename__ = "preprocessing_results"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    upload_document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("upload_documents.id"), nullable=False
    )
    denoise_applied: Mapped[bool] = mapped_column(Boolean, default=False)
    deskew_angle_deg: Mapped[float | None] = mapped_column(Float, nullable=True)
    perspective_corrected: Mapped[bool] = mapped_column(Boolean, default=False)
    quality_score: Mapped[float] = mapped_column(Float, nullable=False)
    quality_gate_passed: Mapped[bool] = mapped_column(Boolean, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ExtractedField(Base):
    """Keyed off upload_document_id (post-evidence-update FK convention, §5.1 note)."""

    __tablename__ = "extracted_fields"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    upload_document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("upload_documents.id"), nullable=False
    )
    field_name: Mapped[str] = mapped_column(String(128), nullable=False)
    field_value: Mapped[str] = mapped_column(Text, nullable=False)
    confidence: Mapped[float] = mapped_column(Float, nullable=False)
    requires_review: Mapped[bool] = mapped_column(Boolean, default=False)
    source: Mapped[FieldSource] = mapped_column(Enum(FieldSource, name="field_source"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class DigitizedSignal(Base):
    __tablename__ = "digitized_signals"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    upload_document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("upload_documents.id"), nullable=False
    )
    lead_name: Mapped[str] = mapped_column(String(16), nullable=False)
    sampling_rate_hz: Mapped[int] = mapped_column(nullable=False)
    calibration_mv_per_pixel: Mapped[float] = mapped_column(Float, nullable=False)
    calibration_ms_per_pixel: Mapped[float] = mapped_column(Float, nullable=False)
    calibration_source: Mapped[CalibrationSource] = mapped_column(
        Enum(CalibrationSource, name="calibration_source")
    )
    # Stored as a compressed array in object storage, not inline in the DB row.
    signal_data_uri: Mapped[str] = mapped_column(Text, nullable=False)
    digitization_model_version_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("model_versions.id"), nullable=True
    )
    signal_quality_snr: Mapped[float] = mapped_column(Float, nullable=False)
