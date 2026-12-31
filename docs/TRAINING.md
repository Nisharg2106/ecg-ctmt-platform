# Phase 5: training and evaluation

**Status: framework built and verified offline; NO clinical model has been or can be trained.** The prediction target, label policy and
reference standard are unapproved, and no waveforms exist. Everything below is page-type classification (which kind of page is this),
not diagnosis.

## What exists
| Component | File | Purpose |
|---|---|---|
| Clinical-training gate | `ml/training/gates.py` | Blocks supervised clinical training unless the Phase 3 audit is ready, labels were approved via a recorded **policy file**, and the eligible-record file hashes to exactly what the audit certified. Exit 3 = blocked. Currently blocks on every real input. |
| Legacy ECG trainer fenced | `ml/training/train_ecg_classifier.py` | Public-dataset (PTB-XL) diagnostic-style trainer from the original scaffold. Now requires `--research-only`, tags MLflow runs `research_only=true, clinical_use=false`, and no longer prints model-registration instructions. **Not runnable here (no PyTorch); its pre-existing tests and the new gate wiring were not executed.** |
| Page features | `ml/training/page_classifier/features.py` | 20 deterministic layout/texture statistics (no OCR text, no weights). |
| Metrics | `.../metrics.py` | Per-class precision/recall/F1 with Wilson CI, confusion matrix, abstention coverage, **routing safety** (relevant pages silently dropped or sent to the wrong branch; unrelated pages leaked into a medical branch), ECE and Brier. A class with examples that is never predicted scores F1 = 0 (a regression test guards this). |
| Models | `.../models.py` | Majority class, logistic regression, random forest; logistic regression exports to a **JSON checkpoint** (no pickle) that a numpy-only loader reproduces exactly. |
| Runner | `.../run.py` | `build-features`, `run`: leave-one-patient-group-out CV (patients sharing a document are merged; disjointness asserted), status gating, run record with input hashes, seed and library versions; identical inputs and seed give an identical `run_sha256` and checkpoint hash. |

## Evaluation rules enforced
- No `human_verified=true` labels: the run is **BLOCKED** (exit 3), nothing is trained. `--development-only` runs on unverified labels and stamps the run record,
  banner and checkpoint `DEVELOPMENT_ONLY_UNVERIFIED_LABELS` (figures = agreement with draft annotations, not accuracy).
- If some labels are verified, **only those** are used (unverified rows are dropped and counted).
- Every labelled page must have features and a pipeline prediction; otherwise the run fails (nothing is silently dropped).
- The existing rule/OCR classifier is always reported next to learned models.

## Development-only results on the 11 sample PDFs (143 pages)
Labels are AI-drafted and **not human-verified**; each document is treated as its own patient (identity unknown); `other` has 2 examples and `ecg` 12, so
treat per-class figures as anecdotes. Out-of-fold, leave-one-document-out:

| Model | Accuracy* | Macro-F1 | ECG P / R | CTMT P / R | `other` recall | Unrelated pages sent to a medical branch | Relevant pages held |
|---|---|---|---|---|---|---|---|
| Rule/OCR baseline (existing) | 0.902 | **0.723** | 0.71 / 0.42 | 1.00 / 0.95 | 0.50 | 0 | 11 |
| Logistic regression, visual features | 0.713 | 0.378 | 0.20 / 0.75 | 0.95 / 0.72 | 0.00 | 2 | 0 |
| Random forest, visual features | 0.881 | 0.313 | 0.00 / 0.00 | 0.91 / 0.98 | 0.00 | 2 | 0 |
| Majority class | 0.902 | 0.316 | - / 0.00 | 0.90 / 1.00 | 0.00 | 2 | 0 |

\*abstentions count as errors. **Reading:** simple visual features do **not** beat the rule baseline here; they find more ECG pages (recall 0.75) at very low
precision and route unrelated pages into medical branches. Majority-class accuracy (0.90) equals the rule baseline's only because 90% of pages are CTMT, which is
why macro-F1 and routing safety are the headline metrics. No conclusion about real-world performance can be drawn from 11 patients.

## Not done, and why
- **EfficientNet-B0 / ResNet-50 page classifiers**: need PyTorch/torchvision and pretrained weights (not installable offline here) and, more importantly, far more
  human-verified pages than 143. Not trained, not claimed.
- **Partial fine-tuning vs frozen-backbone comparison, CTMT stage BiLSTM, fusion head, ECG encoder training**: require approved labels or waveforms that do not exist.
- **Calibration**: ECE/Brier are reported for the development models but are unstable at this size; no calibrated confidence is shown to users.
- **MLflow tracking** for the new runner: not wired (MLflow not installed here); run records are self-contained JSON.

## Run (PowerShell)
```powershell
python ml\training\page_classifier\run.py build-features --pdf-dir C:\phi\pdfs --manifests C:\phi\manifests --out C:\phi\features.csv
python ml\training\page_classifier\run.py run --features C:\phi\features.csv --labels ml\evaluation\page_labels_draft.csv --manifests C:\phi\manifests --out-dir C:\phi\run1            # blocked (exit 3)
python ml\training\page_classifier\run.py run ... --development-only                                                                                                          # stamped dry run
python ml\training\gates.py --audit C:\phi\audit.json --eligible C:\phi\eligible.csv                                                                                         # clinical gate
python -m unittest discover -s ml\tests -v
```
