"""
Train the ECG multi-label classifier — §7.4.

Consumes the manifest produced by ml/datasets/download_ptbxl.py. Tracks
every run with MLflow (§2.2 — "auditable model versioning and locked
model artifacts per version", §9.8 SaMD-readiness), and exports the
trained model to ONNX so it can be served via ONNX Runtime in production
(§2.2) without a PyTorch dependency in the inference path.

The exported artifact + its MLflow run ID are what backend/app/models/
audit_and_registry.py::ModelVersion should be populated from — this
script prints the exact fields needed (model_name, version_tag,
artifact_hash, training_dataset_description) at the end of a run.

Usage:
    python train_ecg_classifier.py \\
        --manifest ../data/ptbxl/manifests/ptbxl_manifest.csv \\
        --raw-data-dir ../data/ptbxl/raw \\
        --epochs 30 --batch-size 32

NETWORK NOTE: needs a populated PTB-XL manifest (run download_ptbxl.py
first) and, for tracking, a reachable MLflow server (defaults to a local
`mlruns/` directory if MLFLOW_TRACKING_URI is unset, so this still works
fully offline for local experimentation).
"""
from __future__ import annotations

import argparse
import hashlib
import sys
from pathlib import Path

import mlflow
import numpy as np
import torch
from sklearn.metrics import average_precision_score, roc_auc_score
from torch.utils.data import DataLoader

sys.path.insert(0, str(Path(__file__).parent.parent / "datasets"))
sys.path.insert(0, str(Path(__file__).parent))
from ecg_model import EcgMultiLabelClassifier
from gates import RESEARCH_ONLY_TAGS, TrainingBlocked, require_research_only_ack
from label_taxonomy import all_labels, load_taxonomy
from ptbxl_dataset import PtbxlDataset

DEFAULT_FIXED_LENGTH = 5000  # 10s @ 500Hz, matches app/ml/digitization TARGET_SAMPLING_RATE_HZ


def compute_metrics(y_true: np.ndarray, y_prob: np.ndarray, label_list: list[str]) -> dict[str, float]:
    """
    Per-label AUROC + average precision. §7.3/§10's full
    sensitivity/specificity/PPV/NPV-with-CIs table is the job of
    ml/evaluation/ (§15.4, not yet built) run against a held-out test
    split post-training — this function gives a fast per-epoch signal
    during training, not the formal validation report.
    """
    metrics: dict[str, float] = {}
    for i, label in enumerate(label_list):
        col_true, col_prob = y_true[:, i], y_prob[:, i]
        if len(np.unique(col_true)) < 2:
            # AUROC is undefined with only one class present in this
            # batch/split slice — skip rather than reporting a misleading
            # number silently (§20.6: don't fabricate plausible-looking metrics).
            continue
        metrics[f"auroc_{label}"] = float(roc_auc_score(col_true, col_prob))
        metrics[f"ap_{label}"] = float(average_precision_score(col_true, col_prob))
    if metrics:
        auroc_values = [v for k, v in metrics.items() if k.startswith("auroc_")]
        metrics["auroc_macro_avg"] = float(np.mean(auroc_values))
    return metrics


def train_one_epoch(model, loader, optimizer, loss_fn, device) -> float:
    model.train()
    total_loss = 0.0
    for signals, labels in loader:
        signals, labels = signals.to(device), labels.to(device)
        optimizer.zero_grad()
        logits = model(signals)
        loss = loss_fn(logits, labels)
        loss.backward()
        optimizer.step()
        total_loss += loss.item() * signals.size(0)
    return total_loss / len(loader.dataset)


@torch.no_grad()
def evaluate(model, loader, loss_fn, device, label_list) -> tuple[float, dict[str, float]]:
    model.eval()
    total_loss = 0.0
    all_probs, all_labels = [], []
    for signals, labels in loader:
        signals, labels = signals.to(device), labels.to(device)
        logits = model(signals)
        loss = loss_fn(logits, labels)
        total_loss += loss.item() * signals.size(0)
        all_probs.append(torch.sigmoid(logits).cpu().numpy())
        all_labels.append(labels.cpu().numpy())

    y_prob = np.concatenate(all_probs)
    y_true = np.concatenate(all_labels)
    metrics = compute_metrics(y_true, y_prob, label_list)
    return total_loss / len(loader.dataset), metrics


def export_onnx(model: torch.nn.Module, output_path: Path, n_leads: int, seq_len: int) -> str:
    """
    Export to ONNX and return the artifact's sha256 — this hash is what
    ModelVersion.artifact_hash should be populated with (§2.2, immutable
    model-artifact traceability).

    IMPORTANT: only the batch axis is dynamic — `seq_len` is fixed at
    export time to the value used for training (--fixed-length /
    DEFAULT_FIXED_LENGTH). This was a deliberate fix, not an oversight:
    nn.TransformerEncoderLayer's internal multi-head-attention reshape
    cannot be traced with a truly dynamic sequence length in ONNX (tested
    empirically — both the dynamo and legacy TorchScript exporters
    produce a graph that fails at inference time with any sequence length
    other than the one used for export, with a Reshape shape-mismatch
    error). Since app/ml/digitization/digitize.py already resamples every
    signal to a fixed rate and this training pipeline pads/crops to a
    fixed length (PtbxlDataset.fixed_length_samples), requiring a fixed
    input length at inference time is consistent with how the rest of
    the pipeline already works, not a new constraint — callers in
    app/workers/inference_worker.py must pad/crop to this same `seq_len`
    before calling the ONNX model.
    """
    model.eval()
    dummy_input = torch.randn(1, n_leads, seq_len)
    torch.onnx.export(
        model,
        dummy_input,
        str(output_path),
        input_names=["ecg_signal"],
        output_names=["logits"],
        dynamic_axes={"ecg_signal": {0: "batch"}, "logits": {0: "batch"}},
        opset_version=17,
        dynamo=False,  # see docstring above — the default dynamo exporter
        # mis-traces this architecture's reshapes (verified empirically:
        # it silently bakes a fixed batch size into an internal Gemm
        # reshape, which then fails at inference for any other batch
        # size). The legacy TorchScript-based exporter traces this
        # architecture correctly for the batch-dynamic/length-fixed case.
    )
    h = hashlib.sha256()
    with open(output_path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--raw-data-dir", type=Path, required=True)
    parser.add_argument("--epochs", type=int, default=30)
    parser.add_argument("--batch-size", type=int, default=32)
    parser.add_argument("--lr", type=float, default=1e-3)
    parser.add_argument("--fixed-length", type=int, default=DEFAULT_FIXED_LENGTH)
    parser.add_argument("--output-dir", type=Path, default=Path("./runs"))
    parser.add_argument("--research-only", action="store_true",
                        help="acknowledge: public-dataset RESEARCH run; output must not be registered/served/cited as project performance")
    parser.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    args = parser.parse_args()
    try:
        require_research_only_ack(args.research_only)
    except TrainingBlocked as exc:
        raise SystemExit(f"refused: {exc}") from None

    args.output_dir.mkdir(parents=True, exist_ok=True)
    taxonomy = load_taxonomy()
    label_list = all_labels(taxonomy)
    print(f"Training against {len(label_list)} labels: {label_list}")

    train_ds = PtbxlDataset(args.manifest, args.raw_data_dir, label_list, "train", args.fixed_length)
    val_ds = PtbxlDataset(args.manifest, args.raw_data_dir, label_list, "val", args.fixed_length)
    train_loader = DataLoader(train_ds, batch_size=args.batch_size, shuffle=True, num_workers=4)
    val_loader = DataLoader(val_ds, batch_size=args.batch_size, shuffle=False, num_workers=2)

    device = torch.device(args.device)
    model = EcgMultiLabelClassifier(n_labels=len(label_list)).to(device)
    optimizer = torch.optim.Adam(model.parameters(), lr=args.lr)
    loss_fn = torch.nn.BCEWithLogitsLoss()

    mlflow.set_experiment("ecg-multilabel-classifier")
    with mlflow.start_run() as run:
        mlflow.set_tags(RESEARCH_ONLY_TAGS)
        mlflow.log_params(
            {
                "epochs": args.epochs,
                "batch_size": args.batch_size,
                "lr": args.lr,
                "fixed_length_samples": args.fixed_length,
                "n_labels": len(label_list),
                "taxonomy_version": taxonomy["taxonomy_version"],
                "train_size": len(train_ds),
                "val_size": len(val_ds),
            }
        )
        mlflow.log_dict(taxonomy, "label_taxonomy.json")

        best_val_auroc = -1.0
        best_model_path = args.output_dir / "best_model.pt"

        for epoch in range(1, args.epochs + 1):
            train_loss = train_one_epoch(model, train_loader, optimizer, loss_fn, device)
            val_loss, val_metrics = evaluate(model, val_loader, loss_fn, device, label_list)
            val_auroc = val_metrics.get("auroc_macro_avg", float("nan"))

            print(f"Epoch {epoch}/{args.epochs}  train_loss={train_loss:.4f}  val_loss={val_loss:.4f}  val_auroc={val_auroc:.4f}")
            mlflow.log_metrics(
                {"train_loss": train_loss, "val_loss": val_loss, **val_metrics}, step=epoch
            )

            if val_auroc > best_val_auroc:
                best_val_auroc = val_auroc
                torch.save(model.state_dict(), best_model_path)

        model.load_state_dict(torch.load(best_model_path))
        onnx_path = args.output_dir / "ecg_classifier.onnx"
        artifact_hash = export_onnx(model, onnx_path, n_leads=12, seq_len=args.fixed_length)
        mlflow.log_artifact(str(onnx_path))

        print("\n--- RESEARCH ONLY: do NOT register this artifact as a ModelVersion ---")
        print(f"artifact_hash:                {artifact_hash}")
        print(f"best_val_auroc_macro_avg:     {best_val_auroc:.4f}  (public-dataset research signal; not project performance)")
        print("The project's prediction target, label policy and reference standard are not approved and our inputs are report")
        print("images, not waveforms; see docs/TRAINING.md. The model registry rejects clinical approval without clinical validation.")
        print(
            "\nNOTE: this val_auroc is a training-time signal only, not the "
            "formal validation report required by §7.3/§10/§15.4 (per-class "
            "sensitivity/specificity/PPV/NPV/AUROC with 95% CIs). Run "
            "ml/evaluation/ (not yet built) against a held-out test split "
            "before citing any performance number in documentation (§20.6)."
        )


if __name__ == "__main__":
    main()
