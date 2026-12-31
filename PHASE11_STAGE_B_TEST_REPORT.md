# Phase 11 — Stage B Test Execution Report

**Verification Scope:** Post-remediation execution on `ecg-ctmt-platform-phase8` (Python `3.11.9`, Pytest `9.2.0`)  
**Coverage:** Remediated Stage B suite ([test_phase11_stage_b.py](backend/tests/test_phase11_stage_b.py)), Stage A regression ([test_phase11_stage_a.py](backend/tests/test_phase11_stage_a.py)), existing PDF pipeline & ML contracts, offline CLI end-to-end verification, and SHA-256 baseline integrity checks.

---

## 1. Automated Pytest Execution Results

| Test Suite Command | Outcome | Duration |
| --- | --- | --- |
| `.venv\Scripts\python -m pytest backend/tests/test_phase11_stage_b.py -v` | **39 passed, 0 failed, 0 skipped** | `94.53s` |
| `.venv\Scripts\python -m pytest backend/tests/test_phase11_stage_b.py backend/tests/test_phase11_stage_a.py backend/tests/pdfpipeline/test_pdf_pipeline.py backend/tests/ml_contracts/ -v` | **149 passed, 0 failed, 0 skipped** | `115.62s` |

*(Database-dependent API route integration tests requiring a live PostgreSQL instance on port 5435 were excluded, maintaining offline research isolation.)*

---

## 2. Stage B Test Breakdown (`39 / 39 Passing`)

| Test Group | Passed | Behaviors Verified |
| --- | ---: | --- |
| `TestSourceIntegrityBlankAndMalformedInputs` | 6 | Pristine SHA-256 unchanged; missing file & corrupt PDF bytes return `FAILED`; blank white page returns `UNKNOWN` + zero leads; non-ECG CTMT report & 4-row table rejected as `UNKNOWN` (`leads == {}`) |
| `TestGridRegionAndAsymmetricMargins` | 5 | `pink`, `green`, and `gray` millimeter grids detected (`5.907–5.908 px/mm`); `plain` paper disables grid scaling & calibration; asymmetric wide left/right margins (`left=160, right=40, top=140`) preserve calibration & lead accuracy |
| `TestMultiStateCalibrationAndAmbiguity` | 9 | Auto-detected `(25, 10)`, `(50, 10)`, `(25, 5)`, `(25, 20)`; missing calibration pulse forces `UNKNOWN` & `UNCALIBRATED` leads; malformed/inconsistent multi-row pulse widths fail calibration (`FAILED`); `USER_SUPPLIED`; partial user params fail (`FAILED`); `GROUND_TRUTH_KNOWN` |
| `TestLayoutOrientationAndLeadIdentityVerification` | 6 | Gross `90°`, `180°`, `270°` rotations rejected (`UNKNOWN`, `0` leads); invalid lead labels (`CH1..CH12`) rejected; unfamiliar swapped lead order rejected; obscured/missing labels rejected |
| `TestStrictPerLeadAcceptanceAndFailureTransparency` | 7 | `200 DPI` `3x4_rhythm` **all 13 traces strictly pass zero-lag** (`r >= 0.95, MAE <= 0.05, |dt| <= 0.02`); `150 DPI` sample reports `aVL` transparently as `BELOW_CORRELATION_THRESHOLD`; `6x2` Col 1 (`V1`–`V6`) achieves `dt == 0.0000 s`; `20 mm/mV` `V2` extracts unclipped (`PASSED`) while Row 0/1 overlap is flagged; `50 mm/s` horizontal overflow flagged `OVERLAP_OR_CLIPPED`; `12x1 @ 5 mm/mV` vs `12x1 @ 10 mm/mV` row collisions; calibration pulse excluded from Lead `I` |
| `TestNoiseMissingContrastIlluminationAndOutputs` | 6 | Faded `0.50` contrast + uneven horizontal illumination (`0.65..1.0`) recovers cleanly; extreme `0.15` washed-out contrast fails safely without guessing leads; clean vs. noisy separation; missing lead `V3` flagged (`MISSING_LEAD` -> `MISSING_LEAD_VERIFIED`); mild tilt `1.5°` + blur `0.6 px` deskew recovery; JSON + `.npz` loadable output & zero PHI leakage |

---

## 3. CLI Verification (`synthetic_ecg_sample.pdf @ 150 DPI`)

Command executed:
```powershell
.venv\Scripts\python backend/scripts/digitize_ecg.py backend/tests/fixtures/phase11/generated/synthetic_ecg_sample.pdf --ground-truth backend/tests/fixtures/phase11/generated/synthetic_ecg_sample_ground_truth.json --out "<scratch_dir>" --dpi 150
```

Observed output (`Layout: 3x4_rhythm`, `Grid: pink`, `px/mm = 5.9071`, `Calibration: DETECTED 25.0 mm/s, 10.0 mm/mV`):

| Lead | Status | Label Verified (`Detected`) | Zero-Lag $r$ | Aligned $r$ | MAE Zero ($\text{mV}$) | RMSE ($\text{mV}$) | Time Offset $dt$ ($\text{s}$) | Strict Acceptance Status |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | --- |
| `I` | `SUCCESS` | `True` (`I`) | `0.9800` | `0.9800` | `0.0156` | `0.0431` | `+0.0000` | **PASSED** |
| `aVR` | `SUCCESS` | `True` (`aVR`) | `0.9426` | `0.9901` | `0.0301` | `0.0917` | `-0.0060` | **BELOW_CORRELATION_THRESHOLD** |
| `V1` | `PARTIAL` | `False` (`None`) | `0.9689` | `0.9949` | `0.0189` | `0.0554` | `-0.0040` | **PARTIAL** |
| `V4` | `SUCCESS` | `True` (`V4`) | `0.9845` | `0.9845` | `0.0197` | `0.0544` | `+0.0000` | **PASSED** |
| `II` | `SUCCESS` | `True` (`II`) | `0.9867` | `0.9867` | `0.0216` | `0.0594` | `+0.0000` | **PASSED** |
| `aVL` | `SUCCESS` | `True` (`aVL`) | `0.8591` | `0.9385` | `0.0121` | `0.0240` | `-0.0060` | **BELOW_CORRELATION_THRESHOLD** |
| `V2` | `SUCCESS` | `True` (`V2`) | `0.9715` | `0.9936` | `0.0272` | `0.0719` | `-0.0040` | **PASSED** |
| `V5` | `SUCCESS` | `True` (`V5`) | `0.9868` | `0.9868` | `0.0191` | `0.0546` | `+0.0000` | **PASSED** |
| `III` | `SUCCESS` | `True` (`III`) | `0.9927` | `0.9927` | `0.0098` | `0.0176` | `+0.0000` | **PASSED** |
| `aVF` | `SUCCESS` | `True` (`aVF`) | `0.9564` | `0.9864` | `0.0268` | `0.0693` | `-0.0060` | **PASSED** |
| `V3` | `SUCCESS` | `True` (`V3`) | `0.9585` | `0.9779` | `0.0274` | `0.0603` | `-0.0040` | **PASSED** |
| `V6` | `SUCCESS` | `True` (`V6`) | `0.9871` | `0.9871` | `0.0159` | `0.0415` | `+0.0000` | **PASSED** |
| `II_rhythm` | `SUCCESS` | `True` (`II`) | `0.9707` | `0.9768` | `0.0282` | `0.0819` | `+0.0020` | **PASSED** |

- **Strict Zero-Lag Lead Pass Count (`150 DPI`):** **`10 / 13`**.
- **Strict Zero-Lag Lead Pass Count (`200 DPI`):** **`13 / 13`** (see [PHASE11_STAGE_B_ACCEPTANCE_CLOSURE.md](PHASE11_STAGE_B_ACCEPTANCE_CLOSURE.md) for the complete 200 DPI table).

---

## 4. Baseline & Safety Integrity Verification

- `baseline_manifest.json` (Phase 8 original): **`339 / 339` intact (`missing=[]`, `modified=[]`)**.
- Stage A fixtures, census CLI & tests: **`18 / 18` intact (`changed=[]`)**.
- `clinical_predictions_enabled`: Verified **`False`** in [backend/app/core/config.py](backend/app/core/config.py#L26).
- Network/OCR import check across `backend/digitization/*.py`: **`0` hits**.
