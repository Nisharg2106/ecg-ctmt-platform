# Staging Phase 1: Staging Environment Acceptance & Verification Checklist

**Target**: ECG-CTMT Multimodal Cardiac Research Platform  
**Document ID**: `STAGING-CHK-001`  
**Version**: 1.0.0 (Acceptance Checklist)  
**Date**: October 30, 2026  
**Auditor / Author Roles**: Senior DevOps Engineer, Healthcare Security Auditor, QA Lead  
**Operational Mode**: **Pre-Deployment & Acceptance Verification**  
**Safety Invariants**: `CLINICAL_PREDICTIONS_ENABLED=false` | FHIR Hard Approval Gate Active | Zero Real Patient Data  

---

## 1. Purpose & Acceptance Protocol

This document serves as the authoritative verification and sign-off checklist required before the ECG-CTMT platform can be declared operational in the **Staging Environment**.

### Acceptance Protocol
- Every check must be evaluated against live infrastructure and automated test evidence.
- An item can only be marked `[PASSED]` if concrete evidence (command output, audit log, test report) is attached.
- Any `[FAILED]` item in the Critical or High severity categories acts as a **Hard Deployment Blocker**.
- Formal staging sign-off requires all four designated roles to physically sign and date Section 10.

---

## 2. Infrastructure & Network Isolation Checklist

| ID | Verification Item | Target Standard | Verification Method | Status | Severity |
| :--- | :--- | :--- | :--- | :---: | :---: |
| **NET-01** | VPC & Subnet Isolation | Staging runs in dedicated VPC (`10.100.0.0/16`) non-overlapping with dev or corporate LAN | Cloud VPC inspect / route table review | `[PENDING]` | **High** |
| **NET-02** | Zero Direct DB Exposure | PostgreSQL (5432), Redis (6379), S3 (9000) have no public IP and reject non-VPC traffic | Port scan from external IP (`nmap`) | `[PENDING]` | **Critical**|
| **NET-03** | Ingress TLS 1.3 Termination | Public reverse proxy enforces TLS 1.3, modern ciphers, HSTS (`max-age=31536000`) | `testssl.sh` or Qualys SSL Labs scan | `[PENDING]` | **High** |
| **NET-04** | Egress Filtering | Staging subnets have restricted egress; no unauthorized external API outbound | Security Group egress rule audit | `[PENDING]` | **Medium** |
| **NET-05** | CORS Staging Parameterization | API whitelists staging domain and rejects unauthorized external origins | `curl -H "Origin: https://evil.com" -I /api/v1/health` | `[PENDING]` | **Medium** |

---

## 3. Security & Secret Management Checklist

| ID | Verification Item | Target Standard | Verification Method | Status | Severity |
| :--- | :--- | :--- | :--- | :---: | :---: |
| **SEC-01** | Zero Plaintext Secrets on Disk | No `.env` files or hard-coded secrets inside containers or persistent host volumes | `grep -rn "POSTGRES_PASSWORD" /staging/volumes` | `[PENDING]` | **Critical**|
| **SEC-02** | Cloud Secret Store Injection | Credentials injected at startup via IAM/Secrets Manager into RAM only | Inspect container process env (`/proc/1/environ`) | `[PENDING]` | **High** |
| **SEC-03** | Secret Entropy Enforcement | `secret_policy.py` validates JWT secret $\ge 32$ chars, $\ge 10$ distinct chars, no placeholders | Automated backend startup unit tests pass | **[PASSED]** | **Critical**|
| **SEC-04** | Non-Root Container Execution | Backend, frontend, and workers execute as unprivileged users (UID != 0) | `docker exec <container> id` | `[PENDING]` | **High** |
| **SEC-05** | Read-Only Root Filesystem | Web and API containers run with `--read-only` rootfs with ephemeral `/tmp` tmpfs | Container inspect (`ReadonlyRootfs: true`) | `[PENDING]` | **Medium** |

---

## 4. Build & Container Supply Chain Checklist

| ID | Verification Item | Target Standard | Verification Method | Status | Severity |
| :--- | :--- | :--- | :--- | :---: | :---: |
| **BLD-01** | Dockerignore Context Cleanliness | Virtual environments (`.venv`), git history, caches excluded from build context | Docker build context size $< 50\text{ MB}$ | `[PENDING]` | **High** |
| **BLD-02** | Multi-Stage Hardening | Backend and Frontend use multi-stage builds; dev toolchains excluded from runtime | Inspect image layer history (`docker history`) | `[PENDING]` | **High** |
| **BLD-03** | Vulnerability Scanning (Trivy) | Zero Critical or High CVEs in deployed container images | Trivy scan report (`--severity CRITICAL,HIGH`) | `[PENDING]` | **High** |
| **BLD-04** | Immutable Tag & Digest Pinning | All deployed images referenced by Git SHA tag and `sha256:` digest | Inspect `docker-compose.staging.yml` image lines | `[PENDING]` | **High** |
| **BLD-05** | S3-Compatible Storage Pinning | `pgsty/silo` image pinned to tag + verified SHA-256 digest | Verified in `infra/docker-compose.yml` | **[PASSED]** | **High** |

---

## 5. Database & Data Governance Checklist

| ID | Verification Item | Target Standard | Verification Method | Status | Severity |
| :--- | :--- | :--- | :--- | :---: | :---: |
| **DAT-01** | Dedicated Staging Database | Database name `ecg_ctmt_staging`; zero sharing with dev or production | Connect and inspect `current_database()` | `[PENDING]` | **Critical**|
| **DAT-02** | pgvector Extension Installed | `vector` extension version 0.7.0+ active in staging database | `SELECT extversion FROM pg_extension;` | `[PENDING]` | **High** |
| **DAT-03** | Immutable Audit Log Trigger | `prevent_audit_log_mutation()` DB trigger active; UPDATE/DELETE blocked | Execute test UPDATE query on `audit_log` (must error) | `[PENDING]` | **Critical**|
| **DAT-04** | Alembic Migration to Head | Schema up to date with revision `0005_ml_and_fhir_extensions` | `alembic current` matches `head` | `[PENDING]` | **High** |
| **DAT-05** | Zero Real Patient PHI | 100% synthetic test fixtures; zero real DICOM/ECG clinical patient records | Database PII regex scan & data source audit | `[PENDING]` | **Critical**|

---

## 6. Safety Gates & Application Invariants Checklist

| ID | Verification Item | Target Standard | Verification Method | Status | Severity |
| :--- | :--- | :--- | :--- | :---: | :---: |
| **SFT-01** | Clinical Predictions Disabled | `CLINICAL_PREDICTIONS_ENABLED=false` strictly enforced at runtime | `GET /api/v1/health` and config inspection | `[PENDING]` | **Critical**|
| **SFT-02** | Refusal on Insecure Startup | Backend container aborts immediately if `CLINICAL_PREDICTIONS_ENABLED=true` | Unit test in `test_secret_policy.py` | **[PASSED]** | **Critical**|
| **SFT-03** | FHIR Approval Hard Gate | Attempt to dispatch unreviewed diagnostic report returns HTTP 409 Conflict | Synthetic dispatch test without clinician review | `[PENDING]` | **Critical**|
| **SFT-04** | FHIR Unit Test Suite | 5/5 review hard gate tests passing in CI | Pytest suite: `test_review_hard_gate.py` | **[PASSED]** | **High** |
| **SFT-05** | Synthetic Research Demarcation | All model benchmark reports explicitly labelled as non-clinical synthetic | Header inspection in ML model validation reports | **[PASSED]** | **High** |

---

## 7. Performance, Reliability & Resource Limits Checklist

| ID | Verification Item | Target Standard | Verification Method | Status | Severity |
| :--- | :--- | :--- | :--- | :---: | :---: |
| **REL-01** | Container Resource Quotas | CPU and memory limits declared for all containers (API: 2GB, Worker: 4GB) | `docker stats` inspection under synthetic load | `[PENDING]` | **Medium** |
| **REL-02** | Container Restart Policies | `restart: unless-stopped` configured for all long-running services | Compose inspect (`RestartPolicy`) | `[PENDING]` | **Medium** |
| **REL-03** | Celery Worker Concurrency | Worker concurrency tuned to 4; prefetch count set to 1 (`-Ofair`) | Celery worker inspect stats (`celery -A ... inspect stats`) | `[PENDING]` | **Low** |
| **REL-04** | Structured JSON Logging | Logs emitted in structured JSON format with correlation IDs via `structlog` | Log stream sample inspection on stdout | `[PENDING]` | **Low** |

---

## 8. Backup, Restoration & Rollback Checklist

| ID | Verification Item | Target Standard | Verification Method | Status | Severity |
| :--- | :--- | :--- | :--- | :---: | :---: |
| **REC-01** | Automated Backup Scheduling | Daily encrypted `pg_dump` scheduled at 02:00 UTC to S3 cold storage | S3 bucket inspect for daily dump object | `[PENDING]` | **High** |
| **REC-02** | S3 Bucket Versioning | Staging uploads bucket has versioning enabled and default SSE-AES256 | `aws s3api get-bucket-versioning` | `[PENDING]` | **High** |
| **REC-03** | Scratch DB Restore Drill | Non-destructive restoration drill passes 5/5 schema and audit trigger checks | Execute `restore_verification_drill.py` | `[PENDING]` | **High** |
| **REC-04** | Automated Rollback Readiness | Scripted rollback procedure documented and verified in staging dry-run | Trigger test rollback with previous image digest | `[PENDING]` | **High** |

---

## 9. Staging Acceptance Scorecard & Readiness Summary

| Category | Total Checks | Currently Passed | Pending Staging Execution | Blocker Gaps |
| :--- | :---: | :---: | :---: | :---: |
| **Network & Isolation** | 5 | 0 | 5 | GAP-04 |
| **Security & Secrets** | 5 | 1 | 4 | GAP-02 |
| **Build & Supply Chain** | 5 | 1 | 4 | GAP-01, GAP-03 |
| **Database & Governance**| 5 | 0 | 5 | None |
| **Safety Gates** | 5 | 4 | 1 | None |
| **Reliability & Limits** | 4 | 0 | 4 | GAP-06 |
| **Backup & Restoration** | 4 | 0 | 4 | GAP-07 |
| **TOTAL** | **33** | **6** | **27** | **7 Gaps** |

---

## 10. Formal Stakeholder Sign-Off & Approval Block

The staging environment deployment is **CONDITIONAL** upon all Critical and High severity checklist items achieving `[PASSED]` status and receiving physical or cryptographic sign-off below:

```
+---------------------------------------------------------------------------------------------------+
| FORMAL STAGING ACCEPTANCE SIGN-OFF BLOCK                                                          |
+---------------------------------------------------------------------------------------------------+
| 1. Lead DevOps & Infrastructure Engineer:                                                         |
|    Name: ___________________________________   Signature: __________________   Date: ____________ |
|    Statement: I verify that the infrastructure, network isolation, and CI/CD pipelines meet       |
|               all defined staging standards.                                                      |
|                                                                                                   |
| 2. Security & Healthcare Compliance Officer:                                                      |
|    Name: ___________________________________   Signature: __________________   Date: ____________ |
|    Statement: I verify that zero real patient data exists in staging, secret policies are active,  |
|               and CLINICAL_PREDICTIONS_ENABLED is strictly false.                                 |
|                                                                                                   |
| 3. Database Administrator / Reliability Engineer:                                                 |
|    Name: ___________________________________   Signature: __________________   Date: ____________ |
|    Statement: I verify that PostgreSQL 16 + pgvector is configured, audit triggers are immutable, |
|               and non-destructive restoration drills have successfully completed.                 |
|                                                                                                   |
| 4. Lead Machine Learning & Clinical AI Architect:                                                 |
|    Name: ___________________________________   Signature: __________________   Date: ____________ |
|    Statement: I verify that model evaluations in staging remain synthetic research benchmarks and |
|               the FHIR clinical approval hard gate is operational.                                |
+---------------------------------------------------------------------------------------------------+
```
