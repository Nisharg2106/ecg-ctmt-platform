> **Phase 8 update.** The 'not run here' statements below describe the Phase 7B authoring sandbox. In the Phase 8 integration most of them were executed (PostgreSQL migrations and DB-backed tests, production-equivalent runtime, smoke, browser E2E, pip-audit/npm-audit/bandit); Docker image builds and Trivy were still not run. Authoritative results: `docs/PHASE8_INTEGRATION_REPORT.md`.

# Phase 7: verification and deployment readiness

## Verdict
**Not verified as deployable, and not verified as AWS-ready.** No image has been built, no container has been started, no migration has run
against PostgreSQL, and no dependency/container vulnerability scan has run: the authoring sandbox has no Docker, PostgreSQL, Redis, network, or audit
tools. What this phase delivered is (a) fixes for deployment defects that are visible in the files, (b) executable checks that keep them fixed, and
(c) the CI pipeline that will produce the missing evidence. Clinical predictions remain disabled and nothing here validates clinical performance.

## Evidence: ran vs not ran
| Check | Status |
|---|---|
| Deployment-readiness rules (`backend/scripts/deploy_readiness_check.py`) on the real repo | **Ran: 0 fail, 18 warn, 13 info** |
| Tooling tests (24: checker rules, stub-API tests of the smoke script, exit-code logic) | **Ran, pass**; 7 deliberate breakages of the tooling were each caught (one required an added test: a run with a missing step must never pass) |
| HTTP hardening tests (20: CORS policy, security headers, readiness verdict, no leakage of error text) | **Ran, pass**; 6 mutations caught |
| Earlier suites (ML/dataset/training 106, orchestration 22, secret policy 14, contracts 33, PDF pipeline 25), static import checker, compileall, `tsc --strict` vs stubs | **Ran, pass** (see README for commands) |
| `tests/test_phase6_workflow.py`, `tests/test_pdf_manifest_api.py`, RBAC/hard-gate DB tests, migrations 0001-0006 on PostgreSQL | **Not run here** (no PostgreSQL). CI job `backend` runs them |
| `npm ci && npm run build` | **Not run here**. CI job `frontend` |
| `docker compose config`, image builds, container start, `/readyz` against real services, smoke test (`scripts/smoke_test.py`) | **Not run here**. CI job `images-and-smoke` |
| Dependency audit (`pip-audit`, `npm audit`), image scan, SAST (`bandit`), lint (`ruff`) | **Not run here** (no network/tools). CI runs `bandit`, `ruff`, `npm audit` as **report-only**; pip-audit and an image scanner are **not yet in CI** |
| Penetration test, DAST, load/soak test, backup/restore drill | **Not done** |

## Defects found in the deployment artefacts and fixed (all verified by reading the files)
1. No `.dockerignore` anywhere: `COPY . .` could bake `.env` files, data, or PDFs into image layers. Added for backend, frontend and the prod build.
2. Backend image ran as root, installed dev extras and compilers in the runtime stage, and had no health check. New `Dockerfile.prod`: multi-stage, non-editable runtime-only install, non-root uid 10001, `HEALTHCHECK`. (Dev `Dockerfile` is now labelled dev-only.)
3. The "frontend image" was the Vite dev server. New `Dockerfile.prod` (static build, unprivileged nginx, explicit `USER 101`, CSP and security headers, SPA routing).
4. `/healthz` was liveness only. Added `/readyz` (database required; Redis and object storage optional, reporting `degraded`); responses carry codes only, never connection details.
5. Interactive API docs were exposed in every environment; now dev-only unless `ENABLE_API_DOCS=true`.
6. CORS could not be configured outside dev and allowed all methods/headers. Now `CORS_ALLOWED_ORIGINS` (explicit https origins, wildcards rejected, https required outside dev); methods limited to GET/POST/OPTIONS.
7. No security headers; authenticated JSON was cacheable. Added middleware (`nosniff`, `X-Frame-Options`, `Referrer-Policy`, `Cache-Control: no-store` on API responses, HSTS outside dev).
8. README claimed a CI file that did not exist. Added `.github/workflows/ci.yml`; `infra/README.md` corrected.
9. Dev compose: datastores (including Redis without auth) were published on all interfaces, the API had no health check, the worker did not wait for it. Ports now bind to `127.0.0.1`; API and worker health checks added; obsolete `version` removed.
10. Two bugs in my own new tooling were found by testing it (case-sensitive header lookup in the smoke test; exec-form `CMD` not detected by the checker); one miscount (12 smoke steps, not 11).

## Open items that block a deployability claim
**Environment (need real infrastructure):** run the CI pipeline; confirm the three unverified assumptions below.
**Unverified assumptions in the artefacts (the first CI run will confirm or refute them):**
- the `minio` health check uses `curl`; I believe recent MinIO images do not ship `curl`, which would keep `backend-api` from ever starting. Not changed because the correct replacement depends on the image version and no tag is pinned;
- `nginxinc/nginx-unprivileged:stable-alpine` honours `/etc/nginx/templates` and uid 101 as documented;
- the strict CSP (`script-src 'self'; style-src 'self'`) does not break the built UI (no inline scripts/styles were found, but it was never rendered in a browser).
**Project-level (not environment):**
- **No login rate limiting or lockout** (checker keeps reporting it). Needs WAF/ALB rules or a shared (Redis) limiter.
- Python dependencies are unpinned ranges with no lockfile; base images are tag- not digest-pinned; GitHub Actions are tag- not SHA-pinned; `:latest` images remain in the dev compose (minio, hapi-fhir, mlflow).
- **Resource limits and autoscaling targets are unmeasured.** The only measured figure is page analysis speed on one CPU (about 4-6 s per scanned page, Phase 2); memory per task and worker concurrency are unknown. Do not size from this document.
- No retention/deletion policy for stored page images; no backup/restore or disaster-recovery procedure; no monitoring/alerting or log-PHI review; no uploads-per-user ownership model.
- Secrets management (Secrets Manager/SSM), KMS keys, bucket policies and IAM least-privilege are not defined. The app can request server-side encryption (`S3_SERVER_SIDE_ENCRYPTION`) but bucket-level encryption and deny policies are unverified.
- The FHIR/EMR push, LLM-generated reports and Kubernetes charts (original "Final Phase") are not started; HAPI FHIR in compose is an unconfigured in-memory dev server.
- Regulatory/clinical safety work (intended use, risk management, clinical validation, privacy/compliance review) is outside this repository's evidence and is **not claimed**.

## AWS options (assessment only; nothing below was deployed or priced)
| Concern | Candidate | Notes / what must be verified |
|---|---|---|
| Compute (API, worker, frontend) | **ECS on Fargate** (simplest fit for 3 stateless containers) or EKS (only if Kubernetes is a requirement) | Worker image reuses the API image: disable the HTTP health check there. Task sizes unmeasured. EC2 is cheaper at steady load but adds patching |
| Database | RDS PostgreSQL with the `vector` extension | Confirm pgvector availability for the chosen engine version; Multi-AZ, automated backups, encryption at rest, private subnets |
| Queue/cache | ElastiCache Redis (current Celery broker) | Redis AUTH/TLS must be configured in the connection URL; consider SQS only after checking Celery feature fit |
| Object storage | S3 | Block Public Access, SSE-KMS, deny non-TLS and unencrypted puts, lifecycle rules for retention, access logging. PHI images/previews live here |
| Ingress | ALB + ACM certificate | Target health should use `/readyz`; container health `/healthz`; WAF rate rules cover the missing login limiter |
| Secrets/config | Secrets Manager or SSM Parameter Store | App already refuses default/placeholder secrets outside dev |
| Images | ECR with scan-on-push | Build `Dockerfile.prod`; adopt a lockfile first for reproducible builds |
| Observability | CloudWatch Logs/metrics; queue-depth based worker scaling | Logs must be reviewed for PHI before enabling retention |
Cost drivers (not estimated): RDS instance class and storage, always-on Fargate tasks, NAT gateway egress, S3 storage of page images, ALB hours.

## Reproduce (PowerShell, needs Docker Desktop)
```powershell
cd backend
python scripts\deploy_readiness_check.py              # static rules; exit 1 on any 'fail'
python -m unittest tests.test_deploy_tooling tests.test_http_hardening -v
cd ..\infra; Copy-Item backend.env.example backend.env   # then edit; dev compose needs dev S3 keys matching compose
docker compose config -q
docker compose up -d --build
docker compose exec backend-api python scripts/create_user.py --username clin@example.org --role clinician
docker compose exec backend-api python scripts/create_user.py --username admin@example.org --role admin
$env:SMOKE_CLINICIAN_PASSWORD = "<clinician password>"; $env:SMOKE_ADMIN_PASSWORD = "<admin password>"
python ..\backend\scripts\smoke_test.py --clinician-user clin@example.org --admin-user admin@example.org
docker build -f ..\backend\Dockerfile.prod -t ecg-backend ..\backend
docker build -f ..\frontend\Dockerfile.prod -t ecg-frontend --build-arg VITE_API_BASE_URL=http://localhost:8000/api/v1 ..\frontend
```
