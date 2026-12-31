"""Multimodal findings table and finding timestamps

Adds multimodal_findings table and adds created_at timestamp column to ecg_findings
and ctmt_findings.

Revision ID: 0006_multimodal_findings
Revises: 0005_pdf_jobs_created_at_nn
Create Date: 2026-10-31
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "0006_multimodal_findings"
down_revision = "0005_pdf_jobs_created_at_nn"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_tables = set(inspector.get_table_names())

    # 1. multimodal_findings table
    if "multimodal_findings" not in existing_tables:
        op.create_table(
            "multimodal_findings",
            sa.Column("id", UUID(as_uuid=True), primary_key=True),
            sa.Column("upload_id", UUID(as_uuid=True), sa.ForeignKey("uploads.id"), nullable=False),
            sa.Column("finding_label", sa.String(128), nullable=False),
            sa.Column("probability", sa.Float(), nullable=False),
            sa.Column("is_primary_flag", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            sa.Column("model_version_id", UUID(as_uuid=True), sa.ForeignKey("model_versions.id"), nullable=False),
            sa.Column("explainability_artifact_uri", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        )
        op.create_index("ix_multimodal_findings_upload_id", "multimodal_findings", ["upload_id"])

    # 2. Add created_at to ecg_findings if not present
    if "ecg_findings" in existing_tables:
        cols = {c["name"] for c in inspector.get_columns("ecg_findings")}
        if "created_at" not in cols:
            op.add_column("ecg_findings", sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()))

    # 3. Add created_at to ctmt_findings if not present
    if "ctmt_findings" in existing_tables:
        cols = {c["name"] for c in inspector.get_columns("ctmt_findings")}
        if "created_at" not in cols:
            op.add_column("ctmt_findings", sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()))


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_tables = set(inspector.get_table_names())

    if "multimodal_findings" in existing_tables:
        op.drop_index("ix_multimodal_findings_upload_id", table_name="multimodal_findings")
        op.drop_table("multimodal_findings")

    if "ecg_findings" in existing_tables:
        cols = {c["name"] for c in inspector.get_columns("ecg_findings")}
        if "created_at" in cols:
            op.drop_column("ecg_findings", "created_at")

    if "ctmt_findings" in existing_tables:
        cols = {c["name"] for c in inspector.get_columns("ctmt_findings")}
        if "created_at" in cols:
            op.drop_column("ctmt_findings", "created_at")
