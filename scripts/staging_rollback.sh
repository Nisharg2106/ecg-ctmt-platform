#!/usr/bin/env bash
# ==============================================================================
# ECG-CTMT Platform — Staging Automated Rollback Script
# Satisfies: Task 12 (Rollback Runbook)
# ==============================================================================

set -euo pipefail

TARGET_TAG="${1:-}"
COMPOSE_FILE="infra/docker-compose.staging.yml"
ROLLBACK_LOG="/var/log/ecg-ctmt-deployment.log"

if [ -z "$TARGET_TAG" ]; then
    echo "ERROR: Target rollback image tag not specified!" >&2
    echo "Usage: ./scripts/staging_rollback.sh <PREVIOUS_IMAGE_TAG>" >&2
    exit 1
fi

echo "=========================================================="
echo " INITIATING STAGING ROLLBACK TO: $TARGET_TAG"
echo " Timestamp: $(date -u)"
echo "=========================================================="

export IMAGE_TAG="$TARGET_TAG"

# 1. Pull target rollback images
echo "[1/4] Pulling previous image tag from ECR: $IMAGE_TAG..."
docker compose -f "$COMPOSE_FILE" pull backend-api celery-worker frontend

# 2. Re-deploy previous containers
echo "[2/4] Restarting containers on previous version..."
docker compose -f "$COMPOSE_FILE" up -d --remove-orphans backend-api celery-worker frontend

# 3. Verify healthcheck on rolled-back stack
echo "[3/4] Verifying health on rolled back services..."
sleep 5
MAX_ATTEMPTS=6
ATTEMPT=0
ROLLED_BACK_HEALTHY=false

while [ $ATTEMPT -lt $MAX_ATTEMPTS ]; do
    ATTEMPT=$((ATTEMPT + 1))
    if curl -fsSL -o /dev/null "http://localhost/healthz" 2>/dev/null; then
        ROLLED_BACK_HEALTHY=true
        break
    fi
    sleep 5
done

if [ "$ROLLED_BACK_HEALTHY" != "true" ]; then
    echo "CRITICAL FAILURE: Service unhealthy even after rollback!" >&2
    exit 2
fi

# 4. Record rollback state
echo "[4/4] Rollback successfully stabilized."
echo "$TARGET_TAG" > /opt/ecg-ctmt-platform/.current_tag 2>/dev/null || true
echo "$(date -u) - ROLLBACK_COMPLETED - RestoredTag: $TARGET_TAG" >> "$ROLLBACK_LOG" 2>/dev/null || true

echo "=========================================================="
echo " Rollback Complete. Active Staging Tag: $TARGET_TAG"
echo "=========================================================="
