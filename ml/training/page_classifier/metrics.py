"""Metrics for page classification. Truth classes: ecg/ctmt/other. Predictions may also be 'uncertain' (abstain).

An abstention counts as a MISS for recall (the page was not routed) and is reported separately as coverage.
Everything is computed from counts so small-sample uncertainty can be shown (Wilson intervals).
"""
from __future__ import annotations

import math

import numpy as np

TRUTH = ("ecg", "ctmt", "other")
PRED = ("ecg", "ctmt", "other", "uncertain")
RELEVANT = ("ecg", "ctmt")


def wilson(k: int, n: int, z: float = 1.96) -> list[float] | None:
    if n == 0:
        return None
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    m = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return [round(max(0.0, c - m), 3), round(min(1.0, c + m), 3)]


def confusion(y_true: list[str], y_pred: list[str]) -> np.ndarray:
    m = np.zeros((len(TRUTH), len(PRED)), dtype=int)
    for t, p in zip(y_true, y_pred, strict=True):
        if t not in TRUTH or p not in PRED:
            raise ValueError(f"unknown class in metrics input: {t!r}/{p!r}")
        m[TRUTH.index(t), PRED.index(p)] += 1
    return m


def report(y_true: list[str], y_pred: list[str]) -> dict:
    cm = confusion(y_true, y_pred)
    n = int(cm.sum())
    per = {}
    for i, c in enumerate(TRUTH):
        tp = int(cm[i, i]); support = int(cm[i].sum()); predicted = int(cm[:, PRED.index(c)].sum())
        p = tp / predicted if predicted else None          # undefined when the class is never predicted
        r = tp / support if support else None              # undefined when the class has no examples
        if r is None:
            f1 = None                                      # no examples: nothing to score
        else:                                              # a class with examples but no correct predictions scores 0
            p0 = p or 0.0
            f1 = 0.0 if p0 + r == 0 else 2 * p0 * r / (p0 + r)
        per[c] = {"precision": None if p is None else round(p, 3), "recall": None if r is None else round(r, 3),
                  "f1": None if f1 is None else round(f1, 3), "support": support, "predicted": predicted,
                  "recall_ci95": wilson(tp, support)}
    f1s = [v["f1"] for v in per.values() if v["f1"] is not None]
    abst = int(cm[:, PRED.index("uncertain")].sum())
    rel_idx = [TRUTH.index(c) for c in RELEVANT]
    oth = TRUTH.index("other")
    return {
        "n": n, "accuracy_abstain_counts_as_error": round(float(np.trace(cm[:, :3])) / n, 3) if n else None,
        "macro_f1_over_classes_with_support": round(sum(f1s) / len(f1s), 3) if f1s else None,
        "per_class": per, "confusion_truth_rows_by_pred_cols": {"truth": list(TRUTH), "pred": list(PRED), "matrix": cm.tolist()},
        "coverage": round(1 - abst / n, 3) if n else None, "abstained": abst,
        "routing_safety": {
            "relevant_pages": int(cm[rel_idx].sum()),
            "relevant_silently_dropped_as_other": int(cm[rel_idx][:, PRED.index("other")].sum()),
            "relevant_to_wrong_relevant_class": int(cm[0, 1] + cm[1, 0]),
            "relevant_held_by_abstention": int(cm[rel_idx][:, PRED.index("uncertain")].sum()),
            "non_relevant_pages": int(cm[oth].sum()),
            "non_relevant_leaked_into_medical_branch": int(cm[oth, 0] + cm[oth, 1]),
        },
    }


def ece(prob: np.ndarray, y_idx: np.ndarray, n_bins: int = 10) -> float:
    """Expected calibration error of the top-class probability."""
    conf, pred = prob.max(axis=1), prob.argmax(axis=1)
    correct = (pred == y_idx).astype(float)
    edges = np.linspace(0, 1, n_bins + 1)
    total = 0.0
    for lo, hi in zip(edges[:-1], edges[1:], strict=True):
        sel = (conf > lo) & (conf <= hi) if lo > 0 else (conf >= lo) & (conf <= hi)
        if sel.any():
            total += sel.mean() * abs(correct[sel].mean() - conf[sel].mean())
    return float(total)


def brier(prob: np.ndarray, y_idx: np.ndarray) -> float:
    onehot = np.eye(prob.shape[1])[y_idx]
    return float(((prob - onehot) ** 2).sum(axis=1).mean())
