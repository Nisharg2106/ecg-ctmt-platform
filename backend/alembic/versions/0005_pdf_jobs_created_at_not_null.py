"""pdf_processing_jobs.created_at NOT NULL (align migrated schema with the ORM model)

Revision ID: 0005_pdf_jobs_created_at_nn
Revises: 0004_pdf_page_manifest
Create Date: 2026-10-17

Migration 0004 created this column as nullable while the model declares it NOT NULL, so a database
upgraded through 0004 drifted from one built by 0001. Idempotent: a no-op if already NOT NULL.
"""
from alembic import op

revision = "0005_pdf_jobs_created_at_nn"
down_revision = "0004_pdf_page_manifest"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("UPDATE pdf_processing_jobs SET created_at = now() WHERE created_at IS NULL")
    op.execute("ALTER TABLE pdf_processing_jobs ALTER COLUMN created_at SET NOT NULL")


def downgrade() -> None:
    op.execute("ALTER TABLE pdf_processing_jobs ALTER COLUMN created_at DROP NOT NULL")
