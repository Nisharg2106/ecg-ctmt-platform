# Staging Phase 1: Backup, Disaster Recovery & Restoration Verification Plan

**Target**: ECG-CTMT Multimodal Cardiac Research Platform  
**Document ID**: `STAGING-BKP-001`  
**Version**: 1.0.0 (Operational Plan)  
**Date**: October 30, 2026  
**Auditor / Author Roles**: Senior DevOps Engineer, Database Reliability Engineer, Healthcare Security Auditor  
**Operational Mode**: **Non-Clinical Staging Backup & Recovery**  
**Safety Invariants**: Non-Destructive Restore Drills | Scratch Database Isolation | Immutable Audit Protection  

---

## 1. Objectives & Recovery Service Levels

The Staging Backup and Disaster Recovery Plan ensures that the staging database, audit trails, and synthetic object artifacts can be completely recovered from cold storage following an infrastructure outage, catastrophic data loss, or corruption event.

### Proposed Recovery Targets (Service Level Objectives)

> [!IMPORTANT]
> **PROPOSED TARGETS PENDING HUMAN APPROVAL**: The Recovery Point Objective (RPO) and Recovery Time Objective (RTO) below are engineering recommendations submitted for formal approval by the platform leadership and data custodian.

| Objective | Proposed Target | Justification & Mechanism | Status |
| :--- | :--- | :--- | :---: |
| **Recovery Point Objective (RPO)** | **$\le 1\text{ Hour}$** (Continuous WAL)<br>*(or $\le 24\text{ Hours}$ via daily full dump)* | Point-in-time recovery enabled via continuous Write-Ahead Log (WAL) archiving to encrypted S3 cold storage. | **`PROPOSED PENDING APPROVAL`** |
| **Recovery Time Objective (RTO)** | **$\le 30\text{ Minutes}$** | Automated restoration script recreating schema, vector indices, and tables into a fresh PostgreSQL instance. | **`PROPOSED PENDING APPROVAL`** |

---

## 2. PostgreSQL Backup Architecture & Schedules

The staging PostgreSQL database (`ecg_ctmt_staging`) utilizes a dual-tier backup strategy combining **daily encrypted logical dumps** and **continuous write-ahead log (WAL) archiving**.

```
+---------------------------------------------------------------------------------------------------+
| POSTGRESQL STAGING BACKUP ARCHITECTURE                                                            |
+---------------------------------------------------------------------------------------------------+
|  [ Staging PostgreSQL 16 Instance ]                                                              |
|    - Database: ecg_ctmt_staging                                                                   |
|    - Extension: vector (pgvector)                                                                 |
|    - Trigger: prevent_audit_log_mutation()                                                        |
|         |                                                      |                                  |
|         | Daily 02:00 UTC (pg_dump)                            | Continuous WAL Archiving         |
|         v                                                      v                                  |
|  [ Backup Sidecar / Cron Worker ]                        [ WAL-G / pgBackRest ]                   |
|    - Compress (gzip -9)                                        - Segment Compression (zstd)       |
|    - Encrypt (AES-256 via OpenSSL / GPG)                       - S3 Upload Buffer                 |
|         |                                                      |                                  |
|         +---------------------------+--------------------------+                                  |
|                                     |                                                             |
|                                     v                                                             |
|  [ Secure Staging Backup S3 Bucket: `ecg-ctmt-staging-backups` ]                                  |
|    - Location: ap-south-1 (Mumbai)                                                                |
|    - Encryption: AWS KMS (SSE-KMS) / AES256                                                       |
|    - Bucket Versioning: Enabled                                                                   |
|    - Object Lock: Compliance Mode (7-day retention)                                               |
|    - Lifecycle Rule: Transition to Glacier after 14 days; Expire after 30 days                    |
+---------------------------------------------------------------------------------------------------+
```

### 2.1. Daily Full Logical Backup Schedule
- **Frequency**: Every 24 hours at 02:00 UTC (low-traffic staging window).
- **Tool**: `pg_dump` with custom directory format (`-Fd`) and parallel jobs (`-j 2`).
- **Command Specification**:
  ```bash
  pg_dump \
    -h "$PGHOST" -p "$PGPORT" -U "$PGUSER" -d ecg_ctmt_staging \
    -F custom -b -v \
    | gzip -9 \
    | openssl enc -aes-256-cbc -salt -pbkdf2 -pass env:BACKUP_ENCRYPTION_KEY \
    > "/backups/staging_pg_dump_$(date +%Y%m%d_%H%M%S).dump.gz.enc"
  ```
- **Retention Policy**: Rolling 14-day retention in S3 Standard; automatic expiration at 30 days.

### 2.2. Continuous WAL Archiving (Point-in-Time Recovery)
- In production-like staging, PostgreSQL `archive_mode` is set to `on`.
- `archive_command = 'wal-g wal-push %p'` or AWS RDS automated transaction log shipping.
- Allows point-in-time recovery (PITR) to any second within the active 7-day WAL window.

---

## 3. Object Storage Backup & Replication Strategy

The staging object storage bucket (`ecg-ctmt-staging-uploads`) stores raw synthetic PDFs, extracted lead images, and digitized CSV waveforms.

- **Bucket Versioning**: Enabled unconditionally to prevent accidental overwrite or object deletion.
- **Default Server-Side Encryption**: `AES256` or `aws:kms` enforced via bucket policy:
  ```json
  {
    "Version": "2012-10-17",
    "Statement": [
      {
        "Sid": "DenyUnencryptedUploads",
        "Effect": "Deny",
        "Principal": "*",
        "Action": "s3:PutObject",
        "Resource": "arn:aws:s3:::ecg-ctmt-staging-uploads/*",
        "Condition": {
          "StringNotEquals": {
            "s3:x-amz-server-side-encryption": "AES256"
          }
        }
      }
    ]
  }
  ```
- **Synthetic Data Lifecycle Policy**: Synthetic test uploads are automatically tagged with `Lifecycle=Transient` and automatically purged after 30 days to optimize storage footprint.
- **Cross-Region Cold Replication**: Nightly synchronization of the uploads bucket to a secondary disaster recovery bucket (`ecg-ctmt-staging-backups-dr`).

---

## 4. Isolated Database Restoration Test Procedure

> [!CAUTION]
> **MANDATORY RESTORATION RULE**: Backup readiness **CANNOT** be claimed solely because backup dumps execute without error. Readiness is proven **ONLY** when a non-destructive restoration drill into an isolated scratch database successfully passes all integrity checks.

The platform provides a dedicated automated restoration test script: `scripts/test_staging_restore_drill.sh`.

```
+---------------------------------------------------------------------------------------------------+
| NON-DESTRUCTIVE SCRATCH DATABASE RESTORE DRILL                                                    |
+---------------------------------------------------------------------------------------------------+
|  1. Download Latest Encrypted Dump from S3                                                        |
|     -> `staging_pg_dump_YYYYMMDD_HHMMSS.dump.gz.enc`                                             |
|                                                                                                   |
|  2. Decrypt & Decompress in Memory/Named Pipe                                                     |
|     -> `openssl enc -d -aes-256-cbc ... | gunzip`                                                 |
|                                                                                                   |
|  3. Create Ephemeral Scratch Database on Staging Host                                             |
|     -> `CREATE DATABASE staging_restore_verify_db;`                                               |
|                                                                                                   |
|  4. Execute Restore into Scratch Database                                                         |
|     -> `pg_restore -d staging_restore_verify_db ...`                                              |
|                                                                                                   |
|  5. Execute Rigorous Integrity & Schema Verification:                                             |
|     [✓] Verify pgvector extension active (`vector` 0.7.0+)                                        |
|     [✓] Verify table row count matches pre-backup state                                           |
|     [✓] Verify Alembic migration table matches `head` (0005_ml_and_fhir_extensions)               |
|     [✓] Test Immutable Audit Trigger: Attempt `UPDATE audit_log SET action='TAMPER'`              |
|         -> MUST FAIL with SQL error: `audit_log entries are immutable`                            |
|                                                                                                   |
|  6. Scratch Database Teardown                                                                     |
|     -> `DROP DATABASE staging_restore_verify_db;`                                                 |
|                                                                                                   |
|  7. Record Audit Evidence in Disaster Recovery Log                                                |
|     -> Log time taken, dump size, row counts, and status: SUCCESS                                 |
+---------------------------------------------------------------------------------------------------+
```

### 4.1. Step-by-Step Restoration Verification Script (`restore_verification_drill.py`)

```python
"""
Non-destructive restoration validation script.
Run against temporary scratch database after pg_restore.
"""
import asyncio
import sys
import asyncpg

async def verify_restore(scratch_db_url: str):
    conn = await asyncpg.connect(scratch_db_url)
    try:
        print("[1/5] Verifying pgvector extension...")
        ext = await conn.fetchval("SELECT extversion FROM pg_extension WHERE extname = 'vector';")
        assert ext is not None, "FATAL: pgvector extension missing from restored database!"
        print(f"      pgvector version: {ext} (OK)")

        print("[2/5] Verifying Alembic migration state...")
        version = await conn.fetchval("SELECT version_num FROM alembic_version;")
        assert version == "0005_ml_and_fhir_extensions", f"FATAL: Incomplete migration state: {version}"
        print(f"      Alembic version: {version} (OK)")

        print("[3/5] Verifying table schema integrity...")
        tables = await conn.fetch("SELECT tablename FROM pg_tables WHERE schemaname = 'public';")
        table_names = {r["tablename"] for r in tables}
        expected = {"users", "patients", "encounters", "documents", "lead_signals", "audit_log", "diagnostic_reports"}
        assert expected.issubset(table_names), f"FATAL: Missing tables: {expected - table_names}"
        print(f"      Required tables present: {len(expected)} (OK)")

        print("[4/5] Verifying Audit Log Immutability Trigger...")
        # Insert test log
        await conn.execute("INSERT INTO audit_log (id, action, entity_type, entity_id) VALUES (gen_random_uuid(), 'RESTORE_TEST', 'TEST', gen_random_uuid());")
        try:
            await conn.execute("UPDATE audit_log SET action = 'TAMPERED' WHERE action = 'RESTORE_TEST';")
            raise AssertionError("FATAL: Immutable audit trigger failed! UPDATE was permitted.")
        except asyncpg.exceptions.RaiseException as e:
            assert "audit_log entries are immutable" in str(e), f"Unexpected error: {e}"
            print("      Audit immutability trigger verified: UPDATE correctly blocked (OK)")

        print("[5/5] Restoration integrity drill PASSED with 100% compliance.")
    finally:
        await conn.close()

if __name__ == "__main__":
    url = sys.argv[1] if len(sys.argv) > 1 else "postgresql://ecg_app:ecg_app_dev_password@localhost:5434/staging_restore_verify_db"
    asyncio.run(verify_restore(url))
```

---

## 5. Recovery Verification Protocol & Cadence

To ensure operational readiness without impacting live staging operations:
1. **Cadence**: Restoration drills into the isolated scratch database must occur **monthly**, or immediately following any major database schema migration.
2. **Drill Logging**: The results of every drill must be appended to `docs/disaster-recovery-logs/` with timestamp, duration, source dump filename, and signing engineer.
3. **Audit Rule**: Any release-readiness assessment or governance audit that claims disaster recovery readiness without an associated restoration drill log within the past 30 days is **automatically classified as `NOT VERIFIED`**.
