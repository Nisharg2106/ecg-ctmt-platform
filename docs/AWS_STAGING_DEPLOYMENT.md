# AWS Staging Phase 2: Deployment & Rollback Operational Runbook

**Target**: ECG-CTMT Multimodal Cardiac Research Platform  
**Document ID**: `AWS-STAGING-DEP-002`  
**Version**: 2.0.0 (Operational Runbook)  
**Date**: October 30, 2026  
**Auditor / Author Roles**: Senior DevOps Engineer, Release Manager, Cloud Reliability Architect  
**Operational Status**: **Non-Clinical Staging Deployment Runbook**  
**Safety Invariants**: `CLINICAL_PREDICTIONS_ENABLED=false` | Automated Health Gating | Fast Automated Rollback  

---

## 1. Deployment Pipeline Architecture

Deployments to AWS Staging follow a strict, automated pipeline orchestrated by GitHub Actions, Amazon ECR, AWS Secrets Manager, and AWS Systems Manager (SSM) Run Command.

```
+---------------------------------------------------------------------------------------------------+
| AUTOMATED STAGING DEPLOYMENT FLOW                                                                 |
+---------------------------------------------------------------------------------------------------+
|  [ Developer Push to 'main' ]                                                                     |
|         |                                                                                         |
|         v                                                                                         |
|  [ GitHub Actions CI Pipeline (.github/workflows/ci-staging.yml) ]                                |
|    - 1. Static AST Security & Syntax Verification (static_check.py)                               |
|    - 2. Backend Unit & Integration Tests (163+ Pytest Suite with Coverage)                        |
|    - 3. ML Scientific Validity & Metric Tests (132+ Suite)                                        |
|    - 4. Multi-Stage Container Build & Trivy Vulnerability Scan (Zero Critical CVEs)              |
|         |                                                                                         |
|         v                                                                                         |
|  [ Publish to Amazon ECR ]                                                                        |
|    - Tags: ${GITHUB_SHA} and 'staging-latest'                                                     |
|    - Repositories: ecg-ctmt/backend, ecg-ctmt/frontend                                            |
|         |                                                                                         |
|         v                                                                                         |
|  [ MANUAL APPROVAL GATE IN GITHUB ENVIRONMENT 'staging' ]                                         |
|    - Requires explicit sign-off from designated DevOps / Security Reviewer                        |
|         |                                                                                         |
|         v                                                                                         |
|  [ AWS Systems Manager (SSM) Remote Execution on Staging EC2 Host ]                               |
|    - Retrieves runtime secrets from AWS Secrets Manager directly into RAM                         |
|    - Executes `scripts/staging_deploy.sh`                                                         |
|    - Pulls new images from ECR                                                                    |
|    - Executes `alembic upgrade head` via one-shot container                                       |
|    - Restarts services via `docker compose -f infra/docker-compose.staging.yml up -d`             |
|    - Runs health checks and negative FHIR security gates                                          |
|    - If healthy -> Deployment Promoted                                                            |
|    - If unhealthy -> Automatically triggers `scripts/staging_rollback.sh`                         |
+---------------------------------------------------------------------------------------------------+
```

---

## 2. Step-by-Step Staging Deployment Procedure

### Step 1: Pre-Deployment Validation (CI Gate)
Prior to triggering deployment, ensure that all automated quality gates passed on GitHub Actions:
- `backend-tests`: 100% pass rate.
- `ml-tests`: 100% pass rate.
- `container-security-scan`: 0 Critical CVEs reported by Trivy.

### Step 2: Secret Verification in AWS Secrets Manager
Verify that the staging secret `ecg-ctmt/staging/credentials` exists and is populated with high-entropy non-placeholder values:
```bash
aws secretsmanager get-secret-value \
    --secret-id ecg-ctmt/staging/credentials \
    --region ap-south-1 \
    --query SecretString \
    --output text | jq 'keys'
```
*Expected keys*: `["CLINICAL_PREDICTIONS_ENABLED", "CORS_ALLOWED_ORIGINS", "DATABASE_URL", "ENVIRONMENT", "JWT_SECRET_KEY", "REDIS_PASSWORD", "S3_BUCKET_UPLOADS", "S3_REGION"]`.

### Step 3: Trigger Staging Deployment via SSM Run Command
If deploying manually or inspecting an automated run:
```bash
aws ssm send-command \
    --region ap-south-1 \
    --instance-ids "$STAGING_EC2_INSTANCE_ID" \
    --document-name "AWS-RunShellScript" \
    --parameters "commands=[
        'cd /opt/ecg-ctmt-platform',
        'export ECR_REGISTRY=123456789012.dkr.ecr.ap-south-1.amazonaws.com',
        'export IMAGE_TAG=COMMIT_SHA_HERE',
        './scripts/staging_deploy.sh \$IMAGE_TAG'
    ]" \
    --timeout-seconds 600
```

---

## 3. Post-Deployment Verification & Smoke Test Protocol

Once containers are launched, the deployment script executes four mandatory verification probes:

### Probe 1: REST API Healthcheck
```bash
curl -fsSL -o /dev/null -w "%{http_code}" https://api.staging.ecg-ctmt.internal/healthz
# MUST return HTTP 200
```

### Probe 2: Celery Worker Task Ping
Verify that Celery worker processes are registered and responsive on Redis queue 1:
```bash
docker exec staging-backend-api python -c "
from app.core.celery_app import celery_app
res = celery_app.control.ping(timeout=5.0)
assert res and any('celery@' in k for k in res[0].keys()), 'Celery workers unreachable!'
print('Celery Ping Succeeded:', res)
"
```

### Probe 3: FHIR HTTP 409 Negative Security Gate
Verify that an unreviewed diagnostic report cannot be pushed to external health systems:
```bash
docker exec staging-backend-api python -c "
import requests
# Attempt to dispatch unreviewed synthetic report
resp = requests.post('http://localhost:8000/api/v1/fhir/diagnostic-reports/00000000-0000-0000-0000-000000000001/dispatch')
assert resp.status_code == 409, f'SECURITY BREACH: Expected HTTP 409, got {resp.status_code}'
print('FHIR Clinical Gate Verified: HTTP 409 Rejected as expected.')
"
```

### Probe 4: Clinical Prediction Hard Gate Verification
```bash
docker exec staging-backend-api python -c "
from app.core.config import get_settings
s = get_settings()
assert s.clinical_predictions_enabled is False, 'FATAL: Clinical predictions enabled in staging!'
print('Clinical Predictions Verified Disabled.')
"
```

---

## 4. Automated Rollback Runbook (`scripts/staging_rollback.sh`)

### Rollback Trigger Conditions
An immediate rollback is automatically triggered under any of the following conditions:
1. `alembic upgrade head` exits with a non-zero exit code.
2. The REST API healthcheck `/healthz` fails to return HTTP 200 within 60 seconds (12 attempts $\times$ 5s).
3. The FHIR HTTP 409 negative security gate fails (e.g. returns 200 without clinician approval).
4. `CLINICAL_PREDICTIONS_ENABLED` evaluates to `true`.

### Rollback Execution Flow
```bash
# Manual invocation syntax if required by on-call engineer:
./scripts/staging_rollback.sh <PREVIOUS_KNOWN_GOOD_TAG>
```
1. Reads previous image tag from `/opt/ecg-ctmt-platform/.current_tag`.
2. Pulls the previous verified container images from Amazon ECR.
3. Re-launches `backend-api`, `celery-worker`, and `frontend` using the previous image tags.
4. Validates healthcheck `/healthz` on the rolled-back containers.
5. Emits a high-severity alert to the CloudWatch alarm `ecg-ctmt-staging-deploy-rollback`.

---

## 5. Emergency Contacts & Escalation Matrix

| Role | Contact Channel | Escalation Scope |
| :--- | :--- | :--- |
| **DevOps Incident Commander** | `#alerts-staging-devops` / PagerDuty | Container crashes, CI/CD failures, SSM connectivity issues |
| **Database Administrator** | `dba-oncall@ecg-ctmt.internal` | RDS replication delay, migration lockups, restore verification |
| **Security & Data Officer** | `security@ecg-ctmt.internal` | Secret policy violations, unexpected network connections |
