"""Add auditable data_origin provenance column to uploads (Phase 13A)."""

import sqlalchemy as sa
from alembic import op

revision = "0013_upload_data_origin"
down_revision = "0012_stage_b_lead_source_box"
branch_labels = None
depends_on = None


def _has_column(table: str, column: str) -> bool:
    cols = {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}
    return column in cols


def upgrade() -> None:
    if not _has_column("uploads", "data_origin"):
        op.add_column(
            "uploads",
            sa.Column("data_origin", sa.String(24), nullable=False, server_default="unknown"),
        )


def downgrade() -> None:
    if _has_column("uploads", "data_origin"):
        op.drop_column("uploads", "data_origin")
