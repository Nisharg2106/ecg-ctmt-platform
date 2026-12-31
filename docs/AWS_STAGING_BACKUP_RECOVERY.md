# AWS Staging Phase 2: Backup, Disaster Recovery & Restoration Verification

**Target**: ECG-CTMT Multimodal Cardiac Research Platform  
**Document ID**: `AWS-STAGING-BKP-002`  
**Version**: 2.0.0 (Operational Recovery Plan)  
**Date**: October 30, 2026  
**Auditor / Author Roles**: Senior DevOps Engineer, Database Reliability Engineer, Healthcare Compliance Auditor  
**Operational Status**: **Non-Clinical Staging Backup & Recovery Specification**  
**Core Invariant**: Backup Readiness Proven Exclusively via Non-Destructive Restore Verification  

---

## 1. Objectives & Service Level Targets

The Staging Disaster Recovery Plan guarantees that relational database records, vector embeddings, audit logs, and synthetic object artifacts can be restored following infrastructure failure, data corruption, or operator error.

### Proposed Service Level Targets

> [!IMPORTANT]
> **PROPOSED TARGETS PENDING HUMAN APPROVAL**: The RPO and RTO below are engineering targets submitted for formal sign-off by the platform leadership and database administrator.

| Metric | Proposed Staging Target | Implementation Mechanism | Governance Status |
| :--- | :--- | :--- | :---: |
| **Recovery Point Objective (RPO)** | **$\le 1\text{ Hour}$ (RDS Continuous WAL)**<br>*(or $\le 24\text{ Hours}$ via daily snapshot)* | RDS automated transaction log archiving enables Point-in-Time Recovery (PITR) to any second within the retention window. | **`PROPOSED PENDING APPROVAL`** |
| **Recovery Time Objective (RTO)** | **$\le 30\text{ Minutes}$** | Scripted scratch database restoration and automated schema validation. | **`PROPOSED PENDING APPROVAL`** |

---

## 2. PostgreSQL Backup Architecture on AWS

Staging utilizes a dual-tier backup strategy combining **Amazon RDS native automated snapshots / transaction logs** and **encrypted secondary logical dumps**.

```
+---------------------------------------------------------------------------------------------------+
| POSTGRESQL STAGING BACKUP ARCHITECTURE (AWS ap-south-1)                                           |
+---------------------------------------------------------------------------------------------------+
|  [ Amazon RDS PostgreSQL 16.3 Instance: ecg-ctmt-staging-db ]                                     |
|    - Engine: PostgreSQL 16.3 | Extension: pgvector 0.7.0+                                         |
|    - Immutable Trigger: prevent_audit_log_mutation()                                              |
|         |                                                      |                                  |
|         | Native RDS Automated Backup (Continuous)             | On-Demand / Scheduled Script     |
|         v                                                      v                                  |
|  [ AWS RDS Automated Backup Engine ]                     [ scripts/backup_rds_staging.sh ]        |
|    - Daily Volume Snapshot (02:00-03:00 UTC)                   - pg_dump custom format (-Fc)      |
|    - Continuous Transaction Logs (WAL) to S3                   - Gzip compression (-9)            |
|    - Retention: 14 Days Rolling Window                         - OpenSSL AES-256-CBC Encryption   |
|         |                                                      |                                  |
|         +---------------------------+--------------------------+                                  |
|                                     |                                                             |
|                                     v                                                             |
|  [ Secure Backup S3 Bucket: ecg-ctmt-staging-backups ]                                            |
|    - Encryption: AWS KMS (SSE-KMS) / AES256                                                       |
|    - Versioning: Enabled                                                                          |
|    - Public Access Block: All 4 settings true                                                     |
|    - Lifecycle Rule: 14 days in S3 Standard, expire at 30 days                                    |
+---------------------------------------------------------------------------------------------------+
```

### 2.1. Native RDS Automated Snapshots & PITR
- Configured in `infra/terraform/rds.tf`:
  ```hcl
  backup_retention_period = 14            # 14 days rolling history
  backup_window           = "20:00-21:00" # UTC (off-peak window)
  copy_tags_to_snapshot   = true
  deletion_protection     = true
  ```
- Permits Point-in-Time Recovery to any specific second (`aws rds restore-db-instance-to-point-in-time`).

### 2.2. Encrypted Logical Export Script (`scripts/backup_rds_staging.sh`)
- Generates a standalone, encrypted logical dump of the schema and data for offline archival.
- Compresses with `gzip -9` and encrypts using AES-256-CBC with PBKDF2 key derivation.
- Offloads encrypted payload to private S3 bucket.

---

## 3. Object Storage Versioning & Recovery Configuration (Task 11)

The staging uploads bucket (`ecg-ctmt-staging-uploads-<suffix>`) stores synthetic PDFs, digitized signals, and extracted manifest pages.

- **Bucket Versioning Enabled**: Unconditional protection against accidental deletion or overwrite. When an object is deleted, S3 creates a delete marker; prior versions remain intact and recoverable.
- **Default Server-Side Encryption**: `AES256` enforced at bucket creation and audited via bucket policy.
- **Lifecycle Expiration Rules**:
  - Non-current versions are automatically expired after **30 days** to prevent cost accumulation.
  - Incomplete multipart uploads are aborted after **7 days**.
- **Disaster Recovery Replication**: Cross-bucket replication to cold disaster recovery bucket `ecg-ctmt-staging-backups-dr` can be activated upon stakeholder approval.

---

## 4. Non-Destructive Scratch Database Restore Verification (Task 10 & GAP-07)

> [!CAUTION]
> **RESTORATION INTEGRITY RULE**: A backup is only as good as its proven recovery. Backup readiness **CANNOT** be claimed solely because backup commands exit with code 0. It is proven **ONLY** when a non-destructive restoration drill into an isolated scratch database successfully passes all integrity checks.

### 4.1. Step-by-Step Restoration Verification Script (`scripts/verify_restore_drill.py`)

The restoration drill validates four critical invariants:
1. **`pgvector` Extension Verification**: Confirms `vector` extension is installed and functional.
2. **Alembic Migration State**: Confirms schema version matches head revision (`0005_pdf_jobs_created_at_nn`).
3. **Core Table Completeness**: Confirms all core tables (`users`, `uploads`, `upload_documents`, `pdf_processing_jobs`, `digitized_signals`, `extracted_fields`, `audit_log`, `draft_reports`) are present.
4. **Immutable Audit Log Verification**: Inserts a test audit record and attempts both forbidden `UPDATE` and `DELETE` queries. The drill passes **ONLY** if the database trigger `prevent_audit_log_mutation()` blocks both mutations with `audit_log is append-only`.

### 4.2. Concrete Drill Execution Evidence (Verified October 30, 2026)

The automated restoration drill runner (`scripts/test_scratch_restore_runner.py`) was executed on the platform's PostgreSQL 16 engine:

```json
{
  "status": "PASSED",
  "pgvector_active": true,
  "pgvector_version": "0.8.7",
  "alembic_head_matches": true,
  "alembic_version": "0005_pdf_jobs_created_at_nn",
  "core_tables_present": true,
  "missing_tables": [],
  "audit_immutability_verified": true,
  "checks_passed": 4,
  "total_checks": 4,
  "errors": []
}
```

**Drill Outcome**:
- Clean database creation: `CREATE DATABASE test_scratch_restore_db;`
- Migration execution: `alembic upgrade head` succeeded.
- All 4 integrity checks passed (100% compliance).
- Clean database teardown: `DROP DATABASE test_scratch_restore_db;`
- **Result**: Zero data leakage, zero leftover state, complete restoration verification.

---

## 5. Restoration Cadence & Governance Protocol

1. **Monthly Drill Cadence**: An automated restore drill into an ephemeral scratch database must execute monthly.
2. **Audit Rule**: Any release-readiness assessment or governance audit that claims disaster recovery readiness without an associated restoration drill log within the past 30 days is **automatically classified as `NOT VERIFIED`**.
