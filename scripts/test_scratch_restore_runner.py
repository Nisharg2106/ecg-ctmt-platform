"""
Scratch verification test for restoration drill.
Creates a temporary scratch database, runs migrations, verifies integrity, and tears it down.
"""
import asyncio
import subprocess
import sys
import asyncpg

ADMIN_DSN = "postgresql://ecg_app:ecg_app_dev_password@localhost:5434/postgres"
SCRATCH_DB_NAME = "test_scratch_restore_db"
SCRATCH_DSN = f"postgresql://ecg_app:ecg_app_dev_password@localhost:5434/{SCRATCH_DB_NAME}"
SCRATCH_ALEMBIC_URL = f"postgresql+asyncpg://ecg_app:ecg_app_dev_password@localhost:5434/{SCRATCH_DB_NAME}"


async def test_full_cycle():
    print(f"Connecting to admin db: {ADMIN_DSN}")
    conn = await asyncpg.connect(ADMIN_DSN)
    try:
        print(f"Dropping existing scratch DB if present: {SCRATCH_DB_NAME}")
        await conn.execute(f"DROP DATABASE IF EXISTS {SCRATCH_DB_NAME};")
        print(f"Creating scratch database: {SCRATCH_DB_NAME}")
        await conn.execute(f"CREATE DATABASE {SCRATCH_DB_NAME};")
    finally:
        await conn.close()

    # Enable pgvector on scratch db
    scratch_conn = await asyncpg.connect(SCRATCH_DSN)
    try:
        await scratch_conn.execute("CREATE EXTENSION IF NOT EXISTS vector;")
        print("pgvector extension created on scratch DB.")
    finally:
        await scratch_conn.close()

    # Run alembic upgrade head on scratch db
    print("Running alembic upgrade head on scratch DB...")
    env = os.environ.copy()
    env["DATABASE_URL"] = SCRATCH_ALEMBIC_URL
    res = subprocess.run(
        [sys.executable, "-m", "alembic", "-c", "alembic.ini", "upgrade", "head"],
        cwd="backend",
        env=env,
        capture_output=True,
        text=True
    )
    if res.returncode != 0:
        print("Alembic failed:")
        print(res.stderr)
        print(res.stdout)
        sys.exit(1)
    print("Alembic upgrade head succeeded.")

    # Run verify_restore_drill
    print("Running verify_restore_drill.py on scratch DB...")
    res2 = subprocess.run(
        [sys.executable, "scripts/verify_restore_drill.py", SCRATCH_DSN],
        capture_output=True,
        text=True
    )
    print("Restore drill output:")
    print(res2.stdout)
    if res2.returncode != 0:
        print("Restore drill failed:")
        print(res2.stderr)
        sys.exit(1)

    # Teardown scratch DB
    conn2 = await asyncpg.connect(ADMIN_DSN)
    try:
        print(f"Tearing down scratch DB: {SCRATCH_DB_NAME}")
        await conn2.execute(f"DROP DATABASE IF EXISTS {SCRATCH_DB_NAME};")
        print("Scratch DB cleanly dropped.")
    finally:
        await conn2.close()

    print("NON-DESTRUCTIVE SCRATCH RESTORE DRILL VERIFIED SUCCESSFULLY!")


if __name__ == "__main__":
    import os
    asyncio.run(test_full_cycle())
