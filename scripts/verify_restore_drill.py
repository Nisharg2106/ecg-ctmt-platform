#!/usr/bin/env python3
"""
Automated non-destructive restoration verification script (GAP-07).
Connects to an isolated scratch database, verifies schema completeness,
validates Alembic version, checks core tables, and proves immutable audit log enforcement.
"""
import asyncio
import json
import os
import sys
import asyncpg


async def run_restoration_integrity_check(scratch_dsn: str) -> dict:
    results = {
        "status": "FAILED",
        "pgvector_active": False,
        "pgvector_version": None,
        "alembic_head_matches": False,
        "alembic_version": None,
        "core_tables_present": False,
        "missing_tables": [],
        "audit_immutability_verified": False,
        "checks_passed": 0,
        "total_checks": 4,
        "errors": []
    }

    try:
        conn = await asyncpg.connect(scratch_dsn)
    except Exception as e:
        results["errors"].append(f"Connection to scratch database failed: {str(e)}")
        return results

    try:
        # Check 1: pgvector extension active
        try:
            ext = await conn.fetchval("SELECT extversion FROM pg_extension WHERE extname = 'vector';")
            if ext:
                results["pgvector_active"] = True
                results["pgvector_version"] = ext
                results["checks_passed"] += 1
            else:
                results["errors"].append("pgvector extension is missing in restored database.")
        except Exception as e:
            results["errors"].append(f"pgvector query error: {str(e)}")

        # Check 2: Alembic version at head (0005_pdf_jobs_created_at_nn)
        try:
            version = await conn.fetchval("SELECT version_num FROM alembic_version;")
            results["alembic_version"] = version
            if version == "0005_pdf_jobs_created_at_nn":
                results["alembic_head_matches"] = True
                results["checks_passed"] += 1
            else:
                results["errors"].append(f"Alembic version mismatch. Expected '0005_pdf_jobs_created_at_nn', got '{version}'")
        except Exception as e:
            results["errors"].append(f"Alembic version check failed: {str(e)}")

        # Check 3: Core tables present
        try:
            rows = await conn.fetch("SELECT tablename FROM pg_tables WHERE schemaname = 'public';")
            found_tables = {r["tablename"] for r in rows}
            expected_tables = {
                "users", "uploads", "upload_documents", "pdf_processing_jobs",
                "digitized_signals", "extracted_fields", "audit_log", "draft_reports"
            }
            missing = expected_tables - found_tables
            if not missing:
                results["core_tables_present"] = True
                results["checks_passed"] += 1
            else:
                results["missing_tables"] = list(missing)
                results["errors"].append(f"Restored database is missing core tables: {list(missing)}")
        except Exception as e:
            results["errors"].append(f"Table inspection failed: {str(e)}")

        # Check 4: Test Immutable Audit Trigger
        try:
            # Insert a disposable audit entry (details requires non-null jsonb)
            await conn.execute("""
                INSERT INTO audit_log (id, action, resource_type, resource_id, details)
                VALUES (gen_random_uuid(), 'RESTORE_DRILL_PROBE', 'DRILL', 'probe-1', '{}'::jsonb);
            """)

            # Attempt forbidden UPDATE — MUST fail with raise exception
            tamper_failed = False
            try:
                await conn.execute("""
                    UPDATE audit_log SET action = 'TAMPERED' WHERE action = 'RESTORE_DRILL_PROBE';
                """)
            except asyncpg.PostgresError as re:
                if "audit_log is append-only" in str(re):
                    tamper_failed = True

            # Attempt forbidden DELETE — MUST fail with raise exception
            delete_failed = False
            try:
                await conn.execute("""
                    DELETE FROM audit_log WHERE action = 'RESTORE_DRILL_PROBE';
                """)
            except asyncpg.PostgresError as re:
                if "audit_log is append-only" in str(re):
                    delete_failed = True

            if tamper_failed and delete_failed:
                results["audit_immutability_verified"] = True
                results["checks_passed"] += 1
            else:
                results["errors"].append("CRITICAL: Immutable audit trigger failed! UPDATE or DELETE was permitted.")
        except Exception as e:
            results["errors"].append(f"Audit immutability test failed: {str(e)}")

        if results["checks_passed"] == results["total_checks"]:
            results["status"] = "PASSED"
        else:
            results["status"] = "FAILED"

    finally:
        await conn.close()

    return results


async def main():
    dsn = sys.argv[1] if len(sys.argv) > 1 else os.getenv("SCRATCH_DATABASE_URL")
    if not dsn:
        print("Usage: python verify_restore_drill.py <SCRATCH_DATABASE_DSN>")
        print("Example: python verify_restore_drill.py postgresql://ecg_app:ecg_app_dev_password@localhost:5434/test_scratch_restore_db")
        sys.exit(1)

    if dsn.startswith("postgresql+asyncpg://"):
        dsn = dsn.replace("postgresql+asyncpg://", "postgresql://")

    report = await run_restoration_integrity_check(dsn)
    print(json.dumps(report, indent=2))
    if report["status"] != "PASSED":
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())
