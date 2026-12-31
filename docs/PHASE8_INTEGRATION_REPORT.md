# Phase 8 integration report — ECG–CTMT master project

**Scope.** One coherent project built from Phase 5 (application foundation) and Phase 7B (deployment hardening and upload-finalization
workflow). Phase 7 was inspected and is identical to 7B except for packaging (`pyproject.toml`); 7B is the source for everything below.

**Verdict: NOT READY for production or AWS.** The merged application, migrations, packaging, runtime behaviour and browser behaviour were
verified with real PostgreSQL, Redis, S3 API, Celery and Chromium. The Docker images were never built, nothing was container-scanned, the
new CI workflow has not run on GitHub Actions, there are no model weights, and the clinical-governance blockers are open. Details in §10–11.

Evidence files (raw outputs, scripts, JSON) are in [`docs/phase8_evidence/`](phase8_evidence/).

---

## 1. What the three archives actually were

| Archive | Finding |
|---|---|
| Phase 5 (273 files) | Complete application. Dashboard, ReviewQueue, ReportReview, Admin and AuditLog pages were **10-line placeholders**. Contained the multimodal cards, findings, demo endpoint, ECG viewer, staging workflow. No pretrained weights anywhere. |
| Phase 7 | Identical to 7B except `pyproject.toml` (old `packages=["app"]`, which ships only two files). |
| Phase 7B | **Branched from an older baseline, not from Phase 5.** It lacks the Phase 5 CORS list parsing, the bcrypt/passlib compatibility patch, the pdfpipeline recovery-ordering fix, the `ml_contracts` fusion heads, the dataset font fallbacks and the pinned MinIO image, and its own test fixtures differ. A directory copy would have regressed all of these. |

Method: Phase 5 is the base. 7B files were copied only where they are new, or where the diff showed 7B's change was purely additive. Every shared file
that differed was read and merged by hand. Result: **0 files deleted, 239 Phase 5 files byte-identical, 34 modified, 54 added** (git diff against the
Phase 5 baseline commit).

## 2. Source of every integrated feature

| Feature | Source | Notes |
|---|---|---|
| ECG / CTMT / Combined result cards, `MultimodalFinding`, `EcgFinding`, `CtmtFinding`, multimodal inference service, synthetic demo endpoint, seven-state prediction lifecycle, PDF processing and page analysis, ECG Viewer, auth/RBAC/audit, model + research code, AWS staging workflow | **Phase 5** (preserved) | Only edits: `multimodal_inference_service.py` (`ML_ROOT`), `security.py` (JWT library), see §6. |
| Real Dashboard / ReviewQueue / ReportReview / AuditLog / Admin pages | **7B** | Replaced Phase 5 placeholders. The placeholder test was rewritten (7 real tests). |
| `/readyz` (DB required; Redis/storage → degraded), CORS policy, security headers, docs gating | **7B** | CORS setting type stays Phase 5's `list[str]`. |
| Upload finalization, orchestration state, `draft_report_contexts`, `/workflow` API, one draft per upload, processing-status panel, `RoleGate` | **7B** | Workers taken from 7B (diff was additive); Phase 5 `health_worker` kept. |
| Production backend + frontend Dockerfiles, nginx template/CSP, `.dockerignore`, packaging tests, readiness checker, smoke test | **7B** | Fixed and extended (§6). |
| Setuptools package discovery | **7B** | Verified: 101 modules in the wheel. |
| Merge migration `0007`, migration tests, `ML_ROOT`, `constraints.txt`, PyJWT, worker event-loop fix, bucket `LocationConstraint`, card polling, browser E2E, prod-image compose, unified `ci.yml` | **Phase 8** (new) | §3–§9. |

Deliberately **not** taken from 7B: its dev compose (regressed MinIO to `:latest`, dropped Phase 5 ports), `static_check.py` (over-permissive AST walk),
`conftest.py`/`test_phase3_security.py` (older fixtures), all `ml/` and `pdfpipeline/rules.py` differences (Phase 5 newer).

## 3. Migration graph and compatibility

```
0001 → 0002 → 0003 → 0004 → 0005_pdf_jobs_created_at_nn ─┬─ 0006_multimodal_findings   (Phase 5, byte-identical)  ─┐
                                                          └─ 0006_draft_report_context   (Phase 7B, byte-identical) ─┴─ 0007_merge_phase5_phase7b  (head)
```

Neither 0006 file was modified. `0007` has both as parents. It is **not** empty: running the real Phase 5 and 7B trees showed the 0006 migrations leave
drift from the ORM (`draft_report_contexts.created_at` nullable vs NOT NULL; stray server defaults on `review_reasons`, `summary`,
`is_primary_flag`). `0007` idempotently reconciles these (backfill + `SET NOT NULL`, `DROP DEFAULT`); no data is lost.
(`0001_initial` builds the schema from the *current* models, which is why every migration here is guarded and idempotent.)

**Tested on throwaway PostgreSQL 16 databases, using databases created by the real Phase 5 and 7B trees** — 21/21 scenarios
(`phase8_evidence/migration_matrix.py`, results JSON alongside):

| # | Scenario | Result |
|---|---|---|
| S1 | Fresh DB → head; no ORM drift | pass |
| S2 | DB created by Phase 5 tree → head; `draft_report_contexts` added, findings kept, seeded row preserved | pass |
| S3 | DB created by 7B tree → head; `multimodal_findings` + finding `created_at` added, row preserved | pass |
| S4 | DB at 0005 → head (both branches run) | pass |
| S5 | DB at each 0006 → head | pass |
| S6 | Re-running `upgrade head` | no-op, pass |
| S7 | `downgrade 0006_multimodal_findings` un-merges (both 0006 heads); `downgrade -1` from the merge point **fails** ("Ambiguous walk"); downgrade to 0005 removes both objects; re-upgrade; downgrade to base leaves no tables | pass |
| S8 | Schema of S2/S3/S4 end states identical to fresh upgrade (columns, types, nullability, defaults, indexes, constraints, triggers) | pass |

In-repo equivalents run in CI without the old trees (`tests/test_migration_merge.py`, 10 tests): historical schemas are emulated, and I verified the
emulated Phase 5 and 7B schemas are identical to those built by the real trees.

**Operational rules.** (1) Downgrades need explicit targets. (2) Downgrading `0006_multimodal_findings` **drops `multimodal_findings` (persisted findings)** —
never on a database that holds data you need. (3) Staging/production were not touched. Before upgrading them: back up, run `alembic current` read-only
(a revision that is in neither branch would fail with "Can't locate revision"), then rehearse `alembic upgrade head` on a restored copy
(`scripts/verify_restore_drill.py` exists for this).

## 4. Backend

| Suite | Result |
|---|---|
| Phase 5 baseline (untouched tree) | 199 passed, 2 skipped (migration tests; no PostgreSQL) → 2 passed once PG16 + `pgcrypto` was available |
| **Final merged tree**, environment built from `constraints.txt`, PostgreSQL 16 | **325 passed, 0 failed, 0 skipped** (`phase8_evidence/backend_pytest_final.txt`) |
| Of which packaging (7) and migration (12) | executed, none skipped |
| ML / dataset / training contract tests (`ml/tests`, `ml/datasets`, `ml/training/tests`), torch 2.15 CPU run | **180 passed** — executed once; the raw log was not retained (disk), CI regenerates it |
| bandit, backend `app/` (6,249 LOC), medium+ | 0 issues |

## 5. Frontend

- `tsc -b`: clean. Vitest: **30 passed** (baseline 18: −2 placeholder tests, +7 review/approval, +4 role navigation, +2 status panel, +1 card polling).
- Production build (`VITE_API_BASE_URL` set): no inline script/style/handlers, no external hosts, no `localhost:8001`.
- **Real browser run (Chromium 153), 21/21**, of the production bundle behind real nginx using the production template, against the production-mode API and a
  separate Celery worker (`phase8_evidence/browser_e2e_results.json`): login (cross-origin API + CORS), role nav incl. ECG Viewer, upload, processing status
  to *Awaiting clinician review*, **three result cards** bound to the real upload with the policy gate on all three and no probability bars, PDF page
  analysis (3 pages), page previews as `blob:` images, synthetic demo mode (and status panel hidden in it), review queue → review page → attestation-gated
  approval → draft leaves queue (checked server-side), ECG Viewer, dashboard, sign-out, **0 CSP violations, 0 foreign-origin requests, 0 console errors**.

## 6. Defects found and fixed during integration

| Defect | Origin | Fix / test |
|---|---|---|
| `CORS_ALLOWED_ORIGINS` as a plain string crashed startup (pydantic-settings JSON-decoded `list[str]`), including the staging compose default | **Phase 5** | `NoDecode`, `pydantic-settings>=2.7`; env-based tests (Phase 5 only tested kwargs) |
| Worker tasks failed/retried: pooled asyncpg connections reused across `asyncio.run` event loops | Phase 5 pattern, worse with 7B | `run_async()` disposes the pool in-loop; regression test with a no-cleanup control |
| `ensure_bucket` omitted `LocationConstraint` → fails in every region but us-east-1 (default region is ap-south-1) | **Phase 5** | fixed + 4 tests |
| Result cards stuck on "PROCESSING" after the pipeline finished (no refetch) | **Phase 5** | poll while any card is `processing` + test |
| `finalize_upload` `rollback()` expired caller objects → 5 test failures (also on 7B's own tree) | 7B | `commit()` of a read-only transaction |
| Readiness checker flagged `FROM base` stage aliases | 7B | fixed + test |
| Prod image defaulted to dev mode; no checkpoint location in a site-packages install; `model_registry.json` missing | 7B | `ENVIRONMENT=production`, `ML_ROOT`, copy |
| Smoke fixture too sparse for the real quality (overexposed) and orientation (≥12 words) gates | 7B | realistic fixture; gates unchanged |
| Stale dashboard test expectation | 7B | corrected |
| `python-jose` + `ecdsa`: advisories with no fixed version | both | replaced with **PyJWT**; existing HS256 tokens remain valid; 8 token tests incl. alg=none, expired, wrong key |
| `zod` declared but never imported (high advisory) | Phase 5 | removed |
| `react-router-dom` 6 advisories (fix only in v7) | Phase 5 | upgraded to 7.18; 30 unit tests + 21 browser checks pass |

**Behaviour changes to be aware of:** `/docs` is off outside dev unless `ENABLE_API_DOCS=true`; non-https CORS origins are refused outside dev; the
image defaults to `ENVIRONMENT=production`; one draft report per upload (was per page); frontend image build requires `VITE_API_BASE_URL`; JWTs must carry
`exp` and `sub`.

## 7. Production image and runtime

**Docker was not available, so no image was built or run.** What was done instead, and what that does and does not prove:

Reproduced `Dockerfile.prod`'s procedure outside Docker: only `pyproject.toml` + `constraints.txt` + `app/` available at install; non-editable install in a fresh
Python 3.11; run from a directory containing **no** `app/` source (like `/app` in the image); uid 10001; `ENVIRONMENT=production` with generated secrets;
PostgreSQL 16.15 + pgvector, Redis, an S3-compatible server (moto, not MinIO).

| Check | Result |
|---|---|
| Wheel contains every module; imports work from the wheel alone; migrations/scripts/registry present | pass (7 packaging tests; 101 modules) |
| `alembic upgrade head` as uid 10001 | pass → `0007_merge_phase5_phase7b (head)` |
| API starts; `/healthz` 200 | pass |
| `/readyz` with DB, Redis, storage up / storage down / **DB down** / DB restored | `ready` / `degraded` / **503** (`/healthz` still 200) / 200 |
| Non-root | API and worker both uid 10001; nginx worker uid 10001 |
| `/docs`, openapi in production | 404 |
| Security headers; CORS allowed origin accepted, foreign origin rejected | pass |
| Celery worker as separate process: registers `ocr.ocr_document`, `pdf.process_job`, `upload.finalize`; log errors | 0 |
| API smoke (upload → worker → one draft → page numbers → uncached preview → one decision → audit → corrupt PDF rejected) | 12/12 |
| Bundle behind real nginx (unprivileged) with production template | CSP exact, security headers on assets, SPA deep link 200, immutable asset cache, missing asset 404 |

**Not proven (needs a real build):** the `apt` package set in `python:3.11-slim` (e.g. native libs for `cv2`/`pypdfium2`), Alpine/`nginx-unprivileged`
template + `envsubst` behaviour, `HEALTHCHECK`s, UID 101 file permissions, image size, `docker compose` file validity (`docker-compose.prod-test.yml`
parses as YAML only). CI's `production-images` job is written to prove these and has not run.

**ML assets (not silently omitted).** No weights exist in any archive; `model_registry.json` is empty. They are not baked into the image nor the wheel. The
service reads `ML_ROOT` (default in the image: `/opt/ecg-ml`, expected layout `checkpoints/pretrained_image_ecg_doc/model_fold0.ckpt`); absent weights are
reported as `weights_available=false`, never assumed. `CLINICAL_PREDICTIONS_ENABLED` stays false, so no prediction can be generated regardless.
Supplying approved weights is a prerequisite for any non-research use and is tracked by the governance blockers (§11).

## 8. CI

`ci.yml` (unified) jobs: `backend` (static checks, readiness rules, bandit, single-head check, full suite, packaging/migration tests that fail if skipped,
empty-DB migration round-trip), `ml-and-dataset-contracts`, `frontend` (tests, build, bundle guard), `dependency-scan`, `production-images`
(build, Trivy image + Dockerfile config scans, non-root, in-image module import, compose stack, backend/frontend runtime, API smoke, browser E2E), `gate`.
`ci-staging.yml` (ECR publish + AWS SSM deploy) is **unchanged**; branch protection should require **both** workflows before a deploy.

**Executed:** `actionlint` 1.7.12 with `shellcheck` — clean; both files parse. **Not executed:** the workflow on GitHub Actions. Its individual commands were
exercised locally where possible (all backend/frontend/ML/migration/smoke/E2E/audit steps); the Docker, compose, Trivy and `google-chrome` steps never ran
anywhere. Actions are version-tagged, not SHA-pinned.

## 9. Security scans

| Scan | Result |
|---|---|
| `pip-audit`, production runtime (68 packages) | **0 known vulnerabilities** |
| `npm audit --omit=dev` | **0** |
| `npm audit` incl. dev tooling | 12 (9 moderate, 1 high, 2 critical): vite / vitest / tinypool dev server and test runner; **not shipped**; upgrade is a larger toolchain jump, left open and non-blocking in CI |
| bandit medium+ | 0 |
| detect-secrets (heuristic) | only dev placeholders, test fixtures and CI throwaways; no key/env files tracked; populated `frontend/.env` and `infra/backend.env` are git-ignored and excluded from the archive |
| **Trivy image / Dockerfile scan** | **Not run** (binary not downloadable here; no images) |
| Deployment-readiness checker | 0 fail, 19 warn (below) |

Readiness warnings, all pre-existing Phase 5 items: **no login rate limiting** (needs WAF/ALB or a shared limiter), legacy `frontend/Dockerfile` final stage runs
as root (staging still uses it; `Dockerfile.prod` fixes it), dev compose literals/`:latest` images/`--reload`, missing healthchecks on some services, staging
reverse proxy publishes 80/443 on all interfaces (intended), no resource limits.

## 10. Preservation and safety

- Phase 5 files: 0 deleted, 239 byte-identical, 34 modified (listed by `git diff --name-status` against the baseline).
- `CLINICAL_PREDICTIONS_ENABLED=false` everywhere, including CI; asserted by tests; the browser run shows all three cards withheld by the policy gate.
- No datasets, checkpoints, model artifacts, volumes, containers, AWS resources or real databases were touched or deleted; no clinical predictions were generated.
  All databases were throwaway on a scratch cluster.
- AWS staging: `ci-staging.yml`, `docker-compose.staging.yml`, `nginx-staging.conf`, Terraform — unchanged. Staging keeps using the Phase 5 Dockerfiles.
  Moving it to `Dockerfile.prod` needs a deliberate follow-up (prod frontend listens on 8080 and takes `API_ORIGIN`; `VITE_API_BASE_URL` is a build arg;
  the staging proxy targets `frontend:80`) after the CI image jobs pass.
- Seven-state *prediction* lifecycle (Phase 5, per result card) and the upload *orchestration* states (7B) are different concepts and both are kept.

## 11. Outstanding blockers and verdict

1. **No container image has been built or scanned** (Docker/Trivy unavailable here). Run CI's `production-images` job.
2. **`ci.yml` has not executed on GitHub Actions.**
3. **No pretrained weights** supplied; production has no model assets.
4. **Governance blockers BLK-01…05** (`PHASE8_BLOCKER_REGISTER_AND_GOVERNANCE.md`: IRB approval, data-transfer agreements, label policy, authorised real data, HSM
   secret provisioning) are unaffected by this work; clinical training and prediction remain **NO-GO**.
5. **No login rate limiting/lockout.**
6. Dev-tooling advisories (vite/vitest) open; Actions not SHA-pinned; dependency pins are versions without hashes.
7. Existing staging/production database state was not inspected (by instruction); compatibility is inferred from revision IDs and the real-tree matrix.

**Deployment-readiness verdict: NOT READY.** Application, migration, packaging, runtime and browser behaviour are verified at process level; production/AWS
readiness cannot be claimed until items 1–2 pass, 3–5 are resolved, and the staging rehearsal in §3 succeeds.

## 12. Reproducing the evidence

```bash
cd backend && pip install -c constraints.txt -e ".[dev]" pyyaml pillow build wheel setuptools
export TEST_DATABASE_URL=postgresql+asyncpg://ecg_app:ecg_app_dev_password@localhost:5432/ecg_ctmt_test   # throwaway DB only
export MIGRATION_TEST_ADMIN_URL=postgresql+psycopg2://ecg_app:ecg_app_dev_password@localhost:5432/postgres
python -m pytest -q -rs                       # expect 325 passed, 0 skipped
cd ../frontend && npm ci && npx tsc -b && npx vitest run && VITE_API_BASE_URL=https://api.example.org/api/v1 npm run build
cd .. && python -m pytest ml/tests ml/datasets ml/training/tests -q    # needs torch + ml/requirements.txt
```
