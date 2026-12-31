"""audit_log immutability trigger

Revision ID: 0002_audit_log_immutable
Revises: 0001_initial
Create Date: 2026-08-15
"""
from alembic import op

revision = "0002_audit_log_immutable"
down_revision = "0001_initial"
branch_labels = None
depends_on = None

_FUNCTION_SQL = """
CREATE OR REPLACE FUNCTION prevent_audit_log_mutation()
RETURNS TRIGGER AS $$
BEGIN
    RAISE EXCEPTION 'audit_log is append-only: % on audit_log is not permitted (§9.6)', TG_OP;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;
"""

# One statement per op.execute(): asyncpg cannot run several commands in a single prepared
# statement ("cannot insert multiple commands into a prepared statement"), which made
# `alembic upgrade head` fail on a clean PostgreSQL database.
_TRIGGER_SQL = (
    """
CREATE TRIGGER trg_audit_log_no_update
BEFORE UPDATE ON audit_log
FOR EACH ROW EXECUTE FUNCTION prevent_audit_log_mutation()
""",
    """
CREATE TRIGGER trg_audit_log_no_delete
BEFORE DELETE ON audit_log
FOR EACH ROW EXECUTE FUNCTION prevent_audit_log_mutation()
""",
)


def upgrade() -> None:
    op.execute(_FUNCTION_SQL)
    for stmt in _TRIGGER_SQL:
        op.execute(stmt)


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_audit_log_no_update ON audit_log")
    op.execute("DROP TRIGGER IF EXISTS trg_audit_log_no_delete ON audit_log")
    op.execute("DROP FUNCTION IF EXISTS prevent_audit_log_mutation")
