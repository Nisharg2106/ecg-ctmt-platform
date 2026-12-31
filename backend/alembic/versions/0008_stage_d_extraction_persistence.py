"""Phase 11 Stage D: separate extraction persistence tables & ownership constraints.

Revision ID: 0008_stage_d_extraction_persistence
Revises: 0007_merge_phase5_phase7b
Create Date: 2026-12-10
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "0008_stage_d_extractions"
down_revision = "0007_merge_phase5_phase7b"
branch_labels = None
depends_on = None

_STAGE_D_TABLES = (
    "stage_c_ctmt_measurements",
    "stage_c_ctmt_extractions",
    "stage_b_ecg_leads",
    "stage_b_ecg_extractions",
)


def _get_inspector(bind):
    try:
        return sa.inspect(bind)
    except Exception:
        return None


def _has_constraint(insp, table: str, name: str) -> bool:
    if insp is None:
        return False
    return any(c["name"] == name for c in insp.get_unique_constraints(table))


def _has_index(insp, table: str, name: str) -> bool:
    if insp is None:
        return False
    return any(ix["name"] == name for ix in insp.get_indexes(table))


def upgrade() -> None:
    bind = op.get_bind()
    insp = _get_inspector(bind)
    existing_tables = set(insp.get_table_names()) if insp is not None else set()

    if not _has_constraint(insp, "pdf_processing_jobs", "uq_pdf_job_id_upload"):
        op.create_unique_constraint(
            "uq_pdf_job_id_upload", "pdf_processing_jobs", ["id", "upload_id"]
        )

    if not _has_constraint(insp, "pdf_manifest_pages", "uq_pdf_page_id_job"):
        op.create_unique_constraint(
            "uq_pdf_page_id_job", "pdf_manifest_pages", ["id", "job_id"]
        )

    if "stage_b_ecg_extractions" not in existing_tables:
        op.create_table(
            "stage_b_ecg_extractions",
            sa.Column("id", UUID(as_uuid=True), primary_key=True),
            sa.Column("upload_id", UUID(as_uuid=True), nullable=False),
            sa.Column("job_id", UUID(as_uuid=True), nullable=False),
            sa.Column("pdf_manifest_page_id", UUID(as_uuid=True), nullable=False),
            sa.Column("source_sha256", sa.String(64), nullable=False),
            sa.Column("page_index", sa.Integer(), nullable=False),
            sa.Column("extractor_version", sa.String(32), nullable=False),
            sa.Column("layout_type", sa.String(32), nullable=False),
            sa.Column("has_grid", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            sa.Column("grid_style", sa.String(24), nullable=False, server_default=sa.text("'unknown'")),
            sa.Column("grid_px_per_mm", sa.Float(), nullable=True),
            sa.Column("calibration_state", sa.String(24), nullable=False),
            sa.Column("paper_speed_mm_s", sa.Float(), nullable=True),
            sa.Column("voltage_gain_mm_mv", sa.Float(), nullable=True),
            sa.Column("px_per_mm", sa.Float(), nullable=True),
            sa.Column("report_json_uri", sa.Text(), nullable=True),
            sa.Column("extraction_status", sa.String(32), nullable=False),
            sa.Column("review_required", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            sa.Column("review_reasons", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
            sa.Column("warnings", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
            sa.Column("errors", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
            sa.Column("is_current", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("locked_by_review_id", UUID(as_uuid=True), sa.ForeignKey("draft_reports.id"), nullable=True),
            sa.Column("locked_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.ForeignKeyConstraint(
                ["job_id", "upload_id"],
                ["pdf_processing_jobs.id", "pdf_processing_jobs.upload_id"],
                name="fk_stage_b_job_upload",
            ),
            sa.ForeignKeyConstraint(
                ["pdf_manifest_page_id", "job_id"],
                ["pdf_manifest_pages.id", "pdf_manifest_pages.job_id"],
                name="fk_stage_b_page_job",
            ),
        )
        op.create_index("ix_stage_b_ecg_extractions_upload_id", "stage_b_ecg_extractions", ["upload_id"])
        op.create_index("ix_stage_b_ecg_extractions_job_id", "stage_b_ecg_extractions", ["job_id"])
        op.create_index("ix_stage_b_ecg_extractions_pdf_manifest_page_id", "stage_b_ecg_extractions", ["pdf_manifest_page_id"])
        op.create_index(
            "uq_stage_b_current_page",
            "stage_b_ecg_extractions",
            ["pdf_manifest_page_id"],
            unique=True,
            postgresql_where=sa.text("is_current"),
        )

    if "stage_b_ecg_leads" not in existing_tables:
        op.create_table(
            "stage_b_ecg_leads",
            sa.Column("id", UUID(as_uuid=True), primary_key=True),
            sa.Column(
                "extraction_id",
                UUID(as_uuid=True),
                sa.ForeignKey("stage_b_ecg_extractions.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("lead_name", sa.String(16), nullable=False),
            sa.Column("status", sa.String(24), nullable=False),
            sa.Column("is_calibrated", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            sa.Column("sampling_rate_hz", sa.Float(), nullable=True),
            sa.Column("duration_s", sa.Float(), nullable=True),
            sa.Column("calibration_mv_per_px", sa.Float(), nullable=True),
            sa.Column("calibration_ms_per_px", sa.Float(), nullable=True),
            sa.Column("signal_quality_snr", sa.Float(), nullable=True),
            sa.Column("confidence", sa.Float(), nullable=True),
            sa.Column("waveforms_npz_uri", sa.Text(), nullable=True),
            sa.Column("error_message", sa.Text(), nullable=True),
            sa.UniqueConstraint("extraction_id", "lead_name", name="uq_stage_b_lead_extraction_name"),
        )
        op.create_index("ix_stage_b_ecg_leads_extraction_id", "stage_b_ecg_leads", ["extraction_id"])

    if "stage_c_ctmt_extractions" not in existing_tables:
        op.create_table(
            "stage_c_ctmt_extractions",
            sa.Column("id", UUID(as_uuid=True), primary_key=True),
            sa.Column("upload_id", UUID(as_uuid=True), nullable=False),
            sa.Column("job_id", UUID(as_uuid=True), nullable=False),
            sa.Column("template_name", sa.String(32), nullable=False),
            sa.Column("extractor_version", sa.String(32), nullable=False),
            sa.Column("extraction_methods_used", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
            sa.Column("report_json_uri", sa.Text(), nullable=True),
            sa.Column("extraction_status", sa.String(32), nullable=False),
            sa.Column("review_required", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            sa.Column("review_reasons", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
            sa.Column("warnings", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
            sa.Column("errors", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
            sa.Column("is_current", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("locked_by_review_id", UUID(as_uuid=True), sa.ForeignKey("draft_reports.id"), nullable=True),
            sa.Column("locked_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.ForeignKeyConstraint(
                ["job_id", "upload_id"],
                ["pdf_processing_jobs.id", "pdf_processing_jobs.upload_id"],
                name="fk_stage_c_job_upload",
            ),
            sa.UniqueConstraint("id", "job_id", name="uq_stage_c_extraction_id_job"),
        )
        op.create_index("ix_stage_c_ctmt_extractions_upload_id", "stage_c_ctmt_extractions", ["upload_id"])
        op.create_index("ix_stage_c_ctmt_extractions_job_id", "stage_c_ctmt_extractions", ["job_id"])
        op.create_index(
            "uq_stage_c_current_job",
            "stage_c_ctmt_extractions",
            ["job_id"],
            unique=True,
            postgresql_where=sa.text("is_current"),
        )

    if "stage_c_ctmt_measurements" not in existing_tables:
        op.create_table(
            "stage_c_ctmt_measurements",
            sa.Column("id", UUID(as_uuid=True), primary_key=True),
            sa.Column("extraction_id", UUID(as_uuid=True), nullable=False),
            sa.Column("job_id", UUID(as_uuid=True), nullable=False),
            sa.Column("scope", sa.String(16), nullable=False),
            sa.Column("phase", sa.String(32), nullable=False, server_default=sa.text("''")),
            sa.Column("field_name", sa.String(48), nullable=False),
            sa.Column("value_text", sa.Text(), nullable=True),
            sa.Column("numeric_value", sa.Float(), nullable=True),
            sa.Column("systolic", sa.Float(), nullable=True),
            sa.Column("diastolic", sa.Float(), nullable=True),
            sa.Column("unit", sa.String(32), nullable=True),
            sa.Column("source_manifest_page_id", UUID(as_uuid=True), nullable=True),
            sa.Column("source_page", sa.Integer(), nullable=True),
            sa.Column("original_text", sa.Text(), nullable=True),
            sa.Column("extraction_method", sa.String(32), nullable=False),
            sa.Column("status", sa.String(24), nullable=False),
            sa.ForeignKeyConstraint(
                ["extraction_id", "job_id"],
                ["stage_c_ctmt_extractions.id", "stage_c_ctmt_extractions.job_id"],
                name="fk_stage_c_meas_extraction_job",
                ondelete="CASCADE",
            ),
            sa.ForeignKeyConstraint(
                ["source_manifest_page_id", "job_id"],
                ["pdf_manifest_pages.id", "pdf_manifest_pages.job_id"],
                name="fk_stage_c_meas_source_page_job",
            ),
            sa.UniqueConstraint("extraction_id", "scope", "phase", "field_name", name="uq_stage_c_meas_key"),
        )
        op.create_index("ix_stage_c_ctmt_measurements_extraction_id", "stage_c_ctmt_measurements", ["extraction_id"])
        op.create_index("ix_stage_c_ctmt_measurements_job_id", "stage_c_ctmt_measurements", ["job_id"])


def downgrade() -> None:
    bind = op.get_bind()
    insp = _get_inspector(bind)
    existing_tables = set(insp.get_table_names()) if insp is not None else set(_STAGE_D_TABLES)

    if insp is not None:
        for tbl in _STAGE_D_TABLES:
            if tbl in existing_tables:
                count = bind.execute(sa.text(f"SELECT COUNT(*) FROM {tbl}")).scalar_one()
                if count > 0:
                    raise RuntimeError(
                        f"Refusing to downgrade {revision}: table '{tbl}' has {count} persisted row(s)"
                    )

    for tbl in _STAGE_D_TABLES:
        if tbl in existing_tables:
            op.drop_table(tbl)

    if _has_constraint(insp, "pdf_manifest_pages", "uq_pdf_page_id_job"):
        op.drop_constraint("uq_pdf_page_id_job", "pdf_manifest_pages", type_="unique")
    if _has_constraint(insp, "pdf_processing_jobs", "uq_pdf_job_id_upload"):
        op.drop_constraint("uq_pdf_job_id_upload", "pdf_processing_jobs", type_="unique")
