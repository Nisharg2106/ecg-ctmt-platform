# Phase 9 — AWS Deployment Readiness Audit Report
## ECG–CTMT Multimodal Platform — Phase 8

**Date:** November 24, 2026  
**Auditor:** Senior DevOps Engineer, Cloud Deployment Engineer & Application Security Auditor  
**Scope:** AWS Infrastructure as Code (`infra/terraform/`), Container Staging Configurations (`infra/docker-compose.staging.yml`), Deployment/Rollback Scripts (`scripts/`), Database Backup/Drill Tools (`scripts/`), IAM Roles, Encryption Controls, and Security Gaps Carried Over from Phase 8.  
**Mode:** Strictly Read-Only Audit (Zero Cloud Resources Provisioned or Modified)  
**Overall Readiness Verdict:** `AWS_DEPLOYMENT_READY_WITH_BLOCKERS`

---

## 1. Executive Summary & Audit Methodology

A comprehensive, non-destructive audit of the AWS cloud deployment architecture and readiness for the ECG–CTMT Multimodal Platform Phase 8 was performed. The inspection evaluated Terraform definitions (`infra/terraform/`), staging Docker Compose configurations (`infra/docker-compose.staging.yml`), deployment/rollback automation (`scripts/staging_deploy.sh`, `scripts/staging_rollback.sh`), and disaster recovery tooling (`scripts/backup_rds_staging.sh`, `scripts/verify_restore_drill.py`, `scripts/verify_rds_pgvector.py`).

The platform infrastructure exhibits strong architectural isolation:
1. **Isolated Multi-Tier VPC:** 3-tier subnet layout (Public Ingress, Private Application, Private Data) across 2 Availability Zones (`ap-south-1`).
2. **Strict Network Segmentation:** Zero direct public ingress to PostgreSQL (RDS) or Redis. All database access is restricted via Security Group references.
3. **Database Security & Vector Capabilities:** RDS PostgreSQL 16.3 configured with `rds.force_ssl = 1` and `maintenance_work_mem = 256MB` for `pgvector` HNSW indexing.
4. **Disaster Recovery Automation:** Runbooks and automated scripts for on-demand RDS snapshots, client-side encrypted logical exports (`pg_dump` + AES-256), and automated rollback with health probes.

However, several **critical and high-priority blockers** must be remediated prior to promoting this stack to a live AWS environment.

---

## 2. Unresolved Security Findings Carried Over from Phase 8

In accordance with audit directives, all unresolved security findings from `PHASE8_SECURITY_AUDIT_REPORT.md` were carried forward, re-examined against the cloud deployment files, and verified with direct technical evidence.

| Phase 8 ID | Title | Original Severity | Cloud Impact / Adjusted Severity | Status & Direct Technical Evidence |
| :--- | :--- | :--- | :--- | :--- |
| **SEC-001** | Missing Login Rate Limiting | **Medium** | **High (Cloud Blocker)** | **Unresolved.** `backend/app/api/v1/auth.py` lacks application-level rate limiting or lockout. `infra/terraform/` contains no AWS WAF WebACL or rate-limiting rules on the Application Load Balancer. |
| **SEC-002** | Unpinned Container Tags | **Medium** | **Medium (Cloud Blocker)** | **Unresolved.** `hapiproject/hapi:latest` and `ghcr.io/mlflow/mlflow:latest` in `infra/docker-compose.yml` use `:latest`. Neither image has an ECR repository provisioned in `infra/terraform/ecr.tf`. |
| **SEC-003** | Frontend Dependencies Vulnerabilities | **Low** | **Critical (Dev/CI) / Low (Prod)** | **Unresolved / Reclassified.** See deep-dive below. `tinypool <= 2.1.1` has 2 Critical RCE advisories affecting CI/CD and developer environments. |
| **SEC-004** | Container Running as Root | **Medium** | **High (Cloud Blocker)** | **Unresolved.** `frontend/Dockerfile` runs as root. `infra/docker-compose.staging.yml` targets `Dockerfile` instead of `Dockerfile.prod`. |
| **SEC-005** | Public Port Exposure in Local Stack | **Low** | **Resolved for Cloud** | **Resolved in Terraform.** `infra/terraform/security_groups.tf` strictly prevents public exposure; RDS port 5432 is accessible only from `aws_security_group.ec2_sg.id`. |
| **SEC-006** | Plaintext HTTP Ingress | **Low** | **Critical (Cloud Blocker)** | **Unresolved.** `aws_lb_listener.staging_http` in `infra/terraform/ec2.tf` listens only on HTTP Port 80. No HTTPS listener or ACM certificate exists in Terraform. |
| **SEC-007** | Obsolete Compose Version Tag | **Info** | **Informational** | **Unresolved.** `version: '3.8'` present in compose files. |

---

## 3. In-Depth Investigations of Targeted Security Controls

### 3.1 npm Audit Severity Discrepancy (2 Critical Vulnerabilities Classified under Low)
- **Direct Evidence:** Executing `npm audit --prefix frontend` reveals:
  - **12 total vulnerabilities** (9 Moderate, 1 High, 2 Critical).
  - **Critical 1:** `tinypool <= 2.1.1` — GHSA-5gmw-xhrv-c9v3 (Prototype Pollution gadget in worker options leads to Remote Code Execution).
  - **Critical 2:** `tinypool <= 2.1.1` — GHSA-85c8-ppgw-ccpr (Prototype Pollution Gadget to RCE in `run()` options).
  - **Moderate / High:** `vitest <= 4.1.10` (Path traversal GHSA-82fw-gwwq-j7x9, Code injection GHSA-qxg6-89mg-rqv8), `esbuild <= 0.24.2` (Dev server CORS/CSRF GHSA-67mh-4wv8-2f99).
- **Discrepancy Analysis:** In Phase 8, SEC-003 was classified as "Low" under the reasoning that these packages are `devDependencies` pruned during `npm run build` and absent from the final Nginx container. While mathematically true for the static client bundle in production Nginx, **classifying a CVSS 9.8 Remote Code Execution vulnerability as "Low" obscures significant pipeline risk**.
- **Impact:** In CI/CD runners (e.g. AWS CodeBuild, GitHub Actions) or developer workstations where `npm test` executes, prototype pollution could allow malicious fixtures or dependencies to compromise the build runner and steal AWS credentials or ECR tokens.
- **Remediation:** Upgrade `vitest` to `>=5.1.1` and `tinypool` to `>=2.2.0` (`npm audit fix --force`), and run CI/CD test phases in sandboxed, short-lived containers.

### 3.2 JWT Refresh-Token Rotation and Revocation
- **Direct Evidence:** In `backend/app/api/v1/auth.py`:
  ```python
  @router.post("/refresh")
  async def refresh(refresh_token: str = Body(..., embed=True)):
      payload = decode_token(refresh_token)
      if payload.token_type != "refresh":
          raise HTTPException(status_code=401, detail="Refresh token required")
      return {
          "access_token": create_token(payload.sub, payload.role, "access"),
          "token_type": "bearer",
      }
  ```
- **Vulnerabilities Identified:**
  1. **No Token Rotation:** When `/auth/refresh` is called, a new `access_token` is returned, but the existing `refresh_token` remains active and unrotated.
  2. **No Revocation / Blacklist Check:** The endpoint does not check Redis or PostgreSQL to verify whether the token was revoked, whether the user logged out, or whether the user account is active. In fact, `refresh()` does not even declare a database dependency (`db: AsyncSession`).
- **Impact (Severity: High):** If a refresh token is stolen, an attacker can continuously mint access tokens for the full 7-day expiration window (`REFRESH_TOKEN_EXPIRE_DAYS = 7`), even if an administrator deactivates the user in PostgreSQL.
- **Remediation:** Implement single-use refresh token rotation (issue a new refresh token and invalidate the old one), record active refresh token families in Redis (`REDIS_URL`), and query user `is_active` status in PostgreSQL before issuing tokens.

### 3.3 Audit-Log Protection Against Privileged Database Bypass
- **Direct Evidence:** `backend/alembic/versions/0002_audit_log_immutable.py` attaches `trg_audit_log_no_update` and `trg_audit_log_no_delete` to call `prevent_audit_log_mutation()` on `BEFORE UPDATE` and `BEFORE DELETE`.
- **Bypass Vectors Identified:**
  1. **Missing `TRUNCATE` Trigger:** There is **no `BEFORE TRUNCATE` trigger** on `audit_log`. Any user with `TRUNCATE` privileges can execute `TRUNCATE TABLE audit_log;` and wipe the audit log without triggering either `BEFORE DELETE` or `BEFORE UPDATE`!
  2. **Privileged Trigger Disablement:** In both local development and AWS staging (`infra/terraform/secrets.tf` line 32), the application connects using the database owner user (`ecg_app`). The table owner possesses permissions to run `ALTER TABLE audit_log DISABLE TRIGGER ALL;` or `DROP TABLE audit_log;`.
- **Impact (Severity: High):** The immutability guarantee is non-existent against a compromised application container possessing the database owner credentials or an insider with database access.
- **Remediation:**
  1. Add `CREATE TRIGGER trg_audit_log_no_truncate BEFORE TRUNCATE ON audit_log FOR EACH STATEMENT EXECUTE FUNCTION prevent_audit_log_mutation();`.
  2. Separate database roles: Create an unprivileged runtime user (`ecg_runtime`) granted only `INSERT, SELECT` on `audit_log` with no `ALTER`, `DROP`, or `TRUNCATE` privileges.
  3. Stream audit logs asynchronously to an external immutable destination (CloudWatch Logs with 365-day retention or an S3 Object Lock bucket with WORM retention).

### 3.4 ECS Execution-Role vs. Task-Role Permissions
- **Architecture Context:** `infra/terraform/` provisions a **single EC2 host with Docker Compose** (`aws_instance.staging_host`), rather than an AWS ECS Fargate cluster.
- **IAM Policy Analysis:**
  - `aws_iam_role.ec2_role` attaches a single instance profile (`ecg-ctmt-staging-ec2-profile`) to the EC2 host.
  - The attached policy `staging_runtime_policy` grants permissions for SSM, Secrets Manager (`secretsmanager:GetSecretValue`), S3 (`s3:PutObject`, `s3:GetObject`, `s3:DeleteObject`), ECR pull, and CloudWatch logs.
  - **Risk:** Because all containers run on this single host, any container capable of escaping the bridge network or leveraging host networking can access the EC2 instance profile credentials.
  - **Mitigation Present:** `infra/terraform/ec2.tf` sets `http_put_response_hop_limit = 1` for IMDSv2. This prevents bridge-networked Docker containers from obtaining EC2 instance metadata tokens directly.
- **ECS Production Migration Requirements:** If deploying to AWS ECS Fargate:
  - **Task Execution Role (`execution_role_arn`):** Granted `ecr:GetDownloadUrlForLayer`, `ecr:BatchGetImage`, `logs:CreateLogStream`, `logs:PutLogEvents`, and `secretsmanager:GetSecretValue`. Used strictly by the AWS ECS agent. Application containers cannot access this role.
  - **Task Role (`task_role_arn`):** Granular per-service roles:
    - `backend-api` & `celery-worker`: Granted `s3:GetObject`, `s3:PutObject` on the uploads bucket.
    - `frontend` & `reverse-proxy`: **Zero IAM permissions** (no task role attached).
- **Remediation:** Ensure that when migrating to ECS, Task Execution Roles and Task Roles are strictly segregated by service.

### 3.5 Actual Encryption Evidence
- **Direct Evidence from Terraform Inspection:**

| Component | Encryption at Rest | Encryption in Transit | Evidence & Policy Details |
| :--- | :--- | :--- | :--- |
| **Amazon RDS (PostgreSQL)** | **Configured** (`storage_encrypted = true`) | **Configured** (`rds.force_ssl = 1`) | Uses default AWS-managed KMS key (`aws/rds`). In-transit SSL strictly forced by parameter group. |
| **Amazon S3 (Uploads)** | **Configured** (`sse_algorithm = "AES256"`) | **Configured** (`aws:SecureTransport = "false"` -> Deny) | Default AES256 server-side encryption enabled. Bucket policy denies unencrypted uploads and non-TLS requests. |
| **EC2 Root EBS Volume** | **Configured** (`encrypted = true`) | N/A | gp3 root block device encryption enabled. |
| **Amazon ECR** | **Configured** (`encryption_type = "KMS"`) | **Configured** (HTTPS via AWS API) | ECR repository encryption enabled with AWS KMS. |
| **ALB Public Ingress** | N/A | **NOT CONFIGURED (BLOCKER)** | `aws_lb_listener.staging_http` listens only on port 80 HTTP. **No HTTPS listener (port 443) exists in Terraform.** |

- **Encryption Deficiencies:**
  1. **Public Ingress is Plaintext:** Traffic over the public internet to the ALB is unencrypted HTTP (`port 80`).
  2. **AWS-Managed vs. Customer-Managed KMS Keys (CMK):** RDS and S3 rely on default AWS-managed encryption keys rather than a customer-managed KMS key (`aws_kms_key`) with automated rotation and key policies.
- **Remediation:** Provision `aws_acm_certificate`, attach an HTTPS (Port 443) listener to the ALB with TLS 1.3 policy (`ELBSecurityPolicy-TLS13-1-2-2021-06`), redirect HTTP to HTTPS, and configure a dedicated KMS CMK for RDS and S3.

### 3.6 Production Container Selection
- **Direct Evidence from Codebase Inspection:**
  - `backend/Dockerfile`: Contains multi-stage targets `dev` and `production`. Target `production` uses `USER appuser` (UID 10001).
  - `backend/Dockerfile.prod`: Standalone production Dockerfile with dependency constraint enforcement (`constraints.txt`), non-root user `app` (UID 10001), and no development extras.
  - `frontend/Dockerfile`: Multi-stage build copying static assets to `nginx:1.27-alpine`. **Lacks `USER` directive in final stage**, running the Nginx master process as root on port 80.
  - `frontend/Dockerfile.prod`: Hardened build using `nginxinc/nginx-unprivileged:stable-alpine`, explicitly setting `USER 101` and binding unprivileged port 8080.
  - **The Configuration Mismatch:**
    - `infra/docker-compose.staging.yml` lines 140-144 specify:
      ```yaml
      build:
        context: ../frontend
        dockerfile: Dockerfile
        target: production
      ```
    - As a result, **staging deployments currently build the unhardened root container (`frontend/Dockerfile`)** instead of `frontend/Dockerfile.prod`!
    - Furthermore, `infra/nginx-staging.conf` sets `server frontend:80;`. Switching to `frontend/Dockerfile.prod` requires updating upstream port to `frontend:8080`.
  - **Tooling Mismatch in Disaster Recovery:**
    - `scripts/verify_restore_drill.py` line 52 contains:
      ```python
      if version == "0005_pdf_jobs_created_at_nn":
      ```
    - The actual Alembic head migration is `0007_merge_phase5_phase7b`. Running `verify_restore_drill.py` against a restored database will falsely report failure due to this hardcoded outdated string.
- **Remediation:** Update `infra/docker-compose.staging.yml` to target `Dockerfile.prod`, update `infra/nginx-staging.conf` to proxy to port 8080, and update `scripts/verify_restore_drill.py` to check for `0007_merge_phase5_phase7b`.

---

## 4. AWS Infrastructure Architecture Evaluation

### 4.1 Networking & Security Groups (`infra/terraform/vpc.tf`, `security_groups.tf`)
- **VPC CIDR:** `10.100.0.0/16` in `ap-south-1` (Mumbai).
- **Subnets:**
  - Public Ingress: `10.100.1.0/24` (1a) and `10.100.2.0/24` (1b).
  - Private Application: `10.100.10.0/24` (1a) and `10.100.11.0/24` (1b).
  - Private Data: `10.100.20.0/24` (1a) and `10.100.21.0/24` (1b).
- **Egress:** NAT Gateway in public subnet provides outbound connectivity for private subnets (ECR pull, AWS APIs, SSM) without allowing inbound connections.
- **Security Groups:**
  - `alb_sg`: Ingress 80/443 from `allowed_ingress_cidrs`. Egress port 80 to `ec2_sg`.
  - `ec2_sg`: Ingress port 80 from `alb_sg`. **Port 22 (SSH) is completely omitted.** All host management uses AWS SSM Session Manager. Egress port 5432 to `rds_sg` and 443 outbound.
  - `rds_sg`: Ingress port 5432 strictly from `ec2_sg`. Egress has zero rules.

### 4.2 Database Architecture (`infra/terraform/rds.tf`)
- **Engine:** PostgreSQL 16.3 on `db.t4g.medium` with gp3 storage (50GB allocated, autoscaling to 200GB).
- **Subnets:** `aws_db_subnet_group.rds_subnet_group` spans isolated private data subnets.
- **Public Access:** `publicly_accessible = false`.
- **High Availability:** `multi_az = false` (configured for cost savings in staging; must be set to `true` for production).
- **Backups:** Automated snapshots with 14-day retention, deletion protection enabled, copy tags to snapshot enabled.
- **Vector Tuning:** Parameter group enforces `shared_preload_libraries = pg_stat_statements`, `rds.force_ssl = 1`, and `maintenance_work_mem = 262144` (256 MB) to support fast HNSW vector index construction.

### 4.3 Secrets Management (`infra/terraform/secrets.tf`)
- **Storage:** Stored in AWS Secrets Manager (`ecg-ctmt/staging/credentials`).
- **Generation:** High-entropy random passwords for RDS (32 chars), Redis (32 chars), and JWT secret key (64 chars).
- **Policy Invariants:** Stored payload explicitly sets `CLINICAL_PREDICTIONS_ENABLED = "false"` and `ENVIRONMENT = "staging"`.

### 4.4 Monitoring & Alerting (`infra/terraform/cloudwatch.tf`)
- **Log Group:** `/ecg-ctmt/staging` with 30-day retention.
- **Metric Alarms Configured:**
  - `ec2_cpu_high`: EC2 CPU > 80% for 10 minutes.
  - `rds_storage_low`: RDS free storage < 10 GB (Critical).
  - `rds_cpu_high`: RDS CPU > 80% for 10 minutes.
  - `alb_5xx_errors`: ALB 5XX count > 10 in 5 minutes (High).

---

## 5. Deployment, Rollback & Disaster Recovery Automation

### 5.1 Deployment Pipeline (`scripts/staging_deploy.sh`)
- Automated steps:
  1. Safety gate verification: Aborts immediately if `CLINICAL_PREDICTIONS_ENABLED != "false"`.
  2. Pulls images from Amazon ECR.
  3. Executes one-shot database migration via `backend-migrate` (`alembic upgrade head`).
  4. Launches application containers with rolling restart (`docker compose up -d`).
  5. Executes 12-attempt health check against `/healthz`.
  6. Automatically invokes `scripts/staging_rollback.sh` if health probes fail.

### 5.2 Automated Rollback (`scripts/staging_rollback.sh`)
- Pulls recorded previous image tag from `/opt/ecg-ctmt-platform/.current_tag`.
- Re-launches previous container stack.
- Verifies post-rollback health across 6 probe attempts.

### 5.3 Backup & Recovery (`scripts/backup_rds_staging.sh`, `scripts/verify_restore_drill.py`)
- **Dual-mode Backup:**
  1. On-demand AWS RDS API snapshot creation.
  2. Optional client-side AES-256 encrypted `pg_dump` streamed directly to S3.
- **Restoration Verification Tool:** `verify_restore_drill.py` verifies database connection, checks `pgvector` extension version, validates Alembic head, confirms table existence, and tests immutable audit triggers.

---

## 6. Comprehensive AWS Production Blockers & Risk Inventory

| Finding ID | Component | Severity | Description | Production Blocker? | Remediation Action |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **AWS-BLK-01** | ALB Ingress | **CRITICAL** | ALB listener is HTTP port 80 only. No HTTPS (port 443) listener or ACM certificate in Terraform. | **YES** | Add ACM certificate, HTTPS listener with TLS 1.3, and HTTP-to-HTTPS redirect. |
| **AWS-BLK-02** | WAF & Rate Limiting | **HIGH** | No AWS WAF on ALB. Authentication endpoints are unprotected from credential stuffing / brute force. | **YES** | Deploy AWS WAF with rate-based rule on `/api/v1/auth/login`. |
| **AWS-BLK-03** | AuthN / JWT Lifecycle | **HIGH** | JWT refresh tokens lack rotation and revocation checks. Replay risk over 7 days. | **YES** | Implement single-use refresh token rotation and Redis blacklist / revocation tracking. |
| **AWS-BLK-04** | Audit Log Protection | **HIGH** | `audit_log` table lacks `TRUNCATE` trigger. Application connects as table owner with drop/alter permissions. | **YES** | Add `BEFORE TRUNCATE` trigger, create restricted DB runtime role, stream logs to CloudWatch/WORM. |
| **AWS-BLK-05** | Container Hardening | **MEDIUM** | Staging compose references `frontend/Dockerfile` (runs as root) rather than `frontend/Dockerfile.prod` (runs as UID 101). | **YES** | Update `infra/docker-compose.staging.yml` to target `Dockerfile.prod` and set upstream port 8080. |
| **AWS-BLK-06** | Third-Party Image Pinning | **MEDIUM** | Auxiliary images (`hapi-fhir`, `mlflow`) use mutable `:latest` tags and lack ECR mirror repositories. | **YES** | Mirror images to private ECR repositories and pin immutable SHA256 digests. |
| **AWS-BLK-07** | KMS Key Management | **MEDIUM** | RDS and S3 use default AWS-managed keys rather than Customer-Managed KMS Keys (CMK). | **NO (Staging) / YES (Prod)** | Create `aws_kms_key` with automatic annual rotation and assign to RDS and S3. |
| **AWS-BLK-08** | Restore Drill Script Bug | **LOW** | `scripts/verify_restore_drill.py` hardcodes outdated Alembic head `0005_...` instead of `0007_merge_phase5_phase7b`. | **NO** | Update expected version string in `scripts/verify_restore_drill.py`. |
| **AWS-BLK-09** | CI/CD Dev Dependencies | **CRITICAL (CI)** | `tinypool <= 2.1.1` in `frontend` has 2 Critical RCE vulnerabilities (GHSA-5gmw-xhrv-c9v3, GHSA-85c8-ppgw-ccpr). | **NO (Static Bundle) / YES (CI/CD)** | Run `npm audit fix --force` to upgrade `vitest` and `tinypool`; isolate test runners. |

---

## 7. AWS Deployment Roadmap (Pre-Launch & Launch Phases)

```mermaid
flowchart TD
    subgraph Phase 1: Security & Container Remediation
        A1["Fix frontend Dockerfile.prod reference"] --> A2["Add TRUNCATE trigger & unprivileged DB role"]
        A2 --> A3["Implement JWT refresh token rotation"]
        A3 --> A4["Update verify_restore_drill.py Alembic head"]
    end

    subgraph Phase 2: Terraform Infrastructure Hardening
        B1["Add ACM Certificate & Route 53 validation"] --> B2["Configure ALB HTTPS Listener (Port 443, TLS 1.3)"]
        B2 --> B3["Deploy AWS WAF with rate-based rules"]
        B3 --> B4["Provision Customer-Managed KMS Key (CMK)"]
        B4 --> B5["Enable Multi-AZ for RDS (Production)"]
    end

    subgraph Phase 3: Staging Deployment Execution
        C1["Run Terraform Apply (VPC, RDS, S3, ALB, EC2)"] --> C2["Run scripts/verify_rds_pgvector.py"]
        C2 --> C3["Push pinned Docker images to Amazon ECR"]
        C3 --> C4["Execute scripts/staging_deploy.sh"]
        C4 --> C5["Execute backup drill & verify_restore_drill.py"]
    end

    Phase 1 --> Phase 2
    Phase 2 --> Phase 3
```

---

## 8. Final Phase 9 Verdict & Sign-Off

```
================================================================================
FINAL PHASE 9 VERDICT: AWS_DEPLOYMENT_READY_WITH_BLOCKERS
================================================================================
```

**Justification:**  
The underlying cloud architecture in Terraform is well-structured, follows modern VPC multi-tier isolation practices, enforces database SSL, isolates Redis, disables SSH in favor of AWS Systems Manager, and provides automated deployment/rollback automation. However, **AWS production deployment cannot proceed until the critical and high-priority blockers are resolved** — specifically the implementation of ALB HTTPS/TLS termination, AWS WAF rate limiting, JWT refresh token rotation/revocation, audit log TRUNCATE/least-privilege hardening, and switching the frontend container to `Dockerfile.prod`.
