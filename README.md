# AI-Based Automated ECG & CTMT Report Interpretation Platform

Ingests ECG and CTMT (treadmill stress test) reports from PDFs/scans/photos,
digitizes the printed waveform, extracts structured fields via OCR,
classifies cardiac findings, drafts a grounded narrative report, and —
**only after mandatory clinician review and approval** — pushes the
result into a hospital EMR via FHIR.

Full specification: [`docs/MASTER_BUILD_PROMPT.md`](docs/MASTER_BUILD_PROMPT.md).
**Status (Phase 8 master project): see [`docs/PHASE8_INTEGRATION_REPORT.md`](docs/PHASE8_INTEGRATION_REPORT.md).** This tree is the Phase 5 application
plus the Phase 7B deployment hardening and upload-finalization workflow, merged into one project (single Alembic head `0007_merge_phase5_phase7b`).
It is **not declared production- or AWS-ready**: container images have not been built or scanned, there are no pretrained weights, and the clinical
governance blockers in `docs/PHASE8_BLOCKER_REGISTER_AND_GOVERNANCE.md` are open. Clinical predictions remain disabled (`CLINICAL_PREDICTIONS_ENABLED=false`).
The paragraph below is older (Phase 3B) status and is kept for history.

**Status (Phase 3B QA): Phase 3 is NOT declared complete.** Code for the PDF page pipeline, manifest API, dataset audit/pairing/split and
page-classification evaluation exists and its unit/DB tests pass, but there is no real data, no human-verified page labels, no approved
clinical target, and Docker/MinIO/Celery end-to-end were not verified. Clinical predictions are disabled. See `docs/AUDIT.md`
(Phase 3B section) and `docs/DATASET.md`. Older sections below may still describe the Phase 1 scaffold; where they conflict, the docs above win.

## Quick start (Phase 1, local dev)

Requires Docker and Docker Compose.

```bash
git clone <this-repo>
cd ecg-ctmt-platform/infra
cp backend.env.example backend.env   # then fill in; backend.env is git-ignored
docker compose up --build   # NOT verified in the Phase 3B QA environment (no Docker)
```

This brings up: PostgreSQL (with `pgvector`), Redis, MinIO, a local HAPI
FHIR test server, the FastAPI backend (+ auto-run Alembic migrations),
a Celery worker, MLflow, and the React frontend.

- API: http://localhost:8000 — Swagger UI at http://localhost:8000/docs
- Frontend: http://localhost:5173
- MinIO console: http://localhost:9001 (development credentials from `docker-compose.yml`; change them for anything beyond local use)
- MLflow: http://localhost:5001
- HAPI FHIR test server: http://localhost:8080

Backend tests (require a running Postgres with `pgvector`, see
`backend/tests/conftest.py`):

```bash
cd backend
pip install -e ".[dev]"
pytest --cov=app
```

## Repository layout

```
backend/    FastAPI app, Celery workers, Alembic migrations, tests
frontend/   React + TypeScript clinician review UI
ml/         Training scripts, dataset prep, synthetic CTMT generator, evaluation harness
infra/      docker-compose (Phase 1), Helm charts (Final Phase), CI config
docs/       Architecture, API export, FHIR guide, security doc, model validation reports
```

Each top-level directory has its own README with more detail.

## Current status

Implemented and tested:
- Full DB schema (§5) via SQLAlchemy models + Alembic migrations, including
  the `pgvector` extension and the **audit_log immutability trigger** (§9.6).
- FastAPI app with versioned `/api/v1` routes (§6.1), JWT auth + RBAC
  enforced at the router-dependency level (§9.3).
- Upload ingestion → document-triage → preprocessing → OCR → digitization →
  classification → explainability → report-generation task chain (§3.1),
  wired end-to-end through Celery with real DB state transitions.
- **§7.4 ECG classifier architecture and training pipeline**: 1D
  ResNet-18 backbone + multiscale attention + Transformer encoder +
  multi-label sigmoid head (`ml/training/ecg_model.py`), full training
  loop with per-label AUROC/AP metrics and MLflow tracking
  (`ml/training/train_ecg_classifier.py`), a `PtbxlDataset` that consumes
  the manifest from `download_ptbxl.py`, and ONNX export for production
  inference via ONNX Runtime (§2.2) — **25 passing tests**
  (`ml/training/tests/`), including regression tests for two real ONNX
  export bugs found and fixed during development (see that file's
  `export_onnx` docstring). Not yet trained against real PTB-XL data —
  needs a run outside this sandbox with `physionet.org` access.
- **§1.4/§7.4 dataset infrastructure**: download/manifest-building
  scripts for PTB-XL, CPSC2018, and PhysioNet Challenge 2024
  (`ml/datasets/download_*.py`), plus a **configurable label taxonomy**
  (`ml/datasets/label_taxonomy.py`) mapping SCP-ECG diagnostic codes to
  internal finding labels — required by §7.4 so the label set isn't
  hard-coded. Manifest-building logic is unit-tested against synthetic
  PTB-XL/CPSC2018-shaped CSVs; the download step itself needs network
  access this sandbox doesn't have.
- **[EVIDENCE-2] Multi-vendor triage hardening**: structural review of four
  further real, multi-vendor CTMT bundles (no patient data retained — see
  §20 item 9) surfaced schema gaps (PVC count, per-phase target-HR %,
  all-12-lead ST reporting) and a real misassignment risk — some vendors
  label recovery captures by elapsed time (`Recovery(5:12)`) rather than
  an ordinal, which a naive parser could misread as `recovery_1`. Fixed
  via punctuation-tolerant regex with an explicit negative-lookahead
  (`app/ml/triage/classify.py`), schema additions
  (`alembic/versions/0003_evidence2_ctmt_fields.py`), and 7 new regression
  tests encoding the exact failure mode found. See
  `docs/MASTER_BUILD_PROMPT.md` for the full structural findings.
- **Real document-type triage (§7.0)**: OCR'd-header keyword/pattern
  heuristic distinguishing `ecg_rhythm_strip` / `tmt_summary_table` /
  `tmt_stage_median_capture` / `out_of_scope`, including phase-name
  detection for median-capture pages across the full 13-phase enum, and
  specific (not generic) rejection reasons for out-of-scope pages —
  tested against synthetic fixtures for all four document types
  (`ml/datasets/synthetic_document_fixtures.py`,
  `backend/tests/test_triage_classifier.py`, 11 tests). Out-of-scope pages
  are now correctly rejected and removed from the pipeline at triage time
  instead of defaulting to `ecg_rhythm_strip`.
- **Real preprocessing (§7.1)**: OpenCV grayscale/denoise/deskew
  (Hough-line angle detection)/perspective-correction (document-quad
  detection + homography) + a quality gate combining blur variance,
  brightness histogram, and doc-detection confidence, returning a
  *specific* rejection reason (F2) — not a generic failure.
- **Real OCR (§7.2 points 1–3, 5)**: Tesseract header-field extraction,
  including the mandatory calibration-string parse (`"25 mm/s 10 mm/mV
  ~0.5-40Hz"` → paper speed / gain), with real per-field Tesseract
  confidence scores. The handwriting path (§7.2 point 4) is a documented
  stub pending a fine-tuned TrOCR checkpoint — see
  `app/ml/ocr/handwriting.py`.
- **Real ECG digitization (§7.3)**: Hough/autocorrelation-based grid-spacing
  detection → calibration derived from the measured grid (cross-checked
  against the OCR'd calibration string, never a fixed assumption),
  adaptive-threshold trace extraction, resampling to 500Hz, and an SNR
  quality metric. A known calibration-accuracy limitation (bold vs. fine
  gridline period selection) is flagged in-code rather than silently shipped.
- A synthetic ECG-on-grid-paper fixture generator
  (`ml/datasets/synthetic_ecg_fixture.py`) used by
  `backend/tests/test_ml_pipeline_modules.py` to exercise the real
  preprocessing → OCR → digitization chain end-to-end without depending on
  external dataset downloads at test time.
- **The clinician-approval hard gate (§8.3) is fully implemented and
  tested**, including the DB-level `CHECK` constraint, the transactional
  review-service, and the negative test proving a direct FHIR-push
  attempt against an unapproved report always returns 409.
- Synthetic CTMT data generator scaffold (§7.5) producing the
  phase-by-phase summary-table schema with clinically-grounded ST-deviation
  labeling logic.

Not yet implemented (tracked against §16.1/§16.3):
- TrOCR handwriting-OCR path (needs a fine-tuned checkpoint + labeled data).
- Actually running the ECG classifier training against real PTB-XL data
  (architecture, training loop, and ONNX export are built and tested —
  only needs a machine with physionet.org access to run
  `download_ptbxl.py` then `train_ecg_classifier.py`).
- Real CTMT classifier training and ONNX/sklearn inference wiring (the
  synthetic data generator exists; the model itself doesn't yet).
- Real explainability (Grad-CAM/SHAP) artifact generation.
- Frontend pages are route-level placeholders pending the real
  `<EcgTraceViewer>`/`<HeatmapOverlay>`/`<ConfidenceBadge>` components.
- Retrospective validation harness (§15.4).

See §22 for the suggested week-by-week build sequence.


## PDF page detection (new, Phase 2)
See `docs/PDF_PIPELINE.md` and `docs/AUDIT.md`. **Clinical predictions are disabled** (`CLINICAL_PREDICTIONS_ENABLED=false`):
no prediction target, labels, or validated model exist yet. Previously, a hardcoded fake finding was emitted; it has been removed.

### Run and verify (Windows PowerShell)
```powershell
# Full stack (requires Docker Desktop)
cd infra
docker compose config                      # validate the compose file
docker compose up --build -d               # postgres, redis, minio, migrate, api, worker, frontend
docker compose logs backend-migrate        # expect: Running upgrade ... -> 0004_pdf_page_manifest
curl http://localhost:8000/healthz         # {"status":"ok"}
docker compose exec backend-api python scripts/create_user.py --username clinician1@example.org --role clinician   # prompts for a password
# Frontend: http://localhost:5173

# Backend tests (need Postgres with pgvector + a test database)
docker compose exec postgres psql -U ecg_app -d ecg_ctmt -c "CREATE DATABASE ecg_ctmt_test;"
cd ..\backend
pip install -e ".[dev]"                    # Tesseract must be on PATH for OCR tests
python scripts\static_check.py             # dependency-free import/name/kwarg check
python -m pytest -q                        # all backend tests incl. tests\pdfpipeline and tests\test_pdf_manifest_api.py
python -m unittest tests.pdfpipeline.test_pdf_pipeline -v   # PDF tests only (no DB needed)
cd ..; python -m unittest discover -s ml\tests -v          # dataset tooling tests (no DB needed)

# Frontend
cd ..\frontend
npm install
npm run build                              # tsc -b && vite build
```


### Phase 5 (training/evaluation framework)
See `docs/TRAINING.md`. Clinical training is **blocked** (`python ml\training\gates.py ...` exits 3 on all current data); the page-classifier
framework refuses to evaluate without human-verified labels unless `--development-only` (stamped, not a performance claim).
