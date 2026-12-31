# Staging Phase 1: Target Staging Architecture

**Target**: ECG-CTMT Multimodal Cardiac Research Platform  
**Document ID**: `STAGING-ARCH-001`  
**Version**: 1.0.0 (Provisional Draft)  
**Date**: October 30, 2026  
**Auditor / Author Roles**: Senior DevOps Engineer, Cloud Architect, Security Engineer  
**Operational Mode**: **Isolated Non-Clinical Research Staging**  
**Safety Invariants**: `CLINICAL_PREDICTIONS_ENABLED=false` | FHIR Hard Approval Gate Active | Zero Real Patient Data  

---

## 1. Architectural Mission & Safety Invariants

The Staging Environment provides an immutable, production-mirroring target for end-to-end integration testing, performance benchmarking, pipeline resilience verification, and disaster recovery drills.

### Absolute Safety & Non-Clinical Boundaries
1. **Zero Real Patient Data**: Real clinical datasets, DICOM studies, or PHI must never enter the staging environment under any circumstances. All test runs utilize 100% synthetic PDF fixtures and generated waveforms.
2. **Clinical Inference Hard Gate**: The platform configuration strictly enforces `CLINICAL_PREDICTIONS_ENABLED=false`. Runtime attempts to enable this flag outside development trigger immediate startup failure via `backend/app/core/config.py` and `backend/app/core/secret_policy.py`.
3. **FHIR Approval Hard Gate**: DiagnosticReport resources cannot be dispatched to the FHIR sandbox unless verified by a documented clinician review (enforced via HTTP 409 rejection in `backend/app/api/v1/fhir.py`).
4. **Environment Isolation**: Staging compute, storage, databases, and networks are completely separated from local development machines and external clinical health systems.

---

## 2. Network Topology & Boundary Controls

The staging environment is deployed inside an isolated Virtual Private Cloud (VPC) with non-routable private subnets. No database, cache, or object storage service is accessible from the public internet.

```
+---------------------------------------------------------------------------------------------------+
| ISOLATED STAGING VPC (10.100.0.0/16)                                                              |
|                                                                                                   |
|  +---------------------------------------------------------------------------------------------+  |
|  | PUBLIC INGRESS SUBNET (10.100.1.0/24)                                                        |  |
|  |                                                                                             |  |
|  |    HTTPS:443  --> [ Ingress / Reverse Proxy (Nginx / ALB) ]                                 |  |
|  |                   - TLS 1.3 Termination (Modern Cipher Suite)                                |  |
|  |                   - WAF / Rate Limiting (100 req/min per IP)                                 |  |
|  |                   - HSTS (max-age=31536000; includeSubDomains)                                |  |
|  +-----------------------------------+---------------------------------------------------------+  |
|                                      | Internal Proxy Pass                                        |
|  +-----------------------------------v---------------------------------------------------------+  |
|  | PRIVATE APPLICATION SUBNET (10.100.2.0/24)                                                  |  |
|  |                                                                                             |  |
|  |    +-----------------------------+               +-----------------------------+            |  |
|  |    | Staging Frontend Web App    |               | Staging Backend API (FastAPI) |            |  |
|  |    | - Nginx Alpine Static Host  |               | - Multi-Worker Uvicorn      |            |  |
|  |    | - Port 80 (Internal Only)   |               | - Port 8000 (Internal Only) |            |  |
|  |    | - Quota: 0.5 CPU / 512MB RAM|               | - Quota: 1.0 CPU / 2GB RAM  |            |  |
|  |    +-----------------------------+               +--------------+--------------+            |  |
|  |                                                                 |                           |  |
|  |                                        Task Dispatch            | Internal REST / DB        |  |
|  |                                              +------------------+                           |  |
|  |                                              v                                              |  |
|  |                               +-----------------------------+                               |  |
|  |                               | Staging Celery Worker Pool  |                               |  |
|  |                               | - Concurrency: 4 Workers    |                               |  |
|  |                               | - OCR / Waveform Extraction |                               |  |
|  |                               | - Quota: 2.0 CPU / 4GB RAM  |                               |  |
|  |                               +--------------+--------------+                               |  |
|  +----------------------------------------------|----------------------------------------------+  |
|                                                 | Database & Object Storage Operations            |
|  +----------------------------------------------v----------------------------------------------+  |
|  | PRIVATE DATA SUBNET (10.100.3.0/24)                                                         |  |
|  |                                                                                             |  |
|  |    +--------------------------+  +--------------------------+  +--------------------------+  |  |
|  |    | PostgreSQL 16 + pgvector |  | Redis 7 (In-Memory)      |  | S3-Compatible Storage    |  |  |
|  |    | - DB: ecg_ctmt_staging   |  | - Celery Broker (db 1)   |  | - Bucket:                |  |  |
|  |    | - Port 5432 (Internal)   |  | - Celery Results (db 2)  |  |   ecg-ctmt-staging-upload|  |  |
|  |    | - Immutable Audit Trigger|  | - Cache (db 0)           |  | - Port 9000 (Internal)   |  |  |
|  |    | - Quota: 1.0 CPU / 2GB   |  | - Quota: 0.5 CPU / 1GB   |  | - Quota: 1.0 CPU / 2GB   |  |  |
|  |    +--------------------------+  +--------------------------+  +--------------------------+  |  |
|  +---------------------------------------------------------------------------------------------+  |
|                                                                                                   |
|  +---------------------------------------------------------------------------------------------+  |
|  | ISOLATED INTEGRATION SUBNET (10.100.4.0/24)                                                 |  |
|  |    +-------------------------------------+   +------------------------------------------+   |  |
|  |    | HAPI-FHIR Mock Sandbox (Port 8080)  |   | MLflow Staging Registry (Port 5000)      |   |  |
|  |    +-------------------------------------+   +------------------------------------------+   |  |
|  +---------------------------------------------------------------------------------------------+  |
+---------------------------------------------------------------------------------------------------+
```

### Security Groups & Ingress/Egress Rule Matrix

| Security Group | Ingress Allowed From | Allowed Ports | Egress Allowed To | Egress Ports | Purpose |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **`sg-staging-alb`** | Internet (Authorized IPs or VPN) | `443/tcp` | `sg-staging-app` | `80/tcp`, `8000/tcp` | TLS 1.3 termination, reverse proxy |
| **`sg-staging-app`** | `sg-staging-alb` | `80/tcp`, `8000/tcp` | `sg-staging-data`, `sg-staging-integ` | `5432`, `6379`, `9000`, `8080`, `5000` | App execution & inter-service comms |
| **`sg-staging-worker`** | None (No listening ports) | None | `sg-staging-data` | `5432`, `6379`, `9000` | Background processing (Celery) |
| **`sg-staging-data`** | `sg-staging-app`, `sg-staging-worker` | `5432`, `6379`, `9000` | Local subnet only | None | Private database, cache, S3 storage |
| **`sg-staging-integ`**| `sg-staging-app` | `8080`, `5000` | Local subnet only | None | Mock FHIR and MLflow sandbox |

---

## 3. Service Topology & Component Specifications

### 3.1. Frontend Single Page Application (SPA)
- **Base Image**: Two-stage Dockerfile (`node:20-alpine` build stage $\rightarrow$ `nginx:1.27-alpine` runtime).
- **Hardening**: Runs as unprivileged `nginx` user (`UID 101`); root filesystem mounted read-only; `/tmp` and `/var/run` mounted on ephemeral tmpfs.
- **Configuration**:
  - `VITE_API_BASE_URL` built with `https://api.staging.ecg-ctmt.internal/api/v1`.
  - Security headers enforced: Content-Security-Policy (CSP), X-Frame-Options (`DENY`), X-Content-Type-Options (`nosniff`), Referrer-Policy (`strict-origin-when-cross-origin`).

### 3.2. Backend REST API
- **Framework**: FastAPI running on Python 3.11-slim (hardened multi-stage build).
- **Execution**: `uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 2` (no `--reload`).
- **Configuration & Parameters**:
  - `ENVIRONMENT=staging`
  - `CLINICAL_PREDICTIONS_ENABLED=false` (Mandatory hard gate)
  - `CORS_ALLOWED_ORIGINS=["https://staging.ecg-ctmt.internal"]` (Resolves GAP-05)
  - `LOG_LEVEL=INFO` (Structured JSON output via `structlog`)
- **Resource Quota**: CPU Reservation 0.5 / Limit 1.0; Memory Reservation 1 GB / Limit 2 GB.

### 3.3. Asynchronous Task Worker (Celery)
- **Role**: Heavy document OCR, layout triage, signal digitization, and synthetic benchmark execution.
- **Execution**: `celery -A app.core.celery_app worker --loglevel=INFO --concurrency=4 -Ofair`
- **Resource Quota**: CPU Reservation 1.0 / Limit 2.0; Memory Reservation 2 GB / Limit 4 GB.
- **Crash Isolation**: High-memory OCR spikes cannot degrade API responsiveness due to strict container memory cgroups.

### 3.4. Relational Database (PostgreSQL 16 + pgvector)
- **Database Name**: `ecg_ctmt_staging`
- **Extensions**: `vector` (pgvector 0.7.0+)
- **Security Features**:
  - Dedicated non-superuser role: `ecg_staging_app`.
  - Immutable Audit Log Trigger: Revision `0002_audit_log_immutable.py` active, prohibiting `UPDATE` and `DELETE` on `audit_log`.
  - SSL enforcement: `ssl=require` on all client connections.
- **Resource Quota**: CPU Limit 1.0; Memory Limit 2 GB.

### 3.5. Cache & Task Broker (Redis 7)
- **Persistence**: Append-Only File (`appendonly yes`) with fsync every second (`appendfsync everysec`).
- **Authentication**: `requirepass <high-entropy-redis-password>`.
- **Database Partitioning**:
  - DB 0: Application session/caching.
  - DB 1: Celery broker queue.
  - DB 2: Celery result backend.

### 3.6. Object Storage (S3-Compatible)
- **Bucket**: `ecg-ctmt-staging-uploads`
- **Default Server-Side Encryption**: `AES256` enforced at bucket policy level.
- **Retention / Lifecycle**: 30-day automatic expiration for synthetic test uploads to prevent storage bloat.

---

## 4. Secret Management & Runtime Injection Flow

In staging, **zero plaintext credentials are stored on disk or checked into version control**.

```
+-----------------------------------------------------------------------------+
| Cloud Secret Store (AWS Secrets Manager / GCP Secret Manager / Vault)        |
| Secret Name: `ecg-ctmt/staging/credentials`                                 |
|                                                                             |
| Contains:                                                                   |
|   - DATABASE_URL (random 32+ char password)                                 |
|   - JWT_SECRET_KEY (random 48+ char entropy string)                         |
|   - S3_ACCESS_KEY / S3_SECRET_KEY                                           |
|   - REDIS_PASSWORD                                                          |
+--------------------------------------+--------------------------------------+
                                       |
                   IAM / Role-Based Authentication (Zero Hard-Coded Keys)
                                       |
                                       v
+-----------------------------------------------------------------------------+
| Staging Deployment Agent (CI/CD Runner or ECS/K8s Task Injector)            |
|                                                                             |
| 1. Reads secrets into ephemeral memory at container startup.                |
| 2. Injects environment variables directly into process environment.         |
| 3. Never writes secrets to `.env` files on disk.                            |
| 4. Never echoes or prints secret values in deployment logs.                 |
+--------------------------------------+--------------------------------------+
                                       |
                                       v
+-----------------------------------------------------------------------------+
| Application Boot & Secret Policy Validation                                 |
| (`backend/app/core/secret_policy.py`)                                       |
|                                                                             |
| Checks verified before API binds to port:                                   |
|   [✓] JWT_SECRET_KEY >= 32 characters                                       |
|   [✓] JWT_SECRET_KEY distinct characters >= 10                              |
|   [✓] Zero placeholder or dev substrings in keys                            |
|   [✓] CLINICAL_PREDICTIONS_ENABLED == False                                 |
|   -> If any check fails: Process aborts immediately (Exit Code 1).         |
+-----------------------------------------------------------------------------+
```

---

## 5. Architectural Decision Records (ADRs) Required from Stakeholders

The following five formal architectural decisions must be finalized and signed off by the platform leadership before provisioning staging infrastructure:

### ADR-01: Cloud Infrastructure Provider & Region Selection
- **Status**: **`PENDING STAKEHOLDER SELECTION`**
- **Options**:
  - **Option A (Recommended)**: AWS Region `ap-south-1` (Mumbai). Justification: Matches existing S3 region setting (`ap-south-1`) in `Settings` and complies with Indian Digital Personal Data Protection (DPDP) data sovereignty principles.
  - **Option B**: Google Cloud Platform (GCP) `asia-south1` (Mumbai).
  - **Option C**: On-Premises Bare-Metal Server running isolated Linux VM.
- **Decision Owner**: Lead Infrastructure Architect / Project Sponsor.

### ADR-02: Staging Deployment Orchestration Model
- **Status**: **`PENDING STAKEHOLDER SELECTION`**
- **Options**:
  - **Option A (Recommended for Staging Phase 1)**: Single Hardened Linux Cloud VM (e.g. AWS `t4g.xlarge` or `c6i.xlarge`) running isolated Docker Compose with resource limits, cgroups, and local bridge isolation. Minimizes initial cost and infrastructure complexity while exactly validating the containerized stack.
  - **Option B**: Managed Kubernetes (AWS EKS / GCP GKE) using Helm charts. Production-grade, supports automated autoscaling and zero-downtime rolling deploys, but incurs higher management overhead and infrastructure cost.
- **Decision Owner**: Lead DevOps Engineer.

### ADR-03: Relational Database Deployment Model
- **Status**: **`PENDING STAKEHOLDER SELECTION`**
- **Options**:
  - **Option A (Recommended)**: Managed Cloud Database (e.g. AWS RDS PostgreSQL 16 with `pgvector` extension). Offers automated point-in-time recovery, automated minor version upgrades, and multi-AZ failover testing.
  - **Option B**: Self-hosted containerized `pgvector/pgvector:pg16` on dedicated cloud volume. Lower operational cost, but requires custom backup cron jobs and manual restore scripting.
- **Decision Owner**: Database Administrator / Lead DevOps Engineer.

### ADR-04: Object Storage Deployment Model
- **Status**: **`PENDING STAKEHOLDER SELECTION`**
- **Options**:
  - **Option A (Recommended)**: Cloud Managed Object Storage (e.g. AWS S3 Standard with bucket versioning and default KMS SSE). Provides high durability ($99.999999999\%$) and automated lifecycle expiration.
  - **Option B**: Self-hosted `pgsty/silo` S3 container on persistent EBS volume. Lower cost, zero cloud egress fees, matches local development environment exactly.
- **Decision Owner**: Security Lead / Infrastructure Architect.

### ADR-05: Ingress & Public Domain Strategy
- **Status**: **`PENDING STAKEHOLDER SELECTION`**
- **Options**:
  - **Option A**: Dedicated staging subdomain on public internet protected by corporate IP whitelist / Cloudflare Zero Trust (e.g., `staging.ecg-ctmt.yourdomain.org`).
  - **Option B**: Purely private VPC accessible exclusively via WireGuard / Tailscale VPN without public DNS exposure.
- **Decision Owner**: Network Security Officer / System Administrator.

---

## 6. Summary of Architecture Compliance

| Architecture Dimension | Staging Design Standard | Compliance Status |
| :--- | :--- | :---: |
| **Compute & Isolation** | Isolated VPC, non-clinical private subnets, strict security groups | Compliant |
| **Data Boundary** | 100% synthetic fixtures, zero PHI, `CLINICAL_PREDICTIONS_ENABLED=false` | Compliant |
| **Secrets & Credentials** | Process-memory injection, zero disk persistence, entropy validation | Compliant |
| **Database & Audit** | PostgreSQL 16 + pgvector, immutable audit trigger, isolated staging DB | Compliant |
| **Ingress & Transport** | TLS 1.3 termination, HSTS, parameterized CORS whitelisting | Compliant |
| **Disaster Recovery** | Scripted scratch-database restore drill, automated dump schedules | Compliant |
