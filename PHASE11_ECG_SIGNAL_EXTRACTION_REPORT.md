# Phase 11 — ECG Signal Extraction Report

**Overall Verdict:** `PHASE11_BLOCKED` (live Compose verification pending Docker Desktop)  
**Real-World ECG Validation Verdict:** `NOT_PERFORMED` (synthetic ECG PDFs only; no real hospital ECGs evaluated)  
**Policy Gate:** `CLINICAL_PREDICTIONS_ENABLED=false`  

## Pipeline & Storage Summary
- **Package:** `backend/digitization/` (packaged in wheel and `backend/Dockerfile` `builder` stage).
- **Capabilities:**
  - Structural layout validation (`3x4_rhythm`, `6x2`, `12x1`) with printed 12-lead label verification (`label_verifier.py`).
  - Non-defaulting calibration pulse detection (`GROUND_TRUTH_KNOWN`, `DETECTED`, `USER_SUPPLIED`, `UNKNOWN`, `FAILED`).
  - Uncalibrated pixel-coordinate fallback (`raw_x_pixels`, `raw_y_pixels`) with explicit `UNCALIBRATED` labeling.
  - Missing-sample gap preservation (`NaN` -> JSON `null` in `/waveform` endpoint, rendered as broken SVG segments in `ExtractedWaveformPlot`).
  - Preserves fractional `sampling_rate_hz` and `LeadWaveform.duration_seconds` -> `duration_s`.
- **Reused Stage B Benchmark Details:** See [PHASE11_STAGE_B_IMPLEMENTATION_REPORT.md](file:///c:/Users/NISHARG/Desktop/ECG-CTMT%20files/ecg-ctmt-platform-phase8/PHASE11_STAGE_B_IMPLEMENTATION_REPORT.md) and [PHASE11_STAGE_B_LIMITATIONS.md](file:///c:/Users/NISHARG/Desktop/ECG-CTMT%20files/ecg-ctmt-platform-phase8/PHASE11_STAGE_B_LIMITATIONS.md) (`13/13` strict zero-lag pass on synthetic `200 DPI` `3x4_rhythm`; `10/13` at `150 DPI`).
- **Stage F UI & API:** Upload-scoped `GET /api/v1/uploads/{upload_id}/extractions/ecg/{extraction_id}/waveform` returns bounded single-lead arrays without exposing `s3://` URIs.
