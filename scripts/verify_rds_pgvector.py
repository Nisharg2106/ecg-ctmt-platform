#!/usr/bin/env python3
"""
Diagnostic verification script for PostgreSQL 16 & pgvector compatibility.
Tests extension availability, vector operations, and index support.
"""
import asyncio
import json
import os
import sys
import asyncpg


async def verify_database_compatibility(dsn: str) -> dict:
    results = {
        "status": "UNKNOWN",
        "engine_version": None,
        "is_postgresql_16": False,
        "pgvector_installed": False,
        "pgvector_version": None,
        "vector_operations_functional": False,
        "hnsw_indexing_supported": False,
        "errors": []
    }

    try:
        conn = await asyncpg.connect(dsn)
    except Exception as e:
        results["status"] = "CONNECTION_FAILED"
        results["errors"].append(f"Connection failed: {str(e)}")
        return results

    try:
        # 1. Check PostgreSQL Engine Version
        raw_version = await conn.fetchval("SHOW server_version;")
        results["engine_version"] = raw_version
        if raw_version and raw_version.startswith("16."):
            results["is_postgresql_16"] = True
        else:
            results["errors"].append(f"Expected PostgreSQL 16.x, found: {raw_version}")

        # 2. Check or create pgvector extension
        try:
            await conn.execute("CREATE EXTENSION IF NOT EXISTS vector;")
        except Exception as e:
            results["errors"].append(f"CREATE EXTENSION vector failed: {str(e)}")

        ext_version = await conn.fetchval("SELECT extversion FROM pg_extension WHERE extname = 'vector';")
        if ext_version:
            results["pgvector_installed"] = True
            results["pgvector_version"] = ext_version
        else:
            results["errors"].append("pgvector extension is not installed in database.")

        # 3. Test Vector Operations (Cosine Distance)
        try:
            # Create disposable test table
            await conn.execute("""
                CREATE TEMP TABLE _vector_probe (
                    id serial PRIMARY KEY,
                    embedding vector(3)
                );
            """)
            await conn.execute("""
                INSERT INTO _vector_probe (embedding) VALUES ('[1,2,3]'), ('[4,5,6]');
            """)
            dist = await conn.fetchval("""
                SELECT embedding <=> '[1,2,3]' AS distance FROM _vector_probe WHERE id = 1;
            """)
            if dist is not None and abs(dist) < 1e-5:
                results["vector_operations_functional"] = True
            else:
                results["errors"].append(f"Vector distance calculation returned unexpected result: {dist}")
        except Exception as e:
            results["errors"].append(f"Vector calculation test failed: {str(e)}")

        # 4. Test HNSW Index Creation
        try:
            await conn.execute("""
                CREATE INDEX ON _vector_probe USING hnsw (embedding vector_cosine_ops);
            """)
            results["hnsw_indexing_supported"] = True
        except Exception as e:
            results["errors"].append(f"HNSW indexing failed: {str(e)}")

        # Overall Status Determination
        if results["is_postgresql_16"] and results["pgvector_installed"] and results["vector_operations_functional"]:
            results["status"] = "VERIFIED_COMPATIBLE"
        else:
            results["status"] = "INCOMPATIBLE"

    finally:
        await conn.close()

    return results


async def main():
    dsn = sys.argv[1] if len(sys.argv) > 1 else os.getenv("DATABASE_URL")
    if not dsn:
        print("Usage: python verify_rds_pgvector.py <POSTGRES_DSN>")
        print("Example: python verify_rds_pgvector.py postgresql://ecg_app:ecg_app_dev_password@localhost:5434/ecg_ctmt")
        sys.exit(1)

    # Convert asyncpg scheme if necessary
    if dsn.startswith("postgresql+asyncpg://"):
        dsn = dsn.replace("postgresql+asyncpg://", "postgresql://")

    report = await verify_database_compatibility(dsn)
    print(json.dumps(report, indent=2))
    if report["status"] != "VERIFIED_COMPATIBLE":
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())
