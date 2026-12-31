"""draft_report_contexts: reasons + counts behind each draft report

Additive and idempotent: 0001_initial builds the schema from the CURRENT models (create_all), so on a fresh database this
table may already exist by the time this revision runs; the guard makes that a no-op. The hard-gate table is untouched.

Revision ID: 0006_draft_report_context
Revises: 0005_pdf_jobs_created_at_nn
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "0006_draft_report_context"
down_revision = "0005_pdf_jobs_created_at_nn"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if "draft_report_contexts" in sa.inspect(op.get_bind()).get_table_names():
        return
    op.create_table(
        "draft_report_contexts",
        sa.Column("draft_report_id", UUID(as_uuid=True), sa.ForeignKey("draft_reports.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("upload_id", UUID(as_uuid=True), sa.ForeignKey("uploads.id"), nullable=False),
        sa.Column("review_reasons", JSONB(), nullable=False, server_default="[]"),
        sa.Column("summary", JSONB(), nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_index("ix_draft_report_contexts_upload_id", "draft_report_contexts", ["upload_id"])


def downgrade() -> None:
    if "draft_report_contexts" in sa.inspect(op.get_bind()).get_table_names():
        op.drop_table("draft_report_contexts")
