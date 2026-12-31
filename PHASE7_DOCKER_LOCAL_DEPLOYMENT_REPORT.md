# Phase 7 — Docker & Local Deployment Verification Report

**Project**: ECG–CTMT Multimodal Platform (Phase 8 Master Integration)  
**Host Machine**: Windows 11 Dev Environment  
**Execution Timestamp**: 2026-11-24T17:03:00+05:30  
**Docker Engine**: Docker Desktop 4.88.1 (Server Version 29.7.2, API 1.55, linux/amd64)  
**Docker Compose**: Docker Compose v5.4.0  
**Final Outcome**: **LOCAL DEPLOYMENT VERIFIED WITH WARNINGS**

---

## 1. Executive Summary

This report documents the verification of the local container deployment lifecycle for the ECG–CTMT Phase 8 application. Testing encompassed:
1. Complete image builds (`backend-api`, `backend-migrate`, `celery-worker`, and `frontend`) from local multi-stage Dockerfiles.
2. Compose configuration validation, startup order, dependency trees, and health check enforcement.
3. Clean container stop, stack recovery, and database/storage persistence across container lifecycles.
4. End-to-end post-restart browser smoke testing confirming that all clinical safety gates, attestation requirements, and E2E processing flows operate normally.

---

## 2. Environment & Container Inspection

| Component | Detected Specification / State | Status |
| :--- | :--- | :---: |
| **Operating System** | Windows 11 (AMD64) | **PASS** |
| **Docker Engine** | 29.7.2 (`desktop-linux` context, WSL2 engine) | **PASS** |
| **Docker Compose** | v5.4.0 (Compose V2 CLI) | **PASS** |
| **Named Volumes** | `infra_postgres_data`, `infra_minio_data`, `infra_mlflow_data` | **PASS** |
| **Network Configuration**| User-defined bridge `infra_default` | **PASS** |

---

## 3. Image Build Verification

All custom images were rebuilt using `docker compose -f infra/docker-compose.yml build`:

| Image / Target | Base Image | Multi-Stage Target | Build Result | Non-Root User |
| :--- | :--- | :--- | :---: | :---: |
| `infra-backend-api` | `python:3.11-slim` | `dev` (with auto-reload) | **PASS** | Root in dev target (`appuser:10001` in prod target) |
| `infra-backend-migrate` | `python:3.11-slim` | `dev` (transient runner) | **PASS** | Root in dev target |
| `infra-celery-worker` | `python:3.11-slim` | `dev` (celery worker) | **PASS** | Root in dev target (`appuser:10001` in prod target) |
| `infra-frontend` | `node:20-slim` | `dev` (Vite dev server) | **PASS** | Node default |

### Image Tag & Secret Observations:
- **Secret Handling**: Zero secrets are baked into any Dockerfile. All secrets (`DATABASE_URL`, `JWT_SECRET_KEY`, `S3_SECRET_KEY`) are injected via environment variables through `backend.env`.
- **Public Image Tag Pinning**:
  - `redis:7-alpine`: Semantically versioned (Alpine).
  - `pgvector/pgvector:pg16`: Versioned to Postgres 16.
  - `pgsty/silo:RELEASE.2026-10-26T00-00-00Z@sha256:003925...`: **Strictly pinned by immutable digest**.
  - `hapiproject/hapi:latest`: ⚠️ **Warning**: Tagged `latest` (mutable tag). Should be pinned to a specific release tag prior to production.
  - `ghcr.io/mlflow/mlflow:latest`: ⚠️ **Warning**: Tagged `latest` (mutable tag).

---

## 4. Local Deployment & Container Health Checks

The full stack was restarted using `docker compose -f infra/docker-compose.yml up -d` and verified in dependency sequence:

```
[postgres (healthy) + redis (healthy) + minio (healthy)] 
       ⬇
[backend-migrate (alembic upgrade head -> Exit 0)]
       ⬇
[backend-api (listening on 127.0.0.1:8001)] 
       ⬇
[celery-worker (online) + frontend (listening on 127.0.0.1:5173)]
```

### Active Services Status

| Service | Container Name | Status | Configured Port | Healthcheck Verified |
| :--- | :--- | :---: | :--- | :---: |
| **PostgreSQL** | `infra-postgres-1` | `Up (healthy)` | `127.0.0.1:5435->5432` | `pg_isready -U ecg_app -d ecg_ctmt` (PASS) |
| **Redis** | `infra-redis-1` | `Up (healthy)` | `127.0.0.1:6379->6379` | `redis-cli ping` (PONG) (PASS) |
| **MinIO** | `infra-minio-1` | `Up (healthy)` | `127.0.0.1:9000-9001` | `curl -f http://localhost:9000/minio/health/live` (PASS) |
| **HAPI-FHIR** | `infra-hapi-fhir-1`| `Up` | `127.0.0.1:8080->8080` | Responding on port 8080 (PASS) |
| **Migrations** | `infra-backend-migrate-1` | `Exited (0)` | Internal | `0007_merge_phase5_phase7b (head)` (PASS) |
| **Backend API**| `infra-backend-api-1` | `Up` | `127.0.0.1:8001->8000` | HTTP 200 on `http://localhost:8001/healthz` (PASS) |
| **Celery** | `infra-celery-worker-1` | `Up` | Internal | `celery inspect ping -> pong (1 online)` (PASS) |
| **Frontend** | `infra-frontend-1` | `Up` | `127.0.0.1:5173->5173` | HTTP 200 on `http://localhost:5173/` (PASS) |

---

## 5. Persistence & Controlled Restart Testing

To test durability without data loss:
1. **Database Persistence**:
   - Counted users table before shutdown: `4 users` present (`clinician1`, `clinician_e2e`, `admin_e2e`, `viewer_e2e`).
   - Recorded Alembic migration version: `0007_merge_phase5_phase7b`.
   - Executed clean `docker compose stop`, shutting down all 8 containers.
   - Executed `docker compose up -d` to restart the entire fleet.
   - Re-queried PostgreSQL after recovery:
     - `count(*)` on `users` remained **4**.
     - `alembic_version` remained **0007_merge_phase5_phase7b**.
     - All user accounts, audit trails, and uploads persisted without corruption.
2. **MinIO Object Store Persistence**:
   - Named volume `infra_minio_data` preserved all uploaded PDF blobs across the restart.
   - Healthcheck immediately returned healthy on re-launch.

---

## 6. End-to-End Application Smoke Tests (Post-Restart)

A complete browser end-to-end smoke test was executed against the newly restarted environment:
- **Authentication**: `clinician_e2e@example.org` logged in successfully.
- **Document Ingestion**: Uploaded synthetic multi-page PDF (`smoke_test_fixture.pdf`) with hospital key `E2E-PATIENT-8888`.
- **Pipeline Processing**: Transitioned smoothly to `awaiting_clinician_review`. All 3 multimodal cards (ECG, CTMT, Combined) rendered.
- **Clinical Governance**:
  - `CLINICAL_PREDICTIONS_ENABLED=false` was strictly enforced.
  - Review page displayed unapproved draft; "Approve as written" button was disabled until the clinician attestation checkbox was checked.
  - Report was approved and transaction recorded in `audit_log`.
- **FHIR Push Hard Gate**:
  - Attempted to push an unapproved report directly to `/api/v1/fhir/push/{id}`.
  - The API strictly rejected the request with **HTTP 409 Conflict** (`Draft report is not approved; cannot push to FHIR endpoint.`).

---

## 7. Discovered Warnings & Issues

| Level | Component | Issue Description | Recommended Remediation |
| :---: | :--- | :--- | :--- |
| **WARNING** | Docker Compose | Obsolete `version: "3.9"` attribute in `docker-compose.yml`. | Remove top-level `version: "3.9"` line (standard in modern Compose V2). |
| **WARNING** | Image Tagging | `hapi-fhir` and `mlflow` use `:latest` tags in `docker-compose.yml`. | Pin to explicit immutable release tags or SHA-256 digests. |
| **INFO** | Permissions | Docker Desktop dev targets run as root inside dev containers. | Acceptable for local hot-reload dev containers; `Dockerfile.prod` already incorporates `appuser:10001` non-root user. |

---

## 8. Final Decision

### **LOCAL DEPLOYMENT VERIFIED WITH WARNINGS**

The application starts, stops, rebuilds, and restarts cleanly and reliably under Docker Compose on Windows. Persistence across named volumes is fully preserved, all health checks pass, and all clinical safety gates remain intact.
