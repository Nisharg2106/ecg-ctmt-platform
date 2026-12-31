"""
Tests for ptbxl_dataset.py — manifest parsing, multi-label vector
construction, and fixed-length crop/pad logic.

Signal loading itself (`_load_signal`, which calls `wfdb.rdrecord`) is
monkeypatched in these tests since it requires real WFDB files — the
logic tested here is everything else the Dataset does with the manifest
and the loaded array.
"""
import sys
import types
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from ptbxl_dataset import PtbxlDataset

LABELS = ["sinus_rhythm_normal", "myocardial_infarction", "st_t_changes", "conduction_disturbance"]


@pytest.fixture()
def manifest_path(tmp_path) -> Path:
    df = pd.DataFrame(
        {
            "ecg_id": [1, 2, 3, 4],
            "signal_path": ["a", "b", "c", "d"],
            "internal_labels": [
                "['sinus_rhythm_normal']",
                "['myocardial_infarction', 'st_t_changes']",
                "['unmapped_scp_code']",
                "['conduction_disturbance']",
            ],
            "split": ["train", "train", "val", "test"],
        }
    )
    path = tmp_path / "manifest.csv"
    df.to_csv(path, index=False)
    return path


def _patch_signal_loader(ds: PtbxlDataset, n_samples: int) -> None:
    def fake_load(self, path):
        return np.random.randn(12, n_samples).astype(np.float32)

    ds._load_signal = types.MethodType(fake_load, ds)


def test_split_filtering(manifest_path, tmp_path):
    train_ds = PtbxlDataset(manifest_path, tmp_path, LABELS, split="train")
    val_ds = PtbxlDataset(manifest_path, tmp_path, LABELS, split="val")
    test_ds = PtbxlDataset(manifest_path, tmp_path, LABELS, split="test")
    assert len(train_ds) == 2
    assert len(val_ds) == 1
    assert len(test_ds) == 1


def test_raises_on_empty_split(manifest_path, tmp_path):
    with pytest.raises(ValueError, match="No rows with split"):
        PtbxlDataset(manifest_path, tmp_path, LABELS, split="nonexistent")


def test_single_label_vector(manifest_path, tmp_path):
    ds = PtbxlDataset(manifest_path, tmp_path, LABELS, split="train", fixed_length_samples=500)
    _patch_signal_loader(ds, n_samples=500)
    _, label_vec = ds[0]
    assert label_vec.numpy().tolist() == [1.0, 0.0, 0.0, 0.0]


def test_multi_label_vector(manifest_path, tmp_path):
    ds = PtbxlDataset(manifest_path, tmp_path, LABELS, split="train", fixed_length_samples=500)
    _patch_signal_loader(ds, n_samples=500)
    _, label_vec = ds[1]
    assert label_vec.numpy().tolist() == [0.0, 1.0, 1.0, 0.0]


def test_unmapped_label_produces_all_zero_vector(manifest_path, tmp_path):
    """A recording whose only label is the taxonomy's catch-all bucket
    should not be silently trained as if it were a named finding."""
    ds = PtbxlDataset(manifest_path, tmp_path, LABELS, split="val", fixed_length_samples=500)
    _patch_signal_loader(ds, n_samples=500)
    _, label_vec = ds[0]
    assert label_vec.numpy().tolist() == [0.0, 0.0, 0.0, 0.0]


def test_signal_cropped_to_fixed_length(manifest_path, tmp_path):
    ds = PtbxlDataset(manifest_path, tmp_path, LABELS, split="train", fixed_length_samples=500)
    _patch_signal_loader(ds, n_samples=1200)  # longer than target
    signal, _ = ds[0]
    assert signal.shape == (12, 500)


def test_signal_padded_to_fixed_length(manifest_path, tmp_path):
    ds = PtbxlDataset(manifest_path, tmp_path, LABELS, split="train", fixed_length_samples=500)
    _patch_signal_loader(ds, n_samples=300)  # shorter than target
    signal, _ = ds[0]
    assert signal.shape == (12, 500)


def test_signal_unchanged_when_no_fixed_length_requested(manifest_path, tmp_path):
    ds = PtbxlDataset(manifest_path, tmp_path, LABELS, split="train", fixed_length_samples=None)
    _patch_signal_loader(ds, n_samples=777)
    signal, _ = ds[0]
    assert signal.shape == (12, 777)
