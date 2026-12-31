"""
Download and prepare PTB-XL — §7.4 primary ECG training dataset.

PTB-XL: ~21,800 12-lead, 10-second ECG recordings from ~18,900 patients,
with cardiologist-validated SCP-ECG diagnostic statement labels.
Open Data Commons Attribution License — freely downloadable, no
credentialing/DUA required (unlike MIMIC-family PhysioNet datasets).

Source: https://physionet.org/content/ptb-xl/1.0.3/
Citation: Wagner, P., et al. (2020). PTB-XL, a large publicly available
electrocardiography dataset. Scientific Data.

Usage:
    python download_ptbxl.py --output-dir ./data/ptbxl

Produces:
    <output-dir>/raw/                       extracted PTB-XL files
    <output-dir>/manifests/ptbxl_manifest.csv   one row per recording, with
        signal path, sampling rate, and internal finding labels (via
        label_taxonomy.py) already applied — ready for
        ml/training/train_ecg_classifier.py to consume directly.

NETWORK NOTE: this script needs outbound access to physionet.org. It will
not run inside network-restricted sandboxes — see _common.fail_with_network_hint.
"""
from __future__ import annotations

import argparse
import ast
from pathlib import Path

import pandas as pd
from _common import download_file, extract_zip, fail_with_network_hint
from label_taxonomy import load_taxonomy, scp_code_to_label

PTBXL_VERSION = "1.0.3"
PTBXL_ZIP_URL = (
    "https://physionet.org/static/published-projects/ptb-xl/"
    f"ptb-xl-a-large-publicly-available-electrocardiography-dataset-{PTBXL_VERSION}.zip"
)
# The zip extracts to a versioned folder name; kept as a constant so
# downstream path-joining doesn't silently break on a version bump.
PTBXL_INNER_DIR = f"ptb-xl-a-large-publicly-available-electrocardiography-dataset-{PTBXL_VERSION}"

# Recommended PTB-XL split, per the dataset's own documentation: folds
# 1-8 train, fold 9 validation, fold 10 test (stratified by strat_fold).
TRAIN_FOLDS = set(range(1, 9))
VAL_FOLDS = {9}
TEST_FOLDS = {10}


def _split_for_fold(fold: int) -> str:
    if fold in TRAIN_FOLDS:
        return "train"
    if fold in VAL_FOLDS:
        return "val"
    if fold in TEST_FOLDS:
        return "test"
    raise ValueError(f"Unexpected strat_fold value: {fold}")


def build_manifest(raw_dir: Path, sampling_rate_hz: int = 500) -> pd.DataFrame:
    """
    Parse ptbxl_database.csv + scp_statements.csv, map each recording's
    SCP codes through label_taxonomy.py, and emit one manifest row per
    recording. `sampling_rate_hz` selects the 100Hz or 500Hz WFDB record
    path PTB-XL ships (both are provided; §7.3 resamples to 500Hz anyway,
    so 500Hz source is preferred when available).
    """
    db_path = raw_dir / "ptbxl_database.csv"
    if not db_path.exists():
        raise FileNotFoundError(
            f"{db_path} not found — did the PTB-XL zip extract correctly? "
            f"Expected it under {raw_dir}."
        )

    df = pd.read_csv(db_path, index_col="ecg_id")
    df["scp_codes"] = df["scp_codes"].apply(ast.literal_eval)  # stored as a string-repr dict in the CSV

    taxonomy = load_taxonomy()
    signal_col = "filename_hr" if sampling_rate_hz == 500 else "filename_lr"

    rows = []
    for ecg_id, row in df.iterrows():
        scp_codes = list(row["scp_codes"].keys())  # keys are SCP codes; values are likelihood %, unused here
        internal_labels = sorted({scp_code_to_label(c, taxonomy) for c in scp_codes})

        rows.append(
            {
                "ecg_id": ecg_id,
                "signal_path": row[signal_col],  # relative WFDB path (.hea/.dat pair), no extension
                "sampling_rate_hz": sampling_rate_hz,
                "age": row.get("age"),
                "sex": row.get("sex"),
                "scp_codes_raw": list(row["scp_codes"].keys()),
                "internal_labels": internal_labels,
                "strat_fold": int(row["strat_fold"]),
                "split": _split_for_fold(int(row["strat_fold"])),
            }
        )

    return pd.DataFrame(rows)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--output-dir", type=Path, default=Path("./data/ptbxl"))
    parser.add_argument("--sampling-rate", type=int, choices=[100, 500], default=500)
    parser.add_argument("--skip-download", action="store_true", help="Reuse an already-downloaded zip/extraction")
    args = parser.parse_args()

    zip_path = args.output_dir / f"ptbxl-{PTBXL_VERSION}.zip"
    raw_dir = args.output_dir / "raw"
    manifest_dir = args.output_dir / "manifests"
    manifest_dir.mkdir(parents=True, exist_ok=True)

    if not args.skip_download:
        try:
            download_file(PTBXL_ZIP_URL, zip_path)
        except Exception:
            fail_with_network_hint("PTB-XL", PTBXL_ZIP_URL)
            raise
        extract_zip(zip_path, raw_dir)

    # The zip extracts into a single versioned subfolder — flatten to raw_dir directly.
    inner = raw_dir / PTBXL_INNER_DIR
    effective_raw_dir = inner if inner.exists() else raw_dir

    manifest = build_manifest(effective_raw_dir, sampling_rate_hz=args.sampling_rate)
    out_path = manifest_dir / "ptbxl_manifest.csv"
    manifest.to_csv(out_path, index=False)

    print(f"\nWrote manifest: {out_path}")
    print(f"Total recordings: {len(manifest)}")
    print(manifest["split"].value_counts().to_string())
    print("\nInternal label distribution (a recording may carry multiple labels):")
    label_counts: dict[str, int] = {}
    for labels in manifest["internal_labels"]:
        for label in labels:
            label_counts[label] = label_counts.get(label, 0) + 1
    for label, count in sorted(label_counts.items(), key=lambda kv: -kv[1]):
        print(f"  {label}: {count}")


if __name__ == "__main__":
    main()
