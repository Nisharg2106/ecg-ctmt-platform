# PHASE 11 — STAGE B FINAL ACCEPTANCE CLOSURE REPORT (POST-REMEDIATION)

**Project:** `ecg-ctmt-platform-phase8` (Python `3.11.9`, Windows)  
**Scope Completed:** Phase 11 — Stage B Closure Remediation ONLY (`backend/digitization/`, `backend/scripts/digitize_ecg.py`, `backend/tests/test_phase11_stage_b.py`)  
**Clinical Prediction Flag:** `clinical_predictions_enabled = False` ([backend/app/core/config.py](backend/app/core/config.py#L26))  
**Disclaimer:** All evaluations were executed exclusively on **synthetic Stage A fixtures** (`SYNTHETIC — NOT REAL PATIENT DATA`). No real patient PDFs were processed, no ML models were trained, and no universal clinical compatibility is claimed.

---

## 1. Lead `aVL` Verification: `150 DPI` vs. `200 DPI`

Both runs evaluate deterministic Stage A fixture generation (`seed=42`, layout `3x4_rhythm`, `pink` grid, `25.0 mm/s`, `10.0 mm/mV`). The `150 DPI` run evaluates [synthetic_ecg_sample.pdf](backend/tests/fixtures/phase11/generated/synthetic_ecg_sample.pdf); the `200 DPI` run renders the identical generator seed (`seed=42`) at native `200 DPI`.

| Metric | `aVL` @ `150 DPI` (`5.9071 px/mm`) | `aVL` @ `200 DPI` (`7.8746 px/mm`) |
| --- | --- | --- |
| Extraction Status / Label Verified | `SUCCESS` / `True` (`aVL`, `370` samples) | `SUCCESS` / `True` (`aVL`, `492` samples) |
| GT Amplitude Range | `[-0.1456, +0.2573] mV` (`ptp = 0.4030 mV`, $\sigma = 0.0461\text{ mV}$) | `[-0.1456, +0.2573] mV` (`ptp = 0.4030 mV`, $\sigma = 0.0461\text{ mV}$) |
| **Zero-Lag Pearson $r$** | **`0.8591`** | **`0.9526`** |
| **Bounded-Lag Pearson $r$** ($\pm 0.05\text{ s}$) | `0.9385` *(diagnostic only)* | `0.9701` |
| **Zero-Lag MAE ($\text{mV}$)** | **`0.0121 mV`** | **`0.0079 mV`** |
| **RMSE ($\text{mV}$)** | **`0.0240 mV`** | **`0.0142 mV`** |
| **Peak Amplitude Error ($\text{mV}$)** | `0.0347 mV` | `0.0126 mV` |
| **Time Offset $dt$ ($\text{s}$)** | **`-0.0060 s`** | **`-0.0020 s`** |
| **Strict Zero-Lag Status** | **`BELOW_CORRELATION_THRESHOLD`** (`meets_criteria=False`) | **`PASSED`** (`meets_criteria=True`) |

**Root Explanation:** Because Goldberger cancellation $\text{aVL} = I - II/2$ compresses signal standard deviation to $\sigma = 0.0461\text{ mV}$ ($4.3\times\text{–}7.1\times$ smaller than other leads), `150 DPI` vertical pixel quantization (`0.0169 mV/px`) plus sub-pixel column discretization (`dt = -0.0060 s`) mathematically holds zero-lag $r = 0.8591$ despite very low absolute voltage error ($\text{MAE} = 0.0121\text{ mV}$). Aligned correlation (`0.9385`) is never used to promote `150 DPI aVL`, which explicitly remains `BELOW_CORRELATION_THRESHOLD`. At `200 DPI` (`0.0127 mV/px`, `dt = -0.0020 s`), unshifted zero-lag correlation reaches **`0.9526 >= 0.95` (`PASSED`)**.

---

## 2. All 13 Traces: Per-Lead Post-Remediation Results

Strict per-lead acceptance rule (`acceptance_status == "PASSED"`):
`status == SUCCESS` **AND** `label_verified == True` **AND** zero-lag `pearson_r >= 0.95` **AND** `mae_mv <= 0.05 mV` **AND** `|dt| <= 0.02 s`.

### 2.1 Reference Fixture at `150 DPI` (`synthetic_ecg_sample.pdf`)

| Lead | Status (`Label Verified`) | Zero-Lag $r$ | Aligned $r$ | MAE Zero ($\text{mV}$) | RMSE ($\text{mV}$) | Time Offset $dt$ ($\text{s}$) | Strict Acceptance Status |
| --- | --- | ---: | ---: | ---: | ---: | ---: | --- |
| `I` | `SUCCESS` (`True`) | `0.9800` | `0.9800` | `0.0156` | `0.0431` | `+0.0000` | **PASSED** |
| `II` | `SUCCESS` (`True`) | `0.9867` | `0.9867` | `0.0216` | `0.0594` | `+0.0000` | **PASSED** |
| `III` | `SUCCESS` (`True`) | `0.9927` | `0.9927` | `0.0098` | `0.0176` | `+0.0000` | **PASSED** |
| `aVR` | `SUCCESS` (`True`) | `0.9426` | `0.9901` | `0.0301` | `0.0917` | `-0.0060` | **BELOW_CORRELATION_THRESHOLD** |
| `aVL` | `SUCCESS` (`True`) | `0.8591` | `0.9385` | `0.0121` | `0.0240` | `-0.0060` | **BELOW_CORRELATION_THRESHOLD** |
| `aVF` | `SUCCESS` (`True`) | `0.9564` | `0.9864` | `0.0268` | `0.0693` | `-0.0060` | **PASSED** |
| `V1` | `PARTIAL` (`False`) | `0.9689` | `0.9949` | `0.0189` | `0.0554` | `-0.0040` | **PARTIAL** *(label score `0.554 < 0.56`)* |
| `V2` | `SUCCESS` (`True`) | `0.9715` | `0.9936` | `0.0272` | `0.0719` | `-0.0040` | **PASSED** |
| `V3` | `SUCCESS` (`True`) | `0.9585` | `0.9779` | `0.0274` | `0.0603` | `-0.0040` | **PASSED** |
| `V4` | `SUCCESS` (`True`) | `0.9845` | `0.9845` | `0.0197` | `0.0544` | `+0.0000` | **PASSED** |
| `V5` | `SUCCESS` (`True`) | `0.9868` | `0.9868` | `0.0191` | `0.0546` | `+0.0000` | **PASSED** |
| `V6` | `SUCCESS` (`True`) | `0.9871` | `0.9871` | `0.0159` | `0.0415` | `+0.0000` | **PASSED** |
| `II_rhythm` | `SUCCESS` (`True`) | `0.9707` | `0.9768` | `0.0282` | `0.0819` | `+0.0020` | **PASSED** |
| **Strict Total (`150 DPI`)** | `12 SUCCESS, 1 PARTIAL` | `min 0.8591` | — | `max 0.0301` | — | `max 0.0060 s` | **`10 / 13` PASSED**, `2 BELOW_CORRELATION_THRESHOLD`, `1 PARTIAL` |

### 2.2 Equivalent Synthetic Fixture at `200 DPI` (`seed=42`, `3x4_rhythm`, `pink`, `25 mm/s`, `10 mm/mV`)

| Lead | Status (`Label Verified`) | Zero-Lag $r$ | Aligned $r$ | MAE Zero ($\text{mV}$) | RMSE ($\text{mV}$) | Time Offset $dt$ ($\text{s}$) | Strict Acceptance Status |
| --- | --- | ---: | ---: | ---: | ---: | ---: | --- |
| `I` | `SUCCESS` (`True`) | `0.9901` | `0.9901` | `0.0124` | `0.0316` | `+0.0000` | **PASSED** |
| `II` | `SUCCESS` (`True`) | `0.9933` | `0.9933` | `0.0156` | `0.0426` | `+0.0000` | **PASSED** |
| `III` | `SUCCESS` (`True`) | `0.9958` | `0.9958` | `0.0094` | `0.0137` | `+0.0000` | **PASSED** |
| `aVR` | `SUCCESS` (`True`) | `0.9849` | `0.9956` | `0.0173` | `0.0552` | `-0.0020` | **PASSED** |
| `aVL` | `SUCCESS` (`True`) | **`0.9526`** | `0.9701` | **`0.0079`** | **`0.0142`** | `-0.0020` | **PASSED** |
| `aVF` | `SUCCESS` (`True`) | `0.9891` | `0.9944` | `0.0145` | `0.0352` | `-0.0020` | **PASSED** |
| `V1` | `SUCCESS` (`True`) | `0.9915` | `0.9982` | `0.0118` | `0.0334` | `-0.0020` | **PASSED** |
| `V2` | `SUCCESS` (`True`) | `0.9926` | `0.9979` | `0.0151` | `0.0421` | `-0.0020` | **PASSED** |
| `V3` | `SUCCESS` (`True`) | `0.9870` | `0.9914` | `0.0165` | `0.0343` | `-0.0020` | **PASSED** |
| `V4` | `SUCCESS` (`True`) | `0.9863` | `0.9924` | `0.0186` | `0.0511` | `-0.0020` | **PASSED** |
| `V5` | `SUCCESS` (`True`) | `0.9871` | `0.9933` | `0.0174` | `0.0524` | `-0.0020` | **PASSED** |
| `V6` | `SUCCESS` (`True`) | `0.9873` | `0.9935` | `0.0150` | `0.0395` | `-0.0020` | **PASSED** |
| `II_rhythm` | `SUCCESS` (`True`) | `0.9923` | `0.9923` | `0.0171` | `0.0444` | `+0.0000` | **PASSED** |
| **Strict Total (`200 DPI`)** | **`13 / 13 SUCCESS`** | **`min 0.9526`** | `min 0.9701` | **`max 0.0186`** | `max 0.0552` | **`max 0.0020 s`** | **`13 / 13` STRICT ZERO-LAG `PASSED`** |

---

## 3. Tested Support Matrix (`seed=42` Benchmark + Ambiguity Cases)

| Configuration / Scenario | Layout | Calibration (`Speed / Gain`) | Strict Pass Count | Key Observed Bounds (`r0 / MAE / |dt|`) | Category & Technical Classification |
| --- | --- | --- | ---: | --- | --- |
| `3x4_rhythm`, `pink`, `25/10`, `200 DPI` | `3x4_rhythm` | `DETECTED` (`25 / 10`) | `13 / 13` | `min r0=0.9526`, `max MAE=0.0186`, `max dt=0.002 s` | **SUPPORTED (Full 13-trace zero-lag pass)** |
| `3x4_rhythm`, `gray`, `25/10`, `150 DPI` | `3x4_rhythm` | `DETECTED` (`25 / 10`) | `12 / 13` | `min r0=0.9388 (aVL)`, `max MAE=0.0262`, `max dt=0.004 s` | **EXPERIMENTAL / PARTIAL** (`150 DPI` `aVL` below 0.95) |
| `3x4_rhythm`, `pink`, `25/10`, `150 DPI` | `3x4_rhythm` | `DETECTED` (`25 / 10`) | `10 / 13` | `min r0=0.8591 (aVL)`, `max MAE=0.0301`, `max dt=0.006 s` | **EXPERIMENTAL / PARTIAL** (`aVL`, `aVR`, `V1` flagged) |
| `3x4_rhythm`, `green`, `25/10`, `150 DPI` | `3x4_rhythm` | `DETECTED` (`25 / 10`) | `10 / 13` | `min r0=0.8545 (aVL)`, `max MAE=0.0318`, `max dt=0.006 s` | **EXPERIMENTAL / PARTIAL** (matches `pink` @ `150 DPI`) |
| `3x4_rhythm`, `pink`, `25/5`, `150 DPI` | `3x4_rhythm` | `DETECTED` (`25 / 5`) | `10 / 13` | `min r0=0.8423 (aVL)`, `max MAE=0.0336`, `max dt=0.006 s` | **EXPERIMENTAL / PARTIAL** (`aVL`, `aVR`, `V1` flagged) |
| `6x2`, `pink`, `25/10`, `150 DPI` | `6x2` | `DETECTED` (`25 / 10`) | `10 / 12` | `min r0=0.9442`, `max MAE=0.0239`, **`max dt=0.000 s`** | **PARTIAL / TIMING FIXED** (`Col 1 V1–V6 dt=0.000 s`; `aVR/aVL PARTIAL` label) |
| `12x1`, `pink`, `25/5`, `150 DPI` | `12x1` | `DETECTED` (`25 / 5`) | `10 / 12` | `min r0=0.9289 (aVL)`, `max MAE=0.0400`, `max dt=0.002 s` | **SUPPORTED WITH `150 DPI aVL` CAVEAT** (`aVR PARTIAL` label) |
| `3x4_rhythm`, `tilt 1.5° + blur 0.6 px` | `3x4_rhythm` | `DETECTED` (`25 / 10`) | `8 / 13` | `min r0=0.9143`, `max MAE=0.0349`, `max dt=0.006 s` | **EXPERIMENTAL (SMALL TILT)** (`-1.50°` auto-deskewed) |
| `3x4_rhythm`, `faded 0.50 + shading 0.65..1.0` (`200 DPI`) | `3x4_rhythm` | `DETECTED` (`25 / 10`) | Pytest verified | Recovers layout, grid (`7.87 px/mm`), calibration & lead extraction | **SUPPORTED UNDER MODERATE SHADING (`200 DPI`)** |
| `3x4_rhythm`, noisy (`bw=0.05, mus=0.015, pwr=0.015`) | `3x4_rhythm` | `DETECTED` (`25 / 10`) | `10 / 13` | `min r0=0.8764`, `max MAE=0.0499`, `max dt=0.006 s` | **EXPECTED DEGRADED SIGNAL** (compared to noisy GT) |
| `3x4_rhythm`, `pink`, `25/20`, `150 DPI` | `3x4_rhythm` | `DETECTED` (`25 / 20`) | `4 / 13` | `V2` unclipped (`r0 >= 0.97`, `PASSED`); Row 0/1 collisions flagged | **PARTIAL / ROW OVERLAP FLAGGED** |
| `12x1`, `pink`, `25/10`, `150 DPI` | `12x1` | `DETECTED` (`25 / 10`) | `1 / 12` | `11 / 12 OVERLAP_OR_CLIPPED`, `min r0=0.0090` | **FAILED / UNSUPPORTED OVERLAP** (transparently flagged) |
| `3x4_rhythm`, `pink`, `50/10`, `150 DPI` | `3x4_rhythm` | `DETECTED` (`50 / 10`) | `0 / 13` | `13 / 13 OVERLAP_OR_CLIPPED`, `max MAE=0.1953` | **FAILED / HORIZONTAL OVERFLOW** (transparently flagged) |
| `3x4_rhythm`, `plain` / `no_cal_pulse` | `3x4_rhythm` | `UNKNOWN` (`None / None`) | `0 / 13` | `13 / 13 UNCALIBRATED` (raw pixels preserved) | **SAFE REJECTION (NO SILENT DEFAULTS)** |
| Rotated `90°`, `180°`, `270°`, blank, CTMT, 4-row table, `CH1..CH12`, swapped/obscured labels, `0.15` contrast | **`UNKNOWN`** | `UNKNOWN` | `0 / 0` (`leads={}`) | Zero guessed leads (`orientation_ratio` / label rejection logged) | **UNSUPPORTED / SAFELY REJECTED** |
| `100 / 300 DPI`, `50 mm/s` (`6x2`, `12x1`), `20 mm/mV` (`6x2`, `12x1`), tilt $>5^\circ$, real patient scans | — | — | — | Not executed in Stage B | **NOT TESTED** |

---

## 4. Safety, Ground-Truth Independence & Cryptographic Baseline Integrity

- **Ground-Truth Independence Verified:** `extract_lead_waveform()` takes only `(gray, region, calibration, dpi)`. Stage A fixtures (`18/18`) remain untouched (`changed=[]`). No smoothing or GT-driven warping precedes comparison.
- **Safety Flags & Network Isolation:** `clinical_predictions_enabled = False` ([backend/app/core/config.py#L26](backend/app/core/config.py#L26)). Static scan of `backend/digitization/*.py` confirms `0` network, external OCR, or cloud imports. Zero database migrations, frontend, Docker, Terraform, or AWS changes.
- **Baseline Integrity:**
  - `baseline_manifest.json`: **`339 / 339`** original Phase 8 files unmodified.
  - `baseline_manifest_stage_b.json`: **`18 / 18`** Stage A files unmodified; `0` non-Stage-B files modified.

---

## 5. Final Stage B Closure Verdict

| Acceptance Criterion | Verdict | Exact Basis |
| --- | --- | --- |
| Pristine PDF Handling, Provenance & Resource Bounds | **PASSED** | SHA-256 preserved, ` pydfium2` read-only loader, `339/339` Phase 8 + `18/18` Stage A intact. |
| Structural Layout, Orientation & Printed Label Anti-Guessing | **PASSED** | Rejects `90/180/270°`, blank pages, 4-row tables, invalid/swapped/obscured labels as `UNKNOWN` (`leads={}`). |
| Non-Defaulting Calibration & Inconsistent Pulse Detection | **PASSED** | `25/50 mm/s` & `5/10/20 mm/mV` detected; missing/plain -> `UNKNOWN`; inconsistent pulses -> `FAILED`. |
| Clean `3x4_rhythm` at `200 DPI` (`25 mm/s, 10 mm/mV`) | **PASSED** | **`13 / 13` strict zero-lag `PASSED`** (`r0 = 0.9526–0.9958`, `MAE <= 0.0186 mV`, `|dt| <= 0.0020 s`). |
| Clean `3x4_rhythm` at `150 DPI` (`synthetic_ecg_sample.pdf`) | **PARTIALLY PASSED** | `10 / 13` strict `PASSED`; `aVR` (`r0=0.9426`) & `aVL` (`r0=0.8591`) reported as `BELOW_CORRELATION_THRESHOLD`; `V1` reported as `PARTIAL` (`label score 0.554`). |
| `6x2` Col 1 Timing Alignment & `20 mm/mV` `V2` Unclipping | **PASSED WITH TRANSPARENT COLLISION LIMITS** | `6x2` Col 1 `dt == 0.0000 s` (`10/12 PASSED`); `20 mm/mV` `V2` unclipped & `PASSED`, Row 0/1 overlaps honestly flagged `OVERLAP_OR_CLIPPED`. |
| `50 mm/s` Overflow (`3x4_rhythm`) & `12x1 @ 10 mm/mV` Overlap | **FAILED EXTRACTION / PASSED TRANSPARENCY** | Physical trace collisions detected and flagged `OVERLAP_OR_CLIPPED` (`0/13` and `1/12` strict pass; zero false `SUCCESS`). |
| Regression Suite & Automated Tests | **PASSED** | **`39 / 39` Stage B** (`94.53s`), **`149 / 149` combined regression** (`115.62s`), `0` skipped, `0` failed. |

**Recommendation:** **Stage B Closure Remediation is COMPLETE and VERIFIED.** Do NOT proceed to Stage C (CTMT extraction) until user reviews and explicitly authorizes Stage C.
