# ML

## Datasets used in this project (§1.4, §7.4, §7.5)

| Dataset | Purpose | Status | License / access |
|---|---|---|---|
| **PTB-XL** | Primary ECG classifier training (§7.4) | Download script ready, not yet run | ODC-BY, open, no credentialing |
| **CPSC2018** | Supplementary ECG labels, broadens taxonomy (§7.4) | Download script ready, not yet run | Open, no credentialing |
| **PhysioNet Challenge 2024** | Ground truth for the learned digitization upgrade (§7.3, not yet started) | Download script ready, no manifest builder yet | Mostly open; check current terms for the real-hospital subset |
| **Synthetic CTMT** | CTMT classifier training — no public CTMT dataset exists (Lit. Review Gap 2) | **Built and working** — `synthetic_ctmt/generator.py` | N/A, generated |
| **Synthetic test fixtures** | Pipeline testing only, not model training | **Built and working** — `datasets/synthetic_ecg_fixture.py`, `datasets/synthetic_document_fixtures.py` | N/A, generated |

**Network note:** the dataset download scripts require outbound access to `physionet.org` / `icbeb.org`. They will not run inside network-restricted sandboxes. Run them on a machine with normal internet access.

### Getting the real datasets

```bash
pip install -r requirements.txt

# PTB-XL — primary training set. ~1.7GB download, ODC-BY license, no login required.
python datasets/download_ptbxl.py --output-dir ./data/ptbxl
# -> ./data/ptbxl/manifests/ptbxl_manifest.csv (signal path + internal labels + train/val/test split)

# CPSC2018 — supplementary labels.
python datasets/download_cpsc2018.py --output-dir ./data/cpsc2018
# -> ./data/cpsc2018/manifests/cpsc2018_manifest.csv

# PhysioNet Challenge 2024 — for the future §7.3 U-Net digitization upgrade (not yet started).
python datasets/download_physionet2024_digitization.py --output-dir ./data/challenge2024
```

Both manifest builders route every diagnostic code through
`datasets/label_taxonomy.py` — the **configurable label taxonomy** §7.4
requires ("the label set is finalized against the hospital's own
diagnostic taxonomy, not assumed a priori"). Nothing downstream should
hard-code a class list; always call `label_taxonomy.load_taxonomy()` /
`all_labels()`. The default taxonomy (`label_taxonomy.json`, generated on
first run) collapses PTB-XL's 71 SCP-ECG codes into 7 internal finding
labels — edit that JSON file to change the taxonomy without touching any
model code.

### Training the ECG classifier (§7.4)

```bash
pip install -r requirements.txt
cd training
pytest tests/ -v   # 15 tests: architecture, dataset, training loop, ONNX export — no dataset download needed

# Once ../data/ptbxl/manifests/ptbxl_manifest.csv exists (see above):
python train_ecg_classifier.py \
    --manifest ../data/ptbxl/manifests/ptbxl_manifest.csv \
    --raw-data-dir ../data/ptbxl/raw \
    --epochs 30 --batch-size 32
```

Architecture (`ecg_model.py`): 1D-convolutional ResNet-18 (the standard
adaptation of ResNet-18 for time-series ECG signals, not the 2D
image-classification version) → multiscale channel-attention block →
2-layer Transformer encoder → multi-label sigmoid head. ~11.7M parameters.

**Two real bugs were found and fixed while building the ONNX export
path**, both now covered by regression tests in
`training/tests/test_ecg_training_pipeline.py`:
1. PyTorch's default (`dynamo=True`) ONNX exporter cannot trace this
   architecture's Transformer self-attention with a truly dynamic
   sequence length — the internal reshape only works for the exact
   length used at export time, failing with a shape-mismatch error for
   any other length. Fixed by pinning `seq_len` at export time (dynamic
   batch axis only) — consistent with the fact that the digitization
   pipeline (§7.3) already resamples every signal to a fixed rate, so
   this isn't a new constraint on the system.
2. The same default exporter also mis-traces the batch dimension in an
   internal `Gemm` reshape, breaking for any batch size other than 1.
   Fixed by switching to the legacy TorchScript-based exporter
   (`dynamo=False`), which traces this architecture correctly across
   batch sizes 1-32 (verified to ~1e-7 numerical parity against PyTorch).

Callers in `backend/app/workers/inference_worker.py` must pad/crop
signals to the same `seq_len` used at training/export time before
calling the ONNX model — see `ptbxl_dataset.py::PtbxlDataset._fit_length`
for the reference crop/pad implementation, and `export_onnx()`'s
docstring for the full explanation of why a fixed length is required.

Every training run logs to MLflow (params, per-label AUROC/AP, the label
taxonomy version, and the exported ONNX artifact) and prints the exact
fields needed to populate
`backend/app/models/audit_and_registry.py::ModelVersion` at the end.

### Generating synthetic CTMT data (works right now, no download needed)

```bash
python synthetic_ctmt/generator.py 200 > synthetic_ctmt_cases.json
```

### Generating test fixtures (works right now, no download needed)

```bash
python datasets/synthetic_ecg_fixture.py /tmp/fixture.png
python -c "from datasets.synthetic_document_fixtures import render_tmt_summary_table_fixture; open('/tmp/table.png','wb').write(render_tmt_summary_table_fixture())"
```

## Directory contents

- `datasets/` — dataset download/prep scripts (`download_ptbxl.py`,
  `download_cpsc2018.py`, `download_physionet2024_digitization.py`),
  the configurable label taxonomy (`label_taxonomy.py`), and synthetic
  fixture generators used by the backend test suite
  (`synthetic_ecg_fixture.py`, `synthetic_document_fixtures.py`)
- `training/` — standalone training scripts (not served in prod):
  `ecg_model.py` (§7.4 architecture — **built and tested**),
  `ptbxl_dataset.py` (WFDB signal loading + label-vector construction —
  **built and tested**), `train_ecg_classifier.py` (full training loop +
  MLflow tracking + ONNX export — **built and tested**), `tests/` (15
  passing tests), `train_ctmt_classifier.py` (not yet built),
  `train_digitization_model.py` (not yet built)
- `synthetic_ctmt/` — the synthetic CTMT data generator (§7.5);
  `generator.py` is implemented and runnable now
- `evaluation/` — retrospective/prospective validation harness (§15.4,
  not yet built), producing `docs/model-validation-reports/{model_version}.md`

None of this is served directly by the backend API — trained artifacts
are registered in MLflow and loaded by `backend/app/workers/inference_worker.py`
via the model registry.
