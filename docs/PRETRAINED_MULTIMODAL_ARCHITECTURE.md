# Pretrained Multimodal ECG–CTMT Architecture Specification

**Status**: Research & Implementation Baseline  
**Environment**: Local Windows 11 + Docker Desktop / AWS Staging Compatible  
**Clinical Safety Gate**: `CLINICAL_PREDICTIONS_ENABLED=false` (Strictly Enforced)  
**Target Modalities**: Resting 12-Lead ECG Document Images + Sequential Cardiac Treadmill Test (CTMT / Bruce Protocol) Stage Images + Validated Summary Metrics  

---

## 1. Executive Summary & Clinical Clarification

### 1.1 Correct Modality Definition: Cardiac Treadmill Test (CTMT)
In this platform, **CTMT** refers specifically to the **Cardiac Treadmill Test** (also referred to as the Exercise Stress Test or Bruce Protocol TMT), **not** the cognitive Trail Making Test. 

A cardiac stress test record consists of:
1. **Resting 12-Lead ECG Document**: Pre-exercise baseline capturing resting cardiac morphology (sinus rhythm, baseline conduction defects, prior infarction Q-waves, hypertrophy).
2. **Sequential CTMT Stage-Capture Images**: Multi-stage chronological captures corresponding to distinct Bruce protocol stress phases:
   - Pre-exercise: `Supine`, `Standing`, `Hyperventilation`
   - Exercise exertion: `Bruce Stage 1`, `Stage 2`, `Stage 3`, `Stage 4`, `Peak Exercise`
   - Post-exercise / Recovery: `Recovery T60`, `T120`, `T180`, `T182` (or ordinal `Recovery 1` through `6`)
   Each stage-capture image (`tmt_stage_median_capture`) contains 12-lead median beat complexes and rhythm strips, providing a direct visual domain match to ECG image representations.
3. **Validated Tabular Summary Metrics**: Derived clinical measurements extracted from the final stress test report table (`tmt_summary_table`), including Peak Heart Rate, Maximum METs, Maximum Systolic Blood Pressure, Peak ST Depression, Exercise Duration, and Rate-Pressure Product (RPP).

---

## 2. Pretrained Backbone Selection & Checkpoint Ingestion

### 2.1 Model Checkpoint Specifications
The resting ECG and CTMT stage image feature extractors integrate the state-of-the-art pretrained document-ECG architecture:
- **Repository**: [`fmenegui/pretrained_image_ecg_doc`](https://huggingface.co/fmenegui/pretrained_image_ecg_doc)
- **Checkpoint File**: `model_fold0.ckpt`
- **File Size**: $111,370,118$ bytes (~$106\text{ MB}$)
- **License**: **CC-BY-4.0** (Creative Commons Attribution 4.0 International — fully permissible for academic and commercial research with attribution)
- **Backbone Architecture**: `ConvNeXt-Tiny` (depths: `[3, 3, 9, 3]`, dimensions: `[96, 192, 384, 768]`)
- **Original Pretraining**: 13-class emergency ECG classification on InCor/CODE15 clinical document datasets (Dias et al., Computing in Cardiology 2024 / medRxiv 2026).

### 2.2 Checkpoint Adaptation Protocol
To repurpose the pretrained checkpoint for multimodal cardiac classification:
1. **Prefix Harmonization**: Strips the PyTorch Lightning `model.` parameter prefixes.
2. **Head Decoupling**: Discards the original 13-class classification head (`head.fc.weight`, `head.fc.bias`).
3. **Shape Validation**: Validates all remaining tensor shapes against the native ConvNeXt-Tiny stem, depthwise blocks, downsampling layers, and LayerNorm modules.
4. **Task-Specific Projection**: Retains the 768-dimensional backbone output and applies Global Average Pooling followed by a task-adapted Linear Projection + LayerNorm + GELU + Dropout layer ($768 \rightarrow 256$).
5. **Zero External Dependency Implementation**: Built in pure PyTorch (`ml/training/pretrained_convnext.py`) without requiring `timm` or `torchvision`, ensuring full offline portability.
6. **Fallback Architectures**: Native ResNet-50 and DenseNet-121 backbones are integrated with identical interfaces for environments requiring alternative CNN encoders.

---

## 3. Sequential CTMT Cardiac Stress Branch

### 3.1 Chronological Bruce Stage Progression
Cardiovascular stress responses (e.g. rate-dependent ischemia, chronotropic incompetence, delayed heart-rate recovery) are intrinsically dynamic trajectories. The model preserves the strictly monotonic chronological order of test stages:

```
[Supine (1)] -> [Standing (2)] -> [Hypervent (3)]
     -> [Bruce Stage 1 (11)] -> [Stage 2 (12)] -> [Stage 3 (13)] -> [Peak Exercise (30)]
     -> [Recovery T60 (160)] -> [Recovery T120 (220)] -> [Recovery T180 (280)] -> [Recovery T182 (282)]
```

### 3.2 Recovery Stage Ordering Resolution
A critical defect in earlier stage-classification rules assigned ordinal recovery stages `recovery_4..6` arbitrary integer order values of `44..46`, conflicting with timed recovery stages `recovery_t60..t182` (values `160..282`). This caused `recovery_4` to sort *before* `recovery_t60`.

**Resolution**: Harmonized all recovery stages to post-exercise elapsed seconds:
$$\text{Order}(\text{recovery\_N}) = 100 + (N \times 60)$$
- `recovery_1` = `recovery_t60` = 160
- `recovery_2` = `recovery_t120` = 220
- `recovery_3` = `recovery_t180` = 280
- `recovery_t182` = 282
- `recovery_4` = 340
- `recovery_5` = 400
- `recovery_6` = 460

Monotonicity is verified in `backend/app/pdfpipeline/rules.py` and strictly validated in `validate_ctmt_stage_ordering()`.

### 3.3 Variable-Length Stage Aggregation via Masked BiLSTM
Patients complete varying numbers of stress stages depending on symptoms, target heart rate attainment, or fatigue.
- Each valid stage image $s_t$ is encoded through the shared ConvNeXt stage encoder:
  $$\mathbf{e}_t = \text{Encoder}(s_t) \in \mathbb{R}^{128}$$
- A boolean mask $m_t \in \{0, 1\}$ isolates valid stages from padding tokens.
- A **Bidirectional LSTM** aggregates temporal features forward and backward across stages:
  $$\mathbf{h}_t = \text{BiLSTM}(\mathbf{e}_t \odot m_t) \in \mathbb{R}^{256}$$
- Masked temporal average pooling computes the final patient stress test representation:
  $$\mathbf{z}_{\text{CTMT}} = \text{Linear}\left(\frac{\sum_t \mathbf{h}_t \odot m_t}{\sum_t m_t}\right) \in \mathbb{R}^{256}$$

---

## 4. Optional Tabular Summary Feature Branch

### 4.1 Safety-Critical Missing-Value Masking
Stress test reports often omit certain numerical measurements (e.g. resting SBP, metabolic equivalents). 

> [!CAUTION]
> **Zero Imputation Risk**: Silently replacing missing clinical values with zeros would introduce lethal artifacts (e.g. a Heart Rate of 0 bpm indicates asystole; a Blood Pressure of 0 mmHg indicates circulatory arrest).

**Implementation**:
- Each tabular feature $x_i$ is explicitly paired with a binary observation flag $m_i \in \{0, 1\}$.
- Input to the tabular encoder is the concatenated $2D$-dimensional vector:
  $$\mathbf{v}_{\text{tab}} = [x_1, \dots, x_D, m_1, \dots, m_D]$$
- When an entire summary table is absent (`has_tabular=False`), the branch outputs a learned absence token $\mathbf{e}_{\text{missing}} \in \mathbb{R}^{64}$ rather than corrupting the joint representation.

---

## 5. Multimodal Fusion & Classification Head

### 5.1 Joint Representation
The multimodal classifier concatenates features from all three branches:
$$\mathbf{z}_{\text{joint}} = [\mathbf{z}_{\text{ECG}}\,(256) \,\|\, \mathbf{z}_{\text{CTMT}}\,(256) \,\|\, \mathbf{z}_{\text{Tabular}}\,(64)] \in \mathbb{R}^{576}$$

### 5.2 Fusion Head & Output Space
The joint vector passes through a multi-layer perceptron:
$$\mathbf{z}_{\text{joint}} \xrightarrow{\text{Linear}(576 \rightarrow 256)} \text{BatchNorm} \xrightarrow{\text{ReLU}} \text{Dropout}(0.2) \xrightarrow{\text{Linear}(256 \rightarrow 128)} \text{ReLU} \xrightarrow{\text{Linear}(128 \rightarrow 5)} \mathbf{y}$$

Outputs are mutually exclusive multiclass Softmax probabilities over 5 diagnostic categories:
1. `normal_sinus_negative_stress`
2. `provocable_myocardial_ischemia`
3. `prior_infarction_fixed_defect`
4. `conduction_chronotropic_impairment`
5. `hypertensive_hypertrophic_response`

$$\hat{p}_k = \frac{\exp(y_k)}{\sum_{j=1}^5 \exp(y_j)}$$

### 5.3 Supplementary Branch-Masking Analysis
The model supports inference with `mask_branch="ecg"` (zeroing out resting ECG) or `mask_branch="ctmt"` (zeroing out stress stages) to quantify the relative contribution and synergy of each modality.

---

## 6. Training & Evaluation Engine

### 6.1 Two-Phase Transfer Learning
1. **Phase 1 (Warmup / Frozen Backbones)**: All pretrained ConvNeXt backbone parameters are frozen (`requires_grad=False`). Only the task projection layer, CTMT BiLSTM, tabular MLP, and fusion head are optimized using a higher learning rate ($\eta = 5 \times 10^{-4}$).
2. **Phase 2 (Gradual Unfreezing)**: Upper ConvNeXt stages (stages 2 and 3) are unfrozen and optimized with a conservative learning rate ($\eta = 10^{-5}$) using AdamW ($\beta_1=0.9, \beta_2=0.999, \text{weight\_decay}=10^{-2}$).

### 6.2 Loss Formulation & Early Stopping
- **Loss**: Class-Weighted Cross-Entropy Loss:
  $$\mathcal{L} = -\sum_{i=1}^B w_{y_i} \log \hat{p}_{i, y_i}$$
  Weights $w_k$ inversely scale with class prevalence to counteract class imbalance.
- **Early Stopping**: Monitored strictly on held-out **Validation Macro-F1**, preserving the best checkpoint state.

### 6.3 Scientific Evaluation Metrics
The evaluation suite (`ml/training/evaluate_multimodal.py`) computes:
- Accuracy, Macro-F1, and Weighted-F1
- Per-class Sensitivity, Specificity, Precision, and Recall
- Multi-class Confusion Matrix
- One-vs-Rest AUROC
- Calibration Metrics: Expected Calibration Error (ECE) and Brier Score
- Unimodal baselines: Standalone ECG-only and Standalone CTMT-only models

---

## 7. Patient-Level Splitting & Scientific Data Integrity

### 7.1 Zero Patient Leakage Guarantee
To eliminate data snooping and patient memorization:
- Partitioning occurs **strictly at the patient ID level**.
- All encounters, resting ECGs, and CTMT stages belonging to a patient reside exclusively in one partition (`train`, `val`, or `test`).
- `assert_zero_patient_leakage()` enforces:
  $$\text{Patients}(\text{Train}) \cap \text{Patients}(\text{Val}) = \emptyset$$
  $$\text{Patients}(\text{Train}) \cap \text{Patients}(\text{Test}) = \emptyset$$
  $$\text{Patients}(\text{Val}) \cap \text{Patients}(\text{Test}) = \emptyset$$

---

## 8. Clinical Safety & Governance Hard-Gates

- **Research Status**: This implementation serves purely as an engineering research baseline and experimental multimodal model.
- **Hard Gate**: `CLINICAL_PREDICTIONS_ENABLED=false` remains unconditionally active.
- **Inference Prohibition**: No automated model output may be used for clinical decision-making, patient triage, or medical diagnosis without institutional IRB approval and regulatory clearance.
