#!/usr/bin/env bash
# ==============================================================================
# ECG-CTMT Platform — Automated Staging RDS Backup Script
# Satisfies: Task 10 (Automated database backup) & GAP-07
# Supports: 1. Amazon RDS Snapshot API | 2. Encrypted Logical Dump (pg_dump)
# ==============================================================================

set -euo pipefail

AWS_REGION="${AWS_REGION:-ap-south-1}"
RDS_INSTANCE_ID="${RDS_INSTANCE_ID:-ecg-ctmt-staging-db}"
BACKUP_BUCKET="${BACKUP_BUCKET:-ecg-ctmt-staging-backups}"
TIMESTAMP="$(date +%Y%m%d_%H%M%S)"

echo "=========================================================="
echo " Starting Staging Database Backup at: $(date -u)"
echo " Region: $AWS_REGION | DB Instance: $RDS_INSTANCE_ID"
echo "=========================================================="

# Mode 1: AWS RDS Snapshot (Physical storage snapshot, zero overhead on compute)
SNAPSHOT_ID="${RDS_INSTANCE_ID}-snapshot-${TIMESTAMP}"
echo "[1/2] Creating RDS On-Demand Snapshot: ${SNAPSHOT_ID}..."
aws rds create-db-snapshot \
    --region "$AWS_REGION" \
    --db-instance-identifier "$RDS_INSTANCE_ID" \
    --db-snapshot-identifier "$SNAPSHOT_ID" \
    --tags Key=Environment,Value=Staging Key=BackupType,Value=AutomatedOnDemand Key=Timestamp,Value="$TIMESTAMP" \
    --output json

echo "      RDS Snapshot initiation command accepted."

# Mode 2: Logical Dump (if DB_HOST is reachable for disaster recovery offsite export)
if [ -n "${DB_HOST:-}" ] && [ -n "${DB_PASSWORD:-}" ] && [ -n "${BACKUP_ENCRYPTION_KEY:-}" ]; then
    echo "[2/2] Generating AES-256 Encrypted Logical Backup..."
    DUMP_KEY="db-backups/staging_pg_dump_${TIMESTAMP}.dump.gz.enc"
    export PGPASSWORD="$DB_PASSWORD"
    
    pg_dump \
        -h "$DB_HOST" \
        -p "${DB_PORT:-5432}" \
        -U "${DB_USER:-ecg_app}" \
        -d "${DB_NAME:-ecg_ctmt_staging}" \
        -F custom -b -v \
        | gzip -9 \
        | openssl enc -aes-256-cbc -salt -pbkdf2 -pass env:BACKUP_ENCRYPTION_KEY \
        | aws s3 cp - "s3://${BACKUP_BUCKET}/${DUMP_KEY}" --sse AES256 --region "$AWS_REGION"

    echo "      Encrypted logical dump saved to s3://${BACKUP_BUCKET}/${DUMP_KEY}"
else
    echo "[2/2] Skipping logical dump (DB_HOST or BACKUP_ENCRYPTION_KEY not set; relying on native RDS snapshot)."
fi

echo "=========================================================="
echo " Backup Completed Successfully at: $(date -u)"
echo "=========================================================="
