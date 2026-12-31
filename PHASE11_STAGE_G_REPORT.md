# Phase 11 — Stage G Report: Read-Only Aggregate Dataset Inventory

**Status:** Implemented & Verified Locally (PostgreSQL 18.7)  
**Clinical Prediction Flag:** `CLINICAL_PREDICTIONS_ENABLED=false`  

## Scope & Implementation
- [backend/app/services/dataset_inventory.py](backend/app/services/dataset_inventory.py) & [backend/scripts/dataset_inventory.py](backend/scripts/dataset_inventory.py):
  - Pure `SELECT` read-only inventory using `upload_visit` (`Upload.id`) as the counting unit (no double-counting across pages or reruns).
  - Separates `paired_evidence` from `paired_extracted`, calibrated vs. uncalibrated ECG traces/leads, `missing` vs. `not_applicable` CTMT fields, and excludes `failed`/`unsupported`/`pending` runs from successful extraction totals.
  - Compares `is_current` run IDs against approved `DraftReport` snapshots (`visits_current_differs_from_approved_snapshot`).
  - Keeps `labels.availability` separate from `labels.confirmation` (`status: "not_assessed"`, `confirmed_clinical_labels: null`).
  - Excludes patient identifiers, filenames, `s3://` URIs, and raw report text from both JSON and text outputs.
- `test_phase11_stage_g.py`: `1 passed`.
