# Phase 11 — Validation Report

**Overall Verdict:** `PHASE11_BLOCKED` (live Compose verification pending Docker Desktop)  
**Real-World ECG Validation Verdict:** `NOT_PERFORMED` (unvalidated on real patient/hospital ECG PDFs)  
**Clinical Label Readiness:** `NOT_ASSESSED`  
**Policy Gate:** `CLINICAL_PREDICTIONS_ENABLED=false`  

## 1. Synthetic Validation (Verified Locally)
- Verified on disposable `PostgreSQL 18.7 (Ubuntu 18.7-0ubuntu0.26.04.1)` with `pgvector 0.8.1` and Alembic head `0010_stage_e2_review_bind`:
  - Synthetic vector and raster ECG PDFs (`3x4_rhythm`, `6x2`, `12x1`) and synthetic `alpha` CTMT PDFs (text and OCR).
  - Uncalibrated pixel traces, fractional `sampling_rate_hz` (`498.75 Hz`), `NaN` waveform gap preservation, CTMT `missing` vs. `not_applicable` vs. `ambiguous` states, cross-upload `404` isolation, PDF-only upload `422` enforcement, `HTTP 409` superseded-snapshot review protection, and post-approval rerun snapshot preservation.

## 2. Real-World Validation (Separate Verdict)
- **Verdict:** `NOT_PERFORMED` — No real clinical or hospital ECG/CTMT PDFs have been tested. Real-world scanning artifacts, vendor layout diversity, and clinical calibration accuracy remain unvalidated.

## 3. Clinical Label Readiness
- **Status:** `NOT_ASSESSED` — No authoritative clinical outcome/ground-truth label source exists in the schema. Approved `DraftReport` rows, PDF conclusions, and `ValidatedCase.finding_labels` are never counted as confirmed clinical labels.

## 4. Compose / PostgreSQL 16 Validation
- **Status:** `BLOCKED` (Docker Desktop not running; `//./pipe/dockerDesktopLinuxEngine` unavailable).
