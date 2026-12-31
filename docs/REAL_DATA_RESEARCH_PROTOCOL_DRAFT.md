# Pre-Training Scientific Research Protocol (Draft)

**Protocol Title**: Multimodal Deep Learning Combining Resting 12-Lead Electrocardiograms and Computerized Treadmill Testing for Non-Invasive Cardiac Diagnostics  
**Short Title**: The ECG-CTMT Multimodal Cardiac Research Study  
**Document ID**: `PROTO-ECG-CTMT-DRAFT-001`  
**Status**: `DRAFT — PROVISIONAL PROTOCOL AWAITING CLINICAL & BIOSTATISTICAL DECISION`  
**Version**: `0.2.0-draft`  
**Date**: October 29, 2026  
**Lead Roles**: Senior ML Systems Engineer, Clinical AI Methodology Reviewer, Lead Clinical Investigator (Cardiology), Hospital Biostatistician  

---

> [!WARNING]
> **DRAFT PROTOCOL & METHODOLOGY NOTICE**:  
> 1. This scientific protocol is a **provisional design document** prepared for formal review, modification, and sign-off by clinical and biostatistical collaborators.  
> 2. **No clinical endpoint has been selected on behalf of clinicians**. Three distinct candidate endpoints (Anatomical CAD, Functional Ischemia, Adjudicated Composite) are defined with their respective reference standards and biases, pending clinician decision.  
> 3. All operational parameters—including the **temporal matching window ($\le 24\text{--}48\text{ hours}$)**, **expected effect size ($\Delta \text{AUROC}$)**, **disease prevalence ($10\text{--}25\%$)**, and **preliminary cohort size ($N_{\text{total}} \approx 1,800\text{--}2,200$)**—are explicitly **provisional** and must be calibrated against actual hospital scheduling and clinical volume data.  
> 4. **No real patient records have been ingested, no clinical model training has been started, and clinical predictions remain strictly disabled (`CLINICAL_PREDICTIONS_ENABLED=false`).**

---

## 1. Study Rationale & Background

Non-invasive evaluation of suspected ischemic heart disease in symptomatic adult outpatients is a cornerstone of cardiology practice:
- **Resting 12-lead ECG** captures baseline electrophysiological conduction, chamber hypertrophy, prior infarctions, and repolarization patterns, but exhibits low sensitivity for stable obstructive coronary lesions in the absence of acute ischemia.
- **Computerized Treadmill Testing (CTMT)** provokes myocardial demand ischemia through graded physical exercise (Bruce protocol), capturing dynamic ST-segment shifts, chronotropic/inotropic response, and exercise capacity. However, conventional visual analysis of ST depression yields modest diagnostic sensitivity (~65–70%) and variable specificity across patient subgroups (e.g., in women, baseline repolarization abnormalities).

Recent deep-learning architectures can jointly represent 1D high-frequency voltage time series (resting 12-lead ECG) and 2D spatial-temporal sequence features (multi-stage exercise rhythm strips). This study investigates whether multimodal fusion offers clinically meaningful diagnostic improvements over unimodal baselines, provided the clinical endpoint and reference standard are scientifically rigorous and free from conflation.

---

## 2. Candidate Clinical Endpoints & Reference Standards

A critical methodological defect in preliminary research proposals is the conflation of **anatomical coronary stenosis**, **functional myocardial ischemia**, and **clinical consensus adjudication** into a single poorly defined composite label. In this protocol, three distinct candidate endpoints are formally separated:

```mermaid
flowchart TD
    subgraph Candidate 1: Anatomical CAD
        C1["Endpoint 1: Anatomical Obstructive CAD\n(Luminal Stenosis >=70% or Left Main >=50%)"]
        R1["Reference Standard: Invasive Coronary Angiography (ICA)\nTiming: Within 60 days of index stress test"]
        B1["Inherent Bias: Verification / Workup Bias\n(Catheterization performed selectively in high-risk patients)"]
        C1 --- R1 --- B1
    end

    subgraph Candidate 2: Functional Ischemia
        C2["Endpoint 2: Functional Inducible Ischemia\n(Reversible Perfusion or Wall Motion Defect)"]
        R2["Reference Standard: Stress Imaging (SPECT / PET / Stress Echo)\nor Invasive Physiology (FFR <=0.80 / iFR <=0.89)"]
        B2["Inherent Bias: Inter-reader variability in wall motion / perfusion\nImaging artifacts and attenuation"]
        C2 --- R2 --- B2
    end

    subgraph Candidate 3: Adjudicated Composite
        C3["Endpoint 3: Adjudicated Composite Ischemic Heart Disease\n(Multi-source clinical consensus diagnosis)"]
        R3["Reference Standard: Blinded 2-Cardiologist Adjudication Panel\n(With independent arbitrator; Cohen's kappa >=0.75)"]
        B3["Inherent Bias: Incorporation Bias\n(ECG/CTMT signals under study partially inform clinical notes)"]
        C3 --- R3 --- B3
    end
```

### 2.1 Candidate Endpoint 1: Anatomical Obstructive CAD
- **Clinical Definition**: Significant anatomical luminal narrowing confirmed on catheterization, defined as $\ge 70\%$ visual diameter stenosis in $\ge 1$ major epicardial coronary artery ($\ge 50\%$ in the Left Main stem).
- **Reference Standard**: Invasive Coronary Angiography (ICA) performed within an agreed window (e.g., $\le 60\text{ days}$) of the index stress test.
- **Methodological Characteristics**:
  - *Strengths*: Highly objective anatomical gold standard widely recognized in interventional cardiology.
  - *Biases*: **Severe Verification / Workup Bias**. In routine outpatient clinical practice, only a minority ($<15\text{--}25\%$) of patients undergoing treadmill tests proceed to invasive catheterization (primarily those with markedly abnormal tests or severe refractory symptoms). Evaluating only catheterized patients artificially distorts specificity and inflates sensitivity.

### 2.2 Candidate Endpoint 2: Functional Inducible Myocardial Ischemia
- **Clinical Definition**: Exercise- or stress-induced demand ischemia characterized by reversible myocardial hypoperfusion or regional wall motion abnormalities, or invasive hemodynamic significance.
- **Reference Standard**: Non-invasive Stress Imaging (SPECT myocardial perfusion scintigraphy, stress cardiac MRI, or stress echocardiography) or invasive fractional flow reserve ($\text{FFR} \le 0.80$ or $\text{iFR} \le 0.89$).
- **Methodological Characteristics**:
  - *Strengths*: Directly reflects functional pathophysiological compromise during stress, aligning with what the treadmill test is physiologically designed to provoke.
  - *Biases*: Soft-tissue attenuation artifacts in SPECT; subjective inter-observer variability in stress echo wall motion scoring; availability restricted to patients referred for secondary imaging.

### 2.3 Candidate Endpoint 3: Adjudicated Composite Clinical Ischemic Heart Disease
- **Clinical Definition**: Expert consensus determination of clinically significant coronary disease requiring intervention or medical therapy, integrating clinical presentation, biomarkers (high-sensitivity troponin), downstream diagnostic testing, and 30-day major adverse cardiovascular events (MACE: cardiovascular death, acute myocardial infarction, or urgent revascularization).
- **Reference Standard**: Blinded consensus review by two independent board-certified cardiologists with a third-party senior arbitrator resolving discordance. Minimum inter-rater concordance threshold: Cohen's $\kappa \ge 0.75$.
- **Methodological Characteristics**:
  - *Strengths*: Applicable across the **entire consecutive outpatient cohort**, entirely eliminating catheterization verification bias.
  - *Biases*: **Incorporation Bias**. The treadmill test and resting ECG findings under evaluation are partially available in the clinical chart. Adjudicators must follow a blinded review protocol where raw AI predictions and detailed waveform features are masked.

### 2.4 Trade-Off Matrix & Clinician Decision Requirement

| Evaluation Dimension | Candidate 1: Anatomical CAD (ICA) | Candidate 2: Functional Ischemia (Imaging/FFR) | Candidate 3: Adjudicated Composite (Panel) |
| :--- | :---: | :---: | :---: |
| **Gold Standard Objectivity** | **Highest** (direct angiographic lumen) | Moderate–High (imaging / pressure wire) | Moderate (clinical consensus) |
| **Cohort Coverage / Generalizability** | **Low** ($<20\%$ catheterization rate) | Moderate ($25\text{--}40\%$ imaging rate) | **Complete** ($100\%$ of referred cohort) |
| **Verification Bias Risk** | **Severe** (workup bias on negatives) | Moderate (referral bias) | **Minimal** (cohort-wide evaluation) |
| **Incorporation Bias Risk** | **None** | Low | **Moderate** (requires strict blinded charts) |
| **Sample Size Availability** | Requires very large source cohort | Requires multi-modality PACS links | Uses standard outpatient clinic visits |

> [!IMPORTANT]
> **Formal Protocol Prerequisite — Clinician & Biostatistician Decision**:  
> The machine learning and engineering team **does NOT select the primary endpoint**. The definitive decision between Candidate 1, Candidate 2, and Candidate 3 (or a formal primary/secondary hierarchical designation) must be formally decided and documented by the Lead Clinical Investigator and Hospital Biostatistician prior to protocol finalization.

---

## 3. Formal Research Hypotheses & Primary Question

Depending on the clinical endpoint selected by the clinical investigators, the study will test the following formal hypotheses on the untouched, vault-sealed test cohort:

### 3.1 Primary Research Question
In adult patients evaluated for suspected coronary heart disease who undergo both resting 12-lead digital ECG and computerized treadmill exercise testing, does a multimodal deep-learning model achieve statistically superior diagnostic discrimination compared to:
1. An optimal unimodal 1D deep-learning baseline on resting 12-lead ECG alone?
2. An optimal unimodal 2D-temporal deep-learning baseline on CTMT exercise sequence alone?
3. Conventional clinical rules (e.g., visual ST-depression $\ge 1.0\text{ mm}$, Duke Treadmill Score)?

### 3.2 Formal Hypotheses
- **Primary Hypothesis ($H_1$) — Multimodal Superiority**:
  The patient-level area under the receiver operating characteristic curve (AUROC) of the multimodal model ($\text{AUROC}_{\text{fused}}$) is statistically superior to the best unimodal baseline:
  $$\Delta \text{AUROC} = \text{AUROC}_{\text{fused}} - \max\left(\text{AUROC}_{\text{ecg}}, \text{AUROC}_{\text{ctmt}}\right) > 0$$
  tested at two-sided $\alpha = 0.05$ via DeLong's test and clustered bootstrap ($B=1,000$), with 95% bootstrap confidence interval lower bound $> 0.00$.
- **Secondary Hypothesis ($H_2$) — Missing Modality Robustness**:
  When one modality is withheld or missing, dynamic fallback to native unimodal pathways preserves diagnostic discrimination without zero-filling or synthetic imputation.

---

## 4. Cohort Eligibility, Matching Windows & Exclusion Criteria

### 4.1 Target Patient Population (Provisional)
- Consecutive adult outpatients ($\ge 18\text{ years}$) referred for diagnostic computerized treadmill exercise testing.

### 4.2 Temporal Matching Window (Provisional)
- **Proposed Baseline Window**: Resting 12-lead digital ECG and CTMT stress test performed within an index window of $\le 24\text{ to }48\text{ hours}$.
- **Operational Reality & Caveat**: In routine outpatient settings, resting ECGs are often recorded weeks prior to treadmill scheduling. If institutional data show that the $\le 48\text{h}$ window excludes $>50\%$ of patients, an expanded window (e.g., $\le 14\text{ to }30\text{ days}$ with strict exclusion of interval acute coronary events or coronary interventions) must be reviewed and approved by the clinical team.

### 4.3 Exclusion Criteria
1. Baseline left bundle branch block (LBBB), Wolff-Parkinson-White (WPW), or ventricular paced rhythms.
2. Resting ST-segment depression $>1.0\text{ mm}$ (e.g., digoxin effect or severe LVH strain).
3. Ongoing acute coronary syndrome (ACS) or acute myocardial infarction.
4. Non-diagnostic submaximal test (peak $\text{HR} < 85\%$ age-predicted maximum terminated for non-cardiac fatigue, musculoskeletal limitation, or severe dyspnea without ischemic ST changes).
5. Severe signal corruption obscuring $>50\%$ of ECG complexes.
6. Refusal or inability to provide informed consent (unless covered under an IRB-approved waiver).

---

## 5. Patient-Level Partitioning & Data Isolation

```mermaid
flowchart TD
    ALL["All Verified Eligible Encounters (eligible.csv)"] --> UF["Union-Find Transitive Patient Grouping\n(Binds repeat encounters & shared docs)"]
    UF --> SPLIT{"Deterministic Patient Split (70/15/15)\nSeeded Hash on pseudo_patient_id"}
    SPLIT --> TRAIN["Training Cohort (70%)\n- Model training\n- Fit waveform preprocessors"]
    SPLIT --> VAL["Validation Cohort (15%)\n- Hyperparameter tuning\n- Decision threshold calibration"]
    SPLIT --> TEST["Vault-Sealed Test Cohort (15%)\n- ENCRYPTED & LOCKED\n- Single blinded evaluation run"]
```

### 5.1 Partition Invariants & Transitive Closure
1. **Unit of Randomization**: Partitioning is performed exclusively on `pseudo_patient_id` hashes.
2. **Transitive Union-Find Grouping**: All encounters, repeat visits, shared source documents, and derived signal segments for a patient are bound to a single disjoint set via `patient_groups()`.
3. **Partition Invariants**:
   $$\text{Patients}(\text{Train}) \cap \text{Patients}(\text{Val}) = \emptyset$$
   $$\text{Patients}(\text{Train}) \cap \text{Patients}(\text{Test}) = \emptyset$$
   $$\text{Patients}(\text{Val}) \cap \text{Patients}(\text{Test}) = \emptyset$$
4. **Vault-Sealed Test Split**: The 15% test cohort remains encrypted and untouched until models, loss weights, hyperparameters, and decision thresholds are permanently locked.

---

## 6. Preprocessing & Normalization Isolation

Any learned signal normalization or standardization parameters must be fitted **strictly on the Training Cohort** and applied unchanged to the Validation and Test cohorts:
1. **Reusable Signal Normalizer**: All raw 12-lead digital waveforms are preprocessed using [`EcgWaveformNormalizer`](file:///c:/Users/NISHARG/Desktop/ECG-CTMT%20files/ecg-ctmt-platform-phase5/ml/preprocessing/ecg_normalizer.py) in `ml/preprocessing/`.
2. **Fit-on-Train Guarantee**: Means $\mu$ and standard deviations $\sigma$ are calculated solely from training patients.
3. **Robust Handling**: Zero-variance (flatline) leads are stabilized with variance floors ($\epsilon = 1\times 10^{-7}$). Missing or invalid signals are formally flagged and rejected.
4. **Auditable JSON Checkpoints**: Normalization parameters are serialized to auditable JSON files (never pickle) containing parameter hashes, preventing runtime tampering.

---

## 7. Provisional Statistical Power & Sample-Size Analysis

> [!IMPORTANT]
> **Provisional Estimates Pending Institutional Data**:  
> The parameters below are literature-derived approximations for discussion with the hospital biostatistician. They will be revised once retrospective hospital case counts and disease prevalence are audited.

### 7.1 Parameter Assumptions (Provisional)
- **Baseline Unimodal AUROC**: $0.75$ (literature range: $0.70\text{--}0.78$).
- **Anticipated Multimodal AUROC**: $0.82$ ($\Delta \text{AUROC} = +0.07$).
  *Caution*: If the true incremental gain is modest ($\Delta \text{AUROC} \approx +0.03$), required sample size will increase substantially.
- **Correlation between Paired Predictions ($r$)**: $0.60$.
- **Statistical Power ($1 - \beta$)**: $80\%$ ($\beta = 0.20$) at two-sided $\alpha = 0.05$.
- **Assumed Positive Disease Prevalence**: $25\%$ in referred diagnostic stress cohorts.

### 7.2 Derived Cohort Requirements (Provisional)
- **Minimum Test Cohort**: $N_{\text{test}} \approx 280\text{--}320$ patients ($\ge 70\text{--}80$ positive cases).
- **Total Dataset Volume (70/15/15 Split)**:
  $$N_{\text{total}} = \frac{N_{\text{test}}}{0.15} \approx \mathbf{1,800\text{ to }2,200\text{ consecutive patients}}.$$
- **Sensitivity Analysis on Prevalence**:
  If clinical disease prevalence is lower ($10\text{--}15\%$), total required cohort volume scales to **$3,000\text{ to }4,500$ patients** to maintain 80 positive test cases.

---

## 8. Clinical Error Audit & Subgroup Equity

Post-hoc error analysis will be conducted jointly with clinical collaborators:
1. **False Negative Review**: Analyze missed ischemic lesions (e.g., single-vessel circumflex stenosis, which is notoriously silent on 12-lead surface ECG).
2. **False Positive Review**: Audit false alarms for non-obstructive coronary vasospasm, microvascular disease, or severe LVH strain patterns.
3. **Demographic Equity**: Assess diagnostic performance across biological sex (male vs. female) and age brackets ($<50$, $50\text{--}65$, $>65$) to detect potential algorithmic disparities.

---

## 9. Governance & Approval Gate Requirements

Prior to real clinical data receipt or model training, all five documented governance blockers must be satisfied:
- `BLK-01`: Institutional Review Board (IRB) / Ethics Committee approval.
- `BLK-02`: Executed Data Transfer Agreement (DTA) / BAA / DPA.
- `BLK-03`: Formally approved clinical label policy signed by the Lead Cardiologist.
- `BLK-04`: Authorized batch export of de-identified clinical records from hospital PACS/EMR.
- `BLK-05`: Production FIPS 140-2/3 HSM provisioning and master secret custody validation.
