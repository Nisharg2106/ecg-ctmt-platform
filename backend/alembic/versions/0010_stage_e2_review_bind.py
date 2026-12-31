"""Phase 11 Stage E2: clinician approval snapshot binding on draft_reports.

Revision ID: 0010_stage_e2_review_bind
Revises: 0009_stage_e_ops
Create Date: 2026-12-10
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0010_stage_e2_review_bind"
down_revision = "0009_stage_e_ops"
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


def upgrade() -> None:
    bind = op.get_bind()
    insp = _get_inspector(bind)

    if not _has_col(insp, "draft_reports", "extraction_snapshot_id"):
        op.add_column("draft_reports", sa.Column("extraction_snapshot_id", sa.String(64), nullable=True))
    if not _has_col(insp, "draft_reports", "stage_b_extraction_ids"):
        op.add_column(
            "draft_reports",
            sa.Column("stage_b_extraction_ids", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        )
    if not _has_col(insp, "draft_reports", "stage_c_extraction_ids"):
        op.add_column(
            "draft_reports",
            sa.Column("stage_c_extraction_ids", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        )


def downgrade() -> None:
    bind = op.get_bind()
    insp = _get_inspector(bind)

    if _has_col(insp, "draft_reports", "stage_c_extraction_ids"):
        op.drop_column("draft_reports", "stage_c_extraction_ids")
    if _has_col(insp, "draft_reports", "stage_b_extraction_ids"):
        op.drop_column("draft_reports", "stage_b_extraction_ids")
    if _has_col(insp, "draft_reports", "extraction_snapshot_id"):
        op.drop_column("draft_reports", "extraction_snapshot_id")
