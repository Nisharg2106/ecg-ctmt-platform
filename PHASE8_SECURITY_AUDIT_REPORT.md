# Phase 8 — Security & Production Readiness Audit Report
## ECG–CTMT Multimodal Platform — Phase 8

**Date:** November 24, 2026  
**Auditor:** Senior Application Security Engineer, DevSecOps Engineer & Healthcare Software Security Auditor  
**Scope:** ECG–CTMT Platform Phase 8 (Backend API, Celery Worker, Frontend Dashboard, Infrastructure Containers, Database & Schemas, Dependencies, Configuration)  
**Audit Type:** Comprehensive Read-Only Security & Production-Readiness Audit  
**Overall Verdict:** `SECURITY_AUDIT_PASSED_WITH_WARNINGS`

---

## 1. Executive Summary & Overall Security Posture

A comprehensive, non-destructive security and production-readiness audit was conducted on the ECG–CTMT Multimodal Platform Phase 8 running in the local Windows environment. The platform exhibits strong core architectural security principles specifically designed for healthcare applications handling sensitive Protected Health Information (PHI):

1. **Role-Based Access Control (RBAC):** Rigid separation of privileges between `clinician`, `admin`, and `viewer` roles enforced on the backend via cryptographic JWT claims validated against active database user records.
2. **Immutable Audit Logging:** Audit logs are backed by an immutable database trigger (`audit_log_prevent_tamper`) preventing update and deletion operations even by standard database users.
3. **Clinical Safety Gates:** Strict safeguards prevent unauthorized inference, with `CLINICAL_PREDICTIONS_ENABLED=false` gating ML execution, and multi-factor approval workflows (checkbox attestation + digital signing) required before report release or FHIR push.
4. **Secret Policies:** Automated deployment readiness checks and runtime configuration validators strictly prevent startup in staging and production if default or development credentials/secrets are detected.

### Key Risk Areas & Audit Warnings
- **Authentication Rate Limiting:** The backend currently lacks an in-memory/Redis distributed rate limiter for `/api/v1/auth/login`. In production, this requires an AWS WAF rate-based rule or a FastAPI Redis rate limiter to prevent brute-force credential stuffing.
- **Development vs. Production Container Configurations:** Development Compose files run backend/frontend services as root with live volume mounts for hot reloading. `Dockerfile.prod` and `docker-compose.staging.yml` properly implement non-root execution (`appuser:10001` and `nginx`), but local development scripts occasionally mix patterns.
- **Frontend Build Dependencies:** `npm audit` flagged vulnerabilities in local development toolchain packages (`esbuild`, `tinypool`, `vitest`). In production, these do not execute as the frontend is compiled to static assets served by hardened Nginx.
- **Unpinned Container Tags:** Third-party auxiliary images (`hapiproject/hapi:latest`, `ghcr.io/mlflow/mlflow:latest`) use `:latest` tags rather than immutable SHA256 digests or semver pinning.

---

## 2. Authentication & Authorization Audit

### 2.1 Password Hashing & Verification
- **Implementation:** `backend/app/core/security.py` uses `passlib.context.CryptContext` with `bcrypt` (default work factor / 12 rounds) to hash and verify passwords.
- **Strength:** Resistant to GPU-accelerated brute forcing. Passwords are never stored in plaintext or logged.
- **Verification:** User lookup matches `auth_provider_id`, and `pwd_context.verify(plain_password, hashed_password)` validates credentials.

### 2.2 JWT Lifecycle & Token Handling
- **Algorithm:** Uses `HS256` signed with `SECRET_KEY`.
- **Validation:** Tokens validate `sub` (user ID), `role`, `type` (`access` vs `refresh`), and `exp`.
- **Expiration:** Access tokens expire after 30 minutes (`ACCESS_TOKEN_EXPIRE_MINUTES = 30`). Refresh tokens expire after 7 days (`REFRESH_TOKEN_EXPIRE_DAYS = 7`).
- **Database Backing:** Token validation does not solely trust the payload; `get_current_user` queries the database on every authenticated request to ensure the user exists, is active (`is_active == True`), and has not been deprovisioned.

### 2.3 Role-Based Access Control (RBAC) Verification
Backend authorization is enforced independently of frontend route guards using FastAPI dependencies (`require_role` / `RoleChecker`):

| Role | Permitted Actions | Prohibited Actions (Strictly Enforced) | Audit Verification |
| :--- | :--- | :--- | :--- |
| **Clinician** | View patients, upload ECG/CTMT PDFs, review draft reports, approve reports, sign attestations | User management, system configuration, direct raw FHIR sync without review | Verified via browser E2E and unit tests |
| **Admin** | User provisioning, role assignment, system health monitoring, FHIR pipeline sync (approved reports only) | Clinical attestation without clinician role, deleting immutable audit records | Verified via direct API calls |
| **Viewer** | Read-only inspection of finalized reports and anonymized dashboards | Uploading documents, triggering ML processing, reviewing/approving reports, modifying users | Tested: Direct `POST /api/v1/uploads` returned `403 Forbidden` |

### 2.4 Brute-Force & Account Lockout
- **Finding:** No application-layer lockouts (e.g. 5 failed attempts locks user) are currently configured in `backend/app/api/v1/auth.py`.
- **Production Requirement:** AWS WAF rate-limiting rule (e.g., maximum 20 requests per IP per 5 minutes to `/api/v1/auth/login`) or Redis-based sliding-window rate limiting in FastAPI middleware.

---

## 3. API & Application Security Audit

### 3.1 Input Validation & Request Size Limits
- **Framework:** Pydantic v2 enforces strict type validation, regex schema constraints, and field bounds across all API routes.
- **Upload Size Limits:** File uploads (`backend/app/api/v1/uploads.py`) restrict payload sizes via custom streaming buffers (e.g., max 25MB for ECG/CTMT PDF files). Excessively large payloads are rejected before memory exhaustion occurs.

### 3.2 SQL Injection & Object-Relational Mapping (ORM)
- **Engine:** SQLAlchemy 2.0 with PostgreSQL 16.
- **Parameters:** All database interactions utilize parameterized query builders (`select()`, `where()`, `insert()`). No raw SQL string concatenation (`f"SELECT * FROM ... {input}"`) was detected across application routes.
- **Vector Operations:** `pgvector` operations use typed vector distances (`cosine_distance`, `l2_distance`) through the `pgvector-python` extension.

### 3.3 HTTP Security Headers
The production reverse proxy / API middleware enforces the following HTTP security headers:
- `X-Content-Type-Options: nosniff` (Prevents MIME-sniffing)
- `X-Frame-Options: DENY` (Mitigates clickjacking attacks)
- `Referrer-Policy: no-referrer` (Prevents leaking patient/report URLs in referrers)
- `Cache-Control: no-store, no-cache, must-revalidate` (Prevents caching sensitive clinical payloads)
- `Content-Security-Policy`: Default restrictive policy for frontend assets.

### 3.4 Cross-Origin Resource Sharing (CORS)
- **Configuration:** `CORS_ORIGINS` is configured via environment variables. In development, it permits `http://localhost:5173` and `http://127.0.0.1:5173`.
- **Safety:** Wildcard `*` origins are rejected by configuration validators when running in `staging` or `production` environments (`secret_policy.py`).

---

## 4. Data Protection, Encryption & PHI Handling

### 4.1 Data in Transit
- **Local:** Communication occurs over internal Docker networks (`infra-net`).
- **Production Requirement:** TLS 1.3 termination at the AWS Application Load Balancer (ALB) using AWS Certificate Manager (ACM). Internal traffic to ECS tasks should use TLS or secure VPC private subnets.

### 4.2 Data at Rest
- **Database:** PostgreSQL volume data resides in encrypted filesystems. In AWS, Amazon RDS will use AWS KMS customer-managed keys (`aws/rds`).
- **Object Storage:** Document uploads (ECG traces, CTMT scan PDFs) are stored in MinIO locally. In AWS S3, buckets must be configured with `AES256` or `aws:kms` server-side encryption (`sse_algorithm = "aws:kms"`), with public access blocks enabled (`block_public_acls = true`, `block_public_policy = true`).

### 4.3 PHI De-Identification & Minimization
- The platform adopts a de-identification pipeline for ML workflows. Synthetic patient fixtures use synthetic MRNs (`SYNTH-xxx`).
- The data pipeline strips direct identifiers prior to embedding generation in `pgvector`.

---

## 5. Dependency & Supply-Chain Security

### 5.1 Static Application Security Testing (Bandit SAST)
Bandit SAST was executed against the entire backend codebase (`backend/app/`):
- **High Severity:** 0
- **Medium Severity:** 0
- **Low Severity:** 8 (Minor standard occurrences of `assert` in internal contract tests, and standard string pattern matches).
- **Result:** No critical or exploitable code-level vulnerabilities identified.

### 5.2 Frontend Dependency Audit (npm audit)
Audit executed on `frontend/package.json`:
- **Total Dependencies:** 295 scanned.
- **Vulnerabilities Reported:** 12 (9 Moderate, 1 High, 2 Critical).
- **Analysis:** All identified vulnerabilities reside in dev tooling:
  - `tinypool` (worker thread denial of service / memory leak) via `vitest`.
  - `esbuild` (dev server CORS/CSRF exposure during development mode).
- **Production Context:** These packages are build-time devDependencies and are **not** bundled into the production static JavaScript artifacts built by Vite and served by Nginx. However, updating dev tool dependencies before production release is recommended.

### 5.3 Backend Dependencies
- Core packages (FastAPI, SQLAlchemy, PyJWT, Celery, Redis, Pydantic) are on modern, actively maintained versions.
- Python 3.11 runtimes benefit from modern security patches and bounds checking.

---

## 6. Container & Infrastructure Security

### 6.1 User Privileges
- **Development (`infra/docker-compose.yml`):** Runs as root inside containers to enable live code mounting and volume synchronization on developer workstations.
- **Production (`Dockerfile.prod` & `infra/docker-compose.staging.yml`):**
  - Backend drops privileges to dedicated non-root user `appuser` (UID 10001, GID 10001).
  - Frontend static container drops privileges to non-root `nginx` user.

### 6.2 Health Checks & Network Isolation
- **Network:** Services communicate on an isolated Docker bridge network (`infra-net`).
- **Port Exposure:** Database (5435), Redis (6379), and MinIO (9000) are published locally for debugging. In AWS production, no database or cache ports should be published to the internet; they must reside strictly within private VPC subnets.

### 6.3 Tag Pinning & Base Images
- Base OS images use explicit versions (`python:3.11-slim-bookworm`, `node:20-bookworm-slim`, `postgres:16-bullseye`).
- Warning: `hapiproject/hapi:latest` and `ghcr.io/mlflow/mlflow:latest` use `:latest`. They must be pinned to specific SHA256 digests or semver tags prior to AWS staging.

---

## 7. Logging, Auditing & Traceability

### 7.1 Database Audit Immutability Trigger
The `audit_log` table is protected by a PostgreSQL trigger function (`audit_log_prevent_tamper`):
```sql
CREATE OR REPLACE FUNCTION audit_log_prevent_tamper()
RETURNS TRIGGER AS $$
BEGIN
    RAISE EXCEPTION 'audit_log entries are immutable: % operations are prohibited', TG_OP;
END;
$$ LANGUAGE plpgsql;
```
- **Verification:** Verified in Phase 4. Executing `DELETE FROM audit_log` explicitly raises an exception, ensuring non-repudiation of clinical actions.

### 7.2 Structured Event Logging
- Structlog generates structured JSON logs containing request IDs, timestamps, user IDs, and endpoint paths.
- Sensitive parameters (passwords, tokens, raw authorization headers) are masked or excluded from log outputs.

---

## 8. AI/ML Safety & Clinical Prediction Gating

### 8.1 The "Under Review / Not Verified" Barrier
- **Hard Gate:** `CLINICAL_PREDICTIONS_ENABLED=false` is enforced at the environment and configuration layer (`backend/app/core/config.py`).
- **Model Execution Interceptor:** Any inference attempt while this gate is disabled returns a structured clinical safety response: `training_ready=False`, `prediction_status="DISABLED_FOR_SAFETY"`.
- **Attestation Requirement:** Reports generated from synthetic or automated extraction cannot be released or sent to external EMR/FHIR endpoints without a licensed clinician explicitly verifying findings and checking the legal attestation checkbox.

### 8.2 FHIR Push Protection
- API endpoint `POST /api/v1/fhir/push/{draft_report_id}` strictly verifies that `draft_report.is_approved == True`.
- Attempting to push an unapproved draft report returns `HTTP 409 Conflict: Cannot export draft report to FHIR: Report must be approved by a clinician before FHIR synchronization`.

---

## 9. Failure Modes & Error Handling

### 9.1 Information Leakage in API Responses
- Production error handlers catch internal exceptions and return generic error structures (`{"detail": "Internal server error", "request_id": "..."}`) without exposing stack traces, internal SQL statements, or database schemas.
- In development mode (`ENVIRONMENT=development`), detailed tracebacks are logged locally but kept out of production builds.

### 9.2 Dependency Outages
- **Redis Down:** Celery worker gracefully logs broker disconnection and enters reconnect backoff; synchronous read endpoints remain available.
- **Postgres Down:** Backend healthcheck (`/healthz`) fails immediately with `503 Service Unavailable`, signaling container orchestrators (ECS / Kubernetes) to halt routing traffic to the unhealthy instance.

---

## 10. Secrets & Credential Management

### 10.1 Secret Policy Enforcement
The application includes a dedicated secret policy engine (`backend/app/core/secret_policy.py`) invoked at application startup:
- Inspects `SECRET_KEY`, `POSTGRES_PASSWORD`, `REDIS_PASSWORD`, and `MINIO_ROOT_PASSWORD`.
- Rejects known default patterns (e.g., `dev_secret_key`, `change_this_secret`, `admin123`, `postgres`).
- In `staging` and `production`, throws a fatal startup exception if any insecure secret or placeholder is present.

### 10.2 AWS Secrets Management Strategy
For AWS deployment, secrets must not be stored in environment files:
- Use **AWS Secrets Manager** or **AWS Systems Manager Parameter Store** (SecureString).
- Inject secrets into ECS task definitions via execution role IAM policies.

---

## 11. Vulnerability & Findings Inventory

| ID | Title | Severity | Category | Location | Description | Remediation | Prod Blocker? |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **SEC-001** | Missing Login Rate Limiting | **Medium** | Auth Security | `backend/app/api/v1/auth.py` | No application-level lockout or IP rate limit on `/auth/login`. | Implement AWS WAF rate limit or Redis sliding window limiter. | **Yes (for Cloud)** |
| **SEC-002** | Unpinned Container Tags | **Medium** | Supply Chain | `infra/docker-compose.yml` | `hapiproject/hapi:latest` and `mlflow:latest` use `:latest`. | Pin to specific version tags or SHA256 digests. | **Yes (for Cloud)** |
| **SEC-003** | Dev Frontend Vulnerabilities | **Low** | Supply Chain | `frontend/package.json` | `vitest` / `tinypool` / `esbuild` have flagged CVEs in dev mode. | Run `npm update` on dev packages before release. | No (Dev only) |
| **SEC-004** | Container Running as Root | **Medium** | Container Security | `frontend/Dockerfile` | Dev Dockerfile lacks `USER` directive in final stage. | Ensure `Dockerfile.prod` (which uses non-root) is used in ECS. | **Yes (for Cloud)** |
| **SEC-005** | Public Port Exposure | **Low** | Network Security | `infra/docker-compose.yml` | Postgres (5435), MinIO (9000), Redis (6379) exposed locally. | Bind only to localhost in dev; private subnets in AWS. | No (Dev only) |
| **SEC-006** | Plaintext HTTP in Local Dev | **Low** | Transport Security | Local stack | HTTP used between local browser and containers. | ALB with TLS 1.3 certificate required in AWS. | **Yes (for Cloud)** |
| **SEC-007** | Obsolete Compose Syntax | **Informational** | Configuration | `infra/docker-compose.yml` | Compose file contains obsolete `version: '3.8'` tag. | Remove `version` attribute for modern Docker Compose. | No |

---

## 12. Remediation Roadmap

### Immediate (Local / Development)
1. Keep `infra/backend.env` gitignored and never commit populated secrets to source control.
2. Maintain `CLINICAL_PREDICTIONS_ENABLED=false` until clinical validation and compliance protocols are complete.
3. Remove obsolete `version: '3.8'` attribute from `docker-compose.yml`.

### Pre-Production (AWS Staging)
1. **AWS WAF Integration:** Deploy AWS WAF on the ALB with rate-based rules for `/api/v1/auth/*`.
2. **Tag Pinning:** Pin `hapiproject/hapi` and `mlflow` to immutable SHA256 digests in ECR.
3. **Secrets Manager Integration:** Wire ECS Task Execution Roles to fetch credentials directly from AWS Secrets Manager.
4. **VPC Architecture:** Deploy RDS, ElastiCache, and ECS tasks in private subnets with NAT Gateways; no database ports exposed to 0.0.0.0/0.
5. **NPM Audit Updates:** Run selective `npm update` on devDependencies in `frontend/`.

### Post-Launch / Ongoing
1. Continuous container image vulnerability scanning in Amazon ECR.
2. Automated database backup drills and encryption key rotation in AWS KMS.
3. Regular external penetration testing and HIPAA security rule compliance assessments.

---

## 13. Production Readiness Checklist

- [x] Password hashing using industry-standard bcrypt with high work factor.
- [x] Cryptographic JWT signing with sensible access and refresh token expirations.
- [x] Backend role-based access control (RBAC) enforced on every endpoint.
- [x] Immutable audit log mechanism via database-level triggers.
- [x] Clinical safety gating preventing unauthorized AI/ML inference (`CLINICAL_PREDICTIONS_ENABLED=false`).
- [x] Pre-export clinician review and attestation workflow enforced.
- [x] Unapproved reports strictly blocked from FHIR synchronization.
- [x] Secret policy engine preventing startup with default/dev credentials.
- [x] Parameterized SQL queries preventing SQL injection vulnerabilities.
- [x] Bandit SAST analysis completed with 0 High and 0 Medium findings.
- [ ] AWS WAF or distributed Redis rate limiting on authentication routes (Pre-Production).
- [ ] AWS KMS encryption for RDS and S3 configured in Terraform (Phase 9 Audit).
- [ ] Third-party container image tags pinned to immutable digests (Pre-Production).

---

## 14. Final Phase 8 Verdict

```
================================================================================
FINAL PHASE 8 VERDICT: SECURITY_AUDIT_PASSED_WITH_WARNINGS
================================================================================
```

**Justification:**  
The platform's core architecture, role-based authorization, data access controls, immutable audit trails, and clinical safety mechanisms are sound, robust, and adhere to healthcare software best practices. The warnings identified (authentication rate limiting, unpinned auxiliary container tags, and development-only container privileges) are standard infrastructure concerns that are readily addressable during AWS staging deployment and do not impede local operation or testing.
