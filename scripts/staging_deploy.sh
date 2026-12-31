#!/usr/bin/env bash
# ==============================================================================
# ECG-CTMT Platform — Staging Deployment Execution Script
# Satisfies: Task 12 (Deployment Runbook)
# Invariants: CLINICAL_PREDICTIONS_ENABLED=false | Automated Health Gating & Rollback
# ==============================================================================

set -euo pipefail

IMAGE_TAG="${1:-${IMAGE_TAG:-staging-latest}}"
COMPOSE_FILE="infra/docker-compose.staging.yml"
DEPLOY_LOG="/var/log/ecg-ctmt-deployment.log"
mkdir -p "$(dirname "$DEPLOY_LOG")" 2>/dev/null || true

echo "=========================================================="
echo " Starting Staging Deployment for Image Tag: $IMAGE_TAG"
echo " Timestamp: $(date -u)"
echo "=========================================================="

# 1. Safety Gate Check: Ensure clinical predictions cannot be enabled
if [ "${CLINICAL_PREDICTIONS_ENABLED:-false}" != "false" ]; then
    echo "FATAL SECURITY ERROR: CLINICAL_PREDICTIONS_ENABLED is not 'false'!" >&2
    exit 1
fi

# 2. Record current deployed tag for automated rollback target
PREVIOUS_TAG="$(cat /opt/ecg-ctmt-platform/.current_tag 2>/dev/null || echo "")"
export PREVIOUS_TAG

# 3. Pull latest container images
echo "[1/5] Pulling container images from ECR..."
export IMAGE_TAG
docker compose -f "$COMPOSE_FILE" pull

# 4. Execute database schema migration
echo "[2/5] Running database migrations (alembic upgrade head)..."
if ! docker compose -f "$COMPOSE_FILE" run --rm backend-migrate; then
    echo "ERROR: Database migration failed! Aborting deployment." >&2
    exit 1
fi

# 5. Launch / rolling restart of services
echo "[3/5] Starting application services..."
docker compose -f "$COMPOSE_FILE" up -d --remove-orphans

# 6. Post-deployment smoke & health validation
echo "[4/5] Running post-deployment health checks..."
MAX_ATTEMPTS=12
ATTEMPT=0
HEALTHY=false

while [ $ATTEMPT -lt $MAX_ATTEMPTS ]; do
    ATTEMPT=$((ATTEMPT + 1))
    echo "      Health probe attempt $ATTEMPT/$MAX_ATTEMPTS..."
    if curl -fsSL -o /dev/null "http://localhost/healthz" 2>/dev/null; then
        HEALTHY=true
        break
    fi
    sleep 5
done

if [ "$HEALTHY" != "true" ]; then
    echo "CRITICAL: Healthcheck failed after $MAX_ATTEMPTS attempts!" >&2
    echo "Initiating automated rollback to previous tag: $PREVIOUS_TAG..."
    ./scripts/staging_rollback.sh "$PREVIOUS_TAG"
    exit 1
fi

# 7. Record successful deployment state
echo "[5/5] Deployment passed all health gates."
echo "$IMAGE_TAG" > /opt/ecg-ctmt-platform/.current_tag 2>/dev/null || true
echo "$(date -u) - DEPLOY_SUCCESS - Tag: $IMAGE_TAG" >> "$DEPLOY_LOG" 2>/dev/null || true

echo "=========================================================="
echo " Staging Deployment Promoted Successfully!"
echo "=========================================================="
