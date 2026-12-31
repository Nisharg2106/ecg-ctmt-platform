"""Baselines and a small, auditable learned model (JSON checkpoint, never pickle)."""
from __future__ import annotations

import hashlib
import json

import numpy as np
from sklearn.dummy import DummyClassifier
from sklearn.ensemble import RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from features import FEATURE_NAMES, FEATURES_VERSION
from metrics import TRUTH

CHECKPOINT_SCHEMA = "linear-checkpoint/1"


def make_majority(seed: int):
    return DummyClassifier(strategy="most_frequent")


def make_logreg(seed: int, C: float = 1.0):
    return Pipeline([("scale", StandardScaler()),
                     ("clf", LogisticRegression(C=C, class_weight="balanced", max_iter=5000, solver="lbfgs", random_state=seed))])


def make_forest(seed: int):
    return RandomForestClassifier(n_estimators=300, min_samples_leaf=2, class_weight="balanced_subsample",
                                  random_state=seed, n_jobs=1)


FACTORIES = {"majority_class": make_majority, "logistic_regression": make_logreg, "random_forest": make_forest}


def fit_predict_proba(factory, seed: int, X_tr: np.ndarray, y_tr: list[str], X_te: np.ndarray) -> np.ndarray:
    """Probabilities over ALL truth classes (0 for classes absent from this training fold)."""
    present = sorted(set(y_tr), key=TRUTH.index)
    out = np.zeros((len(X_te), len(TRUTH)))
    if len(present) == 1:                      # cannot fit a discriminative model on one class
        out[:, TRUTH.index(present[0])] = 1.0
        return out
    model = factory(seed)
    model.fit(X_tr, np.array([TRUTH.index(c) for c in y_tr]))
    proba = model.predict_proba(X_te)
    for j, cls_idx in enumerate(model.classes_):
        out[:, int(cls_idx)] = proba[:, j]
    return out


# ------------------------------------------------------------------------- JSON checkpoint (logistic regression)
def export_linear(pipe: Pipeline) -> dict:
    sc, clf = pipe.named_steps["scale"], pipe.named_steps["clf"]
    return {"schema": CHECKPOINT_SCHEMA, "features_version": FEATURES_VERSION, "feature_names": list(FEATURE_NAMES),
            "classes": [TRUTH[int(i)] for i in clf.classes_], "scaler_mean": sc.mean_.tolist(), "scaler_scale": sc.scale_.tolist(),
            "coef": clf.coef_.tolist(), "intercept": clf.intercept_.tolist(), "multinomial": True}


class LinearModel:
    """numpy-only inference from a checkpoint dict (no sklearn, no pickle)."""

    def __init__(self, d: dict) -> None:
        if d.get("schema") != CHECKPOINT_SCHEMA or d.get("features_version") != FEATURES_VERSION:
            raise ValueError("unsupported checkpoint schema/features version")
        self.classes = d["classes"]
        self.mean, self.scale = np.array(d["scaler_mean"]), np.array(d["scaler_scale"])
        self.coef, self.intercept = np.array(d["coef"]), np.array(d["intercept"])

    def predict_proba(self, X: np.ndarray) -> np.ndarray:
        z = ((X - self.mean) / self.scale) @ self.coef.T + self.intercept
        if z.shape[1] == 1:                      # binary: sklearn stores a single row
            p1 = 1 / (1 + np.exp(-z[:, 0]))
            return np.stack([1 - p1, p1], axis=1)
        z = z - z.max(axis=1, keepdims=True)
        e = np.exp(z)
        return e / e.sum(axis=1, keepdims=True)


def canonical_sha256(obj: object) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
