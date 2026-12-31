import uuid
from datetime import datetime

from pydantic import BaseModel, Field, field_validator

from app.models.enums import DraftReportStatus


class PdfJobBrief(BaseModel):
    job_id: uuid.UUID
    file_index: int
    status: str
    attempts: int
    page_count: int | None
    error_code: str | None


class ProcessingStatusRead(BaseModel):
    upload_id: uuid.UUID
    overall_state: str  # see app.orchestration.state.overall_state
    pdf_jobs: list[PdfJobBrief]
    documents_total: int
    documents_by_status: dict[str, int]
    draft_report_id: uuid.UUID | None
    draft_status: str | None
    requires_manual_review: bool | None
    clinical_predictions_enabled: bool
    notices: list[str]


class ReviewQueueItem(BaseModel):
    draft_report_id: uuid.UUID
    upload_id: uuid.UUID
    created_at: datetime
    requires_manual_review: bool
    review_reasons: list[str]
    pages_total: int | None
    pages_ecg: int | None
    pages_ctmt: int | None
    pages_uncertain: int | None
    pages_review_required: int | None
    ctmt_stage_pages: int | None


class ReviewQueuePage(BaseModel):
    items: list[ReviewQueueItem]
    total: int


class UploadHistoryItem(BaseModel):
    upload_id: uuid.UUID
    hospital_reference_key: str
    source_format: str
    data_origin: str
    uploaded_at: datetime
    uploaded_by: uuid.UUID
    draft_report_id: uuid.UUID | None = None
    draft_status: str | None = None
    approved_at: datetime | None = None
    requires_manual_review: bool | None = None


class UploadHistoryPage(BaseModel):
    items: list[UploadHistoryItem]
    total: int


class ApprovedReportItem(BaseModel):
    draft_report_id: uuid.UUID
    upload_id: uuid.UUID
    hospital_reference_key: str | None = None
    status: DraftReportStatus
    requires_manual_review: bool
    extraction_snapshot_id: str | None = None
    created_at: datetime
    approved_by: uuid.UUID | None = None
    approved_at: datetime | None = None
    clinical_predictions_enabled: bool


class ApprovedReportPage(BaseModel):
    items: list[ApprovedReportItem]
    total: int


class DraftReportDetail(BaseModel):
    id: uuid.UUID
    upload_id: uuid.UUID
    status: DraftReportStatus
    narrative_text: str
    requires_manual_review: bool
    review_reasons: list[str]
    summary: dict
    notices: list[str]
    created_at: datetime
    approved_by: uuid.UUID | None
    approved_at: datetime | None
    clinical_predictions_enabled: bool
    extraction_snapshot_id: str | None = None
    stage_b_extraction_ids: list[str] = Field(default_factory=list)
    stage_c_extraction_ids: list[str] = Field(default_factory=list)
    extraction_runs: list[dict] = Field(default_factory=list)


class AuditLogRead(BaseModel):
    id: uuid.UUID
    timestamp: datetime
    actor_id: uuid.UUID | None
    action: str
    resource_type: str
    resource_id: str
    ip_address: str | None
    details: dict | None

    model_config = {"from_attributes": True}

    @field_validator("ip_address", mode="before")
    @classmethod
    def _inet_to_str(cls, v: object) -> str | None:  # asyncpg returns ipaddress objects for INET columns
        return None if v is None else str(v)
