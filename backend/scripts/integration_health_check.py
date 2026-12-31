"""
Non-Destructive Integration Health Check Script.

Performs safe, read-only and bounded non-clinical verification of:
1. FastAPI app instantiation and /healthz endpoint.
2. PostgreSQL database connectivity on port 5434 (SELECT 1, pgvector extension, table list).
3. Redis key-value store connectivity on port 6379 (PING).
4. Celery application configuration, broker connectivity, and task registration.
5. Celery bounded non-clinical worker smoke test (ping task with nonce, no patient data).
6. MinIO object storage reachability (HTTP /health/live and TCP socket).
7. MinIO dedicated disposable test object lifecycle (upload, read, SHA-256 checksum, delete, deletion confirmation).
8. Clinical prediction safety gate (CLINICAL_PREDICTIONS_ENABLED=false).
9. FHIR export approval hard gate routes and models.

Preserves all databases, audit tables, Docker volumes, and credentials intact.
All connection URLs and secret values are masked in console output and reports.
"""
from __future__ import annotations

import asyncio
import hashlib
import importlib
import json
import os
import socket
import subprocess
import sys
import time
import urllib.parse
import uuid
from pathlib import Path
from typing import Any

# Ensure backend root is on sys.path
backend_dir = Path(__file__).resolve().parents[1]
if str(backend_dir) not in sys.path:
    sys.path.insert(0, str(backend_dir))

import boto3
import httpx
import redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.celery_app import celery_app
from app.core.config import get_settings
from app.main import app
from app.models.enums import DraftReportStatus


def mask_url_credentials(url_str: str) -> str:
    """Masks username and password from connection URLs for safe reporting."""
    try:
        parsed = urllib.parse.urlsplit(url_str)
        if parsed.password or parsed.username:
            netloc = f"{parsed.username or ''}:***@{parsed.hostname}:{parsed.port}"
            return urllib.parse.urlunsplit((parsed.scheme, netloc, parsed.path, parsed.query, parsed.fragment))
        return url_str
    except Exception:
        return "<url_masked>"


async def check_fastapi_health() -> dict[str, Any]:
    """Tests FastAPI app in-memory using httpx AsyncClient."""
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.get("/healthz")
            openapi = await client.get("/api/v1/openapi.json")

        route_paths = []
        for r in app.routes:
            p = getattr(r, "path", None) or getattr(r, "name", None) or str(r)
            route_paths.append(str(p))

        is_healthy = (resp.status_code == 200 and openapi.status_code == 200)
        return {
            "status": "HEALTHY" if is_healthy else "DEGRADED",
            "healthz_status_code": resp.status_code,
            "healthz_response": resp.json(),
            "openapi_available": openapi.status_code == 200,
            "total_routes_registered": len(route_paths),
            "fhir_routes_present": any("/fhir" in p for p in route_paths),
        }
    except Exception as exc:
        return {"status": "FAILED", "error": f"{type(exc).__name__}: {exc}"}


async def check_database_connectivity(db_url: str) -> dict[str, Any]:
    """Tests PostgreSQL connection, SELECT 1, and pgvector extension non-destructively."""
    masked_url = mask_url_credentials(db_url)
    try:
        engine = create_async_engine(db_url, connect_args={"timeout": 5})
        async with engine.connect() as conn:
            # 1. Ping
            result = await conn.execute(text("SELECT 1"))
            one = result.scalar()

            # 2. Check pgvector extension
            ext_result = await conn.execute(
                text("SELECT extname, extversion FROM pg_extension WHERE extname = 'vector'")
            )
            ext_row = ext_result.fetchone()
            vector_installed = ext_row is not None
            vector_version = ext_row[1] if ext_row else None

            # 3. Check existing tables (read-only)
            tables_result = await conn.execute(
                text("SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'")
            )
            table_names = [row[0] for row in tables_result.fetchall()]

        await engine.dispose()
        return {
            "status": "HEALTHY" if (one == 1 and vector_installed) else "PARTIALLY_HEALTHY",
            "target_url": masked_url,
            "can_connect": one == 1,
            "pgvector_extension_installed": vector_installed,
            "pgvector_version": vector_version,
            "public_tables_found": len(table_names),
        }
    except Exception as exc:
        return {
            "status": "UNAVAILABLE",
            "target_url": masked_url,
            "error": f"{type(exc).__name__}: {exc}",
            "note": "Database container on port 5435 may be offline or unreachable.",
        }


def check_redis_connectivity(redis_host: str = "localhost", redis_port: int = 6379) -> dict[str, Any]:
    """Tests direct Redis server connectivity via PING."""
    try:
        r = redis.Redis(host=redis_host, port=redis_port, socket_timeout=3.0)
        pong = r.ping()
        return {
            "status": "HEALTHY" if pong else "DEGRADED",
            "host": redis_host,
            "port": redis_port,
            "ping_response": pong,
        }
    except Exception as exc:
        return {
            "status": "UNAVAILABLE",
            "host": redis_host,
            "port": redis_port,
            "error": f"{type(exc).__name__}: {exc}",
        }


def check_celery_configuration_and_smoke() -> dict[str, Any]:
    """Inspects Celery app configuration, broker connection, and runs a bounded smoke test."""
    try:
        settings = get_settings()
        # For host-based testing, map redis hostname if necessary
        host_broker = settings.celery_broker_url.replace("redis:6379", "localhost:6379")
        host_backend = settings.celery_result_backend.replace("redis:6379", "localhost:6379")

        os.environ["CELERY_BROKER_URL"] = host_broker
        os.environ["CELERY_RESULT_BACKEND"] = host_backend

        # Import worker modules
        for mod_name in celery_app.conf.include:
            importlib.import_module(mod_name)

        registered_tasks = sorted(list(celery_app.tasks.keys()))
        app_workers = sorted([t for t in registered_tasks if not t.startswith("celery.")])

        # Test broker connection
        conn = celery_app.connection()
        conn.ensure_connection(max_retries=3)
        broker_connected = True

        # Run bounded non-clinical worker smoke test
        from app.workers.health_worker import ping_task
        worker_cmd = [
            sys.executable, "-m", "celery", "-A", "app.core.celery_app", "worker",
            "--pool=solo", "--loglevel=WARNING"
        ]
        proc = subprocess.Popen(worker_cmd, cwd=str(backend_dir), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        smoke_result = None
        try:
            time.sleep(2.5)
            nonce = f"SMOKE_{uuid.uuid4().hex[:8]}"
            async_res = ping_task.delay(nonce)
            smoke_result = async_res.get(timeout=6.0)
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=3.0)
            except Exception:
                proc.kill()

        smoke_ok = bool(isinstance(smoke_result, dict) and smoke_result.get("status") == "PONG")

        return {
            "status": "HEALTHY" if (broker_connected and smoke_ok) else "PARTIAL",
            "broker_url": mask_url_credentials(host_broker),
            "result_backend": mask_url_credentials(host_backend),
            "broker_connected": broker_connected,
            "include_modules": list(celery_app.conf.include),
            "total_tasks_registered": len(registered_tasks),
            "app_pipeline_tasks_registered": len(app_workers),
            "registered_pipeline_tasks": app_workers,
            "worker_smoke_test": {
                "executed": True,
                "status": "PASS" if smoke_ok else "FAIL",
                "result": smoke_result,
                "note": "Non-clinical ping task bounded execution with --pool=solo",
            },
        }
    except Exception as exc:
        return {
            "status": "FAILED",
            "error": f"{type(exc).__name__}: {exc}",
            "note": "Celery broker connectivity or smoke task execution failed.",
        }


def check_minio_and_disposable_object_lifecycle() -> dict[str, Any]:
    """Tests MinIO endpoint reachability and executes a safe disposable object lifecycle check."""
    settings = get_settings()
    endpoint = settings.s3_endpoint_url
    if "minio:9000" in endpoint:
        endpoint = "http://localhost:9000"

    access_key = settings.s3_access_key
    secret_key = settings.s3_secret_key
    bucket = settings.s3_bucket_uploads

    # 1. HTTP ping
    http_live = False
    try:
        resp = httpx.get(f"{endpoint}/minio/health/live", timeout=3.0)
        http_live = (resp.status_code == 200)
    except Exception:
        pass

    # 2. Socket check
    parsed = urllib.parse.urlsplit(endpoint)
    host = parsed.hostname or "localhost"
    port = parsed.port or 9000
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(2.0)
    socket_open = (sock.connect_ex((host, port)) == 0)
    sock.close()

    if not socket_open:
        return {
            "status": "OFFLINE",
            "endpoint": endpoint,
            "socket_open": False,
            "http_health_live": False,
            "disposable_object_test": {"executed": False, "status": "NOT_RUN"},
            "note": "MinIO server port is not reachable on host.",
        }

    # 3. Dedicated disposable object lifecycle test
    probe_id = uuid.uuid4().hex[:8]
    test_key = f"_probe_disposable_{probe_id}.txt"
    test_content = f"INTEGRATION_VERIFICATION_PROBE_{probe_id}".encode("utf-8")
    test_digest = hashlib.sha256(test_content).hexdigest()

    lifecycle_report: dict[str, Any] = {
        "executed": True,
        "bucket": bucket,
        "test_key": test_key,
        "upload_successful": False,
        "read_successful": False,
        "checksum_verified": False,
        "delete_successful": False,
        "deletion_confirmed": False,
    }

    try:
        s3 = boto3.client(
            "s3",
            endpoint_url=endpoint,
            aws_access_key_id=access_key,
            aws_secret_access_key=secret_key,
            region_name=settings.s3_region,
        )

        # Ensure bucket exists
        buckets = [b["Name"] for b in s3.list_buckets().get("Buckets", [])]
        if bucket not in buckets:
            s3.create_bucket(Bucket=bucket)

        # Put object
        s3.put_object(Bucket=bucket, Key=test_key, Body=test_content)
        lifecycle_report["upload_successful"] = True

        # Get object
        read_bytes = s3.get_object(Bucket=bucket, Key=test_key)["Body"].read()
        lifecycle_report["read_successful"] = (read_bytes == test_content)
        lifecycle_report["checksum_verified"] = (hashlib.sha256(read_bytes).hexdigest() == test_digest)

        # Delete object
        s3.delete_object(Bucket=bucket, Key=test_key)
        lifecycle_report["delete_successful"] = True

        # Confirm deleted
        try:
            s3.get_object(Bucket=bucket, Key=test_key)
            lifecycle_report["deletion_confirmed"] = False
        except Exception:
            lifecycle_report["deletion_confirmed"] = True

        lifecycle_pass = (
            lifecycle_report["upload_successful"]
            and lifecycle_report["read_successful"]
            and lifecycle_report["checksum_verified"]
            and lifecycle_report["delete_successful"]
            and lifecycle_report["deletion_confirmed"]
        )
        lifecycle_report["status"] = "PASS" if lifecycle_pass else "FAIL"

        return {
            "status": "HEALTHY" if lifecycle_pass else "DEGRADED",
            "endpoint": endpoint,
            "socket_open": socket_open,
            "http_health_live": http_live,
            "disposable_object_test": lifecycle_report,
            "note": "MinIO server responding with full read/write/delete lifecycle verification.",
        }

    except Exception as exc:
        lifecycle_report["status"] = "FAIL"
        lifecycle_report["error"] = f"{type(exc).__name__}: {exc}"
        return {
            "status": "DEGRADED",
            "endpoint": endpoint,
            "socket_open": socket_open,
            "http_health_live": http_live,
            "disposable_object_test": lifecycle_report,
            "error": f"{type(exc).__name__}: {exc}",
        }


def check_safety_and_approval_gates() -> dict[str, Any]:
    """Verifies that CLINICAL_PREDICTIONS_ENABLED=false and approval gates are defined."""
    settings = get_settings()
    predictions_disabled = (settings.clinical_predictions_enabled is False)
    has_pending_status = hasattr(DraftReportStatus, "pending_review")
    has_approved_status = hasattr(DraftReportStatus, "approved")

    return {
        "status": "ENFORCED" if (predictions_disabled and has_pending_status and has_approved_status) else "VIOLATED",
        "clinical_predictions_enabled": settings.clinical_predictions_enabled,
        "clinical_prediction_gate_enforced": predictions_disabled,
        "draft_report_statuses": [s.value for s in DraftReportStatus],
        "fhir_hard_gate_models_intact": bool(has_pending_status and has_approved_status),
    }


async def main() -> None:
    print("=" * 70)
    print("SAFE NON-DESTRUCTIVE INTEGRATION HEALTH CHECK")
    print("=" * 70)

    test_db_url = os.environ.get(
        "TEST_DATABASE_URL",
        "postgresql+asyncpg://ecg_app:ecg_app_dev_password@localhost:5435/ecg_ctmt_test",
    )

    print("\n1. Checking FastAPI Application...")
    api_health = await check_fastapi_health()
    print(f"   Status: {api_health['status']}, Routes: {api_health.get('total_routes_registered')}")

    print("\n2. Checking PostgreSQL Connectivity (Port 5435)...")
    db_health = await check_database_connectivity(test_db_url)
    print(f"   Status: {db_health['status']}, pgvector: {db_health.get('pgvector_extension_installed')}")

    print("\n3. Checking Redis Connectivity (Port 6379)...")
    redis_health = check_redis_connectivity()
    print(f"   Status: {redis_health['status']}, Ping: {redis_health.get('ping_response')}")

    print("\n4. Checking Celery Configuration and Smoke Test...")
    celery_health = check_celery_configuration_and_smoke()
    print(f"   Status: {celery_health['status']}, Pipeline Tasks: {celery_health.get('app_pipeline_tasks_registered')}")
    print(f"   Worker Smoke: {celery_health.get('worker_smoke_test', {}).get('status')}")

    print("\n5. Checking MinIO Object Storage & Disposable Probe...")
    minio_health = check_minio_and_disposable_object_lifecycle()
    print(f"   Status: {minio_health['status']}, Probe: {minio_health.get('disposable_object_test', {}).get('status')}")

    print("\n6. Checking Safety and Approval Gates...")
    gates_health = check_safety_and_approval_gates()
    print(f"   Status: {gates_health['status']} (CLINICAL_PREDICTIONS_ENABLED={gates_health.get('clinical_predictions_enabled')})")

    report = {
        "fastapi": api_health,
        "database": db_health,
        "redis": redis_health,
        "celery": celery_health,
        "minio": minio_health,
        "safety_gates": gates_health,
    }

    out_file = Path(__file__).resolve().parents[2] / "docs" / "integration_health_report.json"
    out_file.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"\n[OK] Comprehensive health report written to {out_file}")
    print("=" * 70)


if __name__ == "__main__":
    asyncio.run(main())
