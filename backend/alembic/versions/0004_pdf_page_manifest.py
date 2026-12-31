"""PDF page-detection manifest tables

Adds pdf_processing_jobs and pdf_manifest_pages. Purely additive: no existing
table, enum, or the audit_log immutability trigger is modified.

Revision ID: 0004_pdf_page_manifest
Revises: 0003_evidence2_ctmt_fields
Create Date: 2026-10-16
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "0004_pdf_page_manifest"
down_revision = "0003_evidence2_ctmt_fields"
branch_labels = None
depends_on = None

_STATUS = ("queued", "processing", "completed", "failed", "rejected")
_PAGE_TYPE = ("ecg", "ctmt", "other", "uncertain")
_EXTRACTION = ("extracted", "skipped", "held_for_review", "failed")
_REVIEW = ("not_required", "required")


def upgrade() -> None:
    # 0001_initial builds the schema from the *current* ORM models, so on a clean database these
    # tables already exist. Only create what is genuinely missing.
    existing = set(sa.inspect(op.get_bind()).get_table_names())
    if {"pdf_processing_jobs", "pdf_manifest_pages"} <= existing:
        return
    op.create_table(
        "pdf_processing_jobs",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("upload_id", UUID(as_uuid=True), sa.ForeignKey("uploads.id"), nullable=False),
        sa.Column("file_index", sa.Integer(), nullable=False),
        sa.Column("source_storage_uri", sa.Text(), nullable=False),
        sa.Column("page_count", sa.Integer(), nullable=True),
        sa.Column("status", sa.Enum(*_STATUS, name="pdf_processing_status"), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("source_doc_id", sa.String(32), nullable=True),
        sa.Column("pipeline_version", sa.String(32), nullable=True),
        sa.Column("document_flags", JSONB(), nullable=True),
        sa.Column("groups", JSONB(), nullable=True),
        sa.Column("config_snapshot", JSONB(), nullable=True),
        sa.Column("error_code", sa.String(64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("upload_id", "file_index", name="uq_pdf_job_upload_file"),
    )
    op.create_index("ix_pdf_processing_jobs_upload_id", "pdf_processing_jobs", ["upload_id"])

    op.create_table(
        "pdf_manifest_pages",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("job_id", UUID(as_uuid=True), sa.ForeignKey("pdf_processing_jobs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("page_number", sa.Integer(), nullable=False),
        sa.Column("page_type", sa.Enum(*_PAGE_TYPE, name="pdf_page_type"), nullable=False),
        sa.Column("ctmt_subtype", sa.String(32), nullable=True),
        sa.Column("phase_name", sa.String(32), nullable=True),
        sa.Column("phase_order", sa.Integer(), nullable=True),
        sa.Column("rule_score", sa.Float(), nullable=False, server_default="0"),
        sa.Column("confidence_calibrated", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("text_source", sa.String(16), nullable=False, server_default="none"),
        sa.Column("rotation_cw_deg", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("orientation_reliable", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("extraction_status", sa.Enum(*_EXTRACTION, name="pdf_extraction_status"), nullable=False),
        sa.Column("review_status", sa.Enum(*_REVIEW, name="pdf_review_status"), nullable=False),
        sa.Column("review_reasons", JSONB(), nullable=False, server_default="[]"),
        sa.Column("signals", JSONB(), nullable=False, server_default="[]"),
        sa.Column("quality", JSONB(), nullable=False, server_default="{}"),
        sa.Column("image_uri", sa.Text(), nullable=True),
        sa.Column("preview_uri", sa.Text(), nullable=True),
        sa.Column("upload_document_id", UUID(as_uuid=True), sa.ForeignKey("upload_documents.id"), nullable=True),
        sa.UniqueConstraint("job_id", "page_number", name="uq_pdf_page_job_number"),
    )
    op.create_index("ix_pdf_manifest_pages_job_id", "pdf_manifest_pages", ["job_id"])


def downgrade() -> None:
    op.drop_index("ix_pdf_manifest_pages_job_id", table_name="pdf_manifest_pages")
    op.drop_table("pdf_manifest_pages")
    op.drop_index("ix_pdf_processing_jobs_upload_id", table_name="pdf_processing_jobs")
    op.drop_table("pdf_processing_jobs")
    bind = op.get_bind()
    for name in ("pdf_review_status", "pdf_extraction_status", "pdf_page_type", "pdf_processing_status"):
        sa.Enum(name=name).drop(bind, checkfirst=True)
