# Phase 11 — Stage B: Known Limitations & Feasibility Boundaries

This document records the explicit technical boundaries, failure modes, and post-remediation empirical limitations observed during Stage B digitization feasibility validation on **synthetic Stage A fixtures (`SYNTHETIC — NOT REAL PATIENT DATA`)**.

---

## 1. Vertical Inter-Row Overlap in Dense `12x1` Layouts at $10\text{ mm/mV}$

- **Observation:** On standard US Letter Landscape pages ($11.0 \times 8.5\text{ in}$), stacking all 12 leads vertically (`12x1`) leaves $\approx 92.9\text{ px}$ ($\approx 15.7\text{ mm}$) between adjacent baselines at $150\text{ DPI}$.
- **Failure Mechanism:** At $10\text{ mm/mV}$ gain, tall QRS complexes ($\ge 1.5\text{ mV}$, such as Lead `II` and `V2`–`V5`) span $90\text{–}106\text{ px}$ above baseline and physically collide with adjacent baselines/waveforms.
- **Post-Remediation Behavior:**
  - **At `5 mm/mV` (supported):** Clean separation with zero collision (`10/12` strict zero-lag `PASSED`, `max MAE = 0.0400 mV`, `max |dt| = 0.0020 s`; `aVL` `r0 = 0.9289 BELOW_CORRELATION_THRESHOLD`, `aVR` `PARTIAL` due to pulse-crossing label score).
  - **At `10 mm/mV` (explicitly fails extraction):** Calibration detects `25 / 10`, and `11 / 12` leads are explicitly flagged `LeadExtractionStatus.OVERLAP_OR_CLIPPED` (`strict_pass_count = 1/12`, `min_r_zero = 0.0090`, `max_mae_mv = 0.0912 mV`) rather than falsely reporting `SUCCESS`.

---

## 2. Horizontal Column Overflow at $50\text{ mm/s}$ & Row Collisions at $20\text{ mm/mV}$ (`3x4_rhythm`)

- **$50\text{ mm/s}$ Horizontal Overflow (`3x4_rhythm`):** While automatic calibration accurately detects `50.0 mm/s`, rendering a $2.5\text{ s}$ segment at $50\text{ mm/s}$ spans $125\text{ mm}$, nearly doubling the $67.3\text{ mm}$ column budget on US Letter Landscape so traces overflow into neighbor columns and off the right margin. **Post-remediation, all `13 / 13` traces are explicitly flagged `OVERLAP_OR_CLIPPED` (`0 / 13` strict passes, `max_mae = 0.1953 mV`)**, never falsely masked as `SUCCESS`. `50 mm/s` on `6x2` and `12x1` remains **NOT TESTED**.
- **$20\text{ mm/mV}$ Gain (`3x4_rhythm`):** Calibration accurately detects `20.0 mm/mV`. After remediation of vertical ROI margins, Lead `V2` (`-1.33 mV` deep S-wave) extracts **unclipped and passes strict zero-lag criteria** (`r0 = 0.9729 >= 0.95`, `MAE = 0.0259 mV`, `dt = -0.0040 s`). However, tall positive R-waves on Row 0/1 (`II`, `V4`, `V5`, `V6`) physically cross into adjacent row bands; collided leads (`I`, `III`, `aVF`, `V3`, `V6` + `V4`) are honestly flagged `OVERLAP_OR_CLIPPED` / `BELOW_CORRELATION_THRESHOLD` (`4 / 13` strict passes).

---

## 3. Low-Amplitude Cancellation Leads (`aVL`) & Label Interference at `150 DPI`

- **Physics of `aVL` at `150 DPI`:** Because $\text{aVL} = I - II/2$ experiences Goldberger cancellation ($\sigma = 0.0461\text{ mV}$, `ptp = 0.4030 mV`), single-pixel quantization (`0.0169 mV/px`) plus integer column start discretization (`dt = -0.0060 s`) yields zero-lag `r0 = 0.8591` (aligned `r = 0.9385`, `MAE = 0.0121 mV`). Under strict Stage B acceptance, `aVL` at `150 DPI` is explicitly reported as **`BELOW_CORRELATION_THRESHOLD`** (not promoted via aligned `r` or averages). `aVR` (`r0 = 0.9426`, `r_al = 0.9901`) is similarly reported as `BELOW_CORRELATION_THRESHOLD` at `150 DPI`.
- **Printed Label Score Edge Cases (`150 DPI`, `6x2`, `12x1`):**
  - In `3x4_rhythm @ 150 DPI`, `V1` occasionally scores `0.554` against the `0.56` confidence cutoff (`detected=None`) and is transparently marked `LeadExtractionStatus.PARTIAL` despite clean waveform fidelity (`r0 = 0.9689, r_al = 0.9949`).
  - In `6x2` and `12x1`, Col 0 labels (`aVR`/`aVL`) can intersect the `1.0 mV` calibration pulse vertical riser, lowering template score below cutoff (`PARTIAL`, `10/12 PASSED` in `6x2` and `12x1 @ 5 mm/mV`).
- **Resolution Mitigation (`200 DPI`):** Rendering `3x4_rhythm` at `200 DPI` resolves both quantization and printed character clarity, yielding **`13 / 13` strict zero-lag `PASSED`** including `aVL` (`r0 = 0.9526`, `MAE = 0.0079 mV`, `dt = -0.0020 s`) and `V1` verified (`label_verified=True`).

---

## 4. Plain Paper & Missing / Malformed Calibration Pulses

- When `grid_style="plain"` (no millimeter grid) or calibration pulses are absent without `--speed` and `--gain`, calibration remains `CalibrationState.UNKNOWN` and waveforms stay in uncalibrated pixels (`LeadExtractionStatus.UNCALIBRATED`).
- When pulses across rows disagree sharply (`width` or `height` spread $> 35\%$), calibration explicitly transitions to `CalibrationState.FAILED`.
- On `plain` paper with `USER_SUPPLIED` calibration, lack of visible right-edge grid borders compresses `bbox[2]` inward slightly, degrading middle-column `x_origin` precision (`Col 1`).

---

## 5. Unsupported Inputs, Rotations & Real Clinical Generalization

- **Cleanly Rejected Inputs (`LayoutType.UNKNOWN`, `leads == {}`):** Gross rotations (`90°`, `180°`, `270°`), blank pages, CTMT pages, non-ECG ruled tables, invalid lead labels (`CH1..CH12`), swapped lead order, obscured/missing labels, and extreme washed-out contrast (`0.15`).
- **Mild Perturbations Supported:** Small tilt `1.5°` + blur `0.6 px` (auto-deskewed `-1.50°`, `8/13` strict zero-lag passes) and faded `0.50` contrast + uneven illumination (`0.65..1.0` shading gradient).
- **No Real-Patient Generalization Claimed:** All benchmarks reflect **Stage A synthetic fixtures only**. Real clinical hospital ECGs (non-standard fonts, overlapping baselines, annotations, curved paper, fax artifacts, multi-vendor headers, alternate `2x6` / `3x4`-without-rhythm layouts) remain untested and outside Stage B scope.
