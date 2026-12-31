"""Why a draft report needs (extra) human attention, and what it was built from.

Kept in its own table so the hard-gate table (`draft_reports`) is not modified. Holds counts and reason CODES only:
no OCR text, no identifiers (spec 20.3).
"""
import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class DraftReportContext(Base):
    __tablename__ = "draft_report_contexts"

    draft_report_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("draft_reports.id", ondelete="CASCADE"), primary_key=True
    )
    upload_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("uploads.id"), nullable=False, index=True)
    review_reasons: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)  # codes, see orchestration.state.REASON_TEXT
    summary: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)         # page counts, notices, manifest flags
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
