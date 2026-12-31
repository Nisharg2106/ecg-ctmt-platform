# Staging Phase 1: Comprehensive Infrastructure Gap Assessment

**Audit Target**: ECG-CTMT Multimodal Cardiac Research Platform  
**Assessment Date**: October 30, 2026  
**Auditor Roles**: Senior DevOps Engineer, Cloud Architect, Security Engineer, Healthcare Software Infrastructure Auditor  
**Document ID**: `STAGING-GAP-ASSESSMENT-001`  
**Operational Status**: **Non-Clinical Staging Preparation Only**  
**Safety Invariants**: `CLINICAL_PREDICTIONS_ENABLED=false` | FHIR Hard Approval Gate Active | Zero Real Patient Data  

---

## 1. Executive Summary & Objective

This document evaluates the existing repository, container definitions, runtime environments, and infrastructure configurations of the ECG-CTMT platform to identify all gaps that must be resolved prior to deploying a secure, isolated, non-clinical **Staging Environment**.

The current platform is verified for **Local Development** and **CI / Synthetic Research** (295 / 295 automated tests passing, healthy local Docker Compose with pinned Silo S3-compatible storage, PostgreSQL 16 + pgvector on host port 5434, Redis 7, and Celery). However, **it is not yet ready for staging or production deployment**.

Every staging requirement is formally classified under one of five audit statuses:
- **`READY`**: Fully implemented, verified by automated tests or live inspection, and meets staging criteria.
- **`PARTIALLY READY`**: Core logic exists, but requires staging-specific configuration, hardening, or parameterization.
- **`MISSING`**: Essential infrastructure, automation script, or configuration does not exist in the codebase.
- **`BLOCKED`**: Depends on an unresolved external decision (e.g. cloud provider choice, institutional approval) or upstream blocker.
- **`NOT VERIFIED`**: Capability may exist conceptually or locally, but has never been tested in an isolated staging environment.

---

## 2. Granular Staging Requirement Classification

| Area / Component | Staging Requirement | Current Repository State & Evidence | Classification | Severity |
| :--- | :--- | :--- | :---: | :---: |
| **Cloud / VM Infrastructure** | Dedicated Compute & OS Specification | Platform currently runs on local Windows developer workstation with Docker Desktop. No cloud VM (EC2/GCE/Azure VM) or cluster sizing exists. | **MISSING** | **High** |
| **Network & Firewall** | VPC Isolation, Private Subnets, Security Groups | Only local Docker bridge network (`infra_default`) defined. No VPC, no public/private subnet segmentation, no egress filtering or NAT gateway. | **MISSING** | **High** |
| **DNS & TLS/SSL** | Staging Domain, TLS 1.3 Termination, Cert Management | Services expose raw HTTP ports (`8001`, `5173`, `9000`). No reverse proxy (Nginx/Traefik/ALB), no DNS records, no automated TLS/Let's Encrypt renewal. | **MISSING** | **High** |
| **Environment Handling** | Staging-Specific Configuration (`staging.env`) | `infra/backend.env` contains local dev credentials. While `secret_policy.py` validates `environment="staging"`, no dedicated staging environment profile exists. | **PARTIALLY READY** | **Medium** |
| **Secret Management** | Secret Manager Integration & Zero Plaintext Secrets | Dev secrets reside in git-ignored `.env` files. No integration with AWS Secrets Manager, HashiCorp Vault, or GCP Secret Manager. | **MISSING** | **Critical** |
| **CI/CD Pipeline** | Automated Build, Test, Scan, and Staging Deploy | `infra/github-actions` is empty; no `.github/workflows/` directory exists. All test execution currently requires manual local CLI invocation. | **MISSING** | **High** |
| **Image Tagging & Supply Chain** | Immutable Tagging, Registry Push, Image Scanning | Local Dockerfiles build without multi-stage caching or `.dockerignore`. `pgsty/silo` is pinned to tag+digest, but app images lack registry repository and digest tracking. | **PARTIALLY READY** | **Medium** |
| **Database Migrations** | Automated Alembic Migration in Staging Pipeline | `alembic upgrade head` is implemented and containerized (`backend-migrate`). Successfully verified locally, but lacks pipeline orchestration and pre-deploy schema validation. | **PARTIALLY READY** | **Low** |
| **PostgreSQL Backup** | Scheduled Automated Database Dumps | Only Docker named volume (`postgres_data`) exists. No automated `pg_dump` cron job, no encrypted dump offloading, no WAL archiving. | **MISSING** | **High** |
| **PostgreSQL Recovery** | Isolated Database Restore & PITR Verification | Point-in-time recovery has never been tested. Zero disaster recovery drill logs exist in the repository. | **NOT VERIFIED** | **High** |
| **Object Storage Backup** | Remote S3 Replication & Snapshot Verification | Volume persistence verified across local restart only (`test_minio_persistence.py`). Cross-region replication, bucket versioning, and cold backups are unconfigured. | **NOT VERIFIED** | **Medium** |
| **Monitoring & Telemetry** | Centralized Metrics, Structured Logging, Alerts | Structured JSON logging via `structlog` to stdout is functional. OpenTelemetry endpoint declared in `Settings` but uninstrumented. No Prometheus/Grafana/alerting. | **PARTIALLY READY** | **Medium** |
| **Deployment Rollback** | Automated Rollback on Deployment Health Failure | Compose does not support automated rollback. No blue/green or canary deployment strategy is defined. | **MISSING** | **Medium** |
| **Vulnerability Scanning** | Container & Dependency Security Scanning (SAST/SCA) | Static check script (`static_check.py`) scans code syntax and AST. No automated container CVE scanning (Trivy) or dependency auditing (`pip-audit`, `npm audit`). | **MISSING** | **Medium** |
| **Resource Limits & Restarts** | Container CPU/Memory Quotas & Restart Policies | `infra/docker-compose.yml` declares no CPU/memory limits (`deploy.resources.limits`) and no restart policies (`restart: unless-stopped`). | **MISSING** | **Medium** |
| **CORS Policy** | Staging Frontend Origin Whitelisting | `app/main.py` explicitly sets `allow_origins=[]` when `environment != "dev"`. Will break staging frontend unless staging origins are parameterized. | **PARTIALLY READY** | **Medium** |
| **Clinical Safety Gate** | `CLINICAL_PREDICTIONS_ENABLED=false` Hard-Coded | Enforced in `Settings`, `secret_policy.py`, and verified by 14 unit tests. Hard gate prevents clinical prediction enablement in staging. | **READY** | **None** |
| **FHIR Approval Hard Gate** | Unreviewed DiagnosticReport HTTP 409 Block | Enforced in `app/api/v1/fhir.py` and verified by 5 unit tests in `test_review_hard_gate.py`. | **READY** | **None** |
| **Audit Log Immutability** | PostgreSQL DB Trigger Rejecting UPDATE/DELETE | Alembic revision `0002_audit_log_immutable.py` enforces DB-level append-only trigger. Verified in database schema. | **READY** | **None** |

---

## 3. Detailed Technical Gap Findings

### GAP-01: Absence of Automated CI/CD Workflows (`MISSING` — Critical)
- **Current State**: The repository root contains zero workflow files (`.github/workflows/` does not exist). The directory `infra/github-actions/` is an empty stub.
- **Risk**: Deployments to staging currently require manual developer intervention from a local terminal, introducing human error, configuration drift, and lack of auditability.
- **Required Remediation**: Implement a unified GitHub Actions pipeline (`.github/workflows/ci-staging.yml`) that executes backend unit tests, ML tests, static code analysis, Dockerfile linting, container vulnerability scanning, and automated deployment to staging only upon passing all quality gates on the `main` or release branch.

### GAP-02: Absence of Cloud Secret Manager Integration (`MISSING` — Critical)
- **Current State**: Application credentials in development rely on local `.env` and `infra/backend.env` files. While protected by `.gitignore` and validated by `secret_policy.py` to prevent default credentials outside `dev`, staging requires real secrets (JWT secret, DB password, S3 credentials) that cannot be stored on disk.
- **Risk**: Storing plaintext credentials in staging environment files exposes sensitive tokens to unauthorized container escape or local host inspection.
- **Required Remediation**: Integrate runtime secret injection using a dedicated cloud secret manager (e.g., AWS Secrets Manager, HashiCorp Vault, or GCP Secret Manager). At container initialization, secrets must be injected into the process environment in memory, with zero disk persistence.

### GAP-03: Dockerfiles Unhardened for Staging / Production (`PARTIALLY READY` — High)
- **Current State**:
  - `backend/Dockerfile`: Uses floating base image `python:3.11-slim`, installs development dependencies via `pip install -e ".[dev]"`, and lacks multi-stage builds.
  - `frontend/Dockerfile`: Uses floating `node:20-slim`, executes `CMD ["npm", "run", "dev"]` (Vite development dev-server), and exposes development port 5173.
  - No `.dockerignore` exists in the repository, resulting in `COPY . .` sending `.venv/` (~2.5 GB), `.ml-test-venv/` (~3.0 GB), and local caches into the Docker build context.
- **Risk**: Staging containers are bloated, slow to build, contain unneeded build toolchains (gcc, make), and run development servers that lack production security controls.
- **Required Remediation**:
  1. Create a root and per-service `.dockerignore` excluding all virtual environments, test caches, logs, and artifacts.
  2. Refactor `backend/Dockerfile` to use multi-stage builds, pin immutable base image digests, and install only production dependencies (`pip install --no-cache-dir .`).
  3. Refactor `frontend/Dockerfile` into a two-stage build: stage 1 compiles TypeScript/Vite (`npm run build`), stage 2 serves static assets via a lightweight, hardened web server (e.g., Alpine Nginx or Caddy) over port 80/443.

### GAP-04: Network & Ingress Security Deficiencies (`MISSING` — High)
- **Current State**: In the local configuration, services bind directly to host ports (`5434`, `6379`, `9000`, `9001`, `8001`, `5173`). Communications occur over unencrypted HTTP.
- **Risk**: Exposing database and storage ports directly to a public or shared network allows unauthorized network traversal, credential sniffing, and man-in-the-middle attacks.
- **Required Remediation**:
  1. Place all backend services (Postgres, Redis, Silo/MinIO, Celery) inside an isolated private subnet with zero direct public ingress.
  2. Implement an Ingress / Reverse Proxy (e.g., Nginx, Traefik, or Cloud ALB) terminating TLS 1.3 with automated certificate renewal (Let's Encrypt or Cloud Certificate Manager).
  3. Restrict database access strictly to the backend API and worker containers via security group / firewall rules.

### GAP-05: CORS Policy Breakage in Staging (`PARTIALLY READY` — Medium)
- **Current State**: In [`backend/app/main.py`](file:///c:/Users/NISHARG/Desktop/ECG-CTMT%20files/ecg-ctmt-platform-phase5/backend/app/main.py#L28-L34):
  ```python
  app.add_middleware(
      CORSMiddleware,
      allow_origins=["http://localhost:5173"] if settings.environment == "dev" else [],
      allow_credentials=True,
      allow_methods=["*"],
      allow_headers=["*"],
  )
  ```
- **Risk**: When `ENVIRONMENT=staging`, `allow_origins` evaluates to an empty list `[]`. Any API request from the staging frontend web application will be rejected by the browser due to CORS policy failure.
- **Required Remediation**: Add a configurable `cors_allowed_origins: list[str]` parameter to [`backend/app/core/config.py`](file:///c:/Users/NISHARG/Desktop/ECG-CTMT%20files/ecg-ctmt-platform-phase5/backend/app/core/config.py), defaulting to localhost in dev, but accepting explicit staging domain origins (e.g., `https://staging.ecg-ctmt.example.org`) from environment variables in staging.

### GAP-06: Container Resource Limits and Restart Policies (`MISSING` — Medium)
- **Current State**: `infra/docker-compose.yml` contains zero CPU or memory resource limits and no container restart policies.
- **Risk**: A high-memory OCR or waveform processing task in Celery could consume all host RAM, triggering the Linux OOM killer and terminating the database or API. A crashing service will remain stopped indefinitely.
- **Required Remediation**: Declare explicit resource reservations and limits in Compose or Kubernetes manifests (e.g., Celery Worker: 2.0 CPU, 4GB RAM limit; Postgres: 1.0 CPU, 2GB RAM limit). Add `restart: unless-stopped` to all persistent services.

### GAP-07: Untested Database Backup and Disaster Recovery (`NOT VERIFIED` — High)
- **Current State**: No automated backup routines (`pg_dump`, WAL archiving) exist. While volume persistence was verified across local container restarts (`test_minio_persistence.py`), restoration from cold storage has never been tested.
- **Risk**: Data corruption, volume deletion, or infrastructure failure in staging will result in permanent loss of synthetic test scenarios and audit trails.
- **Required Remediation**: Design and implement an automated backup service with scripted restore verification on an isolated scratch database.

---

## 4. Key Decisions & Approvals Required Prior to Implementation

The following architectural and institutional decisions must be made by designated stakeholders before staging deployment begins:

```
+-------------------------------------------------------------------------------------------------------------------+
| REQUIRED HUMAN & CLOUD PROVIDER DECISIONS                                                                         |
+-------------------------------------------------------------------------------------------------------------------+
| 1. Cloud Infrastructure Provider Selection:                                   [ DECISION PENDING ]                |
|    Options: AWS (ap-south-1 Mumbai), GCP (asia-south1), Azure (Central India), or On-Premises Kubernetes.         |
|    Impact: Determines IAM model, KMS integration, and deployment tooling (Terraform AWS provider vs GCP, etc.).   |
|    Responsible Party: Cloud Architect / Lead DevOps Engineer.                                                     |
|                                                                                                                   |
| 2. Deployment Topology:                                                        [ DECISION PENDING ]                |
|    Options:                                                                                                       |
|      A) Single Isolated Cloud VM running Docker Compose (Fastest, lowest cost, matches current dev architecture). |
|      B) Container Orchestration via Managed Kubernetes (EKS / GKE) using Helm (Production-aligned, higher cost).  |
|    Responsible Party: Engineering Lead / DevOps Lead.                                                             |
|                                                                                                                   |
| 3. Managed vs. Containerized Database / Object Storage:                        [ DECISION PENDING ]                |
|    Options:                                                                                                       |
|      A) Managed Services: Cloud RDS Postgres + Cloud S3 Bucket (Built-in automated backups, automated HA).        |
|      B) Containerized Services: `pgvector:pg16` + `pgsty/silo` in Docker (Self-contained, lower cloud cost).      |
|    Responsible Party: Technical Architect / Infrastructure Owner.                                                 |
|                                                                                                                   |
| 4. DNS Domain & Certificate Authority Approval:                                [ APPROVAL PENDING ]               |
|    Required: Assignment of staging subdomains (e.g. `api.staging.ecg-ctmt.internal`, `staging.ecg-ctmt.internal`).|
|    Responsible Party: Domain Administrator / Network Security Officer.                                            |
|                                                                                                                   |
| 5. Formal Staging Secret Custody:                                              [ APPROVAL PENDING ]               |
|    Required: Generation and authorization of non-default staging credentials (staging JWT secret, DB password).   |
|    Responsible Party: Security Lead / System Administrator.                                                       |
+-------------------------------------------------------------------------------------------------------------------+
```
