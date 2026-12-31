# Phase 1 — Repository audit (summary)

Audited: backend (FastAPI/SQLAlchemy/Celery), frontend (React/Vite), infra, ml/, tests, plus 11 sample PDFs
(143 pages). **Not executed in the original (Phase 1) audit:** backend DB-dependent tests, Docker builds, frontend build. The Phase 3B QA section below ran the DB-dependent tests, migrations and frontend build; Docker, MinIO and Celery remain unexecuted. Findings below are from reading code and from running the new PDF pipeline.

## What exists and looks sound
- JWT auth + RBAC, audit-log tables, clinician review "hard gate" before report release, Alembic migrations, Docker compose.
- Per-page triage heuristics (`ml/triage`), upload -> storage -> Celery worker chain, label taxonomy/validators.

## Critical issues found
| # | Issue | Status |
|---|---|---|
| 1 | `inference_worker.py` wrote a **hardcoded** `sinus_rhythm_normal` p=0.97 finding for every document | **Fixed** (removed; `clinical_predictions_enabled=False`) |
| 2 | Upload path decodes bytes with OpenCV: **a PDF is rejected / never split into pages** | Fixed (Phase 3): PDFs go through the page-detection pipeline |
| 3 | No size/magic-byte limits on upload; client filename used in storage keys | Fixed for the PDF path and sanitised for the legacy path (Phase 3); page limit enforced in the worker |
| 4 | JWT secret default `CHANGE_ME` with no production guard | **Fixed (Phase 3B QA)**: staging/production refuse to start with placeholder/short JWT secret, dev S3/DB defaults or predictions enabled |
| 5 | Existing ECG training targets PTB-XL 1D waveforms; project data is scanned PDFs without waveforms | Open (architectural mismatch) |
| 6 | No `.gitignore` in the ZIP; stray brace-expansion directories (`frontend/src/{pages,...}`, `backend/app/{core,...`) | `.gitignore` added; stray dirs left for you to delete |
| 7 | **Correction:** the original audit wrongly said the frontend used real APIs. Every page was a 6-line scaffold; there was no login, auth state or API client | Fixed for Login/Upload/Upload-detail (Phase 3); Review queue, Report review, Dashboard, Admin, Audit-log pages are STILL placeholders |
| 8 | `celery_app.include` omitted `app.workers.triage_worker`: a real worker would reject triage tasks as unregistered | Fixed (Phase 3) |
| 9 | `inference_worker.py` (my Phase 2 edit) imported a non-existent `settings`; would crash on import | Fixed (Phase 3) |
| 10 | Legacy `ingest_upload` enqueues Celery tasks *before* the DB commit (race: worker can run first and find no row) | Open for the legacy image path; new PDF path enqueues after commit |
| 11 | Compose: `minio`/`hapi-fhir`/`mlflow` use `:latest`; test DB `ecg_ctmt_test` never created by compose; all service ports published on all interfaces; API runs with `--reload` | Open (dev-only; documented). Frontend lockfile **added** (Phase 3B QA) |

## Real-data findings that shaped the design (11 PDFs / 143 pages)
- 100% of pages are full-page raster scans; 2 documents carry a *hidden* text layer, so "has text" != born-digital.
- ~70% of pages are scanned rotated (90/270); Tesseract OSD (`--psm 0`) was unreliable here; `--psm 3` silently re-rotates blocks so rotations are ambiguous; `--psm 6` discriminates cleanly.
- >=8 vendor layouts; CTMT stage pages are 12-lead median captures (not a "12-stage image"); stage counts differ (9-13); some documents have no summary table; one contains an X-ray report + X-ray image.
- Some pages carry **handwritten/printed conclusions** (e.g. "within normal limit"): a label-leakage hazard for any future text-derived labels.

## Recommended order
Phase 2 PDF pipeline (done, see PDF_PIPELINE.md) -> wire into upload API + DB manifest tables -> human-verify page labels, expand eval set
-> visual page classifier -> CTMT stage cropping -> CTMT/ECG encoders (no clinical head until labels exist) -> dashboard.

## Phase 3B independent QA (verified by execution against a real PostgreSQL 16 + pgvector, SQLAlchemy 2.0.36 and 2.1.5)
| # | Finding | Status |
|---|---|---|
| P0-1 | `alembic upgrade head` **failed on a clean PostgreSQL**: migration 0002 sent two `CREATE TRIGGER` statements in one `execute` (asyncpg forbids this) | Fixed (one statement per execute) |
| P0-2 | After P0-1, 0003/0004 collided with `0001_initial`, which builds the schema with `Base.metadata.create_all` from the **current** models | Fixed (0003/0004 made idempotent). Root cause remains: 0001 is not a frozen snapshot; do not add migrations that rely on it without the regression test `tests/test_migrations.py` |
| P0-3 | `pdf_pipeline_worker` inserted `pdf_manifest_pages` before the `upload_documents` they reference (no `relationship()` => no FK ordering): ForeignKeyViolation on real PostgreSQL; 3 tests failed | Fixed (flush first) |
| P0-4 | `viewer` role could upload PDFs and read any upload incl. `hospital_reference_key`; patient key and refresh token were URL query parameters (access logs) | Fixed (clinician/admin only; both now in the request body) |
| P1-1 | `get_current_user` trusted the JWT: deleted users/changed roles stayed valid until expiry; token for a non-existent user caused an unhandled 500 | Fixed (DB lookup, 401) |
| P1-2 | Empty / >128-char / control-character patient key accepted (500 or empty key stored) | Fixed (422) |
| P1-3 | Dataset audit `training_ready` ignored duplicates, conflicting labels, review-heavy documents and partially-invalid cohorts; no eligible-set output | Fixed (tiered audit, per-encounter eligible set) |
| P1-4 | `pseudonymize` could overwrite its raw input; copied free-text labels verbatim; allowed blank encounter refs; ambiguous encounter-ID encoding; accepted degenerate secrets | Fixed |
| P1-5 | Evaluation: empty label file reported `labels_human_verified=true`; 80 % missing predictions still gave accuracy 1.0; unknown classes and duplicate keys accepted | Fixed |
| P1-6 | Split: tiny cohorts silently all-`train`; NaN fractions; no encounter-level join table | Fixed |
| P1-7 | `npm install` failed (ESLint 9 vs `eslint-plugin-react-hooks@4`); no lockfile | Fixed (bump + lockfile). Frontend has **no tests** and **no ESLint config** (open) |
| P2 | `pdf_processing_jobs.created_at` nullable after 0004 but NOT NULL in the model | Fixed (migration 0005) |
| Open | No human-verified page labels; no real data; no approved target; object storage, Docker Compose, Celery end-to-end not run | Blockers (see docs/DATASET.md and the QA report) |


## Independent re-verification and follow-up repairs (after the Phase 3B QA run)
Re-verified offline in a separate sandbox (no PostgreSQL/Docker/Node install possible there): dataset+eval tests, PDF-pipeline tests,
static checker, compileall, archive secret scan, lockfile consistency, and the dataset CLI end-to-end on 11 real pipeline manifests.
The QA run's PostgreSQL results (85 backend tests, migrations up/down, `npm ci`/build) were **not reproduced** there.

Defects found beyond the QA report and repaired: (1) the production secret guard accepted the unedited env template (34-character
`<generate: ...>` JWT placeholder), now rejected with entropy/placeholder checks (`app/core/secret_policy.py`, 14 tests, one of which
asserts every value in the shipped template is rejected); (2) `outcome_time_point` and `label_reference` were recorded but not enforced;
(3) approval was an unrecorded CLI string; (4) PDF uploads buffered whole files with no file-count/total-size limit; (5) optional
per-object S3 server-side encryption was missing (bucket-level encryption/policy remain unverified).
