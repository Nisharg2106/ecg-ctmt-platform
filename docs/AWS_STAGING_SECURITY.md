# AWS Staging Phase 2: Security Architecture & Healthcare Compliance Controls

**Target**: ECG-CTMT Multimodal Cardiac Research Platform  
**Document ID**: `AWS-STAGING-SEC-002`  
**Version**: 2.0.0 (Security & Compliance Specification)  
**Date**: October 30, 2026  
**Auditor / Author Roles**: Senior Security Engineer, Cloud Compliance Auditor, Healthcare AI Safety Reviewer  
**Operational Status**: **Non-Clinical Staging Security Specification**  
**Guiding Principle**: Defense in Depth & Strict Non-Clinical Boundary Enforcement  

---

## 1. Healthcare Security Mission & Non-Clinical Invariants

The ECG-CTMT platform processes cardiovascular waveforms and automated diagnostic interpretations. While staging operates strictly as a **non-clinical research testbed**, the infrastructure enforces production-grade healthcare security controls to prepare for eventual clinical trials while preventing premature clinical exposure.

### Mandatory Security Invariants
1. **Absolute Prohibition of Protected Health Information (PHI)**: Staging operates exclusively on synthetic PDF fixtures and generated waveforms. No hospital EMR records, real DICOM studies, or identifiable patient data may enter the VPC.
2. **Clinical Safety Hard Gate**: `CLINICAL_PREDICTIONS_ENABLED=false` is enforced at the code, environment, and container level. Startup fails immediately if this flag is enabled outside development.
3. **FHIR Negative Authorization Gate**: DiagnosticReport resources cannot be transmitted to external health systems without verified clinician review (HTTP 409 Conflict hard gate in `app/api/v1/fhir.py`).
4. **Data Sovereignty (DPDP Act Compliance)**: All data, backups, and compute are physically restricted to AWS Mumbai (`ap-south-1`).

---

## 2. Network Security & Perimeter Defense

```
+---------------------------------------------------------------------------------------------------+
| SECURITY GROUP & PERIMETER BOUNDARY MATRIX                                                        |
+---------------------------------------------------------------------------------------------------+
| 1. Public ALB Tier (sg-staging-alb):                                                              |
|    - INBOUND: Port 443 (HTTPS) and Port 80 (HTTP redirect) from approved corporate CIDRs only.   |
|    - OUTBOUND: Port 80 to EC2 application host only.                                              |
|    - WAF / Ingress: 'drop_invalid_header_fields = true' enabled to thwart HTTP smuggling.         |
|                                                                                                   |
| 2. EC2 Compute Host Tier (sg-staging-ec2):                                                        |
|    - INBOUND: Port 80 from ALB only.                                                              |
|    - INBOUND PORT 22 (SSH): COMPLETELY BLOCKED AND DISABLED.                                      |
|    - OUTBOUND: Port 5432 to RDS PostgreSQL only; Port 443 to AWS APIs via NAT Gateway.            |
|                                                                                                   |
| 3. Amazon RDS Database Tier (sg-staging-rds):                                                     |
|    - INBOUND: Port 5432 strictly from sg-staging-ec2.                                             |
|    - INBOUND FROM INTERNET: IMPOSSIBLE (Database resides in private data subnets without route).  |
|    - OUTBOUND: ZERO (No egress rules defined).                                                    |
+---------------------------------------------------------------------------------------------------+
```

---

## 3. Host Hardening & Administrative Access

### Zero-SSH Administration via AWS Systems Manager (SSM)
- Traditional SSH key distribution and management present high operational and exfiltration risks.
- Port 22 is disabled in security groups and OS firewalls.
- All remote administration, software deployments, and debugging are conducted via **AWS Systems Manager (SSM) Session Manager**:
  - Requires IAM authentication and Multi-Factor Authentication (MFA).
  - Every keystroke and session command is automatically logged and encrypted to Amazon CloudWatch Logs.
  - Zero long-lived SSH credentials exist on the instance.

### Instance Metadata Service Version 2 (IMDSv2) Enforcement
- To mitigate Server-Side Request Forgery (SSRF) vulnerabilities in containerized applications from stealing IAM instance role tokens, IMDSv2 is strictly enforced in `infra/terraform/ec2.tf`:
  ```hcl
  metadata_options {
    http_endpoint               = "enabled"
    http_tokens                 = "required" # Rejects IMDSv1 tokenless requests
    http_put_response_hop_limit = 1          # Prevents container from traversing host metadata
  }
  ```

---

## 4. Container Supply Chain & Vulnerability Management

### 4.1. Multi-Stage Dockerfile Hardening (`backend/Dockerfile` & `frontend/Dockerfile`)
- **Elimination of Build Toolchains**: C++ compilers (`gcc`, `g++`, `build-essential`) and development headers (`libpq-dev`) are isolated in the `builder` stage and omitted from the final production runtime image.
- **Unprivileged Execution**:
  - Backend containers execute as unprivileged user `appuser` (UID `10001`, GID `10001`).
  - Frontend containers execute under unprivileged user `nginx`.
  - Root execution is prohibited inside container runtimes.
- **Build Context Cleanliness (`.dockerignore`)**:
  - Virtual environments (`.venv/`, `.ml-test-venv/`), local git history (`.git/`), and local environment files (`.env`) are excluded from build contexts.

### 4.2. Automated CVE Vulnerability Scanning (Trivy)
- Integrated into `.github/workflows/ci-staging.yml`:
  - Every container image is scanned before being pushed to Amazon ECR.
  - Pipeline exits with code `1` (blocking deployment) if any unpatched **CRITICAL** CVE is detected in OS packages or third-party Python/Node libraries.

### 4.3. Immutable ECR Image Tagging & KMS Encryption
- Container registries (`ecg-ctmt/backend`, `ecg-ctmt/frontend`) enforce AWS KMS encryption for all stored container layers.
- Image releases are tagged with the unique Git commit SHA (`${{ github.sha }}`) ensuring full provenance.

---

## 5. Secret Management & In-Memory Injection

### Zero Plaintext Secrets on Disk (Resolves GAP-02)
- Plaintext `.env` files are strictly barred from staging host disks.
- Credentials (`DATABASE_URL`, `JWT_SECRET_KEY`, `REDIS_PASSWORD`) are stored in **AWS Secrets Manager** (`ecg-ctmt/staging/credentials`).
- At container startup, AWS SSM Run Command retrieves secrets directly into host process memory and passes them as container environment variables.
- Secret entropy policy (`backend/app/core/secret_policy.py`) executes at application boot:
  - Validates `JWT_SECRET_KEY` length $\ge 32$ characters.
  - Validates `JWT_SECRET_KEY` distinct characters $\ge 10$.
  - Rejects any template placeholders (`CHANGE_ME`, `dev_password`, `minio_dev`).
  - Aborts immediately if invalid credentials or `CLINICAL_PREDICTIONS_ENABLED=true` are detected.

---

## 6. Database Immutability & Audit Trail Integrity

### DB-Level Immutability Trigger
To satisfy healthcare regulatory audit requirements (FDA 21 CFR Part 11 and HIPAA §164.312(b)), the `audit_log` table cannot be altered or purged, even by application administrators.
- Alembic migration `0002_audit_log_immutable.py` attaches the PostgreSQL trigger:
  ```sql
  CREATE OR REPLACE FUNCTION prevent_audit_log_mutation()
  RETURNS TRIGGER AS $$
  BEGIN
      RAISE EXCEPTION 'audit_log is append-only: % on audit_log is not permitted (§9.6)', TG_OP;
      RETURN NULL;
  END;
  $$ LANGUAGE plpgsql;
  ```
- Any SQL `UPDATE` or `DELETE` issued against `audit_log` causes an immediate database error.
- Verified in automated restoration drill (`scripts/verify_restore_drill.py`).

---

## 7. Security Acceptance & Audit Sign-Off Matrix

| Security Control | Implementation Mechanism | Status |
| :--- | :--- | :---: |
| **PHI Perimeter Isolation** | Synthetic PDF fixtures only; zero real patient data | Enforced by Policy |
| **Clinical Predictions Gate**| `CLINICAL_PREDICTIONS_ENABLED=false` | Verified in Code & Tests |
| **FHIR Approval Gate** | HTTP 409 Conflict on unreviewed reports | Verified in Code & Tests |
| **Network Segmentation** | Multi-AZ Private Subnets, No Public DB/Redis Ports | Verified in Terraform |
| **Host Hardening** | IMDSv2 enforced, SSH port 22 disabled, SSM Session Manager | Verified in Terraform |
| **Container Supply Chain** | Multi-stage builds, non-root user UID 10001, Trivy scanning | Verified in Dockerfiles & CI |
| **Secret Management** | In-memory injection from AWS Secrets Manager, zero disk `.env` | Verified in Terraform & CI |
| **Audit Immutability** | PostgreSQL DB Trigger `prevent_audit_log_mutation()` | Verified in Script & DB |
