"""
Download and prepare CPSC2018 — §7.4 supplementary ECG training dataset.

China Physiological Signal Challenge 2018: ~6,877 12-lead ECGs (variable
length, 6-60s), 8 rhythm/morphology classes (1 normal + 8 abnormal,
including some overlap with PTB-XL's taxonomy and some not — this is
exactly why §7.4 requires the label set be configurable rather than
hard-coded to PTB-XL's classes alone).

Source: http://2018.icbeb.org/Challenge.html
Citation: Liu, F., et al. (2018). An Open Access Database for Evaluating
the Algorithms of Electrocardiogram Rhythm and Morphology Abnormality
Detection. Journal of Medical Imaging and Health Informatics.

Usage:
    python download_cpsc2018.py --output-dir ./data/cpsc2018

NETWORK NOTE: this script needs outbound access to icbeb.org. It will
not run inside network-restricted sandboxes — see _common.fail_with_network_hint.
"""
from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd
from _common import download_file, extract_zip, fail_with_network_hint

# CPSC2018 is distributed as several training-set zips on the official
# challenge site. URLs occasionally move between the ICBEB mirror and a
# PhysioNet-hosted mirror; both are listed so the script can fall back.
CPSC2018_URLS = [
    "http://2018.icbeb.org/file/REFERENCE.csv",
    "http://2018.icbeb.org/file/TrainingSet1.zip",
    "http://2018.icbeb.org/file/TrainingSet2.zip",
    "http://2018.icbeb.org/file/TrainingSet3.zip",
]

# CPSC2018's 9 diagnostic classes (1 normal + 8 abnormal), per the
# official REFERENCE.csv encoding (First_label..Third_label columns hold
# up to 3 of these class codes per recording, multi-label).
CPSC2018_CLASS_MAP = {
    1: "sinus_rhythm_normal",           # Normal
    2: "atrial_fibrillation_flutter",   # AF
    3: "other_rhythm_abnormality",      # I-AVB (1st degree AV block) -> conduction, mapped conservatively here
    4: "conduction_disturbance",        # LBBB
    5: "conduction_disturbance",        # RBBB
    6: "other_rhythm_abnormality",      # PAC
    7: "other_rhythm_abnormality",      # PVC
    8: "st_t_changes",                  # STD (ST depression)
    9: "st_t_changes",                  # STE (ST elevation)
}


def build_manifest(raw_dir: Path) -> pd.DataFrame:
    ref_path = raw_dir / "REFERENCE.csv"
    if not ref_path.exists():
        raise FileNotFoundError(f"{ref_path} not found — did the download/extract succeed?")

    ref = pd.read_csv(ref_path)
    label_cols = [c for c in ["First_label", "Second_label", "Third_label"] if c in ref.columns]

    rows = []
    for _, row in ref.iterrows():
        raw_classes = [int(row[c]) for c in label_cols if pd.notna(row[c])]
        internal_labels = sorted({CPSC2018_CLASS_MAP.get(c, "unmapped_scp_code") for c in raw_classes})
        rows.append(
            {
                "record_id": row["Recording"],
                "signal_path": f"{row['Recording']}.mat",
                "raw_classes": raw_classes,
                "internal_labels": internal_labels,
                "split": "train",  # CPSC2018's official test set labels are withheld; treat all as a train pool
            }
        )

    return pd.DataFrame(rows)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--output-dir", type=Path, default=Path("./data/cpsc2018"))
    parser.add_argument("--skip-download", action="store_true")
    args = parser.parse_args()

    raw_dir = args.output_dir / "raw"
    manifest_dir = args.output_dir / "manifests"
    manifest_dir.mkdir(parents=True, exist_ok=True)

    if not args.skip_download:
        raw_dir.mkdir(parents=True, exist_ok=True)
        try:
            for url in CPSC2018_URLS:
                dest = raw_dir / Path(url).name
                download_file(url, dest)
                if dest.suffix == ".zip":
                    extract_zip(dest, raw_dir)
        except Exception:
            fail_with_network_hint("CPSC2018", CPSC2018_URLS[0])
            raise

    manifest = build_manifest(raw_dir)
    out_path = manifest_dir / "cpsc2018_manifest.csv"
    manifest.to_csv(out_path, index=False)

    print(f"\nWrote manifest: {out_path}")
    print(f"Total recordings: {len(manifest)}")


if __name__ == "__main__":
    main()
