"""Alembic must build the schema from nothing on a REAL PostgreSQL (asyncpg) and match the ORM models.

Offline SQL generation and `Base.metadata.create_all` (used by the other tests) do NOT prove this: they
missed that 0002 could not run under asyncpg and that 0003/0004 collided with a create_all-based 0001.
Uses its own throw-away database; never run against a database holding real data.
"""
import os
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

ADMIN_URL = os.environ.get("MIGRATION_TEST_ADMIN_URL", "postgresql+psycopg2://ecg_app:ecg_app_dev_password@localhost:5435/postgres")
DB_NAME = "ecg_ctmt_migration_test"
BACKEND = Path(__file__).resolve().parents[1]


def _reachable() -> bool:
    try:
        with create_engine(ADMIN_URL).connect():
            return True
    except Exception:  # noqa: BLE001  (any failure => skip)
        return False


pytestmark = pytest.mark.skipif(not _reachable(), reason="PostgreSQL not reachable")


def _alembic(url: str, *args: str, cwd: Path = BACKEND) -> subprocess.CompletedProcess:
    env = {**os.environ, "DATABASE_URL": url}
    return subprocess.run([sys.executable, "-m", "alembic", *args], cwd=cwd, env=env, capture_output=True, text=True, check=False)


@pytest.fixture()
def scratch_db():
    admin = create_engine(ADMIN_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        c.execute(text(f"DROP DATABASE IF EXISTS {DB_NAME}"))
        c.execute(text(f"CREATE DATABASE {DB_NAME}"))
    sync = make_url(ADMIN_URL).set(database=DB_NAME)
    with create_engine(sync, isolation_level="AUTOCOMMIT").connect() as c:
        c.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    yield sync
    with admin.connect() as c:
        c.execute(text(f"DROP DATABASE IF EXISTS {DB_NAME} WITH (FORCE)"))


def test_upgrade_head_downgrade_base_and_no_drift(scratch_db):
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext

    from app.models import Base

    async_url = scratch_db.set(drivername="postgresql+asyncpg").render_as_string(hide_password=False)
    # downgrade targets are explicit: `-1` is ambiguous from the 0007 merge point ("Ambiguous walk").
    # Going back to 0003 drops the PDF tables, so the 2nd upgrade runs 0004's real create_table path.
    for step in (("upgrade", "head"), ("downgrade", "0003_evidence2_ctmt_fields"), ("upgrade", "head")):
        r = _alembic(async_url, *step)
        assert r.returncode == 0, f"alembic {' '.join(step)} failed:\n{r.stderr[-1500:]}"

    with create_engine(scratch_db).connect() as c:
        assert compare_metadata(MigrationContext.configure(c), Base.metadata) == [], "migrated schema drifts from the ORM models"
        triggers = {r[0] for r in c.execute(text(
            "select tgname from pg_trigger where tgrelid='audit_log'::regclass and not tgisinternal"))}
        assert triggers == {"trg_audit_log_no_update", "trg_audit_log_no_delete"}

    r = _alembic(async_url, "downgrade", "base")
    assert r.returncode == 0, r.stderr[-1500:]


def test_audit_log_is_append_only_after_migration(scratch_db):
    async_url = scratch_db.set(drivername="postgresql+asyncpg").render_as_string(hide_password=False)
    assert _alembic(async_url, "upgrade", "head").returncode == 0
    with create_engine(scratch_db, isolation_level="AUTOCOMMIT").connect() as c:
        c.execute(text("INSERT INTO audit_log (id, action, resource_type, resource_id, details) "
                       "VALUES (gen_random_uuid(), 'a', 'x', '1', '{}')"))
        for stmt in ("UPDATE audit_log SET action='b'", "DELETE FROM audit_log"):
            with pytest.raises(Exception, match="append-only"):
                c.execute(text(stmt))


def test_empty_stage_d_schema_can_downgrade_and_reupgrade(scratch_db):
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext
    from app.models import Base

    async_url = scratch_db.set(drivername="postgresql+asyncpg").render_as_string(hide_password=False)
    for step in (("upgrade", "head"), ("downgrade", "0007_merge_phase5_phase7b"), ("upgrade", "head")):
        r = _alembic(async_url, *step)
        assert r.returncode == 0, f"alembic {' '.join(step)} failed:\n{r.stderr[-1500:]}"

    with create_engine(scratch_db).connect() as c:
        assert compare_metadata(MigrationContext.configure(c), Base.metadata) == []


def test_populated_stage_d_schema_refuses_downgrade_and_preserves_data(scratch_db):
    import uuid

    async_url = scratch_db.set(drivername="postgresql+asyncpg").render_as_string(hide_password=False)
    assert _alembic(async_url, "upgrade", "head").returncode == 0

    uid, upload_id, job_id, ext_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    with create_engine(scratch_db, isolation_level="AUTOCOMMIT").connect() as c:
        c.execute(
            text("INSERT INTO users (id, role, auth_provider_id, hashed_password) VALUES (:id, 'clinician', 'mig@example.com', 'x')"),
            {"id": str(uid)},
        )
        c.execute(
            text("INSERT INTO uploads (id, hospital_reference_key, source_format, storage_uri, uploaded_by) VALUES (:id, 'REF-MIG', 'pdf', 's3://b/x.pdf', :u)"),
            {"id": str(upload_id), "u": str(uid)},
        )
        c.execute(
            text("INSERT INTO pdf_processing_jobs (id, upload_id, file_index, source_storage_uri, status, attempts) VALUES (:id, :u, 0, 's3://b/x.pdf', 'completed', 1)"),
            {"id": str(job_id), "u": str(upload_id)},
        )
        c.execute(
            text(
                "INSERT INTO stage_c_ctmt_extractions "
                "(id, upload_id, job_id, template_name, extractor_version, extraction_methods_used, "
                "extraction_status, review_required, review_reasons, warnings, errors, is_current) "
                "VALUES (:id, :u, :j, 'alpha', 'v1', '[\"embedded_text\"]'::jsonb, 'extracted', false, '[]'::jsonb, '[]'::jsonb, '[]'::jsonb, true)"
            ),
            {"id": str(ext_id), "u": str(upload_id), "j": str(job_id)},
        )

    r = _alembic(async_url, "downgrade", "0007_merge_phase5_phase7b")
    assert r.returncode != 0
    assert "Refusing to downgrade" in r.stderr

    with create_engine(scratch_db).connect() as c:
        cnt = c.execute(text("SELECT COUNT(*) FROM stage_c_ctmt_extractions")).scalar_one()
        assert cnt == 1


def test_upgrade_from_seeded_pre_stage_d_0007_backup_preserves_legacy_rows(scratch_db):
    import uuid
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext
    from app.models import Base

    backup_backend = BACKEND.parent.parent / "ecg-ctmt-platform-phase8-backup-20261210" / "backend"
    if not backup_backend.is_dir():
        pytest.skip("Pre-Stage-D backup directory not present")

    async_url = scratch_db.set(drivername="postgresql+asyncpg").render_as_string(hide_password=False)
    r_pre = _alembic(async_url, "upgrade", "0007_merge_phase5_phase7b", cwd=backup_backend)
    assert r_pre.returncode == 0, r_pre.stderr[-1500:]

    uid, upload_id, job_id, page_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    with create_engine(scratch_db, isolation_level="AUTOCOMMIT").connect() as c:
        c.execute(
            text("INSERT INTO users (id, role, auth_provider_id, hashed_password) VALUES (:id, 'clinician', 'legacy@example.com', 'x')"),
            {"id": str(uid)},
        )
        c.execute(
            text("INSERT INTO uploads (id, hospital_reference_key, source_format, storage_uri, uploaded_by) VALUES (:id, 'REF-LEGACY', 'pdf', 's3://b/leg.pdf', :u)"),
            {"id": str(upload_id), "u": str(uid)},
        )
        c.execute(
            text("INSERT INTO pdf_processing_jobs (id, upload_id, file_index, source_storage_uri, status, attempts) VALUES (:id, :u, 0, 's3://b/leg.pdf', 'completed', 1)"),
            {"id": str(job_id), "u": str(upload_id)},
        )
        c.execute(
            text(
                "INSERT INTO pdf_manifest_pages "
                "(id, job_id, page_number, page_type, rule_score, confidence_calibrated, text_source, "
                "rotation_cw_deg, orientation_reliable, extraction_status, review_status, review_reasons, signals, quality) "
                "VALUES (:id, :j, 1, 'ctmt', 0.9, false, 'embedded', 0, true, 'extracted', 'not_required', '[]'::jsonb, '[]'::jsonb, '{}'::jsonb)"
            ),
            {"id": str(page_id), "j": str(job_id)},
        )

    r_up = _alembic(async_url, "upgrade", "head", cwd=BACKEND)
    assert r_up.returncode == 0, r_up.stderr[-1500:]

    with create_engine(scratch_db).connect() as c:
        assert c.execute(text("SELECT COUNT(*) FROM uploads WHERE id = :id"), {"id": str(upload_id)}).scalar_one() == 1
        assert c.execute(text("SELECT COUNT(*) FROM pdf_manifest_pages WHERE id = :id"), {"id": str(page_id)}).scalar_one() == 1
        assert compare_metadata(MigrationContext.configure(c), Base.metadata) == []


def test_stage_e1_0009_upgrade_and_non_destructive_downgrade(scratch_db):
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext
    from app.models import Base

    async_url = scratch_db.set(drivername="postgresql+asyncpg").render_as_string(hide_password=False)
    for step in (("upgrade", "head"), ("downgrade", "0008_stage_d_extractions"), ("upgrade", "head")):
        r = _alembic(async_url, *step)
        assert r.returncode == 0, f"alembic {' '.join(step)} failed:\n{r.stderr[-1500:]}"

    with create_engine(scratch_db).connect() as c:
        assert compare_metadata(MigrationContext.configure(c), Base.metadata) == []


def test_stage_e2_0010_upgrade_and_downgrade(scratch_db):
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext
    from app.models import Base

    async_url = scratch_db.set(drivername="postgresql+asyncpg").render_as_string(hide_password=False)
    for step in (("upgrade", "head"), ("downgrade", "0009_stage_e_ops"), ("upgrade", "head")):
        r = _alembic(async_url, *step)
        assert r.returncode == 0, f"alembic {' '.join(step)} failed:\n{r.stderr[-1500:]}"

    with create_engine(scratch_db).connect() as c:
        assert compare_metadata(MigrationContext.configure(c), Base.metadata) == []
