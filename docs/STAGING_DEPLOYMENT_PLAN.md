# Staging Phase 1: Staging Deployment Plan & Execution Guide

**Target**: ECG-CTMT Multimodal Cardiac Research Platform  
**Document ID**: `STAGING-DEP-001`  
**Version**: 1.0.0 (Execution Plan)  
**Date**: October 30, 2026  
**Auditor / Author Roles**: Senior DevOps Engineer, Release Manager, Cloud Architect  
**Operational Mode**: **Non-Clinical Staging Deployment**  
**Safety Invariants**: `CLINICAL_PREDICTIONS_ENABLED=false` | FHIR Hard Approval Gate Active | Zero Real Patient Data  

---

## 1. Deployment Overview & Philosophy

This document defines the deterministic, phased deployment procedure for launching and updating the ECG-CTMT platform in an isolated staging environment.

### Core Deployment Principles
1. **Zero Downtime Database Migrations**: Schema alterations must be additive and forward-compatible before application container updates.
2. **Strict Supply Chain Provenance**: Every container image must be built from a verified Git commit, scanned for vulnerabilities, and pinned by immutable image digest.
3. **Automated Health Gating**: No deployment is declared successful until all synthetic end-to-end integration tests, Celery task executions, and safety gate verifications pass.
4. **Immediate Rollback on Verification Failure**: Any failure during health check validation triggers an automated rollback to the previously known-good release tag.

---

## 2. Phased Deployment Sequence

```
+---------------------------------------------------------------------------------------------------+
| PHASED STAGING DEPLOYMENT PIPELINE                                                                |
+---------------------------------------------------------------------------------------------------+
| [ Phase 0: Pre-requisites & Cloud Provisioning ]                                                  |
|   -> VPC, Subnets, Security Groups, IAM Roles, Secrets Provisioning                               |
|   -> Gate: Cloud Provisioning Validation & Human Sign-off                                         |
|                                                                                                   |
| [ Phase 1: Storage & Database Initialization ]                                                    |
|   -> PostgreSQL 16 + pgvector spin-up, S3 bucket creation, default SSE verification               |
|   -> Database pre-flight connectivity check                                                       |
|                                                                                                   |
| [ Phase 2: Build, Hardening & Security Scanning ]                                                 |
|   -> Multi-stage container builds (Backend, Frontend)                                             |
|   -> Static code analysis & Trivy container CVE vulnerability scan                                |
|   -> Image tag & digest push to private container registry                                        |
|                                                                                                   |
| [ Phase 3: Service Deployment & Migration ]                                                       |
|   -> Execute `alembic upgrade head` via one-shot migration task                                    |
|   -> Deploy Redis, S3/Silo, Backend API, Celery Workers, Frontend SPA                             |
|                                                                                                   |
| [ Phase 4: Smoke Testing & Synthetic Pipeline Verification ]                                      |
|   -> `/healthz` HTTP 200, Celery task ping, synthetic PDF end-to-end processing                   |
|   -> FHIR HTTP 409 negative security gate test                                                    |
|                                                                                                   |
| [ Phase 5: Gating Decision & Automated Rollback (if failed) ]                                     |
|   -> All checks pass: Deployment Promoted                                                         |
|   -> Any check fails: Rollback to previous Git commit and image digest                            |
+---------------------------------------------------------------------------------------------------+
```

---

### Phase 0: Pre-requisites & Infrastructure Provisioning

**Objective**: Establish cloud resources, network isolation, and secret management before deploying application code.

- **Tasks**:
  1. **Terraform / OpenTofu Execution**: Apply infrastructure-as-code manifests defining:
     - Isolated VPC (`10.100.0.0/16`) across 2 Availability Zones.
     - Public Ingress Subnet, Private Application Subnet, Private Data Subnet.
     - Security Groups (`sg-staging-alb`, `sg-staging-app`, `sg-staging-worker`, `sg-staging-data`).
     - IAM Instance Profiles and Least-Privilege Execution Roles.
  2. **Secret Store Populating**:
     - Generate high-entropy secrets using cryptographic random generators:
       - `JWT_SECRET_KEY`: Random 64-character hexadecimal string.
       - `POSTGRES_PASSWORD`: Random 32-character string (zero placeholder substrings).
       - `REDIS_PASSWORD`: Random 32-character string.
     - Store credentials in Cloud Secret Store (`ecg-ctmt/staging/credentials`).
  3. **Verification Command**:
     ```bash
     # Verify secrets exist and meet policy before container boot
     aws secretsmanager describe-secret --secret-id ecg-ctmt/staging/credentials --region ap-south-1
     ```
- **Prerequisite Gate**: Infrastructure architect sign-off on network boundaries and IAM permissions.

---

### Phase 1: Storage & Database Initialization

**Objective**: Provision and configure persistent data services.

- **Tasks**:
  1. Initialize PostgreSQL 16 instance.
  2. Create staging database `ecg_ctmt_staging` and role `ecg_staging_app`.
  3. Verify `vector` extension installation:
     ```sql
     CREATE EXTENSION IF NOT EXISTS vector;
     SELECT extname, extversion FROM pg_extension WHERE extname = 'vector';
     ```
  4. Create S3 bucket `ecg-ctmt-staging-uploads` with default `AES256` encryption and bucket policy blocking unencrypted `s3:PutObject`.
  5. Verify bucket accessibility using disposable test object:
     ```bash
     aws s3api put-object --bucket ecg-ctmt-staging-uploads --key .probe --body /dev/null
     aws s3api delete-object --bucket ecg-ctmt-staging-uploads --key .probe
     ```

---

### Phase 2: Container Image Build, Multi-Stage Hardening & Vulnerability Scanning

**Objective**: Compile hardened container artifacts and eliminate known CVEs before deployment.

- **Tasks**:
  1. **Enforce Clean Build Context**: Verify `.dockerignore` excludes virtual environments (`.venv/`, `.ml-test-venv/`), test artifacts, git history, and scratch files.
  2. **Build Multi-Stage Backend Image**:
     ```bash
     docker build \
       --target runtime \
       --tag private-registry.ecg-ctmt.internal/backend:${CI_COMMIT_SHA} \
       --tag private-registry.ecg-ctmt.internal/backend:staging-latest \
       backend/
     ```
  3. **Build Multi-Stage Frontend Image**:
     ```bash
     docker build \
       --target runtime \
       --build-arg VITE_API_BASE_URL="https://api.staging.ecg-ctmt.internal/api/v1" \
       --tag private-registry.ecg-ctmt.internal/frontend:${CI_COMMIT_SHA} \
       --tag private-registry.ecg-ctmt.internal/frontend:staging-latest \
       frontend/
     ```
  4. **Vulnerability Scanning via Trivy**:
     ```bash
     trivy image --severity CRITICAL,HIGH --exit-code 1 private-registry.ecg-ctmt.internal/backend:${CI_COMMIT_SHA}
     trivy image --severity CRITICAL,HIGH --exit-code 1 private-registry.ecg-ctmt.internal/frontend:${CI_COMMIT_SHA}
     ```
  5. **Image Push**: Push verified images to private registry and record immutable image digests (`sha256:...`).

---

### Phase 3: Service Deployment & Database Migration

**Objective**: Execute migrations and spin up application containers in deterministic dependency order.

- **Execution Order**:
  1. **Execute Database Migrations**: Run one-shot migration task:
     ```bash
     docker run --rm \
       --network staging-data-net \
       -e DATABASE_URL="${STAGING_DATABASE_URL}" \
       private-registry.ecg-ctmt.internal/backend:${CI_COMMIT_SHA} \
       alembic upgrade head
     ```
     *Verification*: Check migration revision in database:
     ```sql
     SELECT version_num FROM alembic_version;
     -- Must match latest revision: 0005_ml_and_fhir_extensions
     ```
  2. **Deploy Core Services**:
     - Launch `redis` (cache and broker).
     - Launch `minio` / verify managed S3 connectivity.
     - Launch `hapi-fhir` mock sandbox.
  3. **Deploy Backend API**:
     - Launch `backend-api` with resource limits (1 CPU, 2 GB RAM) and `restart: unless-stopped`.
     - Inject secrets into process environment.
  4. **Deploy Celery Workers**:
     - Launch `celery-worker` pool (concurrency: 4, 2 CPU, 4 GB RAM).
  5. **Deploy Frontend SPA**:
     - Launch `frontend` Nginx container behind the staging reverse proxy.

---

### Phase 4: Staging Smoke Verification & Non-Clinical Pipeline Test

**Objective**: Prove system integrity using synthetic workloads prior to opening staging to users.

- **Verification Automated Test Suite**:
  1. **API Health Check**:
     ```bash
     curl -fsSL https://api.staging.ecg-ctmt.internal/healthz
     # Expected: HTTP 200 {"status":"ok","database":"connected","redis":"connected"}
     ```
  2. **Celery Worker Ping**:
     ```bash
     docker exec staging-backend-api python -c "
     from app.core.celery_app import celery_app
     res = celery_app.control.ping(timeout=5.0)
     assert res and any('celery@' in k for k in res[0].keys()), 'Celery workers unreachable!'
     print('Celery Ping Succeeded:', res)
     "
     ```
  3. **Synthetic End-to-End Pipeline Ingestion**:
     - Upload a synthetic ECG-CTMT paired PDF fixture via staging API `/api/v1/ingest/upload`.
     - Poll background task status until completed.
     - Verify OCR layout triage, signal digitization, and database record insertion.
  4. **FHIR Negative Gate Security Probe**:
     - Attempt to dispatch an unreviewed report to `/api/v1/fhir/diagnostic-reports/{id}/dispatch`.
     - **Mandatory Outcome**: Endpoint MUST respond with **HTTP 409 Conflict** (`"Report has not been reviewed by an authorized clinician"`).
  5. **Clinical Prediction Disabled Probe**:
     - Inspect runtime config:
     ```bash
     docker exec staging-backend-api python -c "
     from app.core.config import get_settings
     s = get_settings()
     assert s.clinical_predictions_enabled is False, 'SECURITY BREACH: Clinical predictions enabled in staging!'
     print('Clinical Predictions Verified Disabled.')
     "
     ```

---

### Phase 5: Gating Decision & Automated Rollback Sequence

**Objective**: Guarantee automated recovery if any phase 4 smoke verification test fails.

```
+-----------------------------------------------------------------------------+
| HEALTH EVALUATION GATING                                                    |
+-----------------------------------------------------------------------------+
| Did all Phase 4 smoke tests pass?                                           |
|   YES -> Tag release as `staging-active-release`                            |
|          Notify team via Slack/Teams webhook                                |
|          Deployment Complete.                                               |
|                                                                             |
|   NO  -> INITIATE IMMEDIATE AUTOMATED ROLLBACK:                             |
|          1. Terminate failing staging container tasks.                      |
|          2. Restore previous container image digest from registry.          |
|          3. If migration failed: Run `alembic downgrade <previous_revision>`|
|             (only if non-destructive, otherwise isolate DB for analysis).   |
|          4. Re-launch previous API and worker containers.                   |
|          5. Re-run Phase 4 smoke checks on rolled-back stack.                |
|          6. Emit critical deployment failure alert to DevOps channel.       |
+-----------------------------------------------------------------------------+
```

---

## 3. Human Approval & Governance Sign-Off Matrix

Every staging deployment must be approved by designated functional owners according to this matrix:

| Milestone / Gate | Required Approver | Criteria for Approval | Evidence Required |
| :--- | :--- | :--- | :--- |
| **Pre-Deployment Gate** | Lead DevOps Engineer | Clean CI run, 0 critical CVEs, valid cloud secrets | GitHub Actions CI Run URL |
| **Security & Privacy Gate**| Security Lead | `CLINICAL_PREDICTIONS_ENABLED=false`, zero real PHI | AST Scan & Env Audit Log |
| **Database Migration Gate**| Database Lead / DBA | Schema migration is backward-compatible, rollback tested | Alembic migration script diff |
| **Post-Deployment Sign-Off**| QA / Validation Lead | 100% Phase 4 smoke tests passed, FHIR 409 gate verified | Smoke Test Execution Log |

---

## 4. Emergency Contacts & Incident Escalation

In the event of an infrastructure anomaly, unauthorized credential alert, or container failure during staging deployment:
1. **DevOps Incident Commander**: devops-oncall@ecg-ctmt.internal
2. **Security & Data Governance Officer**: security@ecg-ctmt.internal
3. **Primary Rollback Command**:
   ```bash
   ./scripts/staging-rollback.sh --target-version=PREVIOUS_KNOWN_GOOD_SHA
   ```
