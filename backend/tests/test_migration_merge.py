"""The Phase 5 / Phase 7B Alembic merge (0007_merge_phase5_phase7b), proven on a REAL PostgreSQL.

Both 0006 revisions revise 0005. This file checks the graph shape and that every history a deployed database can be in
reaches the same schema as a fresh database. Historical schemas are emulated inside this repo (so CI needs no old
trees): a "Phase 5" database has no draft_report_contexts; a "Phase 7B" database has no multimodal_findings and no
finding created_at columns. The emulation was validated once against databases built by the real Phase 5 and Phase 7B
trees (identical schema snapshots; see docs/PHASE8_INTEGRATION_REPORT.md). Throw-away databases only.
"""
import os
import subprocess
import sys
from pathlib import Path

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

ADMIN_URL = os.environ.get("MIGRATION_TEST_ADMIN_URL", "postgresql+psycopg2://ecg_app:ecg_app_dev_password@localhost:5435/postgres")
BACKEND = Path(__file__).resolve().parents[1]
CURRENT_HEAD = "0015_stage_c_source_region"
MERGE, P5_HEAD, B_HEAD, BASE5 = "0007_merge_phase5_phase7b", "0006_multimodal_findings", "0006_draft_report_context", "0005_pdf_jobs_created_at_nn"


def _reachable() -> bool:
    try:
        with create_engine(ADMIN_URL).connect():
            return True
    except Exception:  # noqa: BLE001
        return False


def _script() -> ScriptDirectory:
    return ScriptDirectory.from_config(Config(str(BACKEND / "alembic.ini")))


# ------------------------------------------------------------------ graph (no database needed)
def test_single_head_and_merge_parents():
    s = _script()
    heads = s.get_heads()
    assert len(heads) == 1
    assert heads == [CURRENT_HEAD]
    rev = s.get_revision(MERGE)
    assert set(rev.down_revision) == {P5_HEAD, B_HEAD}
    for r in (P5_HEAD, B_HEAD):
        assert s.get_revision(r).down_revision == BASE5
    revisions = list(s.walk_revisions())
    assert any(r.revision == MERGE for r in revisions)
    assert max(len(r.revision) for r in revisions) <= 32  # alembic_version.version_num is VARCHAR(32)


# ------------------------------------------------------------------ database scenarios
pytestmark_db = pytest.mark.skipif(not _reachable(), reason="PostgreSQL not reachable")


def _alembic(url, *args):
    env = {**os.environ, "DATABASE_URL": url}
    return subprocess.run([sys.executable, "-m", "alembic", *args], cwd=BACKEND, env=env, capture_output=True, text=True, check=False)


@pytest.fixture()
def make_db():
    created = []
    admin = create_engine(ADMIN_URL, isolation_level="AUTOCOMMIT")

    def make(name):
        name = f"ecg_mig_merge_{name}"
        with admin.connect() as c:
            c.execute(text(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)"))
            c.execute(text(f"CREATE DATABASE {name}"))
        created.append(name)
        return make_url(ADMIN_URL).set(database=name)

    yield make
    with admin.connect() as c:
        for n in created:
            c.execute(text(f"DROP DATABASE IF EXISTS {n} WITH (FORCE)"))


def _async(url):
    return url.set(drivername="postgresql+asyncpg").render_as_string(hide_password=False)


def _up(url, rev="head"):
    r = _alembic(_async(url), "upgrade", rev)
    assert r.returncode == 0, r.stderr[-1500:]


def _version(url):
    with create_engine(url).connect() as c:
        return sorted(x[0] for x in c.execute(text("select version_num from alembic_version")))


def _snapshot(url):
    q = {
        "columns": "select table_name, column_name, data_type, udt_name, is_nullable, coalesce(column_default,'') from information_schema.columns where table_schema='public' and table_name<>'alembic_version' order by 1,2",
        "indexes": "select tablename, indexdef from pg_indexes where schemaname='public' order by 1,2",
        "constraints": "select conrelid::regclass::text, conname, pg_get_constraintdef(oid) from pg_constraint where connamespace='public'::regnamespace order by 1,2",
        "triggers": "select tgrelid::regclass::text, tgname from pg_trigger where not tgisinternal order by 1,2",
    }
    with create_engine(url).connect() as c:
        return {k: [tuple(map(str, r)) for r in c.execute(text(v))] for k, v in q.items()}


def _drift(url):
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext

    from app.models import Base

    with create_engine(url).connect() as c:
        return compare_metadata(MigrationContext.configure(c), Base.metadata)


def _exec(url, *stmts):
    with create_engine(url, isolation_level="AUTOCOMMIT").connect() as c:
        for st in stmts:
            c.execute(text(st))


_AS_PHASE5 = ("DROP TABLE IF EXISTS draft_report_contexts",)
_AS_PHASE7B = ("DROP TABLE IF EXISTS multimodal_findings", "ALTER TABLE ecg_findings DROP COLUMN IF EXISTS created_at",
               "ALTER TABLE ctmt_findings DROP COLUMN IF EXISTS created_at")


@pytestmark_db
def test_fresh_database_reaches_merge_head_without_drift(make_db):
    u = make_db("fresh")
    _up(u)
    assert _version(u) == [CURRENT_HEAD] and _drift(u) == []


@pytestmark_db
@pytest.mark.parametrize("name,start,strip", [("p5", P5_HEAD, _AS_PHASE5), ("p7b", B_HEAD, _AS_PHASE7B), ("v0005", BASE5, _AS_PHASE5 + _AS_PHASE7B),
                                              ("p5_stamped_only", P5_HEAD, ()), ("p7b_stamped_only", B_HEAD, ())])
def test_every_history_upgrades_to_the_same_schema(make_db, name, start, strip):
    fresh = make_db("ref")
    _up(fresh)
    u = make_db(name)
    _up(u, start)
    _exec(u, "insert into audit_log (id, action, resource_type, resource_id, details) values (gen_random_uuid(),'seed','x','1','{}')", *strip)
    _up(u)
    assert _version(u) == [CURRENT_HEAD]
    assert _drift(u) == []
    assert _snapshot(u) == _snapshot(fresh), "schema differs from a fresh upgrade"
    with create_engine(u).connect() as c:
        assert c.execute(text("select count(*) from audit_log where action='seed'")).scalar() == 1  # existing data survives


@pytestmark_db
def test_downgrade_behaviour(make_db):
    u = make_db("down")
    a = _async(u)
    _up(u)
    assert _alembic(a, "downgrade", MERGE).returncode == 0
    assert _version(u) == [MERGE]
    assert _alembic(a, "downgrade", "-1").returncode != 0  # ambiguous from a merge point: explicit targets are required
    assert _alembic(a, "downgrade", P5_HEAD).returncode == 0
    assert _version(u) == sorted([P5_HEAD, B_HEAD])  # un-merged, both branches still applied
    assert _alembic(a, "downgrade", BASE5).returncode == 0 and _version(u) == [BASE5]
    _up(u)
    assert _version(u) == [CURRENT_HEAD] and _drift(u) == []
    assert _alembic(a, "downgrade", "base").returncode == 0
    with create_engine(u).connect() as c:
        assert c.execute(text("select count(*) from pg_tables where schemaname='public' and tablename<>'alembic_version'")).scalar() == 0
