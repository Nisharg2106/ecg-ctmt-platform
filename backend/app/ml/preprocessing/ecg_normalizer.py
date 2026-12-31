"""
Reusable 12-Lead ECG Waveform Preprocessor & Normalizer — §7.1 / §7.4.

Enforces strict preprocessing isolation:
1. Normalization statistics (means, scales) are fitted strictly on the Training Cohort.
2. Validation and Test cohorts are transformed using frozen training statistics.
3. Transform operations never update or leak distribution parameters.
4. Handles constant signals (flatline leads), zero-variance leads, and non-finite signals safely.
5. Serializes exclusively to auditable JSON checkpoints (never pickle, per project security policy §9.5).
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import numpy as np

NORMALIZER_SCHEMA_VERSION = "ecg_normalizer/1.0"
DEFAULT_12_LEADS = (
    "I", "II", "III", "aVR", "aVL", "aVF",
    "V1", "V2", "V3", "V4", "V5", "V6",
)


class PreprocessingInputError(ValueError):
    """Raised when signal inputs violate shape, dtype, or value bounds (contains no PHI)."""
    pass


class NotFittedError(RuntimeError):
    """Raised when transform is attempted on an unfitted normalizer."""
    pass


class EcgWaveformNormalizer:
    """
    Standardizes 1D multi-lead ECG waveforms (channels x time samples).
    
    Guarantees:
    - Fit-on-train / Transform-on-test isolation (zero data leakage).
    - Stable variance floors to prevent divide-by-zero on flatline leads.
    - JSON-only serialization with SHA-256 parameter hashing.
    """

    def __init__(
        self,
        n_leads: int = 12,
        lead_names: tuple[str, ...] | list[str] | None = None,
        mode: str = "zscore",  # "zscore" or "robust" (median/IQR)
        per_lead: bool = True,
        epsilon: float = 1e-7,
    ) -> None:
        if n_leads < 1:
            raise PreprocessingInputError(f"n_leads must be at least 1, got {n_leads}")
        if mode not in ("zscore", "robust"):
            raise PreprocessingInputError(f"Unsupported normalization mode: {mode!r}. Must be 'zscore' or 'robust'.")
        if epsilon <= 0:
            raise PreprocessingInputError("epsilon must be strictly positive")

        self.n_leads = n_leads
        self.lead_names = tuple(lead_names) if lead_names is not None else DEFAULT_12_LEADS[:n_leads]
        if len(self.lead_names) != self.n_leads:
            raise PreprocessingInputError(
                f"Length of lead_names ({len(self.lead_names)}) does not match n_leads ({self.n_leads})"
            )

        self.mode = mode
        self.per_lead = per_lead
        self.epsilon = float(epsilon)

        # Fitted parameters
        self.mean_: np.ndarray | None = None
        self.scale_: np.ndarray | None = None
        self.n_signals_seen_: int = 0
        self.is_fitted: bool = False

    def _validate_single_signal(self, signal: np.ndarray, identifier: str = "Signal") -> None:
        if not isinstance(signal, np.ndarray):
            raise PreprocessingInputError(f"{identifier} must be a numpy.ndarray, got {type(signal).__name__}")
        if signal.ndim != 2:
            raise PreprocessingInputError(f"{identifier} must have 2 dimensions (n_leads, n_samples), got shape {signal.shape}")
        if signal.shape[0] != self.n_leads:
            raise PreprocessingInputError(f"{identifier} has {signal.shape[0]} leads, expected {self.n_leads}")
        if signal.shape[1] == 0:
            raise PreprocessingInputError(f"{identifier} has 0 time samples (empty recording)")
        if not np.issubdtype(signal.dtype, np.floating):
            raise PreprocessingInputError(f"{identifier} dtype must be floating-point, got {signal.dtype}")
        if not np.isfinite(signal).all():
            raise PreprocessingInputError(f"{identifier} contains non-finite values (NaN or inf)")

    def fit(self, X: list[np.ndarray] | np.ndarray) -> EcgWaveformNormalizer:
        """
        Fits normalization parameters strictly on the training signals.
        
        Args:
            X: A list of 2D arrays of shape (n_leads, n_samples_i), or a 3D array of shape
               (n_signals, n_leads, n_samples).
        """
        if X is None:
            raise PreprocessingInputError("Input X cannot be None")

        if isinstance(X, np.ndarray):
            if X.ndim == 2:
                # Single recording provided
                signal_list = [X]
            elif X.ndim == 3:
                # Batch of recordings: (N, leads, samples)
                signal_list = [X[i] for i in range(X.shape[0])]
            else:
                raise PreprocessingInputError(f"Array X must be 2D or 3D, got ndim={X.ndim}")
        elif isinstance(X, (list, tuple)):
            signal_list = list(X)
        else:
            raise PreprocessingInputError(f"Unsupported input type for X: {type(X).__name__}")

        if len(signal_list) == 0:
            raise PreprocessingInputError("Cannot fit normalizer on empty dataset (0 signals)")

        for i, sig in enumerate(signal_list):
            self._validate_single_signal(sig, identifier=f"Training signal[{i}]")

        # Accumulate statistics across all training samples
        if self.mode == "zscore":
            if self.per_lead:
                # Accumulate per lead
                lead_sums = np.zeros(self.n_leads, dtype=np.float64)
                lead_sq_sums = np.zeros(self.n_leads, dtype=np.float64)
                total_samples_per_lead = np.zeros(self.n_leads, dtype=np.int64)

                for sig in signal_list:
                    sig64 = sig.astype(np.float64)
                    n_samp = sig.shape[1]
                    lead_sums += sig64.sum(axis=1)
                    lead_sq_sums += (sig64 ** 2).sum(axis=1)
                    total_samples_per_lead += n_samp

                means = lead_sums / total_samples_per_lead
                variances = (lead_sq_sums / total_samples_per_lead) - (means ** 2)
                # Numerical clipping for tiny negative floating residuals
                variances = np.maximum(variances, 0.0)
                stds = np.sqrt(variances)

                # Floor zero-variance or constant/flatline leads
                stds_floored = np.where(stds < self.epsilon, 1.0, stds)

                self.mean_ = means.astype(np.float32)
                self.scale_ = stds_floored.astype(np.float32)
            else:
                # Global across all leads and time
                total_sum = 0.0
                total_sq_sum = 0.0
                total_sample_count = 0

                for sig in signal_list:
                    sig64 = sig.astype(np.float64)
                    total_sum += sig64.sum()
                    total_sq_sum += (sig64 ** 2).sum()
                    total_sample_count += sig64.size

                g_mean = total_sum / total_sample_count
                g_var = max(0.0, (total_sq_sum / total_sample_count) - (g_mean ** 2))
                g_std = np.sqrt(g_var)
                g_std_floored = 1.0 if g_std < self.epsilon else g_std

                self.mean_ = np.full(self.n_leads, g_mean, dtype=np.float32)
                self.scale_ = np.full(self.n_leads, g_std_floored, dtype=np.float32)

        elif self.mode == "robust":
            # Robust median / IQR
            if self.per_lead:
                lead_medians = np.zeros(self.n_leads, dtype=np.float32)
                lead_iqrs = np.zeros(self.n_leads, dtype=np.float32)
                for l in range(self.n_leads):
                    concatenated_lead = np.concatenate([sig[l] for sig in signal_list])
                    q75, q50, q25 = np.percentile(concatenated_lead, [75, 50, 25])
                    iqr = q75 - q25
                    lead_medians[l] = float(q50)
                    lead_iqrs[l] = float(iqr if iqr >= self.epsilon else 1.0)
                self.mean_ = lead_medians
                self.scale_ = lead_iqrs
            else:
                concatenated_all = np.concatenate([sig.ravel() for sig in signal_list])
                q75, q50, q25 = np.percentile(concatenated_all, [75, 50, 25])
                iqr = q75 - q25
                g_scale = float(iqr if iqr >= self.epsilon else 1.0)
                self.mean_ = np.full(self.n_leads, float(q50), dtype=np.float32)
                self.scale_ = np.full(self.n_leads, g_scale, dtype=np.float32)

        self.n_signals_seen_ = len(signal_list)
        self.is_fitted = True
        return self

    def transform(self, signal: np.ndarray) -> np.ndarray:
        """
        Transforms a single 2D signal (n_leads, n_samples) using frozen fitted statistics.
        NEVER modifies fitted parameters.
        """
        if not self.is_fitted or self.mean_ is None or self.scale_ is None:
            raise NotFittedError("This EcgWaveformNormalizer instance is not fitted yet. Call 'fit' before 'transform'.")

        self._validate_single_signal(signal, identifier="Input signal")

        # Reshape mean and scale for broadcasting: (n_leads, 1)
        mean_col = self.mean_[:, np.newaxis]
        scale_col = self.scale_[:, np.newaxis]

        # Standardize without modifying input array
        normalized = (signal.astype(np.float32) - mean_col) / scale_col
        return normalized

    def fit_transform(self, X: list[np.ndarray] | np.ndarray) -> list[np.ndarray] | np.ndarray:
        """Fits on X and returns transformed X."""
        self.fit(X)
        if isinstance(X, np.ndarray) and X.ndim == 3:
            out = np.zeros_like(X, dtype=np.float32)
            for i in range(X.shape[0]):
                out[i] = self.transform(X[i])
            return out
        elif isinstance(X, np.ndarray) and X.ndim == 2:
            return self.transform(X)
        elif isinstance(X, (list, tuple)):
            return [self.transform(sig) for sig in X]
        raise PreprocessingInputError("Invalid input format for fit_transform")

    def parameter_hash(self) -> str:
        """Computes deterministic SHA-256 hash of fitted normalization parameters."""
        if not self.is_fitted or self.mean_ is None or self.scale_ is None:
            raise NotFittedError("Cannot compute parameter hash for unfitted normalizer")
        data = {
            "schema_version": NORMALIZER_SCHEMA_VERSION,
            "n_leads": self.n_leads,
            "mode": self.mode,
            "per_lead": self.per_lead,
            "mean": self.mean_.tolist(),
            "scale": self.scale_.tolist(),
            "epsilon": self.epsilon,
        }
        encoded = json.dumps(data, sort_keys=True).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()

    def to_dict(self) -> dict[str, Any]:
        """Exports fitted normalizer state to an auditable JSON dictionary."""
        if not self.is_fitted or self.mean_ is None or self.scale_ is None:
            raise NotFittedError("Cannot export unfitted normalizer")
        return {
            "schema_version": NORMALIZER_SCHEMA_VERSION,
            "n_leads": self.n_leads,
            "lead_names": list(self.lead_names),
            "mode": self.mode,
            "per_lead": self.per_lead,
            "epsilon": self.epsilon,
            "n_signals_seen": self.n_signals_seen_,
            "mean": self.mean_.tolist(),
            "scale": self.scale_.tolist(),
            "parameter_sha256": self.parameter_hash(),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> EcgWaveformNormalizer:
        """Reconstructs normalizer from an auditable JSON dictionary."""
        if data.get("schema_version") != NORMALIZER_SCHEMA_VERSION:
            raise PreprocessingInputError(
                f"Unsupported normalizer schema version: {data.get('schema_version')!r}, expected {NORMALIZER_SCHEMA_VERSION}"
            )
        norm = cls(
            n_leads=int(data["n_leads"]),
            lead_names=data.get("lead_names"),
            mode=str(data["mode"]),
            per_lead=bool(data["per_lead"]),
            epsilon=float(data["epsilon"]),
        )
        norm.mean_ = np.array(data["mean"], dtype=np.float32)
        norm.scale_ = np.array(data["scale"], dtype=np.float32)
        norm.n_signals_seen_ = int(data.get("n_signals_seen", 0))
        norm.is_fitted = True

        # Integrity verification
        expected_hash = data.get("parameter_sha256")
        if expected_hash and norm.parameter_hash() != expected_hash:
            raise PreprocessingInputError(
                f"Normalizer parameter integrity check failed: expected {expected_hash}, calculated {norm.parameter_hash()}"
            )
        return norm

    def save_json(self, path: Path | str) -> None:
        """Saves normalizer to an auditable JSON file."""
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(self.to_dict(), indent=2), encoding="utf-8")

    @classmethod
    def load_json(cls, path: Path | str) -> EcgWaveformNormalizer:
        """Loads and verifies normalizer from a JSON file."""
        p = Path(path)
        if not p.exists():
            raise FileNotFoundError(f"Normalizer checkpoint file not found: {p}")
        data = json.loads(p.read_text(encoding="utf-8"))
        return cls.from_dict(data)
