import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict

from app.models.enums import DataOrigin, DocumentType, PhaseName, SourceFormat, UploadDocumentStatus


class UploadCreateResponse(BaseModel):
    upload_id: uuid.UUID
    status: str = "accepted"
    documents_enqueued: int
    pdf_jobs_enqueued: int = 0  # PDFs queued for page detection (their pages appear in the manifest)


class UploadDocumentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    upload_id: uuid.UUID
    page_index: int
    document_type: DocumentType
    phase_name: PhaseName | None
    status: UploadDocumentStatus
    rejection_reason: str | None


class UploadRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    hospital_reference_key: str
    source_format: SourceFormat
    uploaded_at: datetime
    bundle_group_id: uuid.UUID | None
    data_origin: DataOrigin = DataOrigin.unknown
    documents: list[UploadDocumentRead] = []
