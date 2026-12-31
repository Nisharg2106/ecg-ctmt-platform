# Phase 11 — Dataset Inventory Report

**Overall Verdict:** `PHASE11_BLOCKED` (live Compose verification pending Docker Desktop)  
**Policy Gate:** `CLINICAL_PREDICTIONS_ENABLED=false`  

## Read-Only Inventory Design (`dataset_inventory.py`)
- **Service & CLI:** [backend/app/services/dataset_inventory.py](file:///c:/Users/NISHARG/Desktop/ECG-CTMT%20files/ecg-ctmt-platform-phase8/backend/app/services/dataset_inventory.py) and [backend/scripts/dataset_inventory.py](file:///c:/Users/NISHARG/Desktop/ECG-CTMT%20files/ecg-ctmt-platform-phase8/backend/scripts/dataset_inventory.py) (`--json`, `--out`).
- **Counting Unit & Pairing:** One `Upload` = one visit (`upload_visit`). Multi-page PDFs and post-approval reruns never inflate visit counts. Separates `paired_evidence` (both ECG and CTMT evidence present) from `paired_extracted` (current non-failed/unsupported/pending runs with ≥1 extracted ECG lead waveform and ≥1 `extracted` CTMT measurement).
- **Granular Breakdowns:** Separates calibrated vs. uncalibrated ECG traces/leads, excludes `failed`/`unsupported`/`pending` runs from successful totals, separates CTMT `missing` vs. `not_applicable` vs. `ambiguous` vs. `unreadable`, and tracks `visits_current_differs_from_approved_snapshot`.
- **Label Separation:** `labels.availability` (`visits_with_approved_draft`, `visits_with_rag_finding_labels`) is strictly separated from `labels.confirmation` (`status: "not_assessed"`, `confirmed_clinical_labels: null`).
- **Privacy:** Excludes `hospital_reference_key`, `upload_id`, `original_filename`, `s3://` URIs, `narrative_text`, and `original_text` from both JSON and text outputs (verified in `test_phase11_stage_g.py`).
