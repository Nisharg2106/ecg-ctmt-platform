# Phase 11 — Synthetic 12-Lead ECG Fixture Technical Guide
**Component:** `backend/tests/fixtures/phase11/ecg_signal_math.py` & `backend/tests/fixtures/phase11/ecg_generator.py`  
**Safety Status:** Synthetic Data Only — Not Real Patient Data  
**Disclaimers:** All waveforms and reports are strictly artificial simulations designed for engineering verification.

---

## 1. Overview & Mathematical Integrity

The Synthetic 12-Lead ECG Fixture Generator synthesizes continuous physiological cardiac electrical activity with known numerical ground truth, independent of rasterization or image rendering.

### 1.1 Cardiac Dipole & Limb-Lead Formulation
The electrical activity of the heart is modeled in the frontal plane as a dynamic time-varying dipole $\mathbf{D}(t) = [D_x(t), D_y(t)]^T$ consisting of asymmetric Gaussian wave components for $P$, $Q$, $R$, $S$, and $T$ waves:

$$S(t) = \sum_{w \in \{P, Q, R, S, T\}} A_w \cdot \exp\left( -\frac{(t - \mu_w)^2}{2 \sigma_w^2} \right)$$

Frontal plane leads are defined along standard clinical anatomical axes:
- **Lead I:** Oriented horizontally at $0^\circ$:
  $$V_I(t) = D_x(t)$$
- **Lead II:** Oriented along the cardiac anatomical axis at $60^\circ$:
  $$V_{II}(t) = D_x(t) \cos(60^\circ) + D_y(t) \sin(60^\circ) = \frac{1}{2} D_x(t) + \frac{\sqrt{3}}{2} D_y(t)$$

From $V_I$ and $V_{II}$, the remaining limb leads are derived using strict anatomical and electrical laws:
1. **Einthoven's Law:**
   $$V_{III}(t) = V_{II}(t) - V_I(t) \implies V_I(t) + V_{III}(t) = V_{II}(t)$$
2. **Goldberger's Augmented Limb Leads:**
   $$V_{aVR}(t) = -\frac{V_I(t) + V_{II}(t)}{2}$$
   $$V_{aVL}(t) = V_I(t) - \frac{V_{II}(t)}{2}$$
   $$V_{aVF}(t) = V_{II}(t) - \frac{V_I(t)}{2}$$

### 1.2 Mathematical Verification & Tolerances
Because $V_{III}, V_{aVR}, V_{aVL}, V_{aVF}$ are derived directly from the fundamental basis signals $V_I$ and $V_{II}$, all 4 limb-lead relationships hold to machine floating-point precision:
- **Einthoven Error:** $\max|(I + III) - II| < 1.0 \times 10^{-6}\text{ mV}$ (observed: $6.94 \times 10^{-18}\text{ mV}$)
- **Goldberger Errors:** $\max|aVR - (-(I+II)/2)| = 0.0\text{ mV}$, $\max|aVL - (I-II/2)| = 0.0\text{ mV}$, $\max|aVF - (II-I/2)| = 0.0\text{ mV}$

### 1.3 Precordial Leads ($V_1$–$V_6$)
Precordial chest leads are modeled with physiological R-wave progression from the right to left ventricle:
- **$V_1$:** Dominant negative $S$-wave ($-1.1\text{ mV}$), small $r$-wave ($0.2\text{ mV}$).
- **$V_2$:** Deep $S$-wave ($-1.4\text{ mV}$), moderate $r$-wave ($0.45\text{ mV}$).
- **$V_3$:** Transition zone ($r/S \approx 1.0$).
- **$V_4$:** Prominent $R$-wave ($1.65\text{ mV}$), small $s$-wave ($-0.35\text{ mV}$).
- **$V_5$:** Maximum $R$-wave amplitude ($1.75\text{ mV}$), upright $T$-wave ($0.38\text{ mV}$).
- **$V_6$:** Tall $R$-wave ($1.35\text{ mV}$), minimal $s$-wave ($-0.10\text{ mV}$).

---

## 2. Separation of Calibration Pulse & Physiological Signal

To ensure calibration pulses are never confused with physiological waveforms during ground-truth evaluation:
1. **Clean & Noisy Physiological Ground Truth:**
   The `clean_signals` and `noisy_signals` dictionaries in `EcgGroundTruth` store **pure physiological cardiac waveforms** (e.g., $10.0\text{ s} \times 500\text{ Hz} = 5,000\text{ samples}$ per lead).
2. **Calibration Pulse Specification:**
   The calibration pulse ($1.0\text{ mV}$ square pulse, $0.2\text{ s}$ duration) is defined strictly in the `calibration_pulse` metadata:
   ```json
   {
     "enabled": true,
     "amplitude_mv": 1.0,
     "duration_s": 0.2,
     "sample_count": 100,
     "is_separate_from_physiological_signal": true
   }
   ```
   When rendering the visual report, the renderer draws the calibration pulse before each trace segment, visually calibrating gain and timebase without corrupting the numerical signal arrays.

---

## 3. Independent Noise Engine

The noise engine models 3 independent physical and instrumentation artifacts:
1. **Baseline Wander:** Low-frequency respiratory drift:
   $$N_{\text{bw}}(t) = A_{\text{bw}} \sin(2\pi f_{\text{bw}} t + \phi_{\text{lead}}), \quad f_{\text{bw}} \approx 0.25\text{ Hz}$$
2. **Powerline Interference:** $50\text{ Hz}$ or $60\text{ Hz}$ alternating current hum:
   $$N_{\text{pl}}(t) = A_{\text{pl}} \sin(2\pi f_{\text{pl}} t + \theta_{\text{lead}})$$
3. **Electromyographic (EMG) Noise:** High-frequency muscle tremor modeled as zero-mean Gaussian noise $\mathcal{N}(0, \sigma_{\text{emg}}^2)$.

Noise injection is performed independently from clean signal generation. Mathematical limb-lead validation is strictly executed on the clean ground truth.

---

## 4. Visual Rendering & Standard Clinical Layouts

Reports are rendered on standard clinical millimeter paper grids:
- **Minor Grid:** $1\text{ mm}$ spacing.
- **Major Grid:** $5\text{ mm}$ spacing (bold line).
- **Grid Styles:**
  - `pink`: Standard clinical red/pink grid (minor `#fed7d7`, major `#fca5a5`).
  - `green`: Standard clinical green grid.
  - `gray`: Monochrome clinical gray grid.
  - `plain`: Clean white background without grid.

### 4.1 Supported Layout Formats
1. **`3x4_rhythm` (Standard 12-Lead + Rhythm Strip):**
   - 4 rows total.
   - Rows 1–3 contain 4 columns of $2.5\text{ s}$ segments:
     - Row 1: Lead I ($0$–$2.5\text{s}$), aVR ($2.5$–$5.0\text{s}$), V1 ($5.0$–$7.5\text{s}$), V4 ($7.5$–$10.0\text{s}$)
     - Row 2: Lead II ($0$–$2.5\text{s}$), aVL ($2.5$–$5.0\text{s}$), V2 ($5.0$–$7.5\text{s}$), V5 ($7.5$–$10.0\text{s}$)
     - Row 3: Lead III ($0$–$2.5\text{s}$), aVF ($2.5$–$5.0\text{s}$), V3 ($5.0$–$7.5\text{s}$), V6 ($7.5$–$10.0\text{s}$)
   - Row 4 contains a continuous $10.0\text{ s}$ Lead II rhythm strip across the bottom.
2. **`6x2` (6 Rows × 2 Columns):**
   - 6 rows of $5.0\text{ s}$ traces.
   - Left column: I, II, III, aVR, aVL, aVF ($0$–$5.0\text{s}$).
   - Right column: V1, V2, V3, V4, V5, V6 ($5.0$–$10.0\text{s}$).
3. **`12x1` (12 Full Rows):**
   - 12 vertically stacked continuous $10.0\text{ s}$ traces for all 12 leads.

### 4.2 Paper Speeds & Voltage Gains
- **Paper Speeds:** $25\text{ mm/s}$ ($1\text{ mm} = 0.04\text{ s}$) and $50\text{ mm/s}$ ($1\text{ mm} = 0.02\text{ s}$).
- **Voltage Gains:** $5\text{ mm/mV}$ ($0.5\times$), $10\text{ mm/mV}$ ($1.0\times$ standard), $20\text{ mm/mV}$ ($2.0\times$).

---

## 5. PowerShell Usage & Code Examples

### 5.1 Programmatic Usage
```python
from tests.fixtures.phase11.ecg_generator import generate_synthetic_ecg_fixture, EcgRenderConfig
from tests.fixtures.phase11.ecg_signal_math import NoiseConfig

# Generate a 3x4 layout with standard 25 mm/s, 10 mm/mV settings
fixture = generate_synthetic_ecg_fixture(
    render_config=EcgRenderConfig(
        layout="3x4_rhythm",
        paper_speed_mm_s=25.0,
        voltage_gain_mm_mv=10.0,
        grid_style="pink",
        dpi=150,
    ),
    noise_config=NoiseConfig(),
    seed=42,
)

# Save PDF, ground-truth JSON, NPZ, and manifest
fixture.save_to_directory("test_artifacts/ecg_sample", "sample_001")
```

### 5.2 PowerShell Test Execution
```powershell
.venv\Scripts\python -m pytest backend/tests/test_phase11_stage_a.py -k "TestEcg" -v
```
