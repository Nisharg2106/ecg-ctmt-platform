"""tmt_stage_measurements: add pvc_count, target_hr_pct, st_level_by_lead,
and PhaseName.recovery_6

[EVIDENCE-2]: structural review of multiple real, multi-vendor CTMT
bundles (no patient data retained anywhere — §20 item 9) showed a PVC
count column, a per-phase target-HR percentage, full 12-lead ST-level
reporting on some vendors' summary pages, and up to 6 recovery captures.

Revision ID: 0003_evidence2_ctmt_fields
Revises: 0002_audit_log_immutable
Create Date: 2026-08-16
"""
from alembic import op

revision = "0003_evidence2_ctmt_fields"
down_revision = "0002_audit_log_immutable"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Postgres enums must be altered explicitly to add a new value.
    op.execute("ALTER TYPE phase_name ADD VALUE IF NOT EXISTS 'recovery_6'")

    # NOTE: 0001_initial builds the schema from the *current* ORM models (Base.metadata.create_all),
    # so on a clean database these columns already exist. IF NOT EXISTS keeps this revision a
    # no-op there while still upgrading a database that genuinely lacks them.
    op.execute("ALTER TABLE tmt_stage_measurements ADD COLUMN IF NOT EXISTS pvc_count INTEGER")
    op.execute("ALTER TABLE tmt_stage_measurements ADD COLUMN IF NOT EXISTS target_hr_pct DOUBLE PRECISION")
    op.execute("ALTER TABLE tmt_stage_measurements ADD COLUMN IF NOT EXISTS st_level_by_lead JSONB")


def downgrade() -> None:
    op.execute("ALTER TABLE tmt_stage_measurements DROP COLUMN IF EXISTS st_level_by_lead")
    op.execute("ALTER TABLE tmt_stage_measurements DROP COLUMN IF EXISTS target_hr_pct")
    op.execute("ALTER TABLE tmt_stage_measurements DROP COLUMN IF EXISTS pvc_count")
    # Note: Postgres does not support removing an enum value; downgrade
    # leaves 'recovery_6' in the type (harmless no-op for rollback purposes).
