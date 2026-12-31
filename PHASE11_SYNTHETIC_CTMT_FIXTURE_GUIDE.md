# Phase 11 — Synthetic CTMT Report Generator Technical Guide
**Component:** `backend/tests/fixtures/phase11/ctmt_generator.py`  
**Safety Status:** Synthetic Data Only — Not Real Patient Data  
**Disclaimers:** All measurements, vendor names, and patient references are purely artificial simulations designed for engineering verification.

---

## 1. Overview & Multi-Vendor Layout Architecture

The Synthetic CTMT (Cardiovascular Treadmill Stress Test) Generator produces clinical exercise test reports accompanied by structured, machine-readable ground-truth data. It includes 3 distinct fictional vendor templates simulating real-world variations in document design, table structures, multi-page organization, and data completeness.

All generated reports are watermarked:
`SYNTHETIC — NOT REAL PATIENT DATA`

---

## 2. Supported Vendor Templates

### 2.1 Vendor A: "CardioPulse StressWorks Pro" (Single-Page Tabular)
- **Design:** Compact, high-density clinical summary table.
- **Header:** Institutional banner, Bruce protocol label, target heart rate calculation ($85\%\text{ MPHR}$).
- **Resting Summary Bar:** Resting BP, resting HR, max achieved HR, and percentage of target.
- **Exercise Table:** Detailed stage-by-stage progression with columns:
  - `Phase / Stage`
  - `Stage Time` ($3\text{ min}$ standard Bruce stages)
  - `Total Time`
  - `Speed (km/h)`
  - `Grade (%)`
  - `Heart Rate (bpm)`
  - `Blood Pressure (mmHg)`
  - `RPP/100` (Rate-Pressure Product: $\text{HR} \times \text{SBP} / 100$)
  - `METs` (Metabolic Equivalents)
  - `ST II (mm)`
  - `ST V5 (mm)`
- **Recovery Table:** Dedicated recovery rows at $1$, $2$, $3$, and $5\text{ minutes}$.

### 2.2 Vendor B: "ApexTread Ergometry Suite" (Single-Page Boxed Sections)
- **Design:** Multi-section boxed layout with shaded headers and border delineation.
- **Section 1:** Baseline Resting Hemodynamics (box containing resting HR, resting BP, target max HR, and percent achieved).
- **Section 2:** Exercise Testing Stages (tabular presentation with workload speed/grade).
- **Section 3:** Post-Exercise Recovery Summary (boxed table tracking interval heart rates, recovery BP, and hemodynamic status).
- **Section 4:** Protocol Comments & Ambiguity Notes (explicit space for recording protocol interruptions or measurement caveats).

### 2.3 Vendor C: "VeloCardio Dynamics 9000" (Two-Page Report)
- **Design:** Multi-page clinical stress testing report.
- **Page 1:** Executive Summary & Exercise Hemodynamics (workload profile, stage times, heart rate, blood pressure, and METs).
- **Page 2:** Advanced ST-Segment & Recovery Analysis:
  - Dedicated ST-segment shift table for Lead II and Lead V5.
  - Ambiguity annotation column for motion artifact flags.
  - Recovery hemodynamics table tracking heart rate decline and blood pressure response.

---

## 3. Bruce Protocol Reference Specifications

| Stage | Duration | Speed (km/h) | Grade (%) | METs Equivalent |
| :--- | :--- | :--- | :--- | :--- |
| **Resting Supine** | $03:00$ | $0.0$ | $0\%$ | $1.0$ |
| **Stage 1** | $03:00$ | $2.7$ | $10\%$ | $4.8$ |
| **Stage 2** | $03:00$ | $4.0$ | $12\%$ | $7.0$ |
| **Stage 3** | $03:00$ | $5.5$ | $14\%$ | $10.1$ |
| **Stage 4** | $03:00$ | $6.8$ | $16\%$ | $13.5$ |
| **Peak Exercise** | Variable | $6.8$ | $16\%$ | $13.5$ |

Recovery phases track post-exercise normalization at $1\text{ min}$, $2\text{ min}$, $3\text{ min}$, and $5\text{ min}$.

---

## 4. Realistic Measurement Variations & Edge Cases

The generator explicitly models real-world document variations:
1. **Unrecorded Recovery Blood Pressure (`---`):**
   In stress testing, recovery BP at specific intervals (e.g. $3\text{ min}$) is occasionally omitted due to patient movement or cuff repositioning. The generator supports `has_missing_recovery_bp=True`, which sets `bp_systolic=None`, renders `---` on the report, and tags `recovery_3min.bp` in the ground-truth `missing_fields` list.
2. **Measurement Ambiguity & Artifacts:**
   Excessive arm motion or rapid breathing during Stage 3/4 can cause ST-segment baseline flutter. The generator supports `has_ambiguity=True`, appending an asterisk (`*`) to the printed value and recording an explicit entry in `ambiguous_fields` with the reason.
3. **Table Formatting & Alignment:**
   Varying horizontal column alignments, alternating shaded bands, and varied font sizing simulate diverse scanner and vendor outputs.

---

## 5. Ground-Truth JSON Schema

Every generated CTMT PDF is accompanied by a structured JSON file:
```json
{
  "patient_id_ref": "SYN-CTMT-2026-0042",
  "test_date": "2026-11-20",
  "vendor_template": "cardiopulse",
  "protocol": "Bruce Treadmill Protocol",
  "resting_hr_bpm": 74,
  "resting_bp_systolic": 120,
  "resting_bp_diastolic": 78,
  "target_hr_bpm": 145,
  "max_hr_achieved_bpm": 158,
  "pct_target_hr": 109.0,
  "stages": [
    {
      "phase_name": "Stage 1",
      "stage_time": "03:00",
      "total_time": "06:00",
      "speed_kmh": 2.7,
      "grade_pct": 10.0,
      "heart_rate_bpm": 96,
      "bp_systolic": 134,
      "bp_diastolic": 76,
      "rpp_x100": 128.6,
      "mets": 4.8,
      "st_level_lead_ii_mm": -0.1,
      "st_level_lead_v5_mm": -0.2,
      "is_ambiguous": false,
      "ambiguity_reason": null
    }
  ],
  "recovery": [
    {
      "recovery_phase": "Recovery 1 min",
      "time_min": 1,
      "heart_rate_bpm": 132,
      "bp_systolic": 148,
      "bp_diastolic": 78,
      "is_missing": false
    }
  ],
  "missing_fields": [],
  "ambiguous_fields": [],
  "page_count": 1,
  "is_synthetic": true,
  "disclaimer": "SYNTHETIC — NOT REAL PATIENT DATA"
}
```

---

## 6. PowerShell Usage & Code Examples

### 6.1 Programmatic Generation
```python
from tests.fixtures.phase11.ctmt_generator import generate_synthetic_ctmt_fixture

# Generate a two-page VeloCardio report with simulated missing recovery BP
fixture = generate_synthetic_ctmt_fixture(
    vendor="velocardio",
    seed=101,
    has_ambiguity=True,
    has_missing_recovery_bp=True,
)

# Save PDF and paired ground-truth JSON
fixture.save_to_directory("test_artifacts/ctmt_sample", "ctmt_case_001")
```

### 6.2 PowerShell Test Execution
```powershell
.venv\Scripts\python -m pytest backend/tests/test_phase11_stage_a.py -k "TestCtmt" -v
```
