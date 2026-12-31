"""Add nullable normalized source_region coordinates to stage_c_ctmt_measurements."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0015_stage_c_source_region"
down_revision = "0014_study_adjudication"
branch_labels = None
depends_on = None


def _has_column(table: str, column: str, *, default_in_sql: bool) -> bool:
    if op.get_context().as_sql:
        return default_in_sql
    cols = {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}
    return column in cols


def upgrade() -> None:
    if not _has_column("stage_c_ctmt_measurements", "source_region", default_in_sql=False):
        op.add_column("stage_c_ctmt_measurements", sa.Column("source_region", JSONB, nullable=True))


def downgrade() -> None:
    if _has_column("stage_c_ctmt_measurements", "source_region", default_in_sql=True):
        op.drop_column("stage_c_ctmt_measurements", "source_region")
