import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.models.enums import PdfExtractionStatus, PdfPageType, PdfProcessingStatus, PdfReviewStatus


class PdfPageRead(BaseModel):
    page_number: int  # original 1-based position in the uploaded PDF
    page_type: PdfPageType
    ctmt_subtype: str | None
    phase_name: str | None
    phase_order: int | None
    # Heuristic rule score. NOT a calibrated probability; confidence_calibrated is False until validated.
    rule_score: float
    confidence_calibrated: bool
    text_source: str
    rotation_cw_deg: int
    orientation_reliable: bool
    extraction_status: PdfExtractionStatus
    review_status: PdfReviewStatus
    review_reasons: list[str]
    signals: list[str]
    quality: dict[str, float]
    has_preview: bool
    forwarded_to_pipeline: bool  # became an UploadDocument in the downstream chain


class PdfManifestSummary(BaseModel):
    pages_by_type: dict[str, int]
    pages_by_routing: dict[str, int]
    review_required: int


class PdfManifestRead(BaseModel):
    job_id: uuid.UUID
    upload_id: uuid.UUID
    hospital_reference_key: str | None = None
    file_index: int
    status: PdfProcessingStatus
    attempts: int
    page_count: int | None
    pipeline_version: str | None
    error_code: str | None
    document_flags: list[str]
    groups: dict | None
    summary: PdfManifestSummary
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None
    clinical_predictions_enabled: bool
    pages: list[PdfPageRead]


class SourcePageBoxRead(BaseModel):
    x0: float
    y0: float
    x1: float
    y1: float


class StageBLeadSummaryRead(BaseModel):
    lead_name: str
    status: str
    is_calibrated: bool
    sampling_rate_hz: float | None
    duration_s: float | None
    signal_quality_snr: float | None
    confidence: float | None
    has_waveform: bool
    source_page_box: SourcePageBoxRead | None = None
    error_message: str | None


class StageBEcgExtractionRead(BaseModel):
    extraction_id: uuid.UUID
    job_id: uuid.UUID
    pdf_manifest_page_id: uuid.UUID
    page_number: int
    page_index: int
    layout_type: str
    calibration_state: str
    paper_speed_mm_s: float | None
    voltage_gain_mm_mv: float | None
    px_per_mm: float | None
    extraction_status: str
    review_required: bool
    review_reasons: list[str]
    warnings: list[str]
    errors: list[str]
    is_current: bool
    locked_by_review_id: uuid.UUID | None
    created_at: datetime
    leads: list[StageBLeadSummaryRead]


class StageCCtmtMeasurementRead(BaseModel):
    id: uuid.UUID
    job_id: uuid.UUID
    scope: str
    phase: str
    field_name: str
    value_text: str | None
    numeric_value: float | None
    systolic: float | None
    diastolic: float | None
    unit: str | None
    source_manifest_page_id: uuid.UUID | None
    source_page: int | None
    source_region: list[float] | None = None
    original_text: str | None
    extraction_method: str
    status: str


class StageCCtmtExtractionRead(BaseModel):
    extraction_id: uuid.UUID
    job_id: uuid.UUID
    template_name: str
    extraction_methods_used: list[str]
    extraction_status: str
    review_required: bool
    review_reasons: list[str]
    warnings: list[str]
    errors: list[str]
    is_current: bool
    locked_by_review_id: uuid.UUID | None
    created_at: datetime
    measurements: list[StageCCtmtMeasurementRead]


class ApprovedSnapshotSummaryRead(BaseModel):
    draft_report_id: uuid.UUID
    status: str
    extraction_snapshot_id: str | None
    stage_b_extraction_ids: list[str]
    stage_c_extraction_ids: list[str]
    reviewed_at: datetime | None
    is_superseded: bool


class PrintedEcgPageRead(BaseModel):
    job_id: uuid.UUID
    file_index: int
    page_number: int
    source: Literal["embedded", "ocr"]
    fields: dict[str, float]


class UploadExtractionsRead(BaseModel):
    upload_id: uuid.UUID
    clinical_predictions_enabled: bool
    ecg_status: str  # "processing" | "ready" | "failed" | "needs_review" | "unavailable"
    ctmt_status: str  # "processing" | "ready" | "failed" | "needs_review" | "unavailable"
    ecg_extractions: list[StageBEcgExtractionRead]
    ctmt_extractions: list[StageCCtmtExtractionRead]
    approved_snapshot: ApprovedSnapshotSummaryRead | None = None
    latest_draft_report_id: uuid.UUID | None = None
    printed_ecg_pages: list[PrintedEcgPageRead] = Field(default_factory=list)


class EcgWaveformRead(BaseModel):
    extraction_id: uuid.UUID
    upload_id: uuid.UUID
    job_id: uuid.UUID
    page_number: int
    lead_name: str
    status: str
    is_calibrated: bool
    sampling_rate_hz: float | None
    duration_s: float | None
    paper_speed_mm_s: float | None
    voltage_gain_mm_mv: float | None
    signal_quality_snr: float | None
    confidence: float | None
    x_unit: str  # "s" | "px"
    y_unit: str  # "mV" | "px"
    x_values: list[float]
    y_values: list[float | None]
    total_samples: int
    returned_samples: int
    downsampled: bool
