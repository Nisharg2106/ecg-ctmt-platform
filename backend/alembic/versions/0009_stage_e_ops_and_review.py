"""Phase 11 Stage E1: durable operation IDs & pending extraction tasks.

Revision ID: 0009_stage_e_ops
Revises: 0008_stage_d_extractions
Create Date: 2026-12-10
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "0009_stage_e_ops"
down_revision = "0008_stage_d_extractions"
branch_labels = None
depends_on = None


def _get_inspector(bind):
    try:
        return sa.inspect(bind)
    except Exception:
        return None


def _has_col(insp, table: str, col: str) -> bool:
    if insp is None:
        return False
    return any(c["name"] == col for c in insp.get_columns(table))


def _has_index(insp, table: str, name: str) -> bool:
    if insp is None:
        return False
    return any(ix["name"] == name for ix in insp.get_indexes(table))


def upgrade() -> None:
    bind = op.get_bind()
    insp = _get_inspector(bind)
    existing_tables = set(insp.get_table_names()) if insp is not None else set()

    if not _has_col(insp, "stage_b_ecg_extractions", "operation_id"):
        op.add_column("stage_b_ecg_extractions", sa.Column("operation_id", sa.String(64), nullable=True))
    if not _has_index(insp, "stage_b_ecg_extractions", "uq_stage_b_page_op"):
        op.create_index(
            "uq_stage_b_page_op",
            "stage_b_ecg_extractions",
            ["pdf_manifest_page_id", "operation_id"],
            unique=True,
            postgresql_where=sa.text("operation_id IS NOT NULL"),
        )

    if not _has_col(insp, "stage_c_ctmt_extractions", "operation_id"):
        op.add_column("stage_c_ctmt_extractions", sa.Column("operation_id", sa.String(64), nullable=True))
    if not _has_index(insp, "stage_c_ctmt_extractions", "uq_stage_c_job_op"):
        op.create_index(
            "uq_stage_c_job_op",
            "stage_c_ctmt_extractions",
            ["job_id", "operation_id"],
            unique=True,
            postgresql_where=sa.text("operation_id IS NOT NULL"),
        )

    if "stage_d_extraction_tasks" not in existing_tables:
        op.create_table(
            "stage_d_extraction_tasks",
            sa.Column("id", UUID(as_uuid=True), primary_key=True),
            sa.Column("upload_id", UUID(as_uuid=True), sa.ForeignKey("uploads.id"), nullable=False),
            sa.Column(
                "job_id",
                UUID(as_uuid=True),
                sa.ForeignKey("pdf_processing_jobs.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "pdf_manifest_page_id",
                UUID(as_uuid=True),
                sa.ForeignKey("pdf_manifest_pages.id", ondelete="CASCADE"),
                nullable=True,
            ),
            sa.Column("stage_kind", sa.String(16), nullable=False),
            sa.Column("operation_id", sa.String(64), nullable=False, unique=True),
            sa.Column("status", sa.String(24), nullable=False, server_default=sa.text("'pending'")),
            sa.Column("attempts", sa.Integer(), nullable=False, server_default=sa.text("0")),
            sa.Column("error_code", sa.String(64), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        )
        op.create_index("ix_stage_d_extraction_tasks_upload_id", "stage_d_extraction_tasks", ["upload_id"])
        op.create_index("ix_stage_d_extraction_tasks_job_id", "stage_d_extraction_tasks", ["job_id"])
        op.create_index(
            "ix_stage_d_extraction_tasks_pdf_manifest_page_id",
            "stage_d_extraction_tasks",
            ["pdf_manifest_page_id"],
        )
        op.create_index(
            "uq_stage_d_task_b",
            "stage_d_extraction_tasks",
            ["pdf_manifest_page_id", "stage_kind"],
            unique=True,
            postgresql_where=sa.text("pdf_manifest_page_id IS NOT NULL"),
        )
        op.create_index(
            "uq_stage_d_task_c",
            "stage_d_extraction_tasks",
            ["job_id", "stage_kind"],
            unique=True,
            postgresql_where=sa.text("pdf_manifest_page_id IS NULL"),
        )


def downgrade() -> None:
    bind = op.get_bind()
    insp = _get_inspector(bind)
    existing_tables = set(insp.get_table_names()) if insp is not None else {"stage_d_extraction_tasks"}

    if "stage_d_extraction_tasks" in existing_tables:
        if insp is not None:
            cnt = bind.execute(sa.text("SELECT COUNT(*) FROM stage_d_extraction_tasks")).scalar_one()
            if cnt > 0:
                raise RuntimeError(
                    f"Refusing to downgrade {revision}: table 'stage_d_extraction_tasks' has {cnt} persisted row(s)"
                )
        op.drop_table("stage_d_extraction_tasks")

    if _has_index(insp, "stage_c_ctmt_extractions", "uq_stage_c_job_op"):
        op.drop_index("uq_stage_c_job_op", table_name="stage_c_ctmt_extractions")
    if _has_col(insp, "stage_c_ctmt_extractions", "operation_id"):
        op.drop_column("stage_c_ctmt_extractions", "operation_id")

    if _has_index(insp, "stage_b_ecg_extractions", "uq_stage_b_page_op"):
        op.drop_index("uq_stage_b_page_op", table_name="stage_b_ecg_extractions")
    if _has_col(insp, "stage_b_ecg_extractions", "operation_id"):
        op.drop_column("stage_b_ecg_extractions", "operation_id")
