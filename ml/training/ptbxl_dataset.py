"""
PyTorch Dataset wrapping the PTB-XL manifest (ml/datasets/download_ptbxl.py).

Reads WFDB signal files (.hea/.dat pairs) via the `wfdb` package and
returns (signal_tensor, multi_hot_label_tensor) pairs. Label order is
fixed by ml/datasets/label_taxonomy.py::all_labels() at Dataset
construction time and must be reused unchanged at inference time —
train_ecg_classifier.py persists it into the MLflow run and the exported
ONNX model's metadata for exactly this reason.
"""
from __future__ import annotations

import ast
from pathlib import Path

import numpy as np
import pandas as pd
import torch
from torch.utils.data import Dataset


class PtbxlDataset(Dataset):
    def __init__(
        self,
        manifest_path: Path,
        raw_data_dir: Path,
        label_list: list[str],
        split: str,
        fixed_length_samples: int | None = None,
    ) -> None:
        """
        `fixed_length_samples`: if given, signals are center-cropped or
        zero-padded to exactly this length so a DataLoader can batch them
        (variable-length batching would otherwise require a custom
        collate_fn). The model architecture itself is length-agnostic
        (validated separately — see ecg_model.py's AdaptiveAvgPool1d head)
        but fixed-length batches are simpler and faster to train with.
        """
        df = pd.read_csv(manifest_path)
        self.df = df[df["split"] == split].reset_index(drop=True)
        if len(self.df) == 0:
            raise ValueError(f"No rows with split='{split}' in {manifest_path}")

        # internal_labels is stored as a stringified Python list in the CSV.
        self.df["internal_labels"] = self.df["internal_labels"].apply(ast.literal_eval)

        self.raw_data_dir = raw_data_dir
        self.label_list = label_list
        self.label_to_idx = {label: i for i, label in enumerate(label_list)}
        self.fixed_length_samples = fixed_length_samples

    def __len__(self) -> int:
        return len(self.df)

    def _load_signal(self, relative_path: str) -> np.ndarray:
        import wfdb  # imported lazily so this module is importable without wfdb installed, for unit tests

        record_path = str(self.raw_data_dir / relative_path)
        record = wfdb.rdrecord(record_path)
        signal = record.p_signal.astype(np.float32)  # shape (n_samples, n_leads)
        return signal.T  # -> (n_leads, n_samples), matching EcgMultiLabelClassifier's expected input

    def _fit_length(self, signal: np.ndarray) -> np.ndarray:
        if self.fixed_length_samples is None:
            return signal
        _n_leads, n_samples = signal.shape
        target = self.fixed_length_samples
        if n_samples == target:
            return signal
        if n_samples > target:
            start = (n_samples - target) // 2
            return signal[:, start : start + target]
        pad_total = target - n_samples
        pad_left = pad_total // 2
        pad_right = pad_total - pad_left
        return np.pad(signal, ((0, 0), (pad_left, pad_right)), mode="constant")

    def __getitem__(self, idx: int) -> tuple[torch.Tensor, torch.Tensor]:
        row = self.df.iloc[idx]
        signal = self._load_signal(row["signal_path"])
        signal = self._fit_length(signal)

        label_vec = np.zeros(len(self.label_list), dtype=np.float32)
        for label in row["internal_labels"]:
            if label in self.label_to_idx:
                label_vec[self.label_to_idx[label]] = 1.0
            # Labels outside label_list (e.g. "unmapped_scp_code" if the
            # caller excluded it) are silently dropped from the target —
            # this is intentional: the model shouldn't be trained against
            # a catch-all class, only the named taxonomy entries.

        return torch.from_numpy(signal), torch.from_numpy(label_vec)
