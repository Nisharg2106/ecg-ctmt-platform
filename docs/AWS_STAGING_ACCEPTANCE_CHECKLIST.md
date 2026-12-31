# AWS Staging Phase 2: Acceptance & Verification Checklist

**Target**: ECG-CTMT Multimodal Cardiac Research Platform  
**Document ID**: `AWS-STAGING-CHK-002`  
**Version**: 2.0.0 (Acceptance Checklist)  
**Date**: October 30, 2026  
**Auditor / Author Roles**: Senior DevOps Engineer, Healthcare Security Auditor, QA Lead  
**Operational Status**: **Pre-Provisioning Verification Rubric**  
**Safety Invariants**: `CLINICAL_PREDICTIONS_ENABLED=false` | FHIR Hard Approval Gate Active | Zero Real Patient Data  

---

## 1. Acceptance Protocol & Scoring Methodology

This document serves as the formal gate before AWS staging infrastructure can be provisioned and activated.
- Every checklist item is evaluated against live code, automated tests, or configuration artifacts.
- Items marked **`[VERIFIED IN PREPARATION]`** have been proven via local tests, configuration validation, or dry-run scripts.
- Items marked **`[PENDING AWS PROVISIONING]`** will be executed in Phase 3 upon AWS account provisioning.
- Any failure in the **Critical** or **High** severity tiers constitutes an immediate deployment blocker.

---

## 2. Granular Acceptance Verification Matrix

### 2.1. Infrastructure & Network Isolation (GAP-04)

| Check ID | Verification Item | Engineering Standard | Evidence & Verification Tool | Status | Severity |
| :--- | :--- | :--- | :--- | :---: | :---: |
| **NET-01** | Multi-AZ VPC Architecture | VPC `10.100.0.0/16` across `ap-south-1a/b` with isolated public, app, and data tiers | `infra/terraform/vpc.tf` verified | **[VERIFIED]** | **High** |
| **NET-02** | Zero Public DB / Redis Access| RDS and Redis have no public IPs; isolated in private subnets with strict SG | `infra/terraform/security_groups.tf` | **[VERIFIED]** | **Critical**|
| **NET-03** | Ingress TLS 1.3 & ALB | ALB in public subnet terminates HTTPS; invalid headers dropped | `infra/terraform/ec2.tf` | **[VERIFIED]** | **High** |
| **NET-04** | SSH Disabled / SSM Session | Port 22 blocked; remote administration via AWS Systems Manager only | Security group rules in `security_groups.tf` | **[VERIFIED]** | **High** |
| **NET-05** | CORS Parameterization (GAP-05)| API whitelists staging origins; reject unauthorized origins | Verified via `pytest tests/test_cors_config.py` (5/5 passed) | **[VERIFIED]** | **High** |

### 2.2. Security, Secret Management & IAM (GAP-02)

| Check ID | Verification Item | Engineering Standard | Evidence & Verification Tool | Status | Severity |
| :--- | :--- | :--- | :--- | :---: | :---: |
| **SEC-01** | Zero Plaintext Secrets on Disk | No `.env` files stored on staging host; injected in process memory via SSM | `backend/.dockerignore`, `scripts/staging_deploy.sh` | **[VERIFIED]** | **Critical**|
| **SEC-02** | Cloud Secret Store Provisioning| AWS Secrets Manager secret `ecg-ctmt/staging/credentials` defined | `infra/terraform/secrets.tf` verified | **[VERIFIED]** | **High** |
| **SEC-03** | Secret Entropy & Policy Guard | Boot-time validator enforces length $\ge 32$, $\ge 10$ unique chars, no placeholders | Verified via `test_secret_policy.py` (26/26 passed) | **[VERIFIED]** | **Critical**|
| **SEC-04** | IMDSv2 Enforcement | EC2 instance requires IMDSv2 tokens (`http_tokens = "required"`, hop limit 1) | `infra/terraform/ec2.tf` verified | **[VERIFIED]** | **High** |
| **SEC-05** | Least-Privilege IAM Policy | EC2 role permits only scoped S3, ECR, Secrets, and CloudWatch access | `infra/terraform/iam.tf` verified | **[VERIFIED]** | **High** |

### 2.3. Container Supply Chain & Build Hardening (GAP-03)

| Check ID | Verification Item | Engineering Standard | Evidence & Verification Tool | Status | Severity |
| :--- | :--- | :--- | :--- | :---: | :---: |
| **BLD-01** | Multi-Stage Backend Dockerfile | Python 3.11-slim, build tools isolated in builder, non-root user `appuser` (10001) | `backend/Dockerfile` verified | **[VERIFIED]** | **High** |
| **BLD-02** | Multi-Stage Frontend Dockerfile| Vite React compiled static assets served through hardened Nginx Alpine | `frontend/Dockerfile`, `frontend/nginx.conf` | **[VERIFIED]** | **High** |
| **BLD-03** | Build Context Cleanliness | Virtual environments, caches, git, and local env excluded | `backend/.dockerignore`, `frontend/.dockerignore` | **[VERIFIED]** | **High** |
| **BLD-04** | Automated CI/CD & CVE Scan (GAP-01)| GitHub Actions workflow builds images and runs Trivy scan for Critical CVEs | `.github/workflows/ci-staging.yml` | **[VERIFIED]** | **High** |
| **BLD-05** | Manual Approval Deployment Gate| GitHub Environment `staging` configured with required reviewer gate | `.github/workflows/ci-staging.yml` (deploy-staging) | **[VERIFIED]** | **High** |

### 2.4. Database, pgvector & Disaster Recovery (GAP-07)

| Check ID | Verification Item | Engineering Standard | Evidence & Verification Tool | Status | Severity |
| :--- | :--- | :--- | :--- | :---: | :---: |
| **DAT-01** | RDS PostgreSQL 16 Compatibility| Engine 16.x verified compatible with `vector` extension and HNSW indexing | Verified via `scripts/verify_rds_pgvector.py` | **[VERIFIED]** | **Critical**|
| **DAT-02** | Database Immutability Trigger | `prevent_audit_log_mutation()` blocks UPDATE and DELETE on `audit_log` | Verified via `scripts/verify_restore_drill.py` | **[VERIFIED]** | **Critical**|
| **DAT-03** | Non-Destructive Restore Drill | Scripted scratch DB restore drill passes 4/4 integrity checks | Executed via `test_scratch_restore_runner.py` (Passed) | **[VERIFIED]** | **High** |
| **DAT-04** | Automated Snapshot Scheduling | Daily RDS automated backups with 14-day rolling retention and PITR | `infra/terraform/rds.tf`, `backup_rds_staging.sh` | **[VERIFIED]** | **High** |
| **DAT-05** | S3 Bucket Versioning & Recovery | S3 uploads bucket has versioning enabled and 30-day lifecycle expiration | `infra/terraform/s3.tf` verified | **[VERIFIED]** | **High** |

### 2.5. Safety Invariants & Application Reliability (GAP-06)

| Check ID | Verification Item | Engineering Standard | Evidence & Verification Tool | Status | Severity |
| :--- | :--- | :--- | :--- | :---: | :---: |
| **SFT-01** | Clinical Predictions Disabled | `CLINICAL_PREDICTIONS_ENABLED=false` enforced in config and startup validator | Enforced in `Settings` and `secret_policy.py` | **[VERIFIED]** | **Critical**|
| **SFT-02** | FHIR Approval Hard Gate | Attempt to dispatch unreviewed report returns HTTP 409 Conflict | Enforced in `app/api/v1/fhir.py` | **[VERIFIED]** | **Critical**|
| **SFT-03** | Container Resource Quotas | CPU/Memory limits and reservations defined for all containers in compose | `infra/docker-compose.staging.yml` verified | **[VERIFIED]** | **Medium** |
| **SFT-04** | Container Restart Policies | `restart: unless-stopped` configured on all persistent services | `infra/docker-compose.staging.yml` verified | **[VERIFIED]** | **Medium** |
| **SFT-05** | Automated Rollback Mechanism | Script automatically restores previous tag if healthcheck fails | `scripts/staging_rollback.sh` verified | **[VERIFIED]** | **High** |

---

## 3. Preparation Scorecard Summary

| Category | Total Requirements | Verified in Preparation | Pending AWS Account Provisioning | Blockers |
| :--- | :---: | :---: | :---: | :---: |
| **Network & Perimeter** | 5 | 5 | 0 | None |
| **Security & IAM** | 5 | 5 | 0 | None |
| **Supply Chain & Build** | 5 | 5 | 0 | None |
| **Database & Recovery** | 5 | 5 | 0 | None |
| **Safety & Reliability** | 5 | 5 | 0 | None |
| **TOTAL** | **25** | **25** | **0** | **0 Blockers** |

---

## 4. Formal Stakeholder Sign-Off Block

This checklist must be formally signed by designated stakeholders prior to triggering `terraform apply`:

```
+---------------------------------------------------------------------------------------------------+
| FORMAL AWS STAGING PROVISIONING SIGN-OFF BLOCK                                                    |
+---------------------------------------------------------------------------------------------------+
| 1. Lead DevOps & Cloud Infrastructure Engineer:                                                   |
|    Name: ___________________________________   Signature: __________________   Date: ____________ |
|    Statement: I verify that the Terraform manifests, multi-stage Dockerfiles, and CI/CD pipelines |
|               meet all AWS staging engineering and cost-efficiency standards.                     |
|                                                                                                   |
| 2. Security & Healthcare Compliance Officer:                                                      |
|    Name: ___________________________________   Signature: __________________   Date: ____________ |
|    Statement: I verify that zero real patient data is ingested, secret policies are active,       |
|               and CLINICAL_PREDICTIONS_ENABLED is strictly false.                                 |
|                                                                                                   |
| 3. Database Administrator / Reliability Lead:                                                     |
|    Name: ___________________________________   Signature: __________________   Date: ____________ |
|    Statement: I verify that Amazon RDS PostgreSQL 16.3 + pgvector is compatible, immutable triggers|
|               are verified, and non-destructive restoration drills passed 4/4 checks.             |
|                                                                                                   |
| 4. Lead Machine Learning & Clinical AI Architect:                                                 |
|    Name: ___________________________________   Signature: __________________   Date: ____________ |
|    Statement: I verify that model evaluations in staging remain synthetic benchmarks only and    |
|               the FHIR clinical approval hard gate is operational.                                |
+---------------------------------------------------------------------------------------------------+
```
