# Phase 14A: Report Summary Product Readiness Audit

**Date:** 2026-12-29  
**Scope:** End-to-end readiness assessment of the PDF-based ECG and CTMT report-summary and clinician-review workflow (`CLINICAL_PREDICTIONS_ENABLED=false`), independent of clinical prediction.  
**Status:** Phase 14A defects DEF-01 through DEF-09 resolved. Phase 14B software-level verification **APPROVED**. *[Historical note: Docker Compose live verification, CTMT UI overlay, MLflow fix, and prod-target HTTPS verification were subsequently completed in Phases 15A–15F-R; see Sections 17–24 and `docs/PHASE15G_FINAL_RELEASE_READINESS_AUDIT.md`.]*  
**Disclaimer:** This audit assesses software/workflow readiness on synthetic and non-clinical fixtures only. It makes **no** claim of clinical readiness, diagnostic accuracy, or regulatory clearance.

---

## Executive Summary

The platform already has a strong architectural foundation for PDF ingestion, Stage A page classification/manifesting, Stage B 12-lead ECG digitization, Stage C multi-template CTMT extraction (`gemini_adx`, `rms_vega_201`, `ge_cardiosoft`, `alpha`), durable Stage D extraction persistence with snapshot locking, and a hard-gated clinician review workflow (`pending_review` -> `approved` / `edited_and_approved` / `rejected`).

However, **the report-summary product is not yet ready for reliable end-to-end release** due to several critical gaps and build/test regressions:

1. ~~**Frontend production build is broken (`npm run build` fails):**~~ **Resolved in Step 1 (DEF-01):** `tsc -b && vite build` now passes. (`npm run lint` still fails because ESLint 9 is installed without an `eslint.config.(js|mjs|cjs)` file.)
2. ~~**Draft report narrative is counts-only, not a structured measurement summary:**~~ **Resolved in Step 2 (DEF-02):** `compose_narrative()` in `backend/app/orchestration/state.py` now summarizes available extracted ECG intervals, Stage B digitization lead counts/calibration, and Stage C CTMT summary/stage measurements with source page references and preserved statuses (`missing`, `not_applicable`, `ambiguous`, `unreadable`). (`upload_finalizer.py` DB integration remains unverified locally until Postgres `ecg_ctmt_test` is running.)
3. ~~**CTMT `source_region` bounding-box evidence is dropped before API/UI:**~~ **Resolved in Step 3 (DEF-04, Backend DB/API):** `StageCCtmtMeasurement.source_region` (`JSONB`, migration `0015_stage_c_source_region`), `persist_stage_c_extraction()`, `StageCCtmtMeasurementRead`, and `draft_report_detail()` now persist and expose normalized `[x0, y0, x1, y1]` coordinates (with `null` for legacy rows). Live Postgres migration execution and frontend bounding-box rendering remain unverified/open.
4. ~~**No report export or historical retrieval workflow:**~~ **Resolved in Step 4 (DEF-03):** Added `GET /api/v1/uploads`, `GET /api/v1/draft-reports`, and snapshot-bound `GET /api/v1/draft-reports/{id}/export?format=json|pdf` (409 on unapproved, audit-logged as `draft_report.exported`), plus `ReportsHistoryPage.tsx` and export/print controls on `ReportReviewPage.tsx`.
5. ~~**Backend test suite regressions & unverified DB integration tests:**~~ **Resolved in Phase 14B:** All stale DB/packaging tests were fixed and PostgreSQL-backed suites (`94` Batch 1, `128` Phase 11/13A–B, `24` Batch 3, `7` packaging) passed against `ecg_ctmt_test`. *(Historical Phase 14A note: 6 non-DB failures and unreachable Postgres were observed prior to Phase 14B.)*

---

## 1. Feature-by-Feature Implementation Matrix

| # | Audit Area | Feature / Capability | Status | Observed Evidence & Notes |
|---|---|---|---|---|
| 1 | **PDF Upload, Validation & Page Processing** | PDF magic-byte sniffing, chunked size/count caps (`100 MB` file / `200 MB` total / `10` files), encrypted/corrupt/page-limit rejection | **Implemented** | `backend/app/api/v1/uploads.py`, `backend/app/services/ingestion_service.py` (`sniff_is_pdf`, `ingest_pdf_upload`), `backend/app/pdfpipeline/pdf_io.py`. |
| 1 | PDF Upload & Page Processing | Page rendering, embedded-vs-OCR routing, 90° orientation detection, rule-based page classification (`ecg`, `ctmt`, `other`, `uncertain`), preview generation | **Implemented** | `backend/app/pdfpipeline/pipeline.py` (`_process_page`, `process_pdf_bytes`), `backend/app/workers/pdf_pipeline_worker.py`. |
| 1 | PDF Upload & Page Processing | Config consistency between `config.py` and `infra/backend.env.example` | **Implemented** | `infra/backend.env.example` `PDF_MAX_PAGES=100` now matches `config.py` default `pdf_max_pages=100`. |
| 2 | **ECG Extraction, Digitization & Waveform Visualization** | Stage B 12-lead ECG digitization (orientation, deskew, grid detection, calibration, lead segmentation, waveform extraction to `.npz`) | **Implemented** | `backend/digitization/pipeline.py`, `backend/app/workers/pdf_pipeline_worker.py` (`execute_stage_d_task` for `stage_b`), 39 Phase 12 tests passing. |
| 2 | ECG Digitization & Visualization | Bounded waveform retrieval API (`GET /uploads/{upload_id}/extractions/ecg/{extraction_id}/waveform`) with calibrated (`s`/`mV`) or raw (`px`) coordinates | **Implemented** | `backend/app/api/v1/pdf_manifest.py` (`get_ecg_lead_waveform`), audit-logged as `ecg_waveform.viewed`. |
| 2 | ECG Digitization & Visualization | Interactive waveform viewer for real uploaded ECGs | **Implemented** | `UploadExtractionPanel.tsx` (`ExtractedWaveformPlot`) now renders `EcgCanvasViewer.tsx` (`extractedWaveform` prop) with zoom/pan/grid/theme, calibrated (`s`/`mV`) and uncalibrated (`px`) modes, `null` gap preservation, and caliper measurement tools, while preserving `/ecg-viewer` synthetic demo mode. |
| 3 | **CTMT Extraction (4 Parsers)** | Multi-template dispatcher (`gemini_adx`, `rms_vega_201`, `ge_cardiosoft`, `alpha` fallback) + ambiguous multi-match rejection | **Implemented** | `backend/ctmt_extraction/registry.py` (`dispatch_ctmt_pdf`), `alpha_parser.py`, `gemini_adx_parser.py`, `rms_vega_201_parser.py`, `ge_cardiosoft_parser.py`. |
| 3 | CTMT Extraction | Persistence of `StageCCtmtExtraction` & `StageCCtmtMeasurement` (`summary` + `stage` scopes, `bp`/`systolic`/`diastolic`) | **Implemented** | `backend/app/services/extraction_persistence.py` (`persist_stage_c_extraction`). |
| 4 | **Measurements, Source-Page & Source-Region Evidence** | ECG lead `source_page_box` normalized to upright preview + UI bounding-box overlay | **Implemented** | `extraction_persistence.py` maps `lead_box` -> `source_page_box`; `UploadExtractionPanel.tsx` renders `data-testid="lead-region-overlay"`. |
| 4 | Measurements & Source Evidence | CTMT `source_page` reference + UI click-through to `PageDetailDrawer` | **Implemented** | `StageCCtmtMeasurement.source_page` & `source_manifest_page_id` exposed in `StageCCtmtMeasurementRead`; `CtmtMeasurementRow` opens `PageDetailDrawer`. |
| 4 | Measurements & Source Evidence | CTMT `source_region` (`[x0, y0, x1, y1]`) DB persistence, API exposure, and UI bounding-box highlight | **Implemented (Backend Phase 14A; UI Phase 15A)** | Migration `0015_stage_c_source_region` + `StageCCtmtMeasurement.source_region` + `persist_stage_c_extraction()` + `StageCCtmtMeasurementRead` & `draft_report_detail()` preserve `[x0, y0, x1, y1]` and `null` for legacy rows; frontend `ctmt-region-overlay` completed in **Phase 15A**. |
| 4 | Measurements & Source Evidence | Printed ECG interval table (`HR`, `PR`, `QRS`, `QT`, `QTc`, `paper_speed`, `gain`) | **Implemented** | `backend/app/pdfpipeline/printed_ecg.py`, `_read_printed_ecg_pages()` in `pdf_manifest.py`, `PrintedEcgSection` in `UploadExtractionPanel.tsx`. |
| 5 | **Draft Report Generation & Editing** | Single `DraftReport` per upload via barrier/finalizer (`pending_review` only) | **Implemented** | `backend/app/services/upload_finalizer.py` (`finalize_upload`), `backend/app/orchestration/state.py` (`should_create_draft`). |
| 5 | Draft Report Generation & Editing | Structured report-summary draft narrative containing extracted ECG & CTMT measurements | **Implemented (Verified Phase 14B/15D/15F-R)** | `compose_narrative()` in `state.py` formats extracted ECG intervals, Stage B digitization counts, and Stage C CTMT summary/stage measurements with `[p.N]` traceability and preserved statuses; `finalize_upload()` DB/E2E verified in **Phase 14B, 15D & 15F-R**. |
| 5 | Draft Report Generation & Editing | Clinician text editing (`edit_and_approve`) | **Implemented** | `ReportReviewPage.tsx` textarea + `submitReview()` -> `review_service.py` stores `clinician_edits` and updates `narrative_text`. |
| 6 | **Clinician Review, Approval & Audit Trail** | §8.3 Hard gate (`pending_review` -> `approved` / `edited_and_approved` / `rejected` only via `review_service.py`, DB CHECK constraint) | **Implemented** | `backend/app/services/review_service.py`, `backend/app/api/v1/reviews.py`. |
| 6 | Clinician Review & Audit Trail | Extraction snapshot binding (`extraction_snapshot_id`, `locked_by_review_id`, 409 conflict on stale snapshot) | **Implemented** | `review_service.py`, `extraction_persistence.py` (`lock_extractions_for_review`), `ReportReviewPage.tsx` 409 reload handling. |
| 6 | Clinician Review & Audit Trail | Immutable audit log (`audit_log` + `GET /api/v1/audit-log`) | **Implemented** | `backend/app/services/audit_service.py`, `backend/app/api/v1/audit_log.py`, `AuditLogPage.tsx`. |
| 7 | **Extraction Failures, Ambiguous Values & Unsupported Templates** | Unsupported CTMT template (`template == "unknown"` -> `unsupported`), ambiguous multi-template match (`ambiguous_ctmt_template`), missing/ambiguous field statuses | **Implemented** | `registry.py`, `extraction_persistence.py` (sets `ext_status`), `UploadExtractionPanel.tsx` (`MEAS_STATUS_STYLE`). |
| 7 | Extraction Failures & Ambiguity | Held/uncertain PDF pages & failed Stage D tasks propagate `requires_manual_review` and `review_reasons` | **Implemented** | `finalize_upload()` in `upload_finalizer.py`, `pipeline.py` (`_finalise_status`). |
| 8 | **Frontend Usability & Report Presentation** | Upload, Processing Status polling, Extraction Panel, Review Queue, Report Review, Dashboard, Audit Log | **Implemented** | `UploadPage.tsx`, `UploadDetailPage.tsx`, `UploadExtractionPanel.tsx`, `ReviewQueuePage.tsx`, `ReportReviewPage.tsx`, `DashboardPage.tsx`, `AuditLogPage.tsx`. |
| 8 | Frontend Usability & Build | Production TypeScript build (`npm run build`) and ESLint (`npm run lint`) | **Implemented (Pass)** | `tsc -b && vite build` passes; ESLint 9 flat config (`frontend/eslint.config.js`) passes with 0 errors. |
| 8 | Frontend Usability & Navigation | Role-accurate nav (`viewer` Upload link hidden) & Upload/Report History browsing | **Implemented** | `AppShell.tsx` restricts `/` Upload nav to `clinician`/`admin`; `UploadPage.tsx` & `UploadDetailPage.tsx` wrap `<RoleGate allow={["clinician", "admin"]}>`; `LoginPage.tsx` redirects `viewer` from `/` to `/ecg-viewer`; `ReportsHistoryPage.tsx` provides `/reports`. |
| 9 | **Export & Report Retrieval Capabilities** | Individual draft retrieval (`GET /draft-reports/{id}`) and FHIR push stub (`POST /fhir/push/{id}`) | **Implemented (Stub)** | `workflow.py` (`draft_report_detail`), `fhir_router.py` + `push_service.py` (returns stub FHIR Bundle; no live EMR). |
| 9 | Export & Report Retrieval Capabilities | Downloadable report summary export (PDF / JSON / Print view) & approved reports / upload history endpoints | **Implemented** | `report_export_service.py`, `GET /api/v1/uploads`, `GET /api/v1/draft-reports`, `GET /api/v1/draft-reports/{id}/export?format=json\|pdf` (snapshot-bound, 409 gate, audit-logged), `ReportsHistoryPage.tsx`, and Export/Print actions on `ReportReviewPage.tsx`. |
| 10 | **Docker, Database & Local Deployment Reliability** | Multi-stage backend/frontend Dockerfiles, `docker-compose.yml`, Alembic migrations (`0001`–`0015` single head) | **Verified in Phases 14B, 15C–15F-R** | *[Historical Phase 14A note: previously unverified locally.]* Subsequently hardened (`Phase 15C`), verified in dev Compose + MLflow SQLite (`Phases 15D–15E`), and verified in prod-target HTTPS/Nginx Compose (`Phase 15F-R` after fixing `Dockerfile.prod`). |

---

## 2. Prioritized Defect Register

| ID | Severity | Area | Summary & Exact Location | Impact |
|---|---|---|---|---|
| **DEF-01** | **Resolved (Step 1)** | Frontend Build / CI | **`npm run build` (`tsc -b && vite build`)** previously failed with 2 TypeScript errors in `DashboardPage.test.tsx:41` and `UploadDetailPage.test.tsx:920`. | **Fixed in Step 1** — production build now passes (`121 modules`, `2.69s`). |
| **DEF-02** | **Resolved (Step 2; E2E Phase 14B)** | Area 5 (Draft Report) | **Draft narrative (`compose_narrative` in `backend/app/orchestration/state.py`)** was previously counts-only. | **Fixed in Step 2** — `compose_narrative()` now accepts `NarrativeEvidence` and formats extracted ECG/CTMT measurements deterministically without clinical findings or invented values *(DB/E2E verified in Phase 14B)*. |
| **DEF-03** | **Resolved (Step 4; E2E Phase 14B)** | Area 9 (Export & Retrieval) | **Report export and approved-report / upload history retrieval** were previously missing. | **Fixed in Step 4** — added snapshot-bound JSON/PDF export (`GET /draft-reports/{id}/export`), `GET /uploads`, `GET /draft-reports`, `ReportsHistoryPage.tsx`, and Export/Print actions on `ReportReviewPage.tsx` *(live Postgres/Docker E2E verified in Phases 14B, 15D, 15F-R)*. |
| **DEF-04** | **Resolved (Step 3 Backend; Phase 15A UI)** | Area 4 (Source Evidence) | **CTMT `source_region` coordinates** were previously dropped before DB persistence and API serialization. | **Fixed in Step 3 (Backend) & Phase 15A (UI)** — added `0015_stage_c_source_region` migration, `StageCCtmtMeasurement.source_region`, validation in `persist_stage_c_extraction()`, exposure in `StageCCtmtMeasurementRead` & `draft_report_detail()`, and UI overlay *(live `0015` upgrade verified in Phase 14B)*. |
| **DEF-05** | **Resolved (Step 5)** | Area 10 (Tests / Config) | **Stale backend unit tests** (`test_cors_config.py`, `test_packaging.py`, `test_migration_merge.py`) previously failed due to outdated expectations. | **Fixed in Step 5** — updated all 3 test files to match current `Settings` HMAC key requirement, `ctmt_extraction*` package discovery, and Alembic single head `0015_stage_c_source_region`. |
| **DEF-06** | **Resolved (Step 6)** | Area 8 (Frontend Lint) | **`npm run lint`** previously failed because ESLint 9 had no flat config and `--ext` was passed. | **Fixed in Step 6** — added `frontend/eslint.config.js`, updated `package.json` `lint` script to `eslint .`, and fixed 3 `@typescript-eslint/no-explicit-any` errors in test files. |
| **DEF-07** | **Resolved (Step 7)** | Area 8 (Frontend RBAC / UX) | **Backend-frontend role mismatch** previously showed the `"Upload"` nav link and upload form to `viewer` users. | **Fixed in Step 7** — `AppShell.tsx`, `UploadPage.tsx`, `UploadDetailPage.tsx`, and `LoginPage.tsx` now restrict upload nav/views to `clinician`/`admin` and redirect `viewer` to `/ecg-viewer` on login; backend RBAC (`401`/`403`) preserved. |
| **DEF-08** | **Resolved (Step 8)** | Area 2 (ECG Viewer UX) | **`EcgCanvasViewer` (zoom/pan/grid/measure)** was previously disconnected from real uploaded ECG extractions. | **Fixed in Step 8** — `EcgCanvasViewer.tsx` now supports `extractedWaveform` (calibrated `s`/`mV` and uncalibrated `px` modes, `null` gap breaks, zoom `+`/`-`/wheel, pan, and caliper measurements) and is wired into `UploadExtractionPanel.tsx`. |
| **DEF-09** | **Resolved (Step 9; Live Docker Phase 15D–15F-R)** | Area 10 (Windows / Docker) | **`test_deploy_tooling.py` crashed on Windows (`0xc0000008`)**, `backend-migrate` omitted `env_file`, and `PDF_MAX_PAGES` diverged (`200` vs `100`). | **Fixed in Step 9** — fixed LIFO `addCleanup` socket/thread teardown order in `test_deploy_tooling.py`, added `env_file: ./backend.env` to `backend-migrate`, and aligned `PDF_MAX_PAGES=100` *(live Docker Compose verified in Phases 15D–15F-R)*. |

---

## 3. Recommended Implementation Sequence (Next Phase, Pending Approval)

1. **Step 1 — Restore Green Build, Lint & Unit Tests (DEF-01, DEF-05, DEF-06):**
   - Update `DashboardPage.test.tsx` and `UploadDetailPage.test.tsx` mocks to match current API TypeScript interfaces so `npm run build` passes.
   - Add ESLint 9 flat config (`frontend/eslint.config.js`) so `npm run lint` passes.
   - Update `test_cors_config.py`, `test_packaging.py`, and `test_migration_merge.py` to match current `Settings` validation, `pyproject.toml` packages, and Alembic head `0014_study_adjudication`.
2. **Step 2 — Expose CTMT `source_region` End-to-End (DEF-04):**
   - Add nullable `source_region` (`JSONB`) column via a new Alembic migration (`0015_...`) on `stage_c_ctmt_measurements`, persist `ef.source_region` in `persist_stage_c_extraction()`, expose it in `StageCCtmtMeasurementRead`, and render the bounding-box overlay in `PageDetailDrawer` / `UploadExtractionPanel.tsx`.
3. **Step 3 — Enrich Templated Draft Report Summary Narrative (DEF-02):**
   - Extend `finalize_upload()` / `compose_narrative()` (keeping `CLINICAL_PREDICTIONS_ENABLED=false` and zero diagnostic claims) to include a structured, non-diagnostic summary of extracted ECG intervals and Stage C CTMT summary/stage measurements with missing/ambiguous flags.
4. **Step 4 — Add Report Archive, Retrieval & Export Capabilities (DEF-03):**
   - Add paginated `GET /api/v1/uploads` and `GET /api/v1/draft-reports` (filterable by status) endpoints, plus `GET /api/v1/draft-reports/{id}/export` (JSON and printable/PDF summary of approved report + snapshot metadata).
   - Add Upload History / Reports Archive view and Export button to the frontend.
5. **Step 5 — UI Polish & Full DB-Backed E2E Verification (DEF-07, DEF-08, DEF-09):**
   - Hide `/` Upload route from `viewer` in `AppShell.tsx` (redirecting `viewer` to `/ecg-viewer`).
   - Run the complete backend + DB integration suite against a disposable `ecg_ctmt_test` PostgreSQL (`pgvector/pgvector:pg16`) container and verify `docker compose` end-to-end.

---

## 4. Test Execution Results (Observed in This Session)

All tests were run read-only against synthetic/non-clinical fixtures. **Note:** Docker Desktop / PostgreSQL was not running in this environment, so `localhost:5435/ecg_ctmt_test` was unreachable (`ConnectionRefusedError`).

| Suite / Command | Outcome | Counts / Details |
|---|---|---|
| `cd frontend; npx vitest run` | **PASS** | **6 test files, 39 passed** (`AppShell`, `EcgViewerPage`, `UploadPage`, `DashboardPage`, `ReportReviewPage`, `UploadDetailPage`). |
| `cd frontend; npm run build` (`tsc -b && vite build`) | **PASS (after Step 1)** | `121 modules transformed`, built in `2.69s` (previously failed with 2 TS errors). |
| `cd frontend; npm run lint` | **PASS (after Step 6)** | `0` errors, `2` pre-existing `react-hooks/exhaustive-deps` warnings in `EcgViewerPage.tsx`. |
| `pytest tests/test_phase12_*.py` (11 files) | **PASS** | **39 passed, 8 skipped** in 130.77s. |
| `pytest tests/pdfpipeline tests/ml_contracts tests/test_phase13c_ctmt_parsers.py tests/test_printed_ecg.py tests/test_pdf_census.py tests/test_synthetic_fixtures_pdf.py tests/test_triage_classifier.py tests/test_orchestration_state.py tests/test_secret_policy.py tests/test_cors_config.py tests/test_jwt_library.py tests/test_packaging.py tests/test_ml_assets_config.py tests/test_ml_pipeline_modules.py` | **PARTIAL FAIL** | **194 passed, 3 failed, 6 skipped** in 93.60s. Failures: `test_cors_config.py` (2), `test_packaging.py` (1). |
| `pytest tests/test_migration_merge.py tests/test_secret_policy.py tests/test_worker_event_loops.py tests/test_ecg_api.py tests/test_http_hardening.py` | **PARTIAL FAIL** | **46 passed, 3 failed, 7 skipped** in 14.20s. Failures: `test_migration_merge.py` (1 stale head assertion), `test_worker_event_loops.py` (2 DB `ConnectionRefusedError`). |
| `pytest tests/test_review_hard_gate.py` | **ERROR (DB)** | **5 setup errors** (`ConnectionRefusedError` to `localhost:5435/ecg_ctmt_test`). |
| `pytest tests/test_deploy_tooling.py` | **PASS (after Step 9)** | **26 passed, 9 subtests passed** in 13.23s (previously crashed on Windows with `0xc0000008`). |
| Unverified DB-dependent suites (require running `ecg_ctmt_test` Postgres) | **UNVERIFIED** | `test_migrations.py`, `test_phase6_workflow.py`, `test_pdf_manifest_api.py`, `test_security_rbac.py`, `test_phase3_security.py`, `test_password_security.py`, `test_phase11_stage_a..h.py`, `test_phase13a..b.py`, `test_multimodal_inference_integration.py`, `test_storage_bucket_creation.py`. |

---

---

## 5. Step 1 Resolution Log — DEF-01 (Frontend TypeScript Build Failures)

- **Root Cause:**
  1. `frontend/src/pages/__tests__/DashboardPage.test.tsx` mocked `workflowApi.fetchDashboard` without `confidence_distributions: null` and `clinical_predictions_enabled: false`, which are required on `DashboardMetrics` (`frontend/src/api/workflow.ts:146-160`).
  2. `frontend/src/pages/__tests__/UploadDetailPage.test.tsx` mocked a `StageCCtmtExtraction` entry in `"distinguishes no clinician-review draft from Stage C CTMT Needs review"` without `extraction_methods_used: string[]`, which is required on `StageCCtmtExtraction` (`frontend/src/api/pdfManifest.ts:194-208`).
- **Files Changed:**
  - `frontend/src/pages/__tests__/DashboardPage.test.tsx`
  - `frontend/src/pages/__tests__/UploadDetailPage.test.tsx`
- **Fix Implemented:**
  - Added `confidence_distributions: null` and `clinical_predictions_enabled: false` to the `fetchDashboard` mock in `DashboardPage.test.tsx`.
  - Added `extraction_methods_used: []` to the unsupported `StageCCtmtExtraction` mock in `UploadDetailPage.test.tsx`.
  - No TypeScript strictness settings were weakened, and no `any` or `@ts-ignore` suppressions were added.
- **Verification Results (Post-Edit):**
  - `cd frontend; npm run build` (`tsc -b && vite build`): **PASS** (`121 modules transformed`, built in `2.69s`).
  - `cd frontend; npx vitest run`: **PASS** (`6` test files, `39` tests passed in `15.84s`).

---

## 6. Step 2 Resolution Log — DEF-02 (Structured Report Narrative)

- **Implementation Details:**
  - Added pure ORM-free dataclasses `PrintedEcgSummary`, `EcgExtractionSummary`, `CtmtMeasurementSummary`, `CtmtExtractionSummary`, and `NarrativeEvidence` in `backend/app/orchestration/state.py`.
  - Extended `compose_narrative(f, reasons, evidence=None)` to format:
    - Printed ECG intervals (`HR`, `PR`, `QRS`, `QT`, `QTc`, `Paper speed`, `Gain`) with exact units and page number, omitting absent fields.
    - Stage B digitization summary (`layout`, `calibration`, `status`, `leads_extracted/leads_total`).
    - Stage C CTMT summary and stage measurements grouped deterministically by phase with units and `[p.N]` source-page references, explicitly preserving `missing`, `not_applicable`, `ambiguous`, and `unreadable` statuses without inventing values or emitting diagnostic/clinical words.
  - Updated `finalize_upload()` in `backend/app/services/upload_finalizer.py` to query `StageBEcgLead` and `StageCCtmtMeasurement` for current Stage B/C runs, assemble `NarrativeEvidence` alongside `PdfManifestPage.printed_ecg`, and pass it to `state.compose_narrative(...)`. Snapshot binding, `CLINICAL_PREDICTIONS_ENABLED=false`, and the `pending_review` hard gate are unchanged.
- **Files Changed:**
  - `backend/app/orchestration/state.py`
  - `backend/app/services/upload_finalizer.py`
  - `backend/tests/test_orchestration_state.py`
- **Verification Results (Post-Edit):**
  - `cd backend; ..\.venv\Scripts\python.exe -m pytest tests/test_orchestration_state.py -v --tb=short`: **PASS** (`26 passed in 0.13s`, including 4 new `NarrativeEvidenceTests` for ECG-only, CTMT-only, paired evidence, and `missing`/`not_applicable`/`ambiguous`/`unreadable` statuses).
  - `cd backend; ..\.venv\Scripts\python.exe -c "import app.services.upload_finalizer, app.orchestration.state; print('imports ok')"`: **PASS** (`imports ok`).
  - `upload_finalizer.py` end-to-end DB persistence test: **UNVERIFIED** locally (requires running `ecg_ctmt_test` PostgreSQL).

---

## 7. Step 3 Resolution Log — DEF-04 (CTMT Source Region Persistence & API Exposure)

- **Root Cause:**
  `ExtractedField.source_region` (`[x0, y0, x1, y1]`) was validated in `backend/ctmt_extraction/schema.py` and serialized to S3 JSON, but `StageCCtmtMeasurement` (`backend/app/models/stage_d_extractions.py`) lacked a `source_region` column, `persist_stage_c_extraction()` (`backend/app/services/extraction_persistence.py`) did not persist it, and `StageCCtmtMeasurementRead` (`backend/app/schemas/pdf_manifest.py`) / `pdf_manifest.py` / `workflow.py` did not serialize it.
- **Database Migration Required:**
  - Added `backend/alembic/versions/0015_stage_c_source_region.py` (`down_revision = "0014_study_adjudication"`) to add nullable `source_region` (`JSONB`) to `stage_c_ctmt_measurements` so existing rows remain backward-compatible (`NULL`).
  - Verified single head (`0015_stage_c_source_region (head)`) and offline SQL generation (`ALTER TABLE stage_c_ctmt_measurements ADD COLUMN source_region JSONB;`). Live execution against disposable PostgreSQL `ecg_ctmt_test` was not possible locally because Docker/PostgreSQL is not running.
- **Files Changed:**
  - `backend/app/models/stage_d_extractions.py`
  - `backend/alembic/versions/0015_stage_c_source_region.py` (new)
  - `backend/app/services/extraction_persistence.py`
  - `backend/app/schemas/pdf_manifest.py`
  - `backend/app/api/v1/pdf_manifest.py`
  - `backend/app/api/v1/workflow.py`
  - `backend/tests/test_phase11_stage_d.py`
- **Verification Results (Post-Edit):**
  - `cd backend; ..\.venv\Scripts\alembic.exe heads; ..\.venv\Scripts\alembic.exe upgrade 0014_study_adjudication:0015_stage_c_source_region --sql`: **PASS** (`0015_stage_c_source_region (head)`, clean DDL).
  - `cd backend; ..\.venv\Scripts\python.exe -m pytest tests/test_phase11_stage_d.py tests/test_orchestration_state.py -v --tb=short`: **35 passed, 3 skipped** (the 3 skipped tests require live PostgreSQL `ecg_ctmt_test`; all 4 new DEF-04 tests for migration SQL, summary/stage persistence + legacy `None`, invalid-coordinate rejection, and API serialization on `/uploads/{id}/extractions` + `/draft-reports/{id}` passed).

---

## 8. Step 4 Resolution Log — DEF-03 (Report Export and History)

- **Implementation Details:**
  - **Backend (`backend/app/services/report_export_service.py`, `uploads.py`, `workflow.py`, `schemas/workflow.py`):**
    - `fetch_approved_draft_for_export()` enforces the §8.3 DB-level gate (`approved` / `edited_and_approved` only; `409 Conflict` for unapproved/rejected drafts, `404` if missing).
    - `build_approved_report_export()` loads the exact approved snapshot (`stage_b_extraction_ids`, `stage_c_extraction_ids`, `extraction_snapshot_id`) rather than mutable `is_current` rows, preserving ECG/CTMT summaries, printed ECG pages, `source_page`, and CTMT `source_region`, and safely handling legacy records with empty snapshot IDs.
    - `render_approved_report_pdf()` generates a deterministic multi-page PDF via Pillow.
    - Added `GET /api/v1/uploads` (`UploadHistoryPage`), `GET /api/v1/draft-reports` (`ApprovedReportPage`), and `GET /api/v1/draft-reports/{draft_report_id}/export?format=json|pdf` — all gated by `require_role("clinician", "admin")` (`viewer` receives `403`, unauthenticated receives `401`), with `draft_report.exported` written to `AuditLog`.
  - **Frontend (`ReportsHistoryPage.tsx`, `ReportReviewPage.tsx`, `workflow.ts`, `AppShell.tsx`, `main.tsx`):**
    - Added `/reports` (`ReportsHistoryPage`) for `clinician` and `admin` with Approved Reports and Upload History tabs, pagination, and PDF/JSON export downloads.
    - Added Export PDF, Export JSON, and Print summary (`window.print()` with `print:hidden` navigation/controls) on approved reports in `ReportReviewPage.tsx`.
- **Files Changed:**
  - `backend/app/services/report_export_service.py` (new)
  - `backend/app/schemas/workflow.py`
  - `backend/app/api/v1/uploads.py`
  - `backend/app/api/v1/workflow.py`
  - `backend/tests/test_report_export_and_history.py` (new)
  - `frontend/src/api/workflow.ts`
  - `frontend/src/pages/ReportsHistoryPage.tsx` (new)
  - `frontend/src/pages/ReportReviewPage.tsx`
  - `frontend/src/components/AppShell.tsx`
  - `frontend/src/main.tsx`
  - `frontend/src/components/__tests__/AppShell.test.tsx`
  - `frontend/src/pages/__tests__/ReportsHistoryPage.test.tsx` (new)
- **Verification Results (Post-Edit):**
  - `cd backend; ..\.venv\Scripts\python.exe -m pytest tests/test_report_export_and_history.py tests/test_phase11_stage_d.py tests/test_orchestration_state.py -v --tb=short`: **40 passed, 3 skipped** in 15.76s (including all 5 new DEF-03 tests for RBAC, 409/404 hard gate, JSON/PDF snapshot export + audit log, legacy records, and history pagination; 3 skipped require live Postgres `ecg_ctmt_test`).
  - `cd frontend; npm run build && npx vitest run`: **Build PASS** (`122 modules`, `2.58s`) and **Vitest PASS** (`7` test files, `42` tests passed).

---

## 9. Step 5 Resolution Log — DEF-05 (Stale Backend Tests)

- **Root Cause:**
  1. `backend/tests/test_cors_config.py`: `Settings(environment="staging", ...)` in two tests omitted `patient_token_hmac_key`, which `Settings._refuse_insecure_defaults_outside_dev` now requires outside `dev`.
  2. `backend/tests/test_packaging.py`: `test_pyproject_uses_package_discovery` expected `["app*", "digitization*"]`, whereas `pyproject.toml` now includes `["app*", "digitization*", "ctmt_extraction*"]`. `WheelContentTests` also only checked `app` and `digitization`.
  3. `backend/tests/test_migration_merge.py`: `test_single_head_and_merge_parents` expected `s.get_heads() == ["0007_merge_phase5_phase7b"]`, whereas subsequent migrations advanced the single head to `0015_stage_c_source_region`.
- **Files Changed:**
  - `backend/tests/test_cors_config.py` (added valid `patient_token_hmac_key` to both staging tests)
  - `backend/tests/test_packaging.py` (updated `include` assertion and extended `WheelContentTests` to cover `ctmt_extraction`)
  - `backend/tests/test_migration_merge.py` (asserted single head `0015_stage_c_source_region` while preserving `0007_merge_phase5_phase7b` parent/ancestor and revision-length checks)
- **Verification Results (Post-Edit):**
  - `cd backend; ..\.venv\Scripts\python.exe -m pytest tests/test_cors_config.py tests/test_packaging.py tests/test_migration_merge.py -v --tb=short`: **13 passed, 12 skipped, 0 failed** in 7.58s (5 `WheelContentTests` skipped because `setuptools` is not installed in `.venv`; 7 DB tests in `test_migration_merge.py` skipped because PostgreSQL `localhost:5435` is not reachable).
  - `cd backend; ..\.venv\Scripts\python.exe -m pytest tests/test_secret_policy.py tests/test_http_hardening.py tests/test_jwt_library.py tests/test_orchestration_state.py tests/test_report_export_and_history.py tests/test_phase11_stage_d.py -q --tb=short`: **82 passed, 3 skipped in 15.69s** (3 `pg_session` tests skipped for no Postgres).

---

## 10. Step 6 Resolution Log — DEF-06 (ESLint 9 Flat Configuration)

- **Root Cause:**
  - `frontend/package.json` installed ESLint `^9.8.0`, `@typescript-eslint/parser` `^8.0.0`, `@typescript-eslint/eslint-plugin` `^8.0.0`, and `eslint-plugin-react-hooks` `^5.1.0`, but no `eslint.config.js` existed and the `"lint"` script used legacy `--ext ts,tsx` (rejected by ESLint 9 flat config).
- **Files Changed:**
  - `frontend/eslint.config.js` (new — ESLint 9 flat config using `@eslint/js`, `@typescript-eslint/parser`, `@typescript-eslint/eslint-plugin`, `eslint-plugin-react-hooks`, and `globals`, ignoring `dist/**`, `node_modules/**`, `coverage/**`, `e2e/**`).
  - `frontend/package.json` (updated `"lint"` script to `"eslint ."`).
  - `frontend/src/pages/__tests__/EcgViewerPage.test.tsx` (replaced `as any` canvas mock cast with `as unknown as typeof HTMLCanvasElement.prototype.getContext`).
  - `frontend/src/pages/__tests__/UploadPage.test.tsx` (replaced `any` on `resolveUpload` / `createUpload` spy with `client.UploadCreateResponse`).
- **Verification Results (Post-Edit):**
  - `cd frontend; npm run lint`: **PASS** (`0` errors, `2` pre-existing `react-hooks/exhaustive-deps` warnings in `EcgViewerPage.tsx`).
  - `cd frontend; npm run build`: **PASS** (`122 modules transformed`, built in `3.13s`).
  - `cd frontend; npx vitest run`: **PASS** (`7` test files, `42` tests passed).

---

## 11. Step 7 Resolution Log — DEF-07 (Viewer Navigation & Upload Role Permissions)

- **Root Cause:**
  - `frontend/src/components/AppShell.tsx` listed `viewer` in `NAV` for `"Upload"` (`/`), and `UploadPage.tsx` / `UploadDetailPage.tsx` did not wrap `<RoleGate allow={["clinician", "admin"]}>`, even though backend `uploads.py` and `pdf_manifest.py` enforce `require_role("clinician", "admin")`. `LoginPage.tsx` also defaulted `viewer` logins to `/`.
- **Files Changed:**
  - `frontend/src/components/AppShell.tsx` (removed `"viewer"` from Upload nav item)
  - `frontend/src/pages/UploadPage.tsx` (wrapped in `<RoleGate allow={["clinician", "admin"]}>`)
  - `frontend/src/pages/UploadDetailPage.tsx` (wrapped in `<RoleGate allow={["clinician", "admin"]}>`)
  - `frontend/src/pages/LoginPage.tsx` (redirects `viewer` from default `"/"` to `"/ecg-viewer"`)
  - `frontend/src/components/__tests__/AppShell.test.tsx` (updated viewer nav expectation to `["ECG Viewer"]`)
  - `frontend/src/pages/__tests__/UploadPage.test.tsx` (added `viewer` access-denied & `admin` access test)
  - `frontend/src/pages/__tests__/UploadDetailPage.test.tsx` (set `clinician` role in `beforeEach`)
  - `backend/tests/test_report_export_and_history.py` (added `403` assertions for `viewer` on `POST /api/v1/uploads` and `GET /api/v1/uploads/{id}`)
- **Verification Results (Post-Edit):**
  - `cd frontend; npm run lint && npm run build && npx vitest run`: **Lint PASS** (`0` errors, `2` pre-existing warnings), **Build PASS** (`122 modules`), **Vitest PASS** (`7` test files, `43` tests passed).
  - `cd backend; ..\.venv\Scripts\python.exe -m pytest tests/test_report_export_and_history.py tests/test_security_rbac.py -v --tb=short`: `test_report_export_and_history.py` **5 passed**; `test_security_rbac.py` **3 setup errors** (`ConnectionRefusedError` to `localhost:5435/ecg_ctmt_test` because PostgreSQL is not running locally).

---

## 12. Step 8 Resolution Log — DEF-08 (Real ECG Viewer Integration)

- **Implementation Details:**
  - Extended `frontend/src/components/EcgCanvasViewer.tsx` with optional `extractedWaveform?: EcgWaveformResponse` and `compact?: boolean` props while preserving `data?: EcgSignalResponse` for the synthetic `/ecg-viewer` demo route:
    - Calibrated mode (`is_calibrated: true`): plots `x_values` (s) and `y_values` (mV) on 1mm/5mm ECG grid with 25/50 mm/s and 5/10/20 mm/mV controls, 1 mV calibration pulse, and `t (s) | V (mV)` crosshair tooltip.
    - Uncalibrated mode (`is_calibrated: false`): hides/omits Speed and Gain controls and calibration pulse, preserves raw pixel coordinates (`px`) without inventing seconds or mV, and displays `"Uncalibrated · raw pixel trace (px)"`.
    - Breaks stroke cleanly on `null` / non-finite waveform gaps (`started = false`).
    - Renders `"EXTRACTED ECG TRACE · PAGE N — CLINICIAN VERIFICATION REQUIRED"` watermark for uploaded traces (never `"SYNTHETIC RESEARCH DATA"`).
    - Added accessible `+`/`-` zoom buttons alongside wheel zoom, drag-to-pan, `Reset`, Paper/Monitor theme toggle, Fullscreen, and a click-to-measure **Measure** caliper tool (`Δt (ms) · ΔV (mV)` when calibrated, `Δx (px) · Δy (px)` when uncalibrated).
  - Updated `frontend/src/components/UploadExtractionPanel.tsx` (`ExtractedWaveformPlot`) to render `<EcgCanvasViewer extractedWaveform={waveform} compact />` in place of the static `<svg>`, preserving the lead selector, source-page preview + `source_page_box` overlay, gap count badge, and loading/empty/error states.
- **Files Changed:**
  - `frontend/src/components/EcgCanvasViewer.tsx`
  - `frontend/src/components/UploadExtractionPanel.tsx`
  - `frontend/src/components/__tests__/EcgCanvasViewer.test.tsx` (new)
- **Verification Results (Post-Edit):**
  - `cd frontend; npm run lint && npm run build && npx vitest run`: **Lint PASS** (`0` errors, `2` pre-existing warnings), **Build PASS** (`122 modules`, `2.27s`), **Vitest PASS** (`8` test files, `47` tests passed in `16.10s`, including 4 new `EcgCanvasViewer.test.tsx` tests).
  - `cd backend; ..\.venv\Scripts\python.exe -m pytest tests/test_ecg_api.py tests/test_phase12_lead_source_box.py -v --tb=short`: **15 passed** in `14.60s`.

---

## 13. Step 9 Resolution Log — DEF-09 (Windows / Docker Reliability)

- **Root Cause:**
  1. `backend/tests/test_deploy_tooling.py` (`SmokeAgainstStubTests.setUp`) registered `self.addCleanup(self.server.shutdown)` before `self.addCleanup(self.server.server_close)`. Because `unittest.TestCase.doCleanups()` executes cleanups in LIFO order, `server_close()` closed the listening socket handle while `serve_forever()` was still inside `selectors.select()`, causing Windows fatal exception `0xc0000008` (`STATUS_INVALID_HANDLE`) during `shutdown()`.
  2. `infra/docker-compose.yml` omitted `env_file: - ./backend.env` on `backend-migrate`, unlike `backend-api` and `celery-worker`.
  3. `infra/backend.env.example` set `PDF_MAX_PAGES=200`, diverging from `app/core/config.py` (`pdf_max_pages: int = 100`).
- **Files Changed:**
  - `backend/tests/test_deploy_tooling.py` (replaced dual `addCleanup` with a single `_stop_server()` cleanup that runs `shutdown()`, `thread.join(timeout=2.0)`, then `server_close()`)
  - `infra/docker-compose.yml` (added `env_file: - ./backend.env` to `backend-migrate`)
  - `infra/backend.env.example` (aligned `PDF_MAX_PAGES=100`)
- **Verification Results (Post-Edit):**
  - `cd backend; ..\.venv\Scripts\python.exe -m pytest tests/test_deploy_tooling.py -v --tb=short`: **26 passed, 9 subtests passed** in 13.23s (no crash).
  - `cd backend; ..\.venv\Scripts\python.exe -m pytest tests/test_cors_config.py tests/test_packaging.py tests/test_migration_merge.py tests/test_secret_policy.py tests/test_http_hardening.py -q --tb=short`: **47 passed, 12 skipped** in 9.76s (5 skipped for missing `setuptools`, 7 skipped for unreachable Postgres `localhost:5435`).
  - `yaml.safe_load` check on `infra/docker-compose.yml`: **PASS** (`backend-migrate env_file: ['./backend.env']`).
  - Live `docker compose` / PostgreSQL container startup: **UNVERIFIED** locally (Docker Desktop / `docker compose` plugin not running).

- **Remaining Open Defects:** None (all DEF-01 through DEF-09 resolved; DB-dependent and live Docker Compose checks remain unverified locally until Docker/PostgreSQL is started).

---

## 14. Phase 14B Verification Report

Verification-only phase (`CLINICAL_PREDICTIONS_ENABLED=false`, disposable `ecg_ctmt_test` database only, synthetic fixtures only; production `ecg_ctmt` untouched).

### 14.1 Environment & Docker Status
- **Docker Desktop / Docker Compose:** `dockerDesktopLinuxEngine` failed to stay running in this non-interactive environment (`open //./pipe/dockerDesktopLinuxEngine: The system cannot find the file specified`), and `docker compose` errored with `unknown shorthand flag: 'f'` because the Docker Desktop engine/plugin was not active. Live Docker Compose stack verification (Redis, Celery worker/Beat, MinIO, HAPI-FHIR, Nginx, containerized frontend/backend) remains **UNVERIFIED**.
- **PostgreSQL + pgvector Test Database:** Verified against a live disposable PostgreSQL 18 + `pgvector` test cluster (`stage_d_test`) in WSL2 `Ubuntu` on `localhost:5435/ecg_ctmt_test` (`ecg_app` / `ecg_app_dev_password`).

### 14.2 Alembic Migrations & Rollback Safety (`ecg_ctmt_test`)
- `alembic upgrade head`: Upgraded cleanly from `0001_initial` through `0015_stage_c_source_region (head)`.
- Schema verification: Confirmed `stage_c_ctmt_measurements.source_region` column (`jsonb`) present after upgrade.
- Rollback & re-upgrade verification:
  - `alembic downgrade 0014_study_adjudication`: Cleanly removed `stage_c_ctmt_measurements.source_region` (`[]`).
  - `alembic upgrade head`: Cleanly restored `0015_stage_c_source_region (head)` and `stage_c_ctmt_measurements.source_region`.

### 14.3 Frontend Verification
- `cd frontend; npm run lint && npm run build && npx vitest run`:
  - `eslint .`: **0 errors**, **2 pre-existing `react-hooks/exhaustive-deps` warnings** in `EcgViewerPage.tsx`.
  - `tsc -b && vite build`: **PASS** (122 modules built in `2.59s`).
  - `npx vitest run`: **8 test files, 47 tests passed** in `17.71s`.

### 14.4 Backend Verification (`ecg_ctmt_test` & Non-DB Suites)
1. **Core non-DB regression suite:**
   - `cd backend; ..\.venv\Scripts\python.exe -m pytest tests/test_deploy_tooling.py tests/test_cors_config.py tests/test_packaging.py tests/test_migration_merge.py tests/test_secret_policy.py tests/test_http_hardening.py tests/test_jwt_library.py tests/test_orchestration_state.py tests/test_report_export_and_history.py tests/test_ecg_api.py tests/test_printed_ecg.py tests/test_phase13c_ctmt_parsers.py tests/test_phase12_lead_source_box.py tests/ml_contracts -q --tb=short`
   - Result: **181 passed, 12 skipped, 0 failed, 9 subtests passed** in `70.45s` (5 skipped in `test_packaging.py` for missing `setuptools`; 7 skipped in `test_migration_merge.py` before WSL2 PostgreSQL keepalive was started).
2. **DB-backed Batch 1 (migrations, RBAC, security, worker, workflow, PDF manifest):**
   - `tests/test_migrations.py tests/test_migration_merge.py tests/test_review_hard_gate.py tests/test_security_rbac.py tests/test_phase3_security.py tests/test_password_security.py tests/test_worker_event_loops.py tests/test_phase6_workflow.py tests/test_pdf_manifest_api.py`
   - Result: **86 passed, 8 failed** in `289.31s`.
   - Failures observed:
     - `test_migration_merge.py` (7 DB tests failed: `test_fresh_database_reaches_merge_head_without_drift`, 5x `test_every_history_upgrades_to_the_same_schema`, `test_downgrade_behaviour`): lines 131, 144, and 156 still assert head == `0007_merge_phase5_phase7b` and `downgrade -1` error from the merge point, whereas head is now `0015_stage_c_source_region`.
     - `test_phase3_security.py::test_production_rejects_default_or_weak_secrets_without_echoing_them` (1 test failed): `_prod()` omits `patient_token_hmac_key` required by `Settings`.
3. **DB-backed Batch 2 (Stage A–H, Phase 13A/13B):**
   - `tests/test_phase11_stage_a.py` through `tests/test_phase11_stage_h.py`, `tests/test_phase13a_strict_inventory.py`, `tests/test_phase13b_adjudication.py`, `tests/test_phase13b_study_visits_api.py`
   - Result: **128 passed, 0 failed, 0 skipped** in `195.29s`.
4. **DB-backed Batch 3 (storage & multimodal inference integration):**
   - `tests/test_multimodal_inference_integration.py tests/test_storage_bucket_creation.py`
   - Result: **24 passed, 0 failed, 0 skipped** in `6.68s`.

### 14.5 End-to-End Synthetic PDF Workflow (`ecg_ctmt_test`)
- Executed synthetic workflow verification script against live `ecg_ctmt_test` (`e2e_phase14b.py`, exit code `0`, output: `E2E_WORKFLOW_OK b43c4ec6-6635-4f7a-a039-9c5d05f61968 f8daee99-4ace-44ac-a210-f38274fb2344 b79eab9541066bd59e6f5c1b44f6c9b4 pdf_pages= 1`):
  - `/healthz`: `200`; `/readyz`: `200` (or degraded/ok).
  - RBAC enforcement: viewer role received `403` on `POST /uploads`; clinician role received `201` on upload.
  - Processing pipeline: `_process_job` processed 2 pages, followed by `execute_stage_d_task` and `finalize_upload`.
  - Extraction & clinical prediction flag: `GET /extractions` confirmed `clinical_predictions_enabled: false`.
  - Review hard gate: unapproved `GET /export` returned `409`.
  - Draft report & approval: `GET /draft-reports/{id}` contained `Printed ECG (page 1): HR 72 bpm`; `POST /review` approved the report.
  - Export & history: `GET /export?format=json` returned `200`; `GET /export?format=pdf` returned `200` with a valid 1-page PDF verified via `pypdfium2`; `GET /draft-reports?status=all_approved` returned `total == 1`.
  - Audit logging: `GET /audit-log?action=draft_report.exported` returned 2 records (`json`, `pdf`).

### 14.6 Remaining Blockers & Unverified Items
1. **Docker Compose stack (UNVERIFIED):** Docker Desktop engine (`dockerDesktopLinuxEngine`) did not stay running in this environment, so live container orchestration and service health for Redis, Celery worker/Beat, MinIO, HAPI-FHIR, Nginx, and containerized frontend/backend remain unverified.
2. **Stale DB tests (8 failures):**
   - `backend/tests/test_migration_merge.py` (7 DB tests expecting `0007_merge_phase5_phase7b` instead of `0015_stage_c_source_region`).
   - `backend/tests/test_phase3_security.py::test_production_rejects_default_or_weak_secrets_without_echoing_them` (`_prod()` missing `patient_token_hmac_key`).
3. **Packaging test environment skips (5 skips):** `backend/tests/test_packaging.py` skipped 5 tests due to `setuptools` not being installed in `.venv`.

### 14.7 Phase 14B Final Verification Corrections
- **Database Test Fixes:**
  - `backend/tests/test_migration_merge.py`: Updated stale head expectations in `test_fresh_database_reaches_merge_head_without_drift`, `test_every_history_upgrades_to_the_same_schema`, and `test_downgrade_behaviour` to `CURRENT_HEAD` (`0015_stage_c_source_region`), and updated `test_downgrade_behaviour` to downgrade from `CURRENT_HEAD` to `MERGE` (`0007_merge_phase5_phase7b`) before asserting `downgrade -1` fails at the merge point and preserving all ancestry/branch/schema-snapshot checks.
  - `backend/tests/test_phase3_security.py`: Added a valid `patient_token_hmac_key` to `_prod()` so `test_production_rejects_default_or_weak_secrets_without_echoing_them` tests production secret guards without weakening assertions.
- **Packaging Fix:**
  - Upgraded `setuptools` in `.venv` (`.\.venv\Scripts\python.exe -m pip install --upgrade "setuptools>=68.0"` -> `setuptools-84.2.1` installed; `.venv` previously had `65.5.0` without `bdist_wheel`).
  - Updated `backend/tests/test_packaging.py` (`test_modules_import_from_the_wheel_alone`) to preserve `SYSTEMROOT` (when present in `os.environ`) alongside `PYTHONPATH` and `PATH` in the isolated subprocess environment so Windows Winsock (`import _overlapped` inside `asyncio`) initializes instead of raising `WinError 10106`.
- **Re-Verification Results (Post-Fix):**
  - `cd backend; ..\.venv\Scripts\python.exe -m pytest tests/test_packaging.py -v --tb=short`: **7 passed, 0 skipped, 0 failed** in `6.30s`.
  - `cd backend; $env:TEST_DATABASE_URL="postgresql+asyncpg://ecg_app:ecg_app_dev_password@localhost:5435/ecg_ctmt_test"; $env:DATABASE_URL="postgresql+asyncpg://ecg_app:ecg_app_dev_password@localhost:5435/ecg_ctmt_test"; ..\.venv\Scripts\python.exe -m pytest tests/test_migration_merge.py tests/test_phase3_security.py -v --tb=short`: **20 passed, 0 skipped, 0 failed** in `61.62s`.
  - **DB-backed Batch 1:** `cd backend; $env:TEST_DATABASE_URL="postgresql+asyncpg://ecg_app:ecg_app_dev_password@localhost:5435/ecg_ctmt_test"; $env:DATABASE_URL="postgresql+asyncpg://ecg_app:ecg_app_dev_password@localhost:5435/ecg_ctmt_test"; ..\.venv\Scripts\python.exe -m pytest tests/test_migrations.py tests/test_migration_merge.py tests/test_review_hard_gate.py tests/test_security_rbac.py tests/test_phase3_security.py tests/test_password_security.py tests/test_worker_event_loops.py tests/test_phase6_workflow.py tests/test_pdf_manifest_api.py -q --tb=short`: **94 passed, 0 skipped, 0 failed** in `358.32s`.
  - **Phase 11 & Phase 13A–13B:** `cd backend; $env:TEST_DATABASE_URL="postgresql+asyncpg://ecg_app:ecg_app_dev_password@localhost:5435/ecg_ctmt_test"; $env:DATABASE_URL="postgresql+asyncpg://ecg_app:ecg_app_dev_password@localhost:5435/ecg_ctmt_test"; ..\.venv\Scripts\python.exe -m pytest tests/test_phase11_stage_a.py tests/test_phase11_stage_b.py tests/test_phase11_stage_c.py tests/test_phase11_stage_d.py tests/test_phase11_stage_e1.py tests/test_phase11_stage_e2.py tests/test_phase11_stage_f.py tests/test_phase11_stage_g.py tests/test_phase11_stage_h.py tests/test_phase13a_strict_inventory.py tests/test_phase13b_adjudication.py tests/test_phase13b_study_visits_api.py -q --tb=short`: **128 passed, 0 skipped, 0 failed** in `416.36s`.
  - **Frontend:** `cd frontend; npm run lint && npm run build && npx vitest run`: `eslint .` (**0 errors, 2 pre-existing warnings** in `EcgViewerPage.tsx`), `tsc -b && vite build` (**PASS**, 122 modules in `6.65s`), `npx vitest run` (**8 test files, 47 tests passed** in `26.16s`).
- **Docker Compose Status (Still Unverified):**
  - `docker info --format "{{.ServerVersion}}"` failed with: `failed to connect to the docker API at npipe:////./pipe/dockerDesktopLinuxEngine; check if the path is correct and if the daemon is running: open //./pipe/dockerDesktopLinuxEngine: The system cannot find the file specified.`
  - **Required manual verification:** Start Docker Desktop manually in an interactive Windows session, then validate and start the disposable stack in `infra/docker-compose.yml` (checking `/healthz`, `/readyz`, Celery worker/Beat, Redis, MinIO, frontend access, and synthetic PDF upload/review/export against a disposable database).

---

## 15. Phase 14B Closure & Readiness Distinction

### 15.1 Closure Summary
- **Phase 14A Defects (`DEF-01` through `DEF-09`):** All **9 defects resolved** and verified.
- **Final Phase 14B Verification Totals (Software-Level, `ecg_ctmt_test` + Synthetic Fixtures):**
  - **Alembic Migrations & Rollback (`ecg_ctmt_test`):** `0001_initial` → `0015_stage_c_source_region (head)` verified; downgrade to `0014_study_adjudication` and re-upgrade to `head` verified.
  - **Core Non-DB Backend Suite:** **181 passed, 12 skipped, 0 failed, 9 subtests passed** in `70.45s` (prior to `setuptools` / `SYSTEMROOT` fix and WSL2 Postgres connection; subsequently both packaging and DB-merge suites passed 100%).
  - **Packaging (`tests/test_packaging.py`):** **7 passed, 0 skipped, 0 failed** in `6.30s`.
  - **Migration Merge & Phase 3 Security (`tests/test_migration_merge.py tests/test_phase3_security.py`):** **20 passed, 0 skipped, 0 failed** in `61.62s`.
  - **DB-Backed Batch 1 (`tests/test_migrations.py`, `test_migration_merge.py`, `test_review_hard_gate.py`, `test_security_rbac.py`, `test_phase3_security.py`, `test_password_security.py`, `test_worker_event_loops.py`, `test_phase6_workflow.py`, `test_pdf_manifest_api.py`):** **94 passed, 0 skipped, 0 failed** in `358.32s`.
  - **DB-Backed Batch 2 (Phase 11 Stage A–H & Phase 13A–13B):** **128 passed, 0 skipped, 0 failed** in `416.36s`.
  - **DB-Backed Batch 3 (`test_multimodal_inference_integration.py`, `test_storage_bucket_creation.py`):** **24 passed, 0 skipped, 0 failed** in `6.68s`.
  - **End-to-End Synthetic PDF Workflow (`ecg_ctmt_test`):** **PASS** (viewer `403`, clinician `201`, `_process_job`, `execute_stage_d_task`, `finalize_upload`, `clinical_predictions_enabled: false`, `409` unapproved export gate, `POST /review` approval, JSON + 1-page PDF export `200`, `draft-reports?status=all_approved`, `audit_log` `draft_report.exported`).
  - **Frontend (`npm run lint && npm run build && npx vitest run`):** `eslint .` (**0 errors**, 2 pre-existing warnings), `tsc -b && vite build` (**PASS**, 122 modules in `6.65s`), `npx vitest run` (**8 test files, 47 tests passed** in `26.16s`).
- **Software-Level Verification Status:** **APPROVED**
- **Docker Compose Deployment Verification Status *(at Phase 14B)*:** **OPEN / UNVERIFIED** *(Superseded: dev Compose verified in Phases 15D–15E; prod-target HTTPS/Nginx Compose verified in Phase 15F-R)*.

### 15.2 Readiness Distinction *(Snapshot at Phase 14B; Superseded by Phase 15G Matrix)*

| Dimension | Status (at Phase 14B) | Basis / Constraints |
|---|---|---|
| **Report-summary software verification** | **Approved** | Verified against disposable `ecg_ctmt_test` PostgreSQL 18 + `pgvector` and synthetic fixtures across backend, migrations, RBAC, export, E2E workflow, and frontend build/lint/Vitest. |
| **Docker deployment verification** | **Pending (at Phase 14B) → Closed in Phases 15D–15F-R** | At Phase 14B, Docker Desktop was unavailable; subsequently verified live in Phases 15D–15E (dev Compose + MLflow) and Phase 15F-R (prod-target HTTPS/Nginx Compose). |
| **Clinical prediction readiness** | **Not established** | Out of scope; `CLINICAL_PREDICTIONS_ENABLED=false` enforced across config, API, and tests; no Phase 13D / clinical training or prediction activation performed. |
| **Regulatory clearance** | **Not established** | Non-clinical synthetic verification only; no clinical validation, diagnostic accuracy claims, or regulatory submissions made. |

---

## 16. Phase 15 Proposal *(Historical Planning — Executed in Phases 15A–15F-R)*

### 16.1 Separate Deployment Gate: Live Docker Compose Verification — **[Closed in Phases 15C–15F-R]**
- **Scope:** Validate `infra/docker-compose.yml` end-to-end in an interactive environment with Docker Desktop / Linux Docker Engine running using disposable containers/volumes only (`ecg_ctmt_test`, `CLINICAL_PREDICTIONS_ENABLED=false`).
- **Checklist:**
  1. `docker compose -f infra/docker-compose.yml config` validation.
  2. Clean startup of `postgres`, `redis`, `minio`, `backend-migrate`, `backend-api`, `celery-worker`, `celery-beat`, and `frontend`.
  3. Live HTTP verification of `/healthz`, `/readyz`, MinIO bucket initialization, Celery task execution, and synthetic PDF upload → extraction → clinician review → JSON/PDF export through Nginx/frontend.

### 16.2 Highest-Priority Product Readiness Work (Phase 15)
1. **Frontend CTMT `source_region` Bounding-Box Overlay (`DEF-04` UI completion) — [Closed in Phase 15A]:**
   - Backend persistence (`0015_stage_c_source_region`) and API exposure (`StageCCtmtMeasurementRead.source_region`, `draft_report_detail()`) are already in place.
   - Wire `CtmtMeasurementRow` / `PageDetailDrawer` in `UploadExtractionPanel.tsx` to render normalized `[x0, y0, x1, y1]` bounding-box highlights on the referenced CTMT page preview (mirroring `data-testid="lead-region-overlay"` for ECG leads), handling legacy `null` `source_region` values gracefully.
2. **Remaining Non-Blocking Product & Hygiene Gaps:**
   - **Frontend lint/test cleanliness:** Resolve the 2 pre-existing `react-hooks/exhaustive-deps` warnings in `frontend/src/pages/EcgViewerPage.tsx` and wrap async state updates / canvas context mocks in `EcgViewerPage.test.tsx` to eliminate `act(...)` / `HTMLCanvasElement.getContext` stderr noise.
   - **Backend framework deprecation cleanup:** Replace deprecated `HTTP_422_UNPROCESSABLE_ENTITY` references (`uploads.py`, `study_adjudication.py`) with `HTTP_422_UNPROCESSABLE_CONTENT`, and set `path_separator = os` in `backend/alembic.ini`.
   - **EMR / FHIR Integration Scope Note:** `POST /api/v1/fhir/push/{id}` (`push_service.py`) remains a stub FHIR Bundle builder with no live EMR integration; keep documented as out-of-scope unless EMR integration is explicitly scheduled.

---

## 17. Phase 15A Resolution Log — CTMT Source Region UI Completion

- **Implementation Details:**
  - `frontend/src/api/pdfManifest.ts`: Added `source_region?: number[] | null` to `StageCCtmtMeasurement`, added `NormalizedSourceBox` and `SourcePageHighlight` interfaces, and exported `parseNormalizedSourceRegion()` to validate finite `[x0, y0, x1, y1]` coordinates within `[0, 1]` with positive area (`x1 > x0`, `y1 > y0`), returning `null` for `null`, missing, or invalid inputs.
  - `frontend/src/components/UploadExtractionPanel.tsx`: Updated `CtmtMeasurementRow` and `UploadExtractionPanel` `onOpenSourcePage` callback to pass `SourcePageHighlight` (`label`, `status`, `sourceRegion`) when clicking a CTMT measurement's source page button (`Page N · region` when valid coordinates are present, `Page N` otherwise).
  - `frontend/src/pages/UploadDetailPage.tsx`: Updated `sourcePageTarget` and `PageDetailDrawer` to accept `highlight?: SourcePageHighlight`. When a valid `sourceRegion` is present, `PageDetailDrawer` renders `data-testid="ctmt-region-overlay"` positioned with normalized percentages over the page preview alongside a `"Show extraction region"` toggle (reusing the `lead-region-overlay` pattern). When `highlight.sourceRegion` is `null` (legacy `null`, missing, or invalid coordinates), no overlay is rendered and an informational message (`Source region coordinates unavailable for <label>.`) is displayed.
  - `frontend/src/pages/__tests__/UploadDetailPage.test.tsx`: Added 3 tests covering valid normalized `source_region` highlighting & toggle, legacy `null` `source_region` fallback, and invalid `source_region` coordinates (out-of-bounds, inverted, wrong length).
- **Files Changed:**
  - `frontend/src/api/pdfManifest.ts`
  - `frontend/src/components/UploadExtractionPanel.tsx`
  - `frontend/src/pages/UploadDetailPage.tsx`
  - `frontend/src/pages/__tests__/UploadDetailPage.test.tsx`
- **Verification Results (`cd frontend; npm run lint && npm run build && npx vitest run`):**
  - `eslint .`: **0 errors**, **2 pre-existing `react-hooks/exhaustive-deps` warnings** in `EcgViewerPage.tsx`.
  - `tsc -b && vite build`: **PASS** (`122` modules transformed in `2.47s`).
  - `npx vitest run`: **8 test files, 50 tests passed** in `16.84s` (`UploadDetailPage.test.tsx`: `19` passed).
- **Open Deployment Gate:** Docker Compose live verification (`infra/docker-compose.yml`) remains **OPEN / UNVERIFIED** as a separate deployment gate.

---

## 18. Phase 15B — Docker Compose Deployment Verification

- **Docker Deployment Status:** **UNVERIFIED** (Docker Engine unavailable in this non-interactive environment; no containers built or started, no production `ecg_ctmt` touched).

### 18.1 Commands & Execution Results
1. `docker version; docker info --format "{{.ServerVersion}}"; docker compose version`:
   - Docker Client `29.7.2` and `Docker Compose version v5.4.0` installed.
   - Docker Engine connection failed: `failed to connect to the docker API at npipe:////./pipe/dockerDesktopLinuxEngine; check if the path is correct and if the daemon is running: open //./pipe/dockerDesktopLinuxEngine: The system cannot find the file specified.`
2. `docker compose -f infra/docker-compose.yml config --quiet`:
   - Exit code `0` (Compose YAML syntax valid; emitted warning: `the attribute 'version' is obsolete, it will be ignored`).

### 18.2 Service Verification Status
| Service | Config / Image / Build Target | Live Status | Notes |
|---|---|---|---|
| `postgres` | `pgvector/pgvector:pg16`, healthcheck `pg_isready` | **UNVERIFIED** | Not started (`dockerDesktopLinuxEngine` unavailable). |
| `redis` | `redis:7-alpine`, healthcheck `redis-cli ping` | **UNVERIFIED** | Not started. |
| `minio` | `pgsty/silo` (pinned sha256), healthcheck `/minio/health/live` | **UNVERIFIED** | Not started. |
| `backend-migrate` | `../backend/Dockerfile` (`target: dev`), `alembic upgrade head`, `env_file: ./backend.env` | **UNVERIFIED** | Not started. |
| `backend-api` | `../backend/Dockerfile` (`target: dev`), `uvicorn`, depends on `postgres`/`redis`/`minio`/`backend-migrate` | **UNVERIFIED** | Not started. |
| `celery-worker` | `../backend/Dockerfile` (`target: dev`), `celery worker -B` | **UNVERIFIED** | Not started; no `healthcheck` in `infra/docker-compose.yml`. |
| `frontend` | `../frontend/Dockerfile` (`target: dev`), port `5173` | **UNVERIFIED** | Not started. |
| `hapi-fhir` | `hapiproject/hapi:latest`, port `8080` | **UNVERIFIED** | Not started; no `healthcheck`. |
| `mlflow` | `ghcr.io/mlflow/mlflow:latest`, port `5001:5000` | **UNVERIFIED** | Not started; no `healthcheck`. |
| `nginx` (prod/staging) | `frontend/Dockerfile` (`target: production`), `infra/nginx-staging.conf` | **UNVERIFIED** | Not started. |

### 18.3 Deployment Blockers, Static Audit Findings & Recommended Fixes
1. **Primary Blocker — Docker Engine Unavailable:** `dockerDesktopLinuxEngine` pipe is not running in this non-interactive session.
   - **Recommended Fix:** Start Docker Desktop in an interactive Windows session (or run on a Linux CI/staging host with Docker Engine active) and run `docker compose -p ecg_ctmt_phase15b -f infra/docker-compose.yml up -d --build` with a disposable database (`ecg_ctmt_test`, `CLINICAL_PREDICTIONS_ENABLED=false`).
2. **Missing `PATIENT_TOKEN_HMAC_KEY` in `infra/docker-compose.prod-test.yml` & `infra/backend.env.example`:**
   - `app/core/config.py` (`secret_problems`) requires `patient_token_hmac_key` when `ENVIRONMENT` is `staging` or `production`, but `x-backend-env` in `infra/docker-compose.prod-test.yml` (`ENVIRONMENT: production`) and `infra/backend.env.example` omit `PATIENT_TOKEN_HMAC_KEY`.
   - **Recommended Fix:** Add `PATIENT_TOKEN_HMAC_KEY` to `infra/docker-compose.prod-test.yml` (`x-backend-env`) and document it in `infra/backend.env.example`.
3. **Minor Compose Hardening (`infra/docker-compose.yml`):**
   - Remove obsolete `version: "3.9"` attribute.
   - Update `celery-worker` `depends_on` to wait on `postgres`/`redis`/`minio` (`service_healthy`) and `backend-migrate` (`service_completed_successfully`), and add a `celery inspect ping` healthcheck matching `infra/docker-compose.prod-test.yml`.

### 18.4 Files Changed
- `docs/PHASE14A_REPORT_SUMMARY_READINESS_AUDIT.md` (Phase 15B audit results appended; no application or Compose files modified).

---

## 19. Phase 15C — Docker Configuration Hardening

- **Changes Implemented:**
  - `infra/docker-compose.prod-test.yml`: Added `PATIENT_TOKEN_HMAC_KEY: ${PT_HMAC_KEY:?set PT_HMAC_KEY}` to `x-backend-env` (environment-variable injection; no hardcoded secrets).
  - `infra/backend.env.example`: Added `PATIENT_TOKEN_HMAC_KEY=<generate: >=32 random characters>` template entry.
  - `infra/docker-compose.yml`:
    - Removed obsolete `version: "3.9"`.
    - Updated `celery-worker` `depends_on` to wait for `postgres`, `redis`, and `minio` (`condition: service_healthy`) and `backend-migrate` (`condition: service_completed_successfully`).
    - Added `celery-worker` `healthcheck` using `celery -A app.core.celery_app inspect ping -d celery@$$HOSTNAME --timeout 5 | grep -q pong`.
- **Verification Results:**
  - `docker compose -f infra/docker-compose.yml config --quiet`: Exit code `0` (clean, no obsolete `version` warning).
  - `docker compose -f infra/docker-compose.prod-test.yml config --quiet` (with placeholder `PT_*` env vars): Exit code `0`.
  - Python `yaml.safe_load` & env-reference check on `infra/docker-compose.yml` and `infra/docker-compose.prod-test.yml`: `YAML_AND_ENV_OK`.
  - `cd backend; ..\.venv\Scripts\python.exe -m pytest tests/test_deploy_tooling.py tests/test_secret_policy.py tests/test_cors_config.py -v --tb=short`: **50 passed, 9 subtests passed** in `11.68s` (including `test_every_template_value_in_the_repo_is_rejected`).
- **Docker Runtime Status:** Still **UNVERIFIED** (`dockerDesktopLinuxEngine` pipe unavailable in this non-interactive environment; no containers started).

---

## 20. Phase 15D — Live Docker Compose Verification (Completed on Disposable `ecg_ctmt_phase15d` Stack)

- **Configuration & Isolation:** Used disposable Compose project `ecg_ctmt_phase15d` with `ecg_ctmt_test`, `CLINICAL_PREDICTIONS_ENABLED=false`, isolated `ecg_ctmt_phase15d_*` volumes, and non-conflicting host ports (`25435`, `26379`, `29000/29001`, `28080`, `28001`, `25001`, `25173`). Production `ecg_ctmt` and existing `infra_*` volumes were not touched.
- **Verified Successfully:**
  - **Docker Engine & Compose:** `docker info --format "{{.ServerVersion}}"` -> `29.7.2`; `config --quiet` -> exit `0`; `up -d --no-build` -> exit `0`.
  - **Infrastructure & App Services:** `postgres` (`Up (healthy)`), `redis` (`Up (healthy)`), `minio` (`Up (healthy)`), `backend-migrate` (`Exited (0)`, Alembic `0001_initial` → `0015_stage_c_source_region (head)`), `celery-worker` (`Up (healthy)`, `celery@f179f0387bbd: OK pong`), `backend-api` (`/healthz` `200`, `/readyz` `200` with `database`, `redis`, `object_storage` all `ok: true`), `frontend` (`http://127.0.0.1:25173/` `200`), and `hapi-fhir` (`http://127.0.0.1:28080/fhir/metadata` `200`).
  - **Containerized Synthetic ECG + CTMT PDF E2E (`e2e_phase15d_docker.py`):**
    - Output: `DOCKER_E2E_OK upload_id=18189541-31d3-400d-a825-d272a880ce74 draft_id=31edac0b-160e-41d1-92b5-635664ab8fcf state=awaiting_clinician_review pdf_pages=5 ecg_status=ready ecg_leads=13 ctmt_status=ready ctmt_meas=162 audit_exports=4`.
    - Verified viewer `403` on `POST /uploads`, clinician `201` upload, async Celery + MinIO + PostgreSQL processing, Stage B (`13` leads) & Stage C (`162` measurements) persistence, `clinical_predictions_enabled: false`, `409` unapproved export hard gate, `POST /review` approval, JSON (`200`) and 5-page PDF (`200`, verified with `pypdfium2`) exports, `draft-reports?status=all_approved`, and `audit_log` (`draft_report.exported`).
  - **Logs & Restart Recovery:**
    - `backend-api` and `celery-worker` logs showed zero startup errors, zero failed tasks, `classification.skipped_predictions_disabled`, and single `upload.draft_created`.
    - After `docker compose ... restart backend-api celery-worker`: `/healthz` `200`, `/readyz` `200`, `celery inspect ping` `pong`, `draft_report_id=31edac0b-160e-41d1-92b5-635664ab8fcf`, `attempts=[1, 1]` (no duplicate processing or duplicate draft reports).
- **Failed:**
  - `mlflow` (`ghcr.io/mlflow/mlflow:latest`): `Exited (1)` on startup.
    - **Root Cause (from `logs mlflow`):** Newer MLflow rejects the filesystem tracking backend (`--backend-store-uri /mlflow_data`) with `MlflowException: The filesystem tracking backend (e.g., './mlruns') is in maintenance mode... If the filesystem backend is required for your workflow, set MLFLOW_ALLOW_FILE_STORE=true to opt out of this exception.`
    - **Proposed Minimal Fix:** Pin the `mlflow` image tag in `infra/docker-compose.yml` and either set `MLFLOW_ALLOW_FILE_STORE: "true"` or switch `--backend-store-uri` to `sqlite:////mlflow_data/mlflow.db`.
- **Not Executed / Out of Scope of Dev Compose:**
  - `frontend/Dockerfile` `production` (Nginx) / `infra/docker-compose.prod-test.yml` was not executed in this dev Compose verification.
- **Deployment Readiness Assessment:** Report-summary core stack (`postgres`, `redis`, `minio`, `backend-migrate`, `backend-api`, `celery-worker`, `frontend`, `hapi-fhir`) is verified live on disposable `ecg_ctmt_test`; `mlflow` startup failure in `infra/docker-compose.yml` and production-target Nginx Compose (`docker-compose.prod-test.yml`) remain open before claiming full-stack Compose readiness.

---

## 21. Phase 15E — MLflow Fix and Verification

- **Verdict:** **PASS**
- **Root Cause:** `ghcr.io/mlflow/mlflow:latest` (version `3.18.0`) rejects the filesystem tracking backend (`--backend-store-uri /mlflow_data`) with `MlflowException: The filesystem tracking backend (e.g., './mlruns') is in maintenance mode...`.
- **Configuration Changes (`infra/docker-compose.yml`):**
  - Pinned image to `ghcr.io/mlflow/mlflow:v3.18.0` (`sha256:257204c77980b0f3450a26eb6089e487603fcdd4509529eadaf88f90669f5c13`).
  - Replaced filesystem backend with persistent SQLite: `--backend-store-uri sqlite:////mlflow_data/mlflow.db` and `--default-artifact-root /mlflow_data/artifacts`, backed by persistent volume `mlflow_data:/mlflow_data`.
  - Added Python `urllib.request` `healthcheck` polling `http://127.0.0.1:5000/health` (since `curl` is not installed in the MLflow image).
- **Verification Results (Disposable `ecg_ctmt_phase15d` Stack, `CLINICAL_PREDICTIONS_ENABLED=false`):**
  - `docker compose -p ecg_ctmt_phase15d -f infra/docker-compose.yml -f <phase15d-override> config --quiet`: Exit code `0`.
  - `cd backend; ..\.venv\Scripts\python.exe -m pytest tests/test_deploy_tooling.py -q --tb=short`: **26 passed, 9 subtests passed** in `22.22s`.
  - `MLFLOW_HEALTH`: `200 OK` (`http://127.0.0.1:25001/health`).
  - SQLite database created at `/mlflow_data/mlflow.db` (`1008K`).
  - Created experiment `phase15e-verify-exp` (`experiment_id=1`) and run `9feea6a997c1437e91188b440e68b8bf` via MLflow REST API.
  - Restarted `mlflow`: container reached `Up ... (healthy)`, `/health` returned `200 OK`, and both `phase15e-verify-exp` and run `9feea6a997c1437e91188b440e68b8bf` persisted (`PERSISTED_AFTER_RESTART_OK`); volume `ecg_ctmt_phase15d_mlflow_data` remained intact.
  - Existing services verified healthy: `postgres`, `redis`, `minio`, `celery-worker` (`celery@f179f0387bbd: OK pong`), `backend-api` (`/healthz` `200`, `/readyz` `200`), `frontend` (`200`), `hapi-fhir` (`200`), `backend-migrate` (`Exited (0)`).
- **Remaining Deployment Blockers:** Production-target Nginx / production-image Compose verification ([`infra/docker-compose.prod-test.yml`](infra/docker-compose.prod-test.yml)) has not yet been executed.

---

## 22. Phase 15F — Production-Target Docker and Nginx Verification

- **Verdict:** **FAIL** (Frontend production Nginx image and infrastructure passed; `ecg-backend:ci` production image failed in `celery-worker` due to missing packages in `backend/Dockerfile.prod`, and `backend-api` refused HTTP CORS origin under `ENVIRONMENT=production`).
- **Configuration & Build Results (Isolated `ecg_ctmt_phase15f` Project, `ecg_ctmt_test`, `CLINICAL_PREDICTIONS_ENABLED=false`):**
  - `docker compose -f infra/docker-compose.prod-test.yml config --quiet` (with ephemeral `PT_*` env vars including `PT_HMAC_KEY`): Exit code `0`.
  - `docker compose -p ecg_ctmt_phase15f -f infra/docker-compose.prod-test.yml -f <phase15f-override> up -d --build postgres redis minio backend-migrate backend-api celery-worker frontend`: Built `ecg-backend:ci` and `ecg-frontend:ci` in `2m45s`, exit code `0`.
- **Container Health Results:**
  - `postgres` (`pgvector/pgvector:pg16`): **Up (healthy)**
  - `redis` (`redis:7-alpine`): **Up (healthy)**
  - `minio` (`pgsty/silo`): **Up (healthy)**
  - `backend-migrate` (`ecg-backend:ci`): **Exited (0)**
  - `frontend` (`ecg-frontend:ci`, `nginxinc/nginx-unprivileged:stable-alpine`, uid `101`): **Up (healthy)**
  - `backend-api` (`ecg-backend:ci`): **Exited (1)** (`HttpPolicyError: CORS_ALLOWED_ORIGINS must use https outside the dev environment`)
  - `celery-worker` (`ecg-backend:ci`): **Exited (1)** (`ModuleNotFoundError: No module named 'digitization'`)
  - `tls-proxy`: Not started (requires CI-generated `./tls/cert.pem` and `./tls/key.pem`).
- **Nginx & Frontend Static Verification (`http://127.0.0.1:38080/`):**
  - `GET /` -> `200`; `GET /reports` (SPA fallback) -> `200`.
  - Static assets `/assets/index-ClXSCJRV.js` and `/assets/index-Dxz8cI9N.css` -> `200`; JS bundle contains `http://localhost:38000/api/v1` and does **not** contain `localhost:8001`.
  - Security headers verified: `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, `Content-Security-Policy` includes `connect-src 'self' http://localhost:38000`.
- **Security Findings:**
  - Secrets are environment-injected (`PT_*`) with no hardcoded values; `PATIENT_TOKEN_HMAC_KEY` is required by `infra/docker-compose.prod-test.yml`.
  - `app/core/http_policy.py` strictly rejected `http://` in `CORS_ALLOWED_ORIGINS` under `ENVIRONMENT=production`.
- **Blocked / Not Executed (due to `backend-api` & `celery-worker` exit):**
  - Live `/healthz`, `/readyz`, RBAC, PDF upload, clinician review, JSON/PDF export, and MLflow checks on the `prod-test` stack could not execute.
- **Root Causes & Remaining Blockers:**
  1. **`backend/Dockerfile.prod` missing `digitization` and `ctmt_extraction` packages:** Lines 16–19 copy only `app ./app` before `pip install .`, omitting `COPY digitization ./digitization` and `COPY ctmt_extraction ./ctmt_extraction` (required by `pyproject.toml` and `pdf_pipeline_worker.py`).
  2. **TLS / HTTPS CORS requirement for `prod-test`:** Under `ENVIRONMENT=production`, `backend-api` requires `https://` in `CORS_ALLOWED_ORIGINS` (requires self-signed `./tls/cert.pem` + `./tls/key.pem` and `tls-proxy` on `8443` to run the full `prod-test` stack).

---

## 23. Phase 15F-R — Production Docker Remediation and Re-verification

- **Verdict:** **PASS**
- **Root Causes Resolved:**
  1. `backend/Dockerfile.prod` copied only `app ./app` before `pip install .`, omitting `digitization` and `ctmt_extraction` (required by `pyproject.toml` package discovery and `pdf_pipeline_worker.py`). Added `COPY digitization ./digitization` and `COPY ctmt_extraction ./ctmt_extraction` in the `build` stage.
  2. Under `ENVIRONMENT=production`, `app/core/http_policy.py` enforces `https://` in `CORS_ALLOWED_ORIGINS`. Generated ephemeral self-signed TLS certs in scratch (`tls_phase15f/`, outside tracked source files) and configured isolated `tls-proxy` (`https://localhost:38443`) + `frontend` (`VITE_API_BASE_URL=https://localhost:38443/api/v1`, `API_ORIGIN=https://localhost:38443`) + `CORS_ALLOWED_ORIGINS=https://localhost:38443`.
- **Files Changed:**
  - `backend/Dockerfile.prod` (added `COPY digitization ./digitization` and `COPY ctmt_extraction ./ctmt_extraction`).
- **Docker Build, Imports & Container Health (`ecg_ctmt_phase15f`, `ecg_ctmt_test`, `CLINICAL_PREDICTIONS_ENABLED=false`):**
  - `docker compose -p ecg_ctmt_phase15f -f infra/docker-compose.prod-test.yml -f <phase15f-override> up -d --build ...`: Built `ecg-backend:ci` & `ecg-frontend:ci` in `1m50s`, exit code `0`.
  - `docker exec ecg_ctmt_phase15f-backend-api-1 python -c "import digitization, ctmt_extraction, app; ..."`: `IMPORTS_OK digitization ctmt_extraction app`.
  - Container health (`ps -a`): `postgres` (`healthy`), `redis` (`healthy`), `minio` (`healthy`), `backend-migrate` (`Exited (0)`), `backend-api` (`healthy`), `celery-worker` (`healthy`, `celery@1781bd6ef450: OK pong`), `frontend` (`healthy`), `tls-proxy` (`healthy`).
  - `MLFLOW_HEALTH`: `200 OK` (`http://127.0.0.1:25001/health`).
- **HTTPS, Nginx, CSP, CORS & E2E Workflow (`https://localhost:38443`):**
  - `HTTPS_NGINX_CORS_OK`: `/healthz` (`200`), `/readyz` (`200`, `database`/`redis`/`object_storage` `ok: true`), `/` (`200`, `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, CSP includes `https://localhost:38443`), static assets `/assets/index-kRhke19_.js` & `/assets/index-Dxz8cI9N.css` (`200`, JS contains `https://localhost:38443/api/v1` and omits `localhost:8001`), CORS allows `https://localhost:38443` and rejects `http://evil.example`.
  - `e2e_phase15f_https.py`: `HTTPS_PROD_E2E_OK upload_id=b535fad6-4cff-45e4-80ea-9951a7289363 draft_id=3056d3b3-1921-4e70-91fe-6e04790b7c20 state=awaiting_clinician_review pdf_pages=5 ecg_status=ready ecg_leads=13 ctmt_status=ready ctmt_meas=162 audit_exports=2` (viewer `403`, clinician `201`, async Celery/MinIO/Postgres extraction, `clinical_predictions_enabled: false`, `409` unapproved export gate, `POST /review` approval, JSON + 5-page PDF export `200`, `draft-reports?status=all_approved`, `audit_log`).
- **Remaining Blockers:** None for software/report-summary deployment verification (`CLINICAL_PREDICTIONS_ENABLED=false`). Clinical prediction readiness and regulatory clearance remain out of scope / not established.

---

## 24. Phase 15G Closure Reference

- Phase 15G Final Software Release Readiness Audit & Phase Closure completed in [`docs/PHASE15G_FINAL_RELEASE_READINESS_AUDIT.md`](PHASE15G_FINAL_RELEASE_READINESS_AUDIT.md).
- **Summary Verdicts:**
  - Report-summary software readiness: **PASS (with minor hygiene items)**
  - Actual public production deployment readiness: **FAIL / NOT VERIFIED** (local load testing and remediations completed in Phase 16A; CI/CD, cloud/TLS automation, backup/DR drills, and monitoring pending in Phase 16B)
  - Clinical prediction readiness: **NOT ESTABLISHED** (`CLINICAL_PREDICTIONS_ENABLED=false`)
  - Regulatory clearance: **NOT ESTABLISHED**













