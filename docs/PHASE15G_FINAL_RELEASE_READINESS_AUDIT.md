# Phase 15G — Final Software Release Readiness Audit & Phase Closure

**Date:** 2026-12-31  
**Product:** CardioInsight AI (working product name) — ECG + CTMT AI Platform  
**Scope:** End-to-end software, deployment, extraction, security, operations, and clinical/ML readiness audit following Phase 15F-R (`CLINICAL_PREDICTIONS_ENABLED=false`).  
**Disclaimer:** All runtime and extraction verifications to date used **synthetic/non-clinical fixtures** and disposable test databases (`ecg_ctmt_test`). Production `ecg_ctmt` was never accessed or modified. This audit makes **no** claim of clinical accuracy, clinical readiness, or regulatory clearance.

---

## 1. Executive Summary & Overall Verdict

Across Phases 14A–15F-R, the CardioInsight AI report-summary platform achieved **software-level and containerized deployment verification** on synthetic fixtures:
- All 9 Phase 14A defects (`DEF-01` through `DEF-09`) are resolved.
- Frontend CTMT `source_region` bounding-box visualization (`Phase 15A`), Docker Compose hardening (`Phase 15C`), live dev Compose E2E (`Phase 15D`), pinned MLflow + SQLite persistence (`Phase 15E`), and production-target Docker + Nginx + HTTPS + Celery/Redis/MinIO/PostgreSQL E2E (`Phase 15F-R`) all **passed**.
- **However**, software/container verification in an isolated local test environment is **not** equivalent to public commercial production readiness or clinical validity. Critical operational, security-assurance, load-testing, and real-world clinical/extraction validation gaps remain open.

### Overall Phase 15G Verdicts (Separated by Dimension)

| Assessment Dimension | Verdict | Summary |
|---|---|---|
| **A. Report-summary software readiness** | **PASS (with minor hygiene items)** | Core PDF upload, Stage A/B/C/D extraction, snapshot-locked clinician review, JSON/PDF export, RBAC, audit logging, and dev/prod-target Docker stacks verified on synthetic fixtures. |
| **B. Actual production deployment readiness** | **FAIL / NOT VERIFIED** | CI/CD (`ci.yml`) has not executed in GitHub Actions; AWS Terraform stack (`infra/terraform/`) is unprovisioned; live DB backup/restore drills, TLS cert automation, monitoring/alerting, vulnerability scans, and load tests (`locust`) are unverified. |
| **C. Clinical prediction readiness** | **NOT ESTABLISHED** | `CLINICAL_PREDICTIONS_ENABLED=false` enforced; Phase 13D not started; `0/8` Phase 13C governance/data prerequisites met; no clinical ground truth or outcome labels staged. |
| **D. Regulatory clearance** | **NOT ESTABLISHED** | Synthetic-only verification only; no clinical validation, QMS/design-history evidence, or regulatory submission exists. |

---

## 2. Comprehensive Software Audit (18 Areas)

| # | Area | Status | Observed Evidence | Remaining Gap |
|---|---|---|---|---|
| 1 | Backend architecture, API & error handling | **PASS** | FastAPI + SQLAlchemy async + Pydantic v2; `/healthz` (`200`), `/readyz` (`200`), `401/403/409/422` enforced; `94` DB Batch 1 + `128` Phase 11/13A–B + `24` Batch 3 tests passed. | Minor Starlette `HTTP_422_UNPROCESSABLE_ENTITY` deprecation warnings in `uploads.py` and `study_adjudication.py`. |
| 2 | Frontend functionality, build & lint | **PASS** | `npm run lint` (`0` errors), `npm run build` (`122` modules), `npx vitest run` (`8` files, `50` tests passed including Phase 15A). | `2` pre-existing `react-hooks/exhaustive-deps` warnings in `EcgViewerPage.tsx`; `act(...)` / `getContext` stderr noise in `EcgViewerPage.test.tsx`. |
| 3 | PostgreSQL schema & migration integrity | **PASS** | Alembic `0001_initial` → `0015_stage_c_source_region` single head; upgrade, rollback (`0014`), re-upgrade, and `test_migration_merge.py` (`8` tests) passed on `ecg_ctmt_test`. | `alembic.ini` emits `path_separator` deprecation warning. |
| 4 | ECG PDF extraction & waveform visualization | **PASS (Software) / PARTIAL (Real-World)** | Stage B (`backend/digitization/`) extracted `13` leads in containerized E2E; `EcgCanvasViewer` connected to real waveform API (`DEF-08`). | Real clinical ECG accuracy across manufacturers/scans unvalidated (synthetic fixtures only). |
| 5 | CTMT PDF extraction & measurement persistence | **PASS (Software) / PARTIAL (Real-World)** | 4 parsers (`gemini_adx`, `rms_vega_201`, `ge_cardiosoft`, `alpha`) + `ambiguous_ctmt_template` guard; `162` measurements persisted in containerized E2E. | Real held-out `rms_vega_201` / `ge_cardiosoft` validation blocked on Phase 13C external dependencies (`0/8`). |
| 6 | Source-region traceability & PDF viewer integration | **PASS** | ECG `source_page_box` + CTMT `source_region` persisted (`0015_stage_c_source_region`), exposed via API, and rendered via `lead-region-overlay` / `ctmt-region-overlay` (`Phase 15A`). | Coordinate accuracy on noisy/scanned real-world CTMT PDFs not yet benchmarked. |
| 7 | Clinician review & approval workflow | **PASS** | `pending_review` → `approved` / `edited_and_approved` / `rejected` hard gate + `extraction_snapshot_id` conflict protection (`409`) verified in unit, DB, and containerized E2E tests. | None at software level. |
| 8 | JSON & PDF exports | **PASS** | Unapproved export returns `409`; approved snapshot-bound JSON (`200`) and multi-page PDF (`200`, `5` pages verified via `pypdfium2`) work in dev and prod-target Compose E2E. | Browser-driven print/download E2E (Playwright/Chromium) not executed locally against `prod-test`. |
| 9 | RBAC, authentication & authorization | **PASS (RBAC) / PARTIAL (Auth Hardening)** | Viewer blocked (`403`) on upload & `/audit-log`; Upload nav/views hidden from `viewer` (`DEF-07`); clinician/admin access preserved. | `backend/app/api/v1/auth.py` (`/login`) has **no rate limiting or failed-attempt lockout** (`GAP-08`); no MFA/SSO integration. |
| 10 | Audit logging & report history | **PASS** | `audit_log` immutability trigger (`0002`), `draft_report.exported` logging, `GET /uploads`, and `GET /draft-reports?status=all_approved` verified live. | External SIEM/log shipping and long-term retention archival not deployed. |
| 11 | Celery, Redis & background processing | **PASS** | `celery-worker` + Beat (`recover_pending_stage_d`) + `celery inspect ping` healthcheck (`pong`) verified in dev and prod-target stacks. | High-concurrency worker scaling / queue saturation not load-tested. |
| 12 | MinIO & file storage | **PASS** | MinIO (`pgsty/silo`) healthy; PDF artifacts, previews, and `.npz` waveforms stored/retrieved end-to-end; `/readyz` `object_storage: ok`. | Server-side encryption (`S3_SERVER_SIDE_ENCRYPTION`) empty in dev; AWS S3 KMS/lifecycle policies unverified live. |
| 13 | MLflow availability & persistence | **PASS** | Pinned `ghcr.io/mlflow/mlflow:v3.18.0` with `sqlite:////mlflow_data/mlflow.db` + persistent volume (`Phase 15E`); `/health` `200`, experiment/run survived restart. | Dev Compose service only; not wired to multi-user auth for shared production use. |
| 14 | Docker development configuration | **PASS** | `infra/docker-compose.yml` validated (`config --quiet` exit `0`), `test_deploy_tooling.py` (`26` passed), all dev services + MLflow verified live. | `hapi-fhir` has no container `healthcheck` in `infra/docker-compose.yml`. |
| 15 | Production-target Docker configuration | **PASS** | `backend/Dockerfile.prod` fixed (`digitization` + `ctmt_extraction` copied, `IMPORTS_OK`), `frontend/Dockerfile.prod` unprivileged Nginx (`uid 101`) `healthy`, `prod-test` stack `Up (healthy)`. | `backend/Dockerfile` (`production` target) vs `backend/Dockerfile.prod` duplication should be reconciled; `ci.yml` Trivy scan not run. |
| 16 | HTTPS, TLS, Nginx, CSP & CORS | **PASS (with scratch override)** | `tls-proxy` (`https://localhost:38443`) + Nginx security headers (`DENY`, `nosniff`, `no-referrer`, strict CSP) + HTTPS-only CORS verified live (`Phase 15F-R`). | Tracked `infra/tls/proxy.conf` proxies only `/` (missing `/api/`, `/healthz`, `/readyz`), `docker-compose.prod-test.yml` builds frontend with `http://localhost:8000/api/v1` and lacks `tls-proxy` `depends_on`/healthcheck (`GAP-09`); automated ACME/ACM cert rotation unverified. |
| 17 | Restart recovery & duplicate-processing protection | **PASS** | Restarting `backend-api` & `celery-worker` preserved `draft_report_id`, `attempts=[1, 1]`, and `approved_total=2` with zero duplicate drafts/tasks (`Phase 15D`). | Network-partition / mid-task SIGKILL chaos testing not executed. |
| 18 | Security, secrets & configuration management | **PASS (Software) / PARTIAL (Ops)** | `secret_problems` & `http_policy` fail closed in `production`; `PATIENT_TOKEN_HMAC_KEY` enforced; `CLINICAL_PREDICTIONS_ENABLED=false` enforced. | AWS Secrets Manager rotation (`infra/terraform/secrets.tf`), `pip-audit`/`npm audit`/Trivy CI execution pending. |

---

## 3. Investigation of All Negative, Partial & Unverified Findings

| ID | Issue / Finding | Root Cause | Impact | Severity / Priority | Classification | Recommended Solution | Measurable Acceptance Criteria | Target Phase |
|---|---|---|---|---|---|---|---|---|
| **GAP-01** | GitHub Actions CI (`ci.yml`) & `ci-staging.yml` never executed | Workflows authored for CI/CD, but no live runner execution has occurred (`ci.yml:6-9`). | Regressions, Trivy image CVEs, `pip-audit`, and `bandit` checks are not automatically gated on push/PR. | **High / P1** | Infrastructure / Process Gap | Run `.github/workflows/ci.yml` on GitHub Actions (including Docker build, Trivy scan, `bandit`, `pip-audit`, `npm audit`) and enforce branch protection. | Green `ci.yml` run on `main` with `0` critical/high CVEs and `0` blocking lint/security findings. | **Phase 16B** |
| **GAP-02** | Production ops (AWS Terraform, backups/restore, DR, CloudWatch alerting) unverified live | `infra/terraform/*` and `docs/AWS_STAGING_BACKUP_RECOVERY.md` exist on disk but no live AWS staging/prod environment has been provisioned or drilled. | Cannot guarantee RPO/RTO, automated RDS/S3 backups, or operational alerting for a commercial launch. | **Critical / P0 (for launch)** | Infrastructure Gap | Provision disposable staging via Terraform or equivalent target host; execute documented RDS restore drill and verify CloudWatch/Prometheus alerts. | Documented restore drill passing RPO/RTO targets + active health/error/queue alerts firing in test drill. | **Phase 16B** |
| **GAP-03** | Load & performance testing unverified → **[Resolved in Phase 16A]** | `locust>=2.31.0` was in `pyproject.toml` dev dependencies, with no benchmark executed prior to Phase 16A. | Previously unknown concurrency/memory ceiling; now verified at `10` & `25` concurrent users (`0` OOMKills). | **High / P1** | Missing Evidence *(Closed)* | Repeatable Locust load test (`backend/tests/load/locustfile.py`) executed at `10` & `25` concurrent users against `prod-test` HTTPS stack. | `>= 99%` request success (`100%` achieved), zero OOMKills, documented p95 latency & worker memory. | **Phase 16A (Done)** |
| **GAP-04** | Minor code/test hygiene warnings (`EcgViewerPage.tsx`, `HTTP_422`, `alembic.ini`, `hapi-fhir` healthcheck) → **[Resolved in Phase 16A]** | Legacy `useEffect` deps (`2` ESLint warnings), `act(...)` test warnings, deprecated `HTTP_422_UNPROCESSABLE_ENTITY`, missing `path_separator = os` in `alembic.ini`, no `hapi-fhir` healthcheck. | Log/lint noise during CI and developer verification. | **Low / P3** | Software Defect *(Closed)* | Fixed `EcgViewerPage.tsx` hook deps & test `act(...)`, migrated to `HTTP_422_UNPROCESSABLE_CONTENT`, set `path_separator = os`, added `infra/hapi-healthcheck.java` to `hapi-fhir`. | `0` ESLint errors and `0` ESLint warnings; clean Alembic/FastAPI logs. | **Phase 16A (Done)** |
| **GAP-05** | Real-world ECG digitization accuracy unvalidated | Stage B tested only on synthetic ECG fixtures (`test_phase12_*.py`); no benchmark against real multi-vendor clinical ECG PDFs/scans. | Unknown lead-segmentation, calibration, and waveform reconstruction error on real hospital printouts. | **Critical / P0 (clinical)** | Missing Evidence / External Dependency | Obtain authorized de-identified ECG PDFs (`Phase 17`) and benchmark SNR, amplitude/time calibration error, and lead-box IoU (`Phase 18`). | Documented MAE/SNR/IoU benchmarks across target ECG layouts meeting acceptance thresholds. | **Phase 17–18** |
| **GAP-06** | Real-world CTMT parser accuracy (`rms_vega_201`, `ge_cardiosoft`, `gemini_adx`, `alpha`) unvalidated | `PHASE13C_EXTERNAL_DEPENDENCY_TRACKER.md` is frozen at `0/8` dependencies (no IRB/DUA, no held-out real PDFs, no dual clinician ground truth). | Unknown precision/recall and `source_region` IoU on real vendor CTMT PDFs and OCR fallbacks. | **Critical / P0 (clinical)** | External Dependency / Missing Evidence | Complete Phase 13C governance items (`IRB/DUA`, de-identification, biostatistician sign-off, dual annotations) and run frozen evaluation once. | Field-level precision/recall/F1, `source_region` alignment, and confusion matrix meeting biostatistician sign-off. | **Phase 17–18** |
| **GAP-07** | Clinical outcome dataset & prediction models absent | `CLINICAL_PREDICTIONS_ENABLED=false`; no patient-level linked outcomes or Phase 13D/ML training approved. | Clinical risk prediction cannot be enabled or claimed. | **Critical / P0 (AI/ML)** | External Dependency | Execute IRB-approved clinical data curation (`Phase 19B`), model training/calibration (`Phase 20B`), external clinical validation (`Phase 21B`), and regulatory submission (`Phase 22B`). | Prospective/external validation dossier and regulatory clearance prior to setting `CLINICAL_PREDICTIONS_ENABLED=true`. | **Track B (Phases 19B–22B)** |
| **GAP-08** | No login rate limiting or account lockout on `POST /api/v1/auth/login` | Inspected `backend/app/api/v1/auth.py` (`login()`) and `backend/app/core/`: no IP/account throttling, Redis rate-limit, or failed-attempt lockout exists. | Exposed `/api/v1/auth/login` endpoint is vulnerable to credential-stuffing and brute-force password guessing if deployed publicly. | **High / P1** | Software / Security Defect | Add Redis-backed per-IP and per-account rate limiting + temporary lockout/backoff on `POST /api/v1/auth/login`, with audit logging for repeated failures. | Automated tests verifying `429` throttling / lockout after threshold failed attempts without breaking valid login. | **Phase 16A** |
| **GAP-09** | `15F-R` HTTPS stack is not 100% reproducible verbatim from tracked files alone | Tracked `infra/tls/proxy.conf` proxies only `/` (no `/api/`, `/healthz`, `/readyz`), `infra/docker-compose.prod-test.yml` hardcodes `http://localhost:8000/api/v1` / `API_ORIGIN: http://localhost:8000` and lacks `tls-proxy` `depends_on`/healthcheck, and `infra/README.md` omits the `openssl` cert step from `.github/workflows/ci.yml:163-171`. | Running `docker compose -f infra/docker-compose.prod-test.yml up` from tracked files alone will fail TLS-proxied API routing unless the override/proxy updates are applied. | **Medium / P2** | Infrastructure / Config Gap | Update `infra/tls/proxy.conf` (add `/api/`, `/healthz`, `/readyz` upstream blocks), parameterize `VITE_API_BASE_URL` / `API_ORIGIN` to `https://localhost:8443` in `docker-compose.prod-test.yml`, add `tls-proxy` `depends_on`/healthcheck, and document `openssl` cert generation in `infra/README.md`. | Clean `docker compose -f infra/docker-compose.prod-test.yml up` passing HTTPS E2E using only tracked files + documented ephemeral cert command. | **Phase 16A** |

### 3.1 Repository, Git, Secrets & Patient Files Status
- **Git & Remote:** This workspace is **not** a git repository (`Test-Path .git` = `False`; `git status` fails with `fatal: not a git repository`). No `.git` history or GitHub remote is configured in this directory.
- **Secrets & `.gitignore`:** `.gitignore` excludes `.env`, `.env.*`, `*.env`, `*.env.local` (preserving `!*.env.example`), `data/`, `sample_data/`, `Smaple*/`, `*.pdf`, `*.dcm`, and `infra/tls/*.pem`. On disk, `infra/backend.env` exists locally (for dev Compose) and no `infra/tls/*.pem` files exist in the repo. If initializing git, `infra/backend.env` must remain untracked/ignored and never committed.
- **Patient Files:** Zero `.pdf` or `.dcm` files exist in `backend/`, `frontend/`, `infra/`, `ml/`, or `docs/`, and no `data/`, `sample_data/`, or `Smaple*/` directories exist in the workspace.

---

## 4. ECG Extraction Improvement Assessment (`backend/digitization/`)

- **Current Capabilities:** `backend/digitization/pipeline.py` implements 90° orientation detection (`orientation.py`), skew estimation/deskew (`grid_detector.py`), grid detection, calibration (`calibration.py`), 3x4 / 12x1 / composite strip segmentation (`layout_detector.py`, `composite.py`), waveform extraction (`waveform_extractor.py`), and ground-truth comparison (`validator.py`), plus printed ECG interval extraction (`app/pdfpipeline/printed_ecg.py`).
- **Identified Weaknesses:**
  1. **Synthetic-only validation:** All 39 Phase 12 tests and Phase 15D/15F-R E2E runs used synthetic ECG generators (`ecg_generator.py`), not scanned hospital ECGs with thermal-paper fade, folds, stamps, or overlapping traces.
  2. **Grid & calibration fragility:** Heuristic grid spacing and calibration pulse detection can degrade to `uncalibrated` (`px` coordinates) when grids are faint, cropped, or non-standard (`12.5` / `50 mm/s`, `5` / `20 mm/mV`).
  3. **Manufacturer & layout variance:** Non-3x4+rhythm layouts (e.g., 6x2, single-lead strips, multi-page rhythm strips, handwritten annotations overlapping traces) risk clipping or mis-assigning lead labels.
  4. **OCR/printed interval limits:** `printed_ecg.py` relies on regexes over embedded/Tesseract text; rotated or low-DPI scans can drop `QTc`/`PR` or misread decimal points.
- **Recommended Experiments (Phase 18, post-Phase 17 data authorization):**
  - Benchmark waveform Pearson correlation, amplitude RMSE (mV), and timing error (ms) against paired digital raw ECG signals (e.g., PhysioNet 2024 digitization / authorized hospital pairs).
  - Stress-test synthetic & authorized real scans across `150–300 DPI`, `±5°` skew, `90°/180°/270°` rotation, JPEG compression, and faint/absent grid lines.
  - Evaluate `source_page_box` IoU against clinician-marked lead bounding boxes.

---

## 5. CTMT Extraction Improvement Assessment (`backend/ctmt_extraction/`)

- **Current Capabilities:** `registry.py` dispatches specialized parsers (`gemini_adx_parser.py`, `rms_vega_201_parser.py`, `ge_cardiosoft_parser.py`) with a multi-vendor conflict guard (`ambiguous_ctmt_template`), falling back to `alpha_parser.py`. `common.py` handles word positioning, rotation selection, BP/duration/numeric parsing, and normalized `source_region` `[x0, y0, x1, y1]` calculation, persisted in `0015_stage_c_source_region` and highlighted in `PageDetailDrawer` (`Phase 15A`).
- **Identified Gaps:**
  1. **Zero held-out clinical evaluation:** Parsers remain frozen from Phase 13C Milestone 2; `0/8` external dependencies are satisfied.
  2. **OCR fallback sensitivity:** `_best_upright_lines` and regexes in `rms_vega_201_parser.py` / `ge_cardiosoft_parser.py` depend on Tesseract word-box grouping; multi-column tables, merged cells, or skewed scans can split BP (`170/80`) or `mm:ss` tokens.
  3. **Vendor/version drift:** New firmware/PDF export versions (e.g., Schiller, Nasan, Edan, or newer GE CardioSoft templates) are currently rejected as `unknown` (`unsupported`) rather than supported.
  4. **Unit & status ambiguity:** Ambiguous tokens or missing units must be surfaced without silent coercion; `source_region` accuracy on multi-line wrapped fields needs IoU verification.
- **Proposed Ground-Truth Evaluation (Phase 18):**
  - Once dual-annotated, adjudicated real PDFs (`phase13c_ctmt_gt_v1`) are authorized in Phase 17, measure per-field exact-match accuracy, numeric tolerance accuracy (`HR ±1 bpm`, `BP ±1 mmHg`, `METs ±0.1`), status classification (`extracted` / `missing` / `ambiguous`), and `source_region` bounding-box IoU (`>= 0.5`).

---

## 6. Production & Security Readiness Assessment

Distinguishing **production-target Docker verification (PASS in Phase 15F-R)** from **actual public commercial launch (FAIL / NOT VERIFIED)**:

| Operational Domain | Current Repository State | Gap to Public Production Launch |
|---|---|---|
| **Secrets management & rotation** | `secret_problems()` fails closed in `production`; `infra/terraform/secrets.tf` defines AWS Secrets Manager resources. | No live Secrets Manager provisioning, rotation schedule, or KMS key policy verified. |
| **TLS certificate lifecycle** | Local `tls-proxy` verified with ephemeral self-signed certs (`Phase 15F-R`). | Automated ACM / Let's Encrypt issuance, renewal, and HSTS enforcement unverified in live staging/prod. |
| **Backup, restore & DR** | `infra/terraform/rds.tf`, `s3.tf`, and `docs/AWS_STAGING_BACKUP_RECOVERY.md` documented. | Zero live RDS snapshot restore drills or MinIO/S3 cross-region recovery tests executed. |
| **Monitoring, alerting & logging** | Structured JSON logs (`structlog`), `/healthz`, `/readyz`, `infra/terraform/cloudwatch.tf` defined. | No live alert routing (PagerDuty/SNS/Slack), Celery queue-depth alarms, or incident-response tabletop run. |
| **Security & vulnerability scanning** | `ci.yml` defines `bandit`, `pip-audit`, `npm audit`, and Trivy container scan. | None of these CI security gates have run on GitHub Actions yet; no external penetration test. |
| **Load & performance testing** | `locust` included in `pyproject.toml` `[dev]`. | No concurrency/throughput benchmark or worker autoscaling threshold measured. |
| **Deployment & rollback** | Alembic downgrade (`0015 -> 0014`) tested; `ci-staging.yml` authored. | Zero live blue/green or canary deployment + automated rollback drill executed. |
| **Data retention & governance** | `hospital_reference_key` opaque IDs, `audit_log` immutability trigger, `data_origin` provenance (`0013`). | Institutional retention schedules, S3 object-lock/lifecycle enforcement, and HIPAA/GDPR BAA compliance unverified. |

---

## 7. Clinical Data & AI/ML Readiness Assessment

Per `docs/PHASE13C_EXTERNAL_DEPENDENCY_TRACKER.md`:
- **18 Real/Pilot PDFs (Phase 12) vs. "0 Staged" Reconciliation:**
  - Any Phase 12 inspected/pilot PDFs referenced in project history (including `2490e7ec4193`, `18905e76ebc7`, and "all Phase 12 inspected PDFs" cited in `PHASE13C_EXTERNAL_DEPENDENCY_TRACKER.md` line 19) were **development-inspected / quarantined items** only — **not** authorized held-out validation data, **not** present in this workspace (`0` PDFs/DCMs on disk), and explicitly queued for exclusion via `01_quarantined_dev_do_not_use/dev_sha12_blocklist.json` (**PENDING**).
  - Separately, **0 authorized held-out real PDFs are staged** (`#4 Authorized Held-Out Real PDFs (rms_vega_201 & ge_cardiosoft)` is **BLOCKED** on `#1 IRB/Ethics Approval & Executed DUA`, `#2 De-Identification Attestation`, and `#3 Biostatistician Sample-Size Sign-Off`; `0/8` prerequisites met).
- **Independent Clinical Ground Truth:** **Not available** — dual-blinded clinician annotations (`annotator_a/`, `annotator_b/`) and 3rd-reviewer reconciliation (`adjudicated_reconciled/`) are blocked.
- **Extraction Validation Limitations:** All Phase 12/13C/14B/15D/15F-R tests used synthetic generators; synthetic accuracy **cannot** be extrapolated to real clinical performance.
- **Patient-Level Dataset & Clinical Outcomes:** `ml/datasets/patient_dataset.py` and `test_clinical_ingestion_qc.py` exist as scaffolding, but zero authorized patient cohorts or clinical outcome endpoints are available.
- **Governance Gate:** `CLINICAL_PREDICTIONS_ENABLED=false` remains enforced at config, API, worker, and UI layers; Phase 13D remains halted.

---

## 8. Final Readiness Matrix

| Assessment Area | Status | Evidence | Remaining Gap | Severity | Recommended Action |
|---|---|---|---|---|---|
| **A. Report-Summary Software Readiness** | **PASS** | Phase 14A (`DEF-01`–`09`), Phase 14B (`94` Batch 1 + `128` Phase 11/13A–B + `24` Batch 3 + `7` packaging), Phase 15A (`50` Vitest), Phase 15D/15E/15F-R live Compose E2E, Phase 16A (`GAP-03`, `GAP-04`, `GAP-08`, `GAP-09`). | None locally. | Low | Completed in Phase 16A. |
| **B. Actual Production Deployment Readiness** | **FAIL** | `prod-test` containers (`ecg-backend:ci`, `ecg-frontend:ci`, `tls-proxy`) verified from fresh clone (`Phase 16A`), plus `10`/`25`-user Locust load tests. | CI/CD (`ci.yml`), live cloud/TLS automation, backups/DR drills, monitoring, and Trivy/CVE scans unexecuted. | Critical | Execute Phase 16B before any external deployment. |
| **C. Clinical Prediction Readiness** | **FAIL** | `CLINICAL_PREDICTIONS_ENABLED=false` verified in all environments; `classification.skipped_predictions_disabled` logged. | `0/8` Phase 13C dependencies met; no real patient cohorts, outcome labels, or trained/calibrated clinical models. | Critical | Gate behind Phases 17–21. |
| **D. Regulatory Clearance** | **FAIL** | Non-clinical synthetic verification disclaimers enforced in UI, API, and docs. | No clinical validation, QMS/SaMD documentation, or regulatory submission. | Critical | Gate behind Phase 22. |

---

## 9. Prioritized Two-Track Improvement Roadmap

The roadmap is split into **Track A (Report-Summary Commercial Launch)** and **Track B (Clinical Prediction & AI/ML)**. **Track A does not depend on Track B**, but **does** require real-PDF extraction accuracy validation and a formal regulatory/intended-use assessment before commercial launch.

### Track A — Report-Summary Commercial Launch *(Independent of Track B)*

#### Phase 16A — Local Software & Config Remediation *(Executable Locally Now)*
- **Objectives:** Close all local code, hygiene, auth-throttling, Compose reproducibility, and local load-test gaps without cloud dependencies.
- **Identified Problems:** `GAP-04` (ESLint `EcgViewerPage.tsx` warnings, `act(...)`/canvas test noise, `HTTP_422_UNPROCESSABLE_ENTITY`, `alembic.ini` `path_separator`, `hapi-fhir` healthcheck), `GAP-08` (no login rate limiting/lockout in `auth.py`), `GAP-09` (`infra/tls/proxy.conf` & `docker-compose.prod-test.yml` reproducibility from tracked files), `GAP-03` (local Locust load benchmark against `prod-test`).
- **Proposed Solutions:** Implement Redis-backed login rate limiting/lockout with tests; fix `GAP-04` hygiene warnings; update `infra/tls/proxy.conf`, `docker-compose.prod-test.yml`, and `infra/README.md` so `15F-R` rebuilds verbatim from tracked files + documented cert step; run Locust load test (`10–25` concurrent synthetic uploads) locally against `prod-test`.
- **Dependencies:** Local Python/Node/Docker Desktop environment only.
- **Acceptance Criteria:** `0` ESLint errors/warnings; `429`/lockout test passing; `15F-R` HTTPS E2E passing from tracked files; Locust benchmark report (`>= 99%` success, zero OOMs).
- **Deliverables:** Hardened `auth.py`, reproducible `prod-test` TLS config, clean test/lint logs, local Locust benchmark report.

#### Phase 16B — Cloud CI/CD, Infrastructure, Security & Ops *(Requires Cloud, Server, or GitHub Access)*
- **Objectives:** Prove automated CI/CD security gates, live cloud/staging infrastructure, TLS lifecycle, backups/DR, and monitoring.
- **Identified Problems:** `GAP-01` (GitHub Actions `ci.yml` never executed), `GAP-02` (AWS Terraform/RDS backups/DR/CloudWatch alerting unverified live), external pen-test / automated ACME/ACM TLS.
- **Proposed Solutions:** Initialize git/GitHub remote and run `ci.yml` (`bandit`, `pip-audit`, `npm audit`, Trivy); provision staging (`infra/terraform/*` or target server) with Secrets Manager rotation and ACM/ACME TLS; execute live RDS snapshot restore drill and CloudWatch/alerting test.
- **Dependencies:** GitHub repository/runner, AWS/cloud account & domain/TLS access.
- **Acceptance Criteria:** Green `ci.yml` (`0` critical/high CVEs); signed backup/restore drill meeting RPO/RTO; active health/queue/error alerts verified.
- **Deliverables:** Green CI pipeline, staging DR & alert drill report, security scan archive.

#### Phase 17A — Real-World Report-Summary PDF Data Authorization *(Blocked on Institutional Governance)*
- **Objectives:** Obtain authorized, de-identified real ECG + CTMT PDFs and dual-clinician extraction ground truth for report-summary validation (`CLINICAL_PREDICTIONS_ENABLED=false`).
- **Identified Problems:** `GAP-05`, `GAP-06` (`0/8` Phase 13C dependencies met; Phase 12 pilot PDFs un-blocklisted/quarantined).
- **Proposed Solutions:** Execute IRB/DUA, de-identification attestation, 64-char SHA-256 blocklist (`dev_sha12_blocklist.json`), biostatistician sample-size sign-off, and dual-blinded extraction annotation (`phase13c_ctmt_gt_v1` + ECG calibration/lead boxes).
- **Dependencies:** Partner hospital IRB, Privacy Officer, Data Custodian, Biostatistician, Clinician Annotators.
- **Acceptance Criteria:** `8/8` governance items signed off and checksum-locked.
- **Deliverables:** `02_heldout_pdfs_deidentified/manifest_sha256.json`, `adjudicated_reconciled/`, `annotation_manifest.sha256`.

#### Phase 18A — Real-PDF Extraction Accuracy & Usability Validation *(Blocked on Phase 17A)*
- **Objectives:** Measure and improve real-world ECG digitization, CTMT parser accuracy, and `source_region` alignment for the report-summary product.
- **Identified Problems:** `GAP-05`, `GAP-06` (real-world OCR, faint-grid calibration, `source_region` IoU, and vendor layout variance unmeasured).
- **Proposed Solutions:** Evaluate frozen Stage B & Stage C parsers against Phase 17A ground truth; improve calibration/OCR/table grouping and add priority vendor parsers if needed; run clinician UAT on `UploadExtractionPanel` + `PageDetailDrawer` + export workflow.
- **Dependencies:** Phase 17A frozen dataset.
- **Acceptance Criteria:** Pre-specified F1, numeric MAE (`HR ±1 bpm`, `BP ±1 mmHg`, `METs ±0.1`), status accuracy, and `source_region` IoU (`>= 0.5`) met on held-out real PDFs.
- **Deliverables:** Real-PDF extraction accuracy report and clinician UAT sign-off.

#### Phase 19A — Report-Summary Regulatory Assessment & Commercial Launch *(Blocked on Phases 16B & 18A)*
- **Objectives:** Determine regulatory classification for the non-diagnostic report-summary workflow (`CLINICAL_PREDICTIONS_ENABLED=false`) and complete commercial launch governance.
- **Identified Problems:** Software-only verification does not establish whether PDF extraction/summarization + clinician sign-off qualifies as non-SaMD / Class I / exempt CDS in target jurisdictions.
- **Proposed Solutions:** Conduct formal intended-use and regulatory classification assessment (e.g., CDSCO/FDA/EU MDR); verify HIPAA/DPDP BAA, data retention, and SLA runbooks.
- **Dependencies:** Phase 16B ops readiness + Phase 18A real-PDF accuracy dossier + regulatory/legal counsel.
- **Acceptance Criteria:** Written regulatory classification determination and commercial go-live sign-off with `CLINICAL_PREDICTIONS_ENABLED=false`.
- **Deliverables:** Regulatory classification memo and commercial launch authorization.

---

### Track B — Clinical Prediction & AI/ML *(Separate Long-Term Track — Not Required for Track A)*

#### Phase 17B/19B — Clinical Outcome Dataset & Label Validation *(Blocked on Institutional Governance)*
- **Objectives:** Curate patient-level paired ECG + CTMT cohorts linked to adjudicated clinical outcomes (e.g., angiography/SPECT ischemia labels).
- **Identified Problems:** `GAP-07` (no clinical outcome labels or patient-level split governance).
- **Proposed Solutions:** Enforce patient-level train/val/test splits (zero patient leakage), dual-adjudicated outcome definitions (`study_adjudication`), and demographic/site subgroup auditing.
- **Dependencies:** IRB/DUA + longitudinal clinical outcome records.
- **Acceptance Criteria:** Locked clinical dataset manifest with zero patient-ID leakage and verified inter-rater kappa.
- **Deliverables:** Clinical dataset card, label policy, and locked split manifests.

#### Phase 20B — AI/ML Research & Multimodal Model Development *(Blocked on Phases 18A & 19B)*
- **Objectives:** Train, calibrate, and version multimodal ECG + CTMT clinical prediction models in MLflow (`Phase 13D`+).
- **Identified Problems:** `GAP-07` (no trained/calibrated clinical models).
- **Proposed Solutions:** Train baseline and multimodal models with out-of-fold calibration, subgroup fairness checks, and `MLflow` lineage (`CLINICAL_PREDICTIONS_ENABLED` remains `false`).
- **Dependencies:** Phase 18A extraction quality + Phase 19B clinical labels.
- **Acceptance Criteria:** Calibrated AUROC/AUPRC/Brier targets achieved on internal validation without subgroup degradation.
- **Deliverables:** Registered candidate models in MLflow and internal model cards.

#### Phase 21B — Independent Clinical Validation *(Blocked on Phase 20B)*
- **Objectives:** Prove generalizability and clinical safety on an external/prospective held-out cohort.
- **Identified Problems:** Internal validation cannot prove external clinical safety.
- **Proposed Solutions:** Execute pre-registered external validation study with frozen model weights and independent biostatistical analysis.
- **Dependencies:** Phase 20B frozen model + external clinical cohort.
- **Acceptance Criteria:** Pre-registered primary/secondary clinical endpoints met with acceptable false-negative/calibration bounds.
- **Deliverables:** Independent clinical validation study report.

#### Phase 22B — SaMD Regulatory Clearance for Clinical Predictions *(Blocked on Phases 16B & 21B)*
- **Objectives:** Obtain formal SaMD regulatory clearance before ever enabling `CLINICAL_PREDICTIONS_ENABLED=true`.
- **Identified Problems:** Clinical prediction is regulated medical device functionality (SaMD) requiring formal clearance and QMS/ISO 14971 risk management.
- **Proposed Solutions:** Submit regulatory dossier (CDSCO/FDA/CE as applicable), complete ISO 14971 clinical risk file, post-market surveillance plan, and executive clinical go-live sign-off.
- **Dependencies:** Phase 16B ops readiness + Phase 21B external clinical validation.
- **Acceptance Criteria:** Formal regulatory clearance granted prior to setting `CLINICAL_PREDICTIONS_ENABLED=true`.
- **Deliverables:** SaMD regulatory clearance dossier and production prediction activation approval.
