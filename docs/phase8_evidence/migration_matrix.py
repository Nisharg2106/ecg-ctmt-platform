"""Migration compatibility matrix. Every database is a throw-away DB on the scratch cluster (127.0.0.1:55432)."""
import json, os, subprocess, sys
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

ADMIN = "postgresql+psycopg2://ecg_app:ecg_app_dev_password@127.0.0.1:55432/postgres"
TREES = {"merged": "/home/claude/p8/backend", "p5": "/tmp/tree_p5/backend", "p7b": "/home/claude/src/phase7b-wip/backend"}
PY = "/home/claude/venv311/bin/python"
RESULTS = []

def db(name):
    a = create_engine(ADMIN, isolation_level="AUTOCOMMIT")
    with a.connect() as c:
        c.execute(text(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")); c.execute(text(f"CREATE DATABASE {name}"))
    return make_url(ADMIN).set(database=name)

def alembic(url, tree, *args):
    env = {**os.environ, "DATABASE_URL": url.set(drivername="postgresql+asyncpg").render_as_string(hide_password=False),
           "PYTHONPATH": TREES[tree]}
    r = subprocess.run([PY, "-m", "alembic", *args], cwd=TREES[tree], env=env, capture_output=True, text=True)
    return r

def versions(url):
    with create_engine(url).connect() as c:
        try: return sorted(r[0] for r in c.execute(text("select version_num from alembic_version")))
        except Exception: return None

def snapshot(url):
    q = {
     "columns": "select table_name, column_name, data_type, udt_name, is_nullable, coalesce(column_default,'') from information_schema.columns where table_schema='public' and table_name<>'alembic_version' order by 1,2",
     "indexes": "select tablename, indexdef from pg_indexes where schemaname='public' order by 1,2",
     "constraints": "select conrelid::regclass::text, conname, pg_get_constraintdef(oid) from pg_constraint where connamespace='public'::regnamespace order by 1,2",
     "triggers": "select tgrelid::regclass::text, tgname from pg_trigger where not tgisinternal order by 1,2",
     "enums": "select t.typname, string_agg(e.enumlabel, ',' order by e.enumsortorder) from pg_type t join pg_enum e on e.enumtypid=t.oid group by 1 order by 1",
     "extensions": "select extname from pg_extension order by 1",
    }
    with create_engine(url).connect() as c:
        return {k: [list(map(str, r)) for r in c.execute(text(v))] for k, v in q.items()}

def drift(url):
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext
    sys.path.insert(0, TREES["merged"])
    from app.models import Base
    with create_engine(url).connect() as c:
        return [str(d) for d in compare_metadata(MigrationContext.configure(c), Base.metadata)]

def rec(name, ok, detail=""):
    RESULTS.append({"scenario": name, "pass": bool(ok), "detail": detail}); print(("PASS " if ok else "FAIL ") + name + (f"  -- {detail}" if detail else ""))

def run(url, tree, *a):
    r = alembic(url, tree, *a)
    if r.returncode != 0: print("   alembic", tree, a, "FAILED:", r.stderr[-600:])
    return r.returncode == 0

snaps = {}
# S1 fresh DB -> merged head
u = db("mig_s1_fresh"); ok = run(u, "merged", "upgrade", "head")
rec("S1 fresh database -> merged head", ok and versions(u) == ["0007_merge_phase5_phase7b"], str(versions(u)))
d = drift(u); rec("S1 no ORM drift after fresh upgrade", d == [], str(d)[:300]); snaps["S1_fresh"] = snapshot(u)

# S2 database created by the REAL Phase 5 tree (head = 0006_multimodal_findings) -> merged head
u = db("mig_s2_p5"); ok0 = run(u, "p5", "upgrade", "head"); v0 = versions(u)
with create_engine(u).connect() as c:
    pre_tables = {r[0] for r in c.execute(text("select tablename from pg_tables where schemaname='public'"))}
rec("S2a Phase 5 tree builds its own DB (precondition)", ok0 and v0 == ["0006_multimodal_findings"] and "draft_report_contexts" not in pre_tables, f"{v0}, has draft_report_contexts={'draft_report_contexts' in pre_tables}")
with create_engine(u, isolation_level="AUTOCOMMIT").connect() as c:   # seed one real row so we can prove data survives
    c.execute(text("insert into audit_log (id, action, resource_type, resource_id, details) values (gen_random_uuid(),'seed','x','1','{}')"))
ok = run(u, "merged", "upgrade", "head")
with create_engine(u).connect() as c:
    n = c.execute(text("select count(*) from audit_log where action='seed'")).scalar(); has = c.execute(text("select to_regclass('draft_report_contexts') is not null and to_regclass('multimodal_findings') is not null")).scalar()
rec("S2 Phase 5 history -> merged head (adds draft_report_contexts, keeps multimodal_findings, data preserved)", ok and versions(u) == ["0007_merge_phase5_phase7b"] and n == 1 and has, f"{versions(u)} rows={n}")
rec("S2 no ORM drift", drift(u) == []); snaps["S2_from_p5"] = snapshot(u)

# S3 database created by the REAL Phase 7B tree (head = 0006_draft_report_context) -> merged head
u = db("mig_s3_p7b"); ok0 = run(u, "p7b", "upgrade", "head"); v0 = versions(u)
with create_engine(u).connect() as c:
    pre = {r[0] for r in c.execute(text("select tablename from pg_tables where schemaname='public'"))}
    legacy_cols = c.execute(text("select count(*) from information_schema.columns where table_name in ('ecg_findings','ctmt_findings') and column_name='created_at'")).scalar()
rec("S3a Phase 7B tree builds its own DB (precondition)", ok0 and v0 == ["0006_draft_report_context"] and "multimodal_findings" not in pre and legacy_cols == 0, f"{v0}, multimodal_findings present={'multimodal_findings' in pre}, finding created_at cols={legacy_cols}")
with create_engine(u, isolation_level="AUTOCOMMIT").connect() as c:
    c.execute(text("insert into audit_log (id, action, resource_type, resource_id, details) values (gen_random_uuid(),'seed','x','1','{}')"))
ok = run(u, "merged", "upgrade", "head")
with create_engine(u).connect() as c:
    n = c.execute(text("select count(*) from audit_log where action='seed'")).scalar()
    cols = c.execute(text("select count(*) from information_schema.columns where table_name in ('ecg_findings','ctmt_findings') and column_name='created_at'")).scalar()
    has = c.execute(text("select to_regclass('multimodal_findings') is not null")).scalar()
rec("S3 Phase 7B history -> merged head (adds multimodal_findings + created_at cols, data preserved)", ok and versions(u) == ["0007_merge_phase5_phase7b"] and n == 1 and has and cols == 2, f"{versions(u)} rows={n} created_at cols={cols}")
rec("S3 no ORM drift", drift(u) == []); snaps["S3_from_p7b"] = snapshot(u)

# S4 legacy 0005 database (Phase 5 tree downgraded to 0005) -> merged head
u = db("mig_s4_0005"); run(u, "p5", "upgrade", "head"); run(u, "p5", "downgrade", "0005_pdf_jobs_created_at_nn")
v0 = versions(u)
ok = run(u, "merged", "upgrade", "head")
rec("S4 database at 0005 -> merged head (both branches run)", ok and v0 == ["0005_pdf_jobs_created_at_nn"] and versions(u) == ["0007_merge_phase5_phase7b"], f"{v0} -> {versions(u)}")
rec("S4 no ORM drift", drift(u) == []); snaps["S4_from_0005"] = snapshot(u)

# S5 stamped-only compatibility (what a staging DB that merely records a revision looks like)
for name, rev in (("S5a", "0006_multimodal_findings"), ("S5b", "0006_draft_report_context")):
    u = db(f"mig_{name.lower()}_stamp")
    base = "p5" if rev.endswith("findings") else "p7b"
    run(u, base, "upgrade", "head"); ok = run(u, "merged", "upgrade", "head")
    rec(f"{name} DB at {rev} -> merged head", ok and versions(u) == ["0007_merge_phase5_phase7b"], str(versions(u)))

# S6 idempotency / re-run / current
u = db("mig_s6"); run(u, "merged", "upgrade", "head")
rec("S6 re-running upgrade head is a no-op", run(u, "merged", "upgrade", "head") and versions(u) == ["0007_merge_phase5_phase7b"])

# S7 downgrade behaviour
u = db("mig_s7"); run(u, "merged", "upgrade", "head")
ok = run(u, "merged", "downgrade", "0006_multimodal_findings"); v = versions(u)
rec("S7a downgrade to 0006_multimodal_findings un-merges (both 0006 heads remain)", ok and v == ["0006_draft_report_context", "0006_multimodal_findings"], str(v))
run(u, "merged", "upgrade", "head"); r = alembic(u, "merged", "downgrade", "-1")
rec("S7b downgrade -1 from the merge point is rejected as ambiguous (documented; explicit target required)", r.returncode != 0 and "Ambiguous" in (r.stderr + r.stdout), (r.stderr or r.stdout)[-160:].replace("\n"," "))
ok = run(u, "merged", "downgrade", "0005_pdf_jobs_created_at_nn")
with create_engine(u).connect() as c:
    gone = c.execute(text("select to_regclass('multimodal_findings') is null and to_regclass('draft_report_contexts') is null")).scalar()
rec("S7c downgrade to 0005 removes both 0006 objects", ok and gone and versions(u) == ["0005_pdf_jobs_created_at_nn"], str(versions(u)))
ok = run(u, "merged", "upgrade", "head"); rec("S7d re-upgrade after downgrade", ok and versions(u) == ["0007_merge_phase5_phase7b"] and drift(u) == [])
ok = run(u, "merged", "downgrade", "base")
with create_engine(u).connect() as c:
    left = c.execute(text("select count(*) from pg_tables where schemaname='public' and tablename<>'alembic_version'")).scalar()
rec("S7e downgrade to base leaves no application tables", ok and left == 0, f"tables left={left}")

# S8 schema consistency across every upgrade path
base = snaps["S1_fresh"]
for k in ("S2_from_p5", "S3_from_p7b", "S4_from_0005"):
    diffs = {sec: [x for x in snaps[k][sec] if x not in base[sec]] + [("MISSING",) + tuple(x) for x in base[sec] if x not in snaps[k][sec]] for sec in base}
    diffs = {s: v for s, v in diffs.items() if v}
    rec(f"S8 schema({k}) identical to fresh-upgrade schema", not diffs, json.dumps(diffs)[:500])

json.dump(RESULTS, open("/home/claude/migtest/results.json", "w"), indent=1)
json.dump(snaps["S1_fresh"], open("/home/claude/migtest/schema_fresh.json", "w"), indent=1)
print(f"\n{sum(r['pass'] for r in RESULTS)}/{len(RESULTS)} passed")
sys.exit(0 if all(r["pass"] for r in RESULTS) else 1)
