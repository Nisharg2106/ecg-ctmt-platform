# Phase 11 — Stage B: ECG Digitization Technical Guide

## 1. Overview

The `backend/digitization/` package implements offline, deterministic, non-destructive ECG PDF-to-waveform digitization for Phase 11 Stage B. It processes synthetic ECG PDF pages directly from rendered bitmaps via `pypdfium2`, `numpy`, `opencv-python-headless`, and `pillow`, without external OCR APIs, cloud services, or machine-learning model training.

---

## 2. Package Architecture

| Module | Responsibility |
| --- | --- |
| [backend/digitization/schema.py](backend/digitization/schema.py) | Typed contracts: `CalibrationState`, `LeadExtractionStatus`, `LayoutType`, `LeadWaveform`, `LeadValidationMetrics` (`acceptance_status`), `DigitizationResult`. |
| [backend/digitization/source_loader.py](backend/digitization/source_loader.py) | Read-only PDF loading, SHA-256 provenance, memory/pixel safety caps (`50 MB`, `15 MP`), `pypdfium2` rendering. |
| [backend/digitization/label_verifier.py](backend/digitization/label_verifier.py) | Morphological local-background trace masking (`compute_adaptive_trace_mask`) & multi-scale template recognition (`recognize_printed_lead_label`) for all 12 standard lead names. |
| [backend/digitization/grid_detector.py](backend/digitization/grid_detector.py) | Header banner exclusion, Hough skew deskewing, local-contrast grid segmentation (immune to uneven shading and white-margin JPEG chroma bleed), projection orientation ratio, 1D FFT spatial scale (`px/mm`) with 5 mm & 2.5 mm harmonic unwrapping. |
| [backend/digitization/calibration.py](backend/digitization/calibration.py) | Upward square calibration pulse measurement ($1.0\text{ mV}, 0.2\text{ s}$) using outer step edges + multi-row consistency checks and strict non-defaulting calibration states. |
| [backend/digitization/layout_detector.py](backend/digitization/layout_detector.py) | Row-band baseline detection, structural layout + printed lead validation (`validate_and_infer_layout`), pulse-snapped column origins (`3x4_rhythm` Col 0 & `6x2` Col 1), overflow/ROI geometry, pulse suffix skipping. |
| [backend/digitization/waveform_extractor.py](backend/digitization/waveform_extractor.py) | Adaptive illumination-normalized ink isolation, printed label masking, continuity-guided sub-pixel intensity centroiding, clip/collision/gap/flatline checks. |
| [backend/digitization/validator.py](backend/digitization/validator.py) | Unsmoothed linear projection onto 500 Hz ground truth; computes strict zero-lag metrics (`pearson_r`, `mae_mv`, `rmse_mv`, `amplitude_error_mv`, `dt`) and bounded-lag diagnostics (`pearson_r_aligned`) without promoting failures. |
| [backend/digitization/pipeline.py](backend/digitization/pipeline.py) | End-to-end orchestrator (`digitize_ecg_pdf`) and versioned JSON/NPZ serializer (`save_digitization_outputs`). |

---

## 3. Structural Verification, Calibration & Lead Status Semantics

### 3.1 Anti-Guessing Layout Rule
`validate_and_infer_layout()` never infers `3x4_rhythm`, `6x2`, or `12x1` from horizontal band count alone. Before assigning any lead name, it requires:
- `orientation_ratio >= 0.75` (rejects `90°`, `180°`/`270°` landscape/portrait swaps and unoriented sheets).
- `baseline_pitch_cv <= 0.25`.
- Continuous Row 4 rhythm strip ink coverage `>= 0.75` for `3x4_rhythm`.
- Verified printed lead order: `< 3` out-of-order 12-lead mismatches AND `>= 9 / 12` slots matching expected lead labels.

Failure of any check returns `LayoutType.UNKNOWN` with **`leads == {}`** and explicit diagnostic `layout_evidence`.

### 3.2 Mutually Exclusive Calibration States (`CalibrationState`)
Never silently defaults to `25 mm/s` or `10 mm/mV`:
1. `GROUND_TRUTH_KNOWN`: Calibration passed explicitly from ground-truth metadata.
2. `DETECTED`: Both millimeter grid scale (`px_per_mm`) AND consistent upward `1.0 mV` calibration pulses across rows are detected.
3. `USER_SUPPLIED`: Explicit `--speed` and `--gain` supplied by caller.
4. `UNKNOWN`: Millimeter grid or calibration pulse absent without external calibration; raw pixel coordinates returned (`voltage_mv=None, time_seconds=None`).
5. `FAILED`: Unreadable PDF, partial user parameters (speed without gain), inconsistent multi-row pulse dimensions (`spread > 35%`), or missing trace rows.

### 3.3 Failure-Transparent `LeadExtractionStatus` & `acceptance_status`
- `LeadExtractionStatus.SUCCESS`: Validated printed label, calibrated physical units, no vertical ROI clipping, no horizontal overflow, no multi-trace column collision, and non-flatline trace.
- `LeadExtractionStatus.PARTIAL`: Waveform extracted cleanly, but printed lead label verification fell below cutoff (`min_confidence=0.56`) or excessive sample gaps exist.
- `LeadExtractionStatus.OVERLAP_OR_CLIPPED`: Waveform collided vertically across adjacent baselines/rows, clipped vertical ROI bounds, or overflowed horizontal column duration (`50 mm/s` in `3x4_rhythm`).
- `LeadExtractionStatus.UNCALIBRATED`: Calibration state is `UNKNOWN`/`FAILED`; raw pixel arrays only.
- `LeadExtractionStatus.MISSING_LEAD`: Trace is flatline / absent (validated via `MISSING_LEAD_VERIFIED` only when ground truth confirms near-zero signal variance).
- Strict acceptance (`acceptance_status == "PASSED"`) requires `status == SUCCESS`, zero-lag `pearson_r >= 0.95`, `mae_mv <= 0.05`, and `|time_offset_s| <= 0.02`. Traces violating only zero-lag `r` receive `BELOW_CORRELATION_THRESHOLD`.

---

## 4. Coordinate Conversion Formulas

When `calibration.is_calibrated` is `True`:

$$t(x) = \frac{x - x_{\text{origin}}}{S_{\text{px/mm}} \times v_{\text{paper}}}$$

$$V(y) = \frac{y_{\text{baseline}} - y}{S_{\text{px/mm}} \times g_{\text{voltage}}}$$

---

## 5. CLI Usage (Windows PowerShell)

```powershell
# Basic digitization (prints summary to stdout)
.venv\Scripts\python backend/scripts/digitize_ecg.py <input.pdf>

# Recommended 200 DPI digitization with GT comparison and JSON/NPZ output
.venv\Scripts\python backend/scripts/digitize_ecg.py `
  backend/tests/fixtures/phase11/generated/synthetic_ecg_sample.pdf `
  --dpi 200 `
  --ground-truth backend/tests/fixtures/phase11/generated/synthetic_ecg_sample_ground_truth.json `
  --out scratch/digitization_out

# Explicit calibration for plain/pulseless scans
.venv\Scripts\python backend/scripts/digitize_ecg.py <input.pdf> --speed 25 --gain 10 --json
```

### Reading Output Waveforms in Python

```python
import numpy as np

with np.load("scratch/digitization_out/synthetic_ecg_sample_waveforms.npz") as npz:
    lead_ii_t = npz["II_time_s"]       # float32 seconds (only when calibrated)
    lead_ii_v = npz["II_voltage_mv"]   # float32 millivolts (only when calibrated)
    rhythm_v = npz["II_rhythm_voltage_mv"]
```
