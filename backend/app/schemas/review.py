import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.models.enums import DraftReportStatus, ReviewAction


class DraftReportReviewRequest(BaseModel):
    action: ReviewAction
    edited_text: str | None = None
    comment: str | None = None
    expected_snapshot_id: str | None = None
    expected_stage_b_extraction_ids: list[uuid.UUID] | None = None
    expected_stage_c_extraction_ids: list[uuid.UUID] | None = None

    @model_validator(mode="after")
    def edited_text_required_for_edit_action(self) -> "DraftReportReviewRequest":
        if self.action == ReviewAction.edit_and_approve and not self.edited_text:
            raise ValueError("edited_text is required when action=edit_and_approve")
        return self


class DraftReportRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    upload_id: uuid.UUID
    narrative_text: str
    status: DraftReportStatus
    requires_manual_review: bool
    approved_by: uuid.UUID | None
    approved_at: datetime | None
    created_at: datetime
    extraction_snapshot_id: str | None = None
    stage_b_extraction_ids: list[str] = Field(default_factory=list)
    stage_c_extraction_ids: list[str] = Field(default_factory=list)


class ReviewActionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    draft_report_id: uuid.UUID
    reviewer_id: uuid.UUID
    action: ReviewAction
    timestamp: datetime
    comment: str | None
