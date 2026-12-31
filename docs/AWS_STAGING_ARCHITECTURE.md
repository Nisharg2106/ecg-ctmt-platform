# AWS Staging Phase 2: Staging Target Architecture Specification

**Target**: ECG-CTMT Multimodal Cardiac Research Platform  
**Document ID**: `AWS-STAGING-ARCH-002`  
**Version**: 2.0.0 (Implementation Specification)  
**Date**: October 30, 2026  
**Auditor / Author Roles**: Senior DevOps Engineer, Cloud Architect, Security Engineer  
**Operational Status**: **Non-Clinical Staging Implementation Specification**  
**Confirmed Decisions**:
- **AWS Region**: `ap-south-1` (Mumbai, India)
- **Compute Orchestration**: Single Hardened EC2 Host (`t4g.xlarge` Graviton2) with Docker Compose
- **Relational Database**: Amazon RDS PostgreSQL 16.3 with `pgvector` (0.7.0+)
- **Object Storage**: Amazon S3 (Encrypted, Versioned, Private)
- **Container Registry**: Amazon ECR (`IMMUTABLE` image tags, KMS encrypted)
- **Secret Management**: AWS Secrets Manager (`ecg-ctmt/staging/credentials`)
- **Remote Host Access**: AWS Systems Manager (SSM) Session Manager (Zero open SSH port 22)
- **Monitoring & Telemetry**: Amazon CloudWatch Logs & Metrics
- **Clinical Safety Hard Gate**: `CLINICAL_PREDICTIONS_ENABLED=false` (Mandatory Invariant)

---

## 1. Architectural Mission & Strict Non-Clinical Scope

The AWS Staging Environment is designed to mirror production networking, storage durability, secret injection, and container supply chains, while strictly isolating experimental machine learning models and synthetic research pipelines from live clinical health networks.

### Non-Clinical Safety Invariants
1. **Zero Real Patient Data (PHI/PII)**: Real patient records, institutional DICOM series, and clinical hospital encounters are **strictly prohibited**. Staging consumes only synthetic PDF fixtures and mathematically generated waveforms.
2. **Clinical Prediction Disablement**: `CLINICAL_PREDICTIONS_ENABLED=false` is enforced at application startup in `backend/app/core/config.py` and validated by `backend/app/core/secret_policy.py`.
3. **FHIR Clinical Gate**: Unreviewed diagnostic reports cannot be pushed to external EHRs (HTTP 409 rejection enforced in `backend/app/api/v1/fhir.py`).
4. **Data Sovereignty**: All data and compute are pinned exclusively to AWS Mumbai (`ap-south-1`) in compliance with the Indian Digital Personal Data Protection (DPDP) Act.

---

## 2. Cloud Network Topology & Security Boundaries

The architecture operates inside an isolated Virtual Private Cloud (VPC) with a dedicated CIDR block (`10.100.0.0/16`) spanning two Availability Zones (`ap-south-1a`, `ap-south-1b`).

```
+-------------------------------------------------------------------------------------------------------------------+
| ISOLATED AWS STAGING VPC: 10.100.0.0/16 (ap-south-1 Mumbai)                                                      |
|                                                                                                                   |
|  +-------------------------------------------------------------------------------------------------------------+  |
|  | PUBLIC INGRESS SUBNETS (ALB & NAT GATEWAY TIER)                                                              |  |
|  |   - Subnet Public 1a: 10.100.1.0/24  |  Subnet Public 1b: 10.100.2.0/24                                     |  |
|  |                                                                                                             |  |
|  |   Internet Inbound (Port 443 / 80)                                                                          |  |
|  |         |                                                                                                   |  |
|  |         v                                                                                                   |  |
|  |   [ Application Load Balancer (ALB) ]                                    [ NAT Gateway (Elastic IP) ]       |  |
|  |     - Drop invalid header fields: true                                     - Outbound internet for EC2      |  |
|  |     - Security Group: sg-staging-alb (Ingress: 443/80 from approved IPs)   - Private subnet egress routing  |  |
|  +------------------------------------+---------------------------------------------------+--------------------+  |
|                                       | Proxy Pass Port 80                                | Secure HTTPS Egress   |
|  +------------------------------------v---------------------------------------------------v--------------------+  |
|  | PRIVATE APPLICATION SUBNETS (EC2 COMPUTE TIER — ZERO PUBLIC IP)                                             |  |
|  |   - Subnet Private App 1a: 10.100.11.0/24  |  Subnet Private App 1b: 10.100.12.0/24                             |  |
|  |                                                                                                             |  |
|  |   [ Hardened EC2 Host: t4g.xlarge (4 vCPU Graviton2, 16 GB RAM, 100 GB Encrypted gp3 Root EBS) ]             |  |
|  |     - IMDSv2 Required (SSRF Protection) | IAM Instance Profile: SSM, S3, SecretsManager, ECR                 |  |
|  |     - Security Group: sg-staging-ec2 (Inbound: Port 80 from ALB only; Port 22 SSH DISABLED)                  |  |
|  |                                                                                                             |  |
|  |     +-------------------------------------------------------------------------------------------------+     |  |
|  |     | Docker Compose Staging Runtime (infra/docker-compose.staging.yml)                               |     |  |
|  |     |                                                                                                 |     |  |
|  |     |   [ reverse-proxy (Nginx:1.27) ] ---> [ frontend (Nginx SPA, port 80) ]                         |     |  |
|  |     |                                 |                                                               |     |  |
|  |     |                                 +-> [ backend-api (FastAPI, 2 workers, port 8000) ]             |     |  |
|  |     |                                       |                                                         |     |  |
|  |     |                                       +-> [ redis:7-alpine ] <--- [ celery-worker (4 workers) ] |     |  |
|  |     |                                             (Task Broker & Cache)   (OCR & Waveform Pipeline)   |     |  |
|  |     |                                             (NO HOST PORTS)                                     |     |  |
|  |     +---------------------------------------------------+---------------------------------------------+     |  |
|  +---------------------------------------------------------|---------------------------------------------------+  |
|                                                            | Private Database Connection (Port 5432)              |
|  +---------------------------------------------------------v---------------------------------------------------+  |
|  | PRIVATE DATA SUBNETS (ISOLATED DATABASE TIER — ZERO INTERNET ACCESS)                                         |  |
|  |   - Subnet Private Data 1a: 10.100.21.0/24  |  Subnet Private Data 1b: 10.100.22.0/24                          |  |
|  |                                                                                                             |  |
|  |   [ Amazon RDS PostgreSQL 16.3 with pgvector ]                                                              |  |
|  |     - Instance: db.t4g.medium (2 vCPU, 4 GB RAM, 50 GB gp3 auto-expanding to 200 GB)                        |  |
|  |     - Security Group: sg-staging-rds (Inbound: Port 5432 strictly from sg-staging-ec2; Zero Egress)           |  |
|  |     - SSL Enforced (rds.force_ssl=1) | Immutable Audit Trigger | Automated Backups (14-day retention)        |  |
|  +-------------------------------------------------------------------------------------------------------------+  |
+-------------------------------------------------------------------------------------------------------------------+
```

---

## 3. Component & Service Specifications

### 3.1. Compute Host & Container Resource Allocation

| Container Service | Base Image | CPU Limit / Reservation | Memory Limit / Reservation | Restart Policy | Host Port Exposure |
| :--- | :--- | :--- | :--- | :---: | :---: |
| **`reverse-proxy`** | `nginx:1.27-alpine` | `0.50` / `0.25` CPU | `512 MB` / `256 MB` | `unless-stopped` | `80:80`, `443:443` |
| **`frontend`** | `nginx:1.27-alpine` | `0.50` / `0.25` CPU | `512 MB` / `256 MB` | `unless-stopped` | None (Internal only) |
| **`backend-api`** | `python:3.11-slim` | `1.00` / `0.50` CPU | `2048 MB` / `1024 MB` | `unless-stopped` | None (Internal only) |
| **`celery-worker`** | `python:3.11-slim` | `2.00` / `1.00` CPU | `4096 MB` / `2048 MB` | `unless-stopped` | None (Worker only) |
| **`redis`** | `redis:7-alpine` | `0.50` / `0.25` CPU | `1024 MB` / `512 MB` | `unless-stopped` | None (Internal only) |
| **`backend-migrate`**| `python:3.11-slim` | Unbounded (One-shot)| Unbounded (One-shot) | `no` | None |

### 3.2. Database & Vector Storage
- **Engine**: Amazon RDS PostgreSQL 16.3.
- **Extensions**: `vector` (pgvector 0.7.0+), `pgcrypto`, `pg_stat_statements`.
- **Optimization**: `maintenance_work_mem = 256MB` for fast HNSW index builds on embeddings.
- **Immutability Enforcement**: Database-level function `prevent_audit_log_mutation()` blocks all `UPDATE` and `DELETE` queries on `audit_log`.

### 3.3. Object Storage
- **Bucket**: `ecg-ctmt-staging-uploads-<suffix>` in `ap-south-1`.
- **Encryption**: Default `AES256` encryption; bucket policy denies non-SSL and unencrypted `s3:PutObject`.
- **Lifecycle**: Expire noncurrent versions after 30 days; abort failed multipart uploads after 7 days.

---

## 4. Secret Management & In-Memory Runtime Injection

Zero credentials are stored in git repositories or plain text files on disk:
1. Terraform provisions AWS Secrets Manager secret `ecg-ctmt/staging/credentials`.
2. At deployment, AWS Systems Manager (SSM) retrieves the secret into process memory.
3. Values are passed directly as environment variables into `docker compose up`.
4. Application validates secret entropy and placeholder substrings at startup via `backend/app/core/secret_policy.py`.

---

## 5. Security & Isolation Matrix

| Layer | Implementation Standard | Status |
| :--- | :--- | :---: |
| **Network Perimeter** | Private subnets, NAT Gateway, ALB, zero public database ports | Verified in Terraform |
| **Host Hardening** | IMDSv2 required, SSH port 22 disabled, SSM Session Manager only | Verified in Terraform |
| **Container Hardening**| Multi-stage builds, non-root `appuser` (UID 10001), lean runtime images | Verified in Dockerfiles |
| **CORS Policy** | Parameterized `CORS_ALLOWED_ORIGINS`, whitelisting staging domains | Verified in Code & Tests |
| **Clinical Safety Gate**| Hard-coded `CLINICAL_PREDICTIONS_ENABLED=false` | Verified in Code & Tests |
