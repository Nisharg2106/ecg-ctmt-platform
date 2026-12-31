"""
Multimodal ECG-CTMT Training Pipeline.

Features:
1. Two-Phase Training: Frozen Pretrained Encoder -> Gradual Unfreezing.
2. Differential Learning Rates for Pretrained Backbones vs. Downstream Heads.
3. Class-Weighted Cross-Entropy Loss for Mutually Exclusive Multiclass Targets.
4. AdamW Optimizer with Weight Decay Decoupling.
5. Early Stopping based on Validation Macro-F1.
6. Standalone ECG, Standalone CTMT, and Combined Multimodal Model Training.
7. Zero Real-Patient Data Ingestion (Synthetic/De-Identified Research Data Only).
"""
from __future__ import annotations

import argparse
import copy
import json
import math
import os
import random
from pathlib import Path
from typing import Any

import numpy as np
from sklearn.metrics import accuracy_score, f1_score
import torch
import torch.nn as nn
from torch.utils.data import DataLoader

from evaluate_multimodal import run_full_ablation_benchmark
from multimodal_dataset import (
    CLASSES,
    N_CLASSES,
    PairedMultimodalDataset,
    generate_paired_multimodal_benchmark,
    split_multimodal_corpus_by_patient,
)
from multimodal_transformer import (
    MultimodalCardiacClassifier,
    StandaloneCtmtClassifier,
    StandaloneEcgClassifier,
)


def seed_everything(seed: int = 42) -> None:
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed)


def compute_class_weights(labels: list[int], n_classes: int = N_CLASSES) -> torch.Tensor:
    """Computes inverse frequency class weights: w_c = N / (C * N_c)."""
    counts = np.bincount(labels, minlength=n_classes)
    total = len(labels)
    weights = np.zeros(n_classes, dtype=np.float32)
    for c in range(n_classes):
        weights[c] = total / (n_classes * max(counts[c], 1))
    # Normalize weights so mean is 1.0
    weights = weights / np.mean(weights)
    return torch.from_numpy(weights).float()


def create_optimizer(
    model: nn.Module,
    base_lr: float = 5e-4,
    backbone_lr: float = 1e-5,
    weight_decay: float = 0.01,
) -> torch.optim.Optimizer:
    """
    Creates an AdamW optimizer with differential learning rates:
    - Pretrained backbones: backbone_lr (e.g. 1e-5)
    - Downstream BiLSTM, projections, fusion head: base_lr (e.g. 5e-4)
    - Biases and LayerNorm weights have weight decay 0.0.
    """
    backbone_params = []
    downstream_params = []
    no_decay_params = []

    for name, param in model.named_parameters():
        if not param.requires_grad:
            continue
        is_no_decay = "bias" in name or "norm" in name or "gamma" in name
        if is_no_decay:
            no_decay_params.append(param)
        elif "backbone" in name or "dwconv" in name or "pwconv" in name:
            backbone_params.append(param)
        else:
            downstream_params.append(param)

    param_groups = [
        {"params": downstream_params, "lr": base_lr, "weight_decay": weight_decay},
        {"params": backbone_params, "lr": backbone_lr, "weight_decay": weight_decay},
        {"params": no_decay_params, "lr": base_lr, "weight_decay": 0.0},
    ]

    return torch.optim.AdamW(param_groups)


def train_epoch(
    model: nn.Module,
    dataloader: DataLoader,
    optimizer: torch.optim.Optimizer,
    criterion: nn.Module,
    model_type: str = "multimodal",
    device: str | torch.device = "cpu",
) -> float:
    model.train()
    total_loss = 0.0
    total_samples = 0

    for batch in dataloader:
        ecg_img = batch["ecg_image"].to(device)
        ctmt_stages = batch["ctmt_stages"].to(device)
        ctmt_mask = batch["ctmt_mask"].to(device)
        tab_vals = batch["tabular_values"].to(device)
        tab_mask = batch["tabular_mask"].to(device)
        has_tab = batch["has_tabular"].to(device)
        labels = batch["label"].to(device)

        optimizer.zero_grad()

        if model_type == "multimodal":
            logits = model(ecg_img, ctmt_stages, ctmt_mask, tab_vals, tab_mask, has_tab)
        elif model_type == "ecg_only":
            logits = model(ecg_img)
        elif model_type == "ctmt_only":
            logits = model(ctmt_stages, ctmt_mask, tab_vals, tab_mask, has_tab)
        else:
            raise ValueError(f"Unknown model_type {model_type}")

        loss = criterion(logits, labels)
        loss.backward()
        torch.nn.utils.clip_grad_norm_(model.parameters(), max_norm=1.0)
        optimizer.step()

        batch_size = labels.shape[0]
        total_loss += loss.item() * batch_size
        total_samples += batch_size

    return total_loss / max(total_samples, 1)


@torch.no_grad()
def evaluate_epoch(
    model: nn.Module,
    dataloader: DataLoader,
    criterion: nn.Module,
    model_type: str = "multimodal",
    device: str | torch.device = "cpu",
) -> tuple[float, float, float]:
    model.eval()
    total_loss = 0.0
    total_samples = 0
    all_preds = []
    all_targets = []

    for batch in dataloader:
        ecg_img = batch["ecg_image"].to(device)
        ctmt_stages = batch["ctmt_stages"].to(device)
        ctmt_mask = batch["ctmt_mask"].to(device)
        tab_vals = batch["tabular_values"].to(device)
        tab_mask = batch["tabular_mask"].to(device)
        has_tab = batch["has_tabular"].to(device)
        labels = batch["label"].to(device)

        if model_type == "multimodal":
            logits = model(ecg_img, ctmt_stages, ctmt_mask, tab_vals, tab_mask, has_tab)
        elif model_type == "ecg_only":
            logits = model(ecg_img)
        elif model_type == "ctmt_only":
            logits = model(ctmt_stages, ctmt_mask, tab_vals, tab_mask, has_tab)

        loss = criterion(logits, labels)
        batch_size = labels.shape[0]
        total_loss += loss.item() * batch_size
        total_samples += batch_size

        preds = torch.argmax(logits, dim=-1).cpu().numpy()
        all_preds.extend(preds)
        all_targets.extend(labels.cpu().numpy())

    avg_loss = total_loss / max(total_samples, 1)
    acc = float(accuracy_score(all_targets, all_preds))
    macro_f1 = float(f1_score(all_targets, all_preds, average="macro", zero_division=0))

    return avg_loss, acc, macro_f1


def train_multimodal_model(
    model: nn.Module,
    train_dataset: PairedMultimodalDataset,
    val_dataset: PairedMultimodalDataset,
    model_type: str = "multimodal",
    epochs: int = 10,
    frozen_epochs: int = 3,
    batch_size: int = 8,
    base_lr: float = 5e-4,
    backbone_lr: float = 1e-5,
    patience: int = 5,
    device: str = "cpu",
) -> dict[str, Any]:
    """
    Executes two-phase training with early stopping on validation Macro-F1.
    """
    train_loader = DataLoader(train_dataset, batch_size=batch_size, shuffle=True)
    val_loader = DataLoader(val_dataset, batch_size=batch_size, shuffle=False)

    # Class-weighted Cross-Entropy loss for mutually exclusive classes
    train_labels = [rec.label_idx for rec in train_dataset.records]
    class_weights = compute_class_weights(train_labels, N_CLASSES).to(device)
    criterion = nn.CrossEntropyLoss(weight=class_weights)

    # Phase 1: Freeze backbones initially
    if hasattr(model, "freeze_backbones"):
        model.freeze_backbones()
    elif hasattr(model, "freeze_backbone"):
        model.freeze_backbone()

    optimizer = create_optimizer(model, base_lr=base_lr, backbone_lr=backbone_lr)

    best_macro_f1 = -1.0
    best_weights = copy.deepcopy(model.state_dict())
    epochs_no_improve = 0
    history: list[dict[str, float]] = []

    print(f"\n--- Training {model_type.upper()} Model ({epochs} epochs, device: {device}) ---")

    for epoch in range(1, epochs + 1):
        # Phase 2: Gradual unfreezing after frozen_epochs
        if epoch == frozen_epochs + 1:
            print(f"Epoch {epoch}: Gradual unfreezing upper CNN stages...")
            if hasattr(model, "unfreeze_stages"):
                model.unfreeze_stages([2, 3])
            elif hasattr(model, "unfreeze_all"):
                model.unfreeze_all()
            # Recreate optimizer to attach newly unfrozen parameters
            optimizer = create_optimizer(model, base_lr=base_lr * 0.5, backbone_lr=backbone_lr)

        train_loss = train_epoch(model, train_loader, optimizer, criterion, model_type, device)
        val_loss, val_acc, val_f1 = evaluate_epoch(model, val_loader, criterion, model_type, device)

        history.append({
            "epoch": epoch,
            "train_loss": round(train_loss, 4),
            "val_loss": round(val_loss, 4),
            "val_acc": round(val_acc, 4),
            "val_macro_f1": round(val_f1, 4),
        })

        print(
            f"Epoch {epoch:02d}/{epochs:02d} | Train Loss: {train_loss:.4f} | "
            f"Val Loss: {val_loss:.4f} | Val Acc: {val_acc:.4f} | Val Macro-F1: {val_f1:.4f}"
        )

        if val_f1 > best_macro_f1:
            best_macro_f1 = val_f1
            best_weights = copy.deepcopy(model.state_dict())
            epochs_no_improve = 0
        else:
            epochs_no_improve += 1
            if epochs_no_improve >= patience:
                print(f"Early stopping triggered at epoch {epoch} (patience={patience}).")
                break

    # Restore best checkpoint
    model.load_state_dict(best_weights)
    print(f"Best Validation Macro-F1: {best_macro_f1:.4f}")

    return {
        "model_type": model_type,
        "best_macro_f1": best_macro_f1,
        "epochs_trained": len(history),
        "history": history,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Multimodal ECG-CTMT Model Training")
    parser.add_argument("--epochs", type=int, default=4, help="Total training epochs")
    parser.add_argument("--batch-size", type=int, default=8, help="Mini-batch size")
    parser.add_argument("--dry-run", action="store_true", help="Run fast dry-run for validation")
    parser.add_argument("--model-type", type=str, default="all", choices=["multimodal", "ecg_only", "ctmt_only", "all"])
    args = parser.parse_args()

    seed_everything(42)
    device = "cuda" if torch.cuda.is_available() else "cpu"

    print("Generating synthetic paired research corpus...")
    corpus = generate_paired_multimodal_benchmark(n_patients=50, encounters_per_patient=2, img_size=64)
    train_encs, val_encs, test_encs = split_multimodal_corpus_by_patient(corpus, seed=42)

    train_ds = PairedMultimodalDataset(train_encs)
    val_ds = PairedMultimodalDataset(val_encs)

    models_to_train = ["multimodal", "ecg_only", "ctmt_only"] if args.model_type == "all" else [args.model_type]
    trained_models: dict[str, nn.Module] = {}

    for m_type in models_to_train:
        if m_type == "multimodal":
            m = MultimodalCardiacClassifier(n_classes=N_CLASSES).to(device)
        elif m_type == "ecg_only":
            m = StandaloneEcgClassifier(n_classes=N_CLASSES).to(device)
        elif m_type == "ctmt_only":
            m = StandaloneCtmtClassifier(n_classes=N_CLASSES).to(device)

        res = train_multimodal_model(
            model=m,
            train_dataset=train_ds,
            val_dataset=val_ds,
            model_type=m_type,
            epochs=args.epochs if not args.dry_run else 2,
            frozen_epochs=1,
            batch_size=args.batch_size,
            device=device,
        )
        trained_models[m_type] = m
        print(f"Result for {m_type}: Best Val Macro-F1 = {res['best_macro_f1']:.4f}")

    if args.model_type == "all":
        test_ds = PairedMultimodalDataset(test_encs)
        benchmark_results = run_full_ablation_benchmark(
            multimodal_model=trained_models["multimodal"],
            ecg_model=trained_models["ecg_only"],
            ctmt_model=trained_models["ctmt_only"],
            test_dataset=test_ds,
            device=device,
        )
        out_path = Path(__file__).resolve().parent / "ablation_benchmark_results.json"
        with open(out_path, "w") as f:
            json.dump(benchmark_results, f, indent=2)
        print(f"\nAblation benchmark saved to: {out_path}")


if __name__ == "__main__":
    main()
