"""Add nullable normalized source_page_box coordinates to stage_b_ecg_leads."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0012_stage_b_lead_source_box"
down_revision = "0011_printed_ecg"
branch_labels = None
depends_on = None


def _has_column(table: str, column: str) -> bool:
    cols = {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}
    return column in cols


def upgrade() -> None:
    if not _has_column("stage_b_ecg_leads", "source_page_box"):
        op.add_column("stage_b_ecg_leads", sa.Column("source_page_box", JSONB, nullable=True))


def downgrade() -> None:
    if _has_column("stage_b_ecg_leads", "source_page_box"):
        op.drop_column("stage_b_ecg_leads", "source_page_box")
