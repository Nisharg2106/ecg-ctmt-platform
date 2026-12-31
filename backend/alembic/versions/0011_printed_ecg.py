"""Store page-level printed ECG measurements separately from waveforms."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0011_printed_ecg"
down_revision = "0010_stage_e2_review_bind"
branch_labels = None
depends_on = None


def _has_column(table: str, column: str) -> bool:
    cols = {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}
    return column in cols


def upgrade() -> None:
    if not _has_column("pdf_manifest_pages", "printed_ecg"):
        op.add_column("pdf_manifest_pages", sa.Column("printed_ecg", JSONB, nullable=True))


def downgrade() -> None:
    if _has_column("pdf_manifest_pages", "printed_ecg"):
        op.drop_column("pdf_manifest_pages", "printed_ecg")
