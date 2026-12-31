"""Merge the Phase 5 and Phase 7B revision branches and reconcile their schema differences

Phase 5 added ``0006_multimodal_findings`` and Phase 7B added ``0006_draft_report_context``. Both revise
``0005_pdf_jobs_created_at_nn`` and neither knows about the other, which left Alembic with two heads. This revision is
the merge point: it has BOTH as parents and contains no DDL.

Reconciliation (idempotent, no data loss): running the matrix against databases built by the real Phase 5 and 7B trees
showed that the two 0006 migrations leave small differences from what ``Base.metadata.create_all`` produces on a fresh
database. This revision aligns every path with the ORM models (the single source of truth):

* ``draft_report_contexts.created_at`` was created nullable (model: NOT NULL) -> backfill NULLs, set NOT NULL.
* server defaults the models do not declare (``draft_report_contexts.review_reasons`` / ``summary``,
  ``multimodal_findings.is_primary_flag``) are dropped; the ORM always supplies these values.

Why the merge itself is safe:

* The two branches touch disjoint objects. ``0006_multimodal_findings`` owns ``multimodal_findings`` and the
  ``created_at`` columns of ``ecg_findings`` / ``ctmt_findings``; ``0006_draft_report_context`` owns
  ``draft_report_contexts``. Neither reads or alters anything the other creates, so their relative order is irrelevant.
* Both are idempotent (each checks the live schema before acting), which matters because ``0001_initial`` builds the
  schema from the *current* ORM models: on a fresh database every one of these objects already exists by the time the
  0006 revisions run.
* A database stamped at either 0006 revision upgrades to this head by running exactly the other branch (and then this
  no-op), and a database at 0005 runs both. That covers every history that can exist in the field.

Downgrading this revision only "un-merges" it (the reconciliation is not reverted: it only makes the schema match the models): the database is left at both 0006 heads (two rows in
``alembic_version``). Use an explicit target (``alembic downgrade 0005_pdf_jobs_created_at_nn`` or ``base``) to go further;
``downgrade -1`` is ambiguous (Alembic: "Ambiguous walk") from the merge point; ``downgrade 0006_multimodal_findings`` un-merges. NOTE that downgrading ``0006_multimodal_findings`` drops
``multimodal_findings`` (persisted findings) - never run a downgrade against a database that holds data you need.

Revision ID: 0007_merge_phase5_phase7b
Revises: 0006_multimodal_findings, 0006_draft_report_context
"""

import sqlalchemy as sa
from alembic import op

revision = "0007_merge_phase5_phase7b"
down_revision = ("0006_multimodal_findings", "0006_draft_report_context")
branch_labels = None
depends_on = None


def _cols(table: str) -> dict[str, dict]:
    return {c["name"]: c for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    tables = set(sa.inspect(op.get_bind()).get_table_names())
    if "draft_report_contexts" in tables:
        cols = _cols("draft_report_contexts")
        if cols["created_at"]["nullable"]:
            op.execute("UPDATE draft_report_contexts SET created_at = now() WHERE created_at IS NULL")
            op.execute("ALTER TABLE draft_report_contexts ALTER COLUMN created_at SET NOT NULL")
        for name in ("review_reasons", "summary"):
            if cols[name].get("default") is not None:
                op.execute(f"ALTER TABLE draft_report_contexts ALTER COLUMN {name} DROP DEFAULT")
    if "multimodal_findings" in tables and _cols("multimodal_findings")["is_primary_flag"].get("default") is not None:
        op.execute("ALTER TABLE multimodal_findings ALTER COLUMN is_primary_flag DROP DEFAULT")


def downgrade() -> None:
    pass
