"""
Download and prepare the PhysioNet Challenge 2024 digitization dataset
— supplementary training data for the learned trace-segmentation upgrade
mentioned in §2.2/§7.3.

Challenge 2024 ("Digitization and Classification of ECG Images") pairs
synthetic and real scanned/photographed ECG images with the exact
digitized signal that produced them — ground truth for training the
U-Net segmentation model that isolates trace pixels (our current
digitization module, app/ml/digitization/digitize.py, uses classical
grid-detection + adaptive thresholding, no learned segmentation yet).

Source: https://physionet.org/content/challenge-2024/1.0.0/
Citation: Reyna, M., et al. (2024). PhysioNet/CinC Challenge 2024.

Usage:
    python download_physionet2024_digitization.py --output-dir ./data/challenge2024

NETWORK NOTE: this script needs outbound access to physionet.org. It will
not run inside network-restricted sandboxes — see _common.fail_with_network_hint.
Unlike PTB-XL, some Challenge 2024 source recordings (the real-hospital
subset) may require PhysioNet credentialed access — check the current
data-use terms on the content page above before running this at scale.
"""
from __future__ import annotations

import argparse
from pathlib import Path

from _common import download_file, extract_zip, fail_with_network_hint

CHALLENGE2024_VERSION = "1.0.0"
CHALLENGE2024_ZIP_URL = (
    f"https://physionet.org/static/published-projects/challenge-2024/"
    f"physionet-org-ecg-image-digitization-and-classification-{CHALLENGE2024_VERSION}.zip"
)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--output-dir", type=Path, default=Path("./data/challenge2024"))
    parser.add_argument("--skip-download", action="store_true")
    args = parser.parse_args()

    zip_path = args.output_dir / f"challenge2024-{CHALLENGE2024_VERSION}.zip"
    raw_dir = args.output_dir / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)

    if not args.skip_download:
        try:
            download_file(CHALLENGE2024_ZIP_URL, zip_path)
        except Exception:
            fail_with_network_hint("PhysioNet Challenge 2024", CHALLENGE2024_ZIP_URL)
            raise
        extract_zip(zip_path, raw_dir)

    image_pairs = list(raw_dir.rglob("*.hea"))
    print(f"\nExtracted to: {raw_dir}")
    print(f"Found {len(image_pairs)} WFDB header files (each pairs with a rendered image + ground-truth signal).")
    print(
        "\nNo manifest builder is provided yet for this dataset — the "
        "U-Net segmentation upgrade in §7.3 is not yet started (see "
        "README §'Not yet implemented'). When that work begins, build "
        "build_manifest() here following the same pattern as "
        "download_ptbxl.py's build_manifest()."
    )


if __name__ == "__main__":
    main()
