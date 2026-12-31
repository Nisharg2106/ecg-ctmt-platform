"""Add Phase 13B study_visits, study_visit_uploads, adjudication_reviews, and clinical_adjudications."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "0014_study_adjudication"
down_revision = "0013_upload_data_origin"
branch_labels = None
depends_on = None

_CUTOFF_FN_SQL = """
CREATE OR REPLACE FUNCTION prevent_study_visit_cutoff_mutation()
RETURNS TRIGGER AS $$
BEGIN
    IF OLD.earliest_eligible_prediction_time IS NOT NULL
       AND NEW.earliest_eligible_prediction_time IS DISTINCT FROM OLD.earliest_eligible_prediction_time THEN
        RAISE EXCEPTION 'earliest_eligible_prediction_time is immutable once locked on study_visits';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
"""

_CUTOFF_TRG_SQL = """
CREATE TRIGGER trg_study_visits_cutoff_immutable
BEFORE UPDATE ON study_visits
FOR EACH ROW EXECUTE FUNCTION prevent_study_visit_cutoff_mutation()
"""


def _has_table(table: str) -> bool:
    return table in set(sa.inspect(op.get_bind()).get_table_names())


def upgrade() -> None:
    if not _has_table("study_visits"):
        op.create_table(
            "study_visits",
            sa.Column("id", UUID(as_uuid=True), primary_key=True, nullable=False),
            sa.Column("study_visit_id", sa.String(64), nullable=False),
            sa.Column("patient_group_token", sa.String(64), nullable=False),
            sa.Column("data_origin", sa.String(24), nullable=False, server_default=sa.text("'unknown'")),
            sa.Column("earliest_eligible_prediction_time", sa.DateTime(timezone=True), nullable=True),
            sa.Column("cutoff_locked_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("verification_completed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("archived_by", UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=True),
            sa.Column("archive_reason", sa.String(256), nullable=True),
            sa.Column("created_by", UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.CheckConstraint(
                "data_origin IN ('real_clinical', 'synthetic', 'public_research', 'unknown')",
                name="ck_study_visits_data_origin",
            ),
        )
        op.create_index("ix_study_visits_study_visit_id", "study_visits", ["study_visit_id"], unique=True)
        op.create_index("ix_study_visits_patient_group_token", "study_visits", ["patient_group_token"], unique=False)

    op.execute(_CUTOFF_FN_SQL)
    op.execute("DROP TRIGGER IF EXISTS trg_study_visits_cutoff_immutable ON study_visits")
    op.execute(_CUTOFF_TRG_SQL)

    if not _has_table("study_visit_uploads"):
        op.create_table(
            "study_visit_uploads",
            sa.Column("id", UUID(as_uuid=True), primary_key=True, nullable=False),
            sa.Column(
                "study_visit_pk",
                UUID(as_uuid=True),
                sa.ForeignKey("study_visits.id", ondelete="RESTRICT"),
                nullable=False,
            ),
            sa.Column(
                "upload_id",
                UUID(as_uuid=True),
                sa.ForeignKey("uploads.id", ondelete="RESTRICT"),
                nullable=False,
            ),
            sa.Column("modality_role", sa.String(24), nullable=False),
            sa.Column("linkage_source", sa.String(64), nullable=False),
            sa.Column("linked_by", UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
            sa.Column("linked_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("deactivated_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("deactivated_by", UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=True),
            sa.Column("deactivation_reason", sa.String(256), nullable=True),
            sa.CheckConstraint(
                "modality_role IN ('ecg', 'ctmt', 'paired_bundle')",
                name="ck_study_visit_uploads_modality_role",
            ),
        )
        op.create_index("ix_study_visit_uploads_study_visit_pk", "study_visit_uploads", ["study_visit_pk"], unique=False)
        op.create_index("ix_study_visit_uploads_upload_id", "study_visit_uploads", ["upload_id"], unique=False)
        op.create_index(
            "uq_study_visit_active_upload",
            "study_visit_uploads",
            ["upload_id"],
            unique=True,
            postgresql_where=sa.text("is_active"),
        )

    if not _has_table("adjudication_reviews"):
        op.create_table(
            "adjudication_reviews",
            sa.Column("id", UUID(as_uuid=True), primary_key=True, nullable=False),
            sa.Column(
                "study_visit_pk",
                UUID(as_uuid=True),
                sa.ForeignKey("study_visits.id", ondelete="RESTRICT"),
                nullable=False,
            ),
            sa.Column("target_name", sa.String(64), nullable=False),
            sa.Column("review_role", sa.String(24), nullable=False),
            sa.Column(
                "reviewer_id",
                UUID(as_uuid=True),
                sa.ForeignKey("users.id", ondelete="RESTRICT"),
                nullable=False,
            ),
            sa.Column("review_status", sa.String(24), nullable=False),
            sa.Column("proposed_outcome", sa.String(24), nullable=True),
            sa.Column("outcome_provenance", sa.String(64), nullable=False),
            sa.Column("evidence_reference_id", sa.String(128), nullable=False),
            sa.Column("evidence_date", sa.DateTime(timezone=True), nullable=True),
            sa.Column("criteria_version", sa.String(32), nullable=False),
            sa.Column("blinded_to_model_outputs", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("blinded_to_index_interpretation", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.CheckConstraint(
                "review_role IN ('reviewer_1', 'reviewer_2', 'consensus_tiebreak')",
                name="ck_adj_reviews_role",
            ),
            sa.CheckConstraint(
                "(review_status = 'submitted' AND proposed_outcome IN ('positive', 'negative', 'indeterminate')) "
                "OR (review_status = 'insufficient_evidence' AND proposed_outcome IS NULL)",
                name="ck_adj_reviews_status_outcome",
            ),
            sa.CheckConstraint(
                "blinded_to_model_outputs IS TRUE AND blinded_to_index_interpretation IS TRUE",
                name="ck_adj_reviews_mandatory_blinding",
            ),
        )
        op.create_index("ix_adjudication_reviews_study_visit_pk", "adjudication_reviews", ["study_visit_pk"], unique=False)
        op.create_index("ix_adjudication_reviews_reviewer_id", "adjudication_reviews", ["reviewer_id"], unique=False)
        op.create_index(
            "uq_adjudication_reviews_active_reviewer",
            "adjudication_reviews",
            ["study_visit_pk", "target_name", "reviewer_id"],
            unique=True,
            postgresql_where=sa.text("is_active"),
        )

    if not _has_table("clinical_adjudications"):
        op.create_table(
            "clinical_adjudications",
            sa.Column("id", UUID(as_uuid=True), primary_key=True, nullable=False),
            sa.Column(
                "study_visit_pk",
                UUID(as_uuid=True),
                sa.ForeignKey("study_visits.id", ondelete="RESTRICT"),
                nullable=False,
            ),
            sa.Column("target_name", sa.String(64), nullable=False),
            sa.Column("workflow_status", sa.String(24), nullable=False),
            sa.Column("clinical_outcome", sa.String(24), nullable=True),
            sa.Column("resolution_method", sa.String(32), nullable=True),
            sa.Column("conflict_detected", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            sa.Column("outcome_provenance", sa.String(64), nullable=True),
            sa.Column("evidence_date", sa.DateTime(timezone=True), nullable=True),
            sa.Column("criteria_version", sa.String(32), nullable=True),
            sa.Column("reviewer_id", UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=True),
            sa.Column("blinded_to_model_outputs", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("blinded_to_index_interpretation", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("adjudicated_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("is_current", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column(
                "supersedes_id",
                UUID(as_uuid=True),
                sa.ForeignKey("clinical_adjudications.id", ondelete="RESTRICT"),
                nullable=True,
            ),
            sa.CheckConstraint(
                "workflow_status IN ('pending', 'completed', 'insufficient_evidence')",
                name="ck_clinical_adj_workflow_status",
            ),
            sa.CheckConstraint(
                "resolution_method IS NULL OR resolution_method IN "
                "('single_reviewer', 'dual_concordant', 'consensus_tiebreak')",
                name="ck_clinical_adj_resolution_method",
            ),
            sa.CheckConstraint(
                "blinded_to_model_outputs IS TRUE AND blinded_to_index_interpretation IS TRUE",
                name="ck_clinical_adj_mandatory_blinding",
            ),
            sa.CheckConstraint(
                "(workflow_status = 'completed' "
                "AND clinical_outcome IN ('positive', 'negative', 'indeterminate') "
                "AND adjudicated_at IS NOT NULL "
                "AND reviewer_id IS NOT NULL "
                "AND COALESCE(outcome_provenance, '') <> '') "
                "OR (workflow_status IN ('pending', 'insufficient_evidence') AND clinical_outcome IS NULL)",
                name="ck_clinical_adj_status_outcome_consistency",
            ),
        )
        op.create_index("ix_clinical_adjudications_study_visit_pk", "clinical_adjudications", ["study_visit_pk"], unique=False)
        op.create_index(
            "uq_clinical_adj_current",
            "clinical_adjudications",
            ["study_visit_pk", "target_name"],
            unique=True,
            postgresql_where=sa.text("is_current"),
        )


def downgrade() -> None:
    if _has_table("clinical_adjudications"):
        op.drop_table("clinical_adjudications")
    if _has_table("adjudication_reviews"):
        op.drop_table("adjudication_reviews")
    if _has_table("study_visit_uploads"):
        op.drop_table("study_visit_uploads")
    if _has_table("study_visits"):
        op.execute("DROP TRIGGER IF EXISTS trg_study_visits_cutoff_immutable ON study_visits")
        op.execute("DROP FUNCTION IF EXISTS prevent_study_visit_cutoff_mutation")
        op.drop_table("study_visits")
