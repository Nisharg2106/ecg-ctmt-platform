"""
Multimodal ECG-CTMT Dataset & Patient-Level Split Pipeline.

Ensures:
1. Strict Patient-Level Splitting (zero patient leakage across train, val, and test partitions).
2. ECG-CTMT patient and encounter pairing.
3. Verification of chronological Bruce protocol CTMT stage ordering.
4. Variable-length stage handling via boolean masks.
5. Explicit handling of missing tabular summary features without zero imputation.
6. Mutually exclusive multiclass target assertion.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import random
from typing import Any, Sequence

import numpy as np
import torch
from torch.utils.data import Dataset

import math
import sys
from pathlib import Path

# Ensure ml/datasets and ml/training are discoverable
datasets_dir = str(Path(__file__).resolve().parent.parent / "datasets")
if datasets_dir not in sys.path:
    sys.path.insert(0, datasets_dir)

try:
    from label_taxonomy import DEFAULT_TAXONOMY, load_taxonomy
except ImportError:
    DEFAULT_TAXONOMY = {}
    load_taxonomy = lambda: {}

# Canonical Bruce protocol phases and their monotonic chronological orders
STAGE_ORDER_MAP: dict[str, int] = {
    "supine": 1,
    "standing": 2,
    "hypervent": 3,
    "stage_1": 11,
    "stage_2": 12,
    "stage_3": 13,
    "stage_4": 14,
    "peak_exercise": 30,
    "post_exercise": 31,
    "recovery": 100,
    "recovery_t60": 160,
    "recovery_1": 160,
    "recovery_t120": 220,
    "recovery_2": 220,
    "recovery_t180": 280,
    "recovery_3": 280,
    "recovery_t182": 282,
    "recovery_4": 340,
    "recovery_5": 400,
    "recovery_6": 460,
}

CLASSES = [
    "normal_sinus_negative_stress",
    "provocable_myocardial_ischemia",
    "prior_infarction_fixed_defect",
    "conduction_chronotropic_impairment",
    "hypertensive_hypertrophic_response",
]
N_CLASSES = len(CLASSES)


@dataclass
class MultimodalEncounterRecord:
    patient_id: str
    encounter_id: str
    ecg_image: np.ndarray          # (3, H, W) normalized float32
    ctmt_stages: np.ndarray        # (max_stages, 3, H, W) normalized float32
    ctmt_mask: np.ndarray          # (max_stages,) bool
    stage_names: list[str]         # Chronological phase names
    tabular_values: np.ndarray     # (D,) float32
    tabular_mask: np.ndarray       # (D,) bool
    has_tabular: bool              # True if summary table was detected
    label_idx: int                 # Mutually exclusive class index (0 .. N_CLASSES - 1)


class PairedMultimodalDataset(Dataset):
    """
    PyTorch Dataset yielding paired Resting ECG images, Sequential CTMT stage images,
    optional tabular metrics, and mutually exclusive multiclass targets.
    """

    def __init__(self, records: list[MultimodalEncounterRecord], transform=None) -> None:
        self.records = records
        self.transform = transform
        self._validate_mutually_exclusive_labels()

    def _validate_mutually_exclusive_labels(self) -> None:
        """
        Validates that every sample carries a valid mutually exclusive scalar target.
        """
        for rec in self.records:
            if not isinstance(rec.label_idx, (int, np.integer)):
                raise ValueError(
                    f"Invalid label for patient {rec.patient_id}: label must be integer class index, "
                    f"got {type(rec.label_idx)}"
                )
            if not (0 <= rec.label_idx < N_CLASSES):
                raise ValueError(
                    f"Label index {rec.label_idx} out of range [0, {N_CLASSES - 1}] for patient {rec.patient_id}"
                )

    def __len__(self) -> int:
        return len(self.records)

    def __getitem__(self, idx: int) -> dict[str, torch.Tensor | str]:
        rec = self.records[idx]

        ecg_tensor = torch.from_numpy(rec.ecg_image).float()
        ctmt_stages_tensor = torch.from_numpy(rec.ctmt_stages).float()
        ctmt_mask_tensor = torch.from_numpy(rec.ctmt_mask).bool()

        tab_vals_tensor = torch.from_numpy(rec.tabular_values).float()
        tab_mask_tensor = torch.from_numpy(rec.tabular_mask).bool()
        has_tab_tensor = torch.tensor(rec.has_tabular, dtype=torch.bool)

        label_tensor = torch.tensor(rec.label_idx, dtype=torch.long)

        return {
            "patient_id": rec.patient_id,
            "encounter_id": rec.encounter_id,
            "ecg_image": ecg_tensor,
            "ctmt_stages": ctmt_stages_tensor,
            "ctmt_mask": ctmt_mask_tensor,
            "tabular_values": tab_vals_tensor,
            "tabular_mask": tab_mask_tensor,
            "has_tabular": has_tab_tensor,
            "label": label_tensor,
        }


def validate_ctmt_stage_ordering(stage_names: list[str]) -> tuple[bool, list[str]]:
    """
    Verifies that the stage sequence is strictly chronologically non-decreasing.
    Returns (is_valid, inversions) where inversions lists any pairwise ordering violations.
    """
    orders = [STAGE_ORDER_MAP.get(name, 999) for name in stage_names]
    inversions: list[str] = []
    for i in range(len(orders) - 1):
        if orders[i] > orders[i + 1]:
            inversions.append(
                f"Stage '{stage_names[i]}' (order {orders[i]}) precedes '{stage_names[i + 1]}' (order {orders[i + 1]})"
            )
    return len(inversions) == 0, inversions


def assert_zero_patient_leakage(
    train_encs: list[MultimodalEncounterRecord],
    val_encs: list[MultimodalEncounterRecord],
    test_encs: list[MultimodalEncounterRecord],
) -> None:
    """
    Asserts zero patient leakage across train, val, and test partitions.
    Raises ValueError if any patient is observed in more than one partition.
    """
    train_p = {enc.patient_id for enc in train_encs}
    val_p = {enc.patient_id for enc in val_encs}
    test_p = {enc.patient_id for enc in test_encs}

    tv_leak = train_p & val_p
    tt_leak = train_p & test_p
    vt_leak = val_p & test_p

    if tv_leak or tt_leak or vt_leak:
        raise ValueError(
            f"Patient leakage detected! Train/Val overlap: {tv_leak}, "
            f"Train/Test overlap: {tt_leak}, Val/Test overlap: {vt_leak}"
        )


def split_multimodal_corpus_by_patient(
    encounters: list[MultimodalEncounterRecord],
    train_ratio: float = 0.70,
    val_ratio: float = 0.15,
    test_ratio: float = 0.15,
    seed: int = 42,
) -> tuple[list[MultimodalEncounterRecord], list[MultimodalEncounterRecord], list[MultimodalEncounterRecord]]:
    """
    Splits encounters strictly at the PATIENT level.
    Guarantees that no patient's resting ECG or CTMT stages cross partitions.
    """
    assert math.isclose(train_ratio + val_ratio + test_ratio, 1.0, abs_tol=1e-5)

    # Group encounters by patient
    patient_map: dict[str, list[MultimodalEncounterRecord]] = {}
    for enc in encounters:
        patient_map.setdefault(enc.patient_id, []).append(enc)

    unique_patients = sorted(patient_map.keys())
    rng = random.Random(seed)
    rng.shuffle(unique_patients)

    n_patients = len(unique_patients)
    n_train = int(n_patients * train_ratio)
    n_val = int(n_patients * val_ratio)

    train_p = set(unique_patients[:n_train])
    val_p = set(unique_patients[n_train : n_train + n_val])
    test_p = set(unique_patients[n_train + n_val :])

    train_encs = [enc for p in train_p for enc in patient_map[p]]
    val_encs = [enc for p in val_p for enc in patient_map[p]]
    test_encs = [enc for p in test_p for enc in patient_map[p]]

    assert_zero_patient_leakage(train_encs, val_encs, test_encs)

    return train_encs, val_encs, test_encs


def generate_paired_multimodal_benchmark(
    n_patients: int = 60,
    encounters_per_patient: int = 2,
    max_stages: int = 6,
    img_size: int = 64,  # Compact dimension for fast unit tests, scalable to 224
    seed: int = 42,
) -> list[MultimodalEncounterRecord]:
    """
    Generates a deterministic, de-identified paired research benchmark corpus.
    Combines simulated resting 12-lead ECG pages, sequential Bruce protocol CTMT stress images,
    and optional summary-table parameters.
    """
    rng = np.random.RandomState(seed)
    py_rng = random.Random(seed)
    records: list[MultimodalEncounterRecord] = []

    # Bruce stage pool in strict chronological order
    ordered_phase_pool = [
        "supine",
        "standing",
        "hypervent",
        "stage_1",
        "stage_2",
        "stage_3",
        "peak_exercise",
        "recovery_t60",
        "recovery_t120",
        "recovery_t180",
    ]

    for p_idx in range(n_patients):
        patient_id = f"PAT_CARDIAC_{p_idx + 1:04d}"
        # Patient intrinsic cardiac phenotype
        patient_class = p_idx % N_CLASSES

        for enc_idx in range(encounters_per_patient):
            encounter_id = f"ENC_CARDIAC_{p_idx + 1:04d}_{enc_idx + 1:02d}"

            # 1. Generate Resting 12-lead ECG Document Image (3, H, W)
            # Simulated pink grid background + waveform lines
            ecg_img = np.full((3, img_size, img_size), 0.95, dtype=np.float32)
            ecg_img[0, :, :] = 0.98  # Slight reddish/pink hue
            ecg_img[1:, :, :] = 0.92

            # Add simulated QRS complex traces across grid
            t = np.linspace(0, 10, img_size)
            r_spike = np.exp(-((t - 5.0) ** 2) / 0.1)
            if patient_class == 1:  # Ischemia: ST depression on resting ECG
                r_spike -= 0.3 * np.exp(-((t - 6.2) ** 2) / 0.5)
            elif patient_class == 2:  # Infarction: pathological Q wave
                r_spike -= 0.5 * np.exp(-((t - 4.5) ** 2) / 0.1)

            for c in range(3):
                ecg_img[c, img_size // 2, :] -= r_spike * 0.7
            ecg_img = np.clip(ecg_img + rng.normal(0, 0.02, ecg_img.shape), 0.0, 1.0).astype(np.float32)

            # 2. Select a subset of chronological CTMT stages for this patient (e.g. 4 to 6 stages)
            n_stages = py_rng.randint(3, max_stages)
            # Pick strictly increasing phase indices from the chronological pool
            selected_indices = sorted(py_rng.sample(range(len(ordered_phase_pool)), n_stages))
            stage_names = [ordered_phase_pool[i] for i in selected_indices]
            is_valid, _ = validate_ctmt_stage_ordering(stage_names)
            assert is_valid, "Stage sequence must be chronologically ordered"

            # 3. Generate Sequential CTMT Stage-Capture Images (max_stages, 3, H, W)
            ctmt_stages = np.zeros((max_stages, 3, img_size, img_size), dtype=np.float32)
            ctmt_mask = np.zeros(max_stages, dtype=bool)

            for s_idx, phase in enumerate(stage_names):
                ctmt_mask[s_idx] = True
                phase_order_val = STAGE_ORDER_MAP[phase]
                stage_img = np.full((3, img_size, img_size), 0.92, dtype=np.float32)

                # Simulate exercise-induced progressive ST deviation
                exertion = min(s_idx / max(1, n_stages - 1), 1.0)
                if patient_class == 1 and phase_order_val >= 11:  # Ischemia emerges during Bruce exercise
                    st_depression = 0.4 * exertion
                    stage_img[:, img_size // 2 + 4, :] -= st_depression

                ctmt_stages[s_idx] = np.clip(stage_img + rng.normal(0, 0.03, stage_img.shape), 0.0, 1.0)

            # 4. Generate Optional Summary Table Metrics (D=6) with Realistic Missingness
            # [Peak HR, Max METs, Max SBP, Peak ST-Depression, Duration (s), Resting HR]
            has_tabular = py_rng.random() > 0.15  # 85% of documents have summary table, 15% miss it
            tab_values = np.zeros(6, dtype=np.float32)
            tab_mask = np.zeros(6, dtype=bool)

            if has_tabular:
                # Fill physiologically realistic values
                base_hr = rng.randint(60, 85)
                max_hr = int(base_hr + 60 + patient_class * 5)
                mets = 5.0 + rng.uniform(2.0, 8.0)
                max_sbp = 130 + rng.randint(10, 50)
                st_dep = -1.8 if patient_class == 1 else -0.2
                duration = 360 + rng.randint(60, 400)

                raw_vals = [max_hr, mets, max_sbp, st_dep, duration, base_hr]
                for v_idx, val in enumerate(raw_vals):
                    # 10% chance for an individual field to be unreadable/missing
                    if py_rng.random() > 0.10:
                        tab_values[v_idx] = float(val)
                        tab_mask[v_idx] = True
                    else:
                        tab_values[v_idx] = 0.0  # Paired with tab_mask[v_idx] = False
                        tab_mask[v_idx] = False

            records.append(
                MultimodalEncounterRecord(
                    patient_id=patient_id,
                    encounter_id=encounter_id,
                    ecg_image=ecg_img,
                    ctmt_stages=ctmt_stages,
                    ctmt_mask=ctmt_mask,
                    stage_names=stage_names,
                    tabular_values=tab_values,
                    tabular_mask=tab_mask,
                    has_tabular=has_tabular,
                    label_idx=patient_class,
                )
            )

    return records
