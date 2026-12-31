"""
Shared helpers for ml/datasets/download_*.py scripts.

All PTB-XL/CPSC2018/PhysioNet-Challenge-2024 data handled by these scripts
is public, de-identified research data (§1.4) — none of it is subject to
the real-patient-data hard constraints in §20; those apply to the
evidence-derived fixtures elsewhere in ml/datasets/, not to this module.
"""
from __future__ import annotations

import hashlib
import sys
import zipfile
from pathlib import Path

import requests
from tqdm import tqdm


def download_file(url: str, dest: Path, *, expected_sha256: str | None = None, chunk_size: int = 1 << 20) -> Path:
    """
    Stream-download `url` to `dest`, skipping if it already exists (and
    matches the checksum, if given) — safe to re-run without re-fetching
    multi-GB archives.
    """
    dest.parent.mkdir(parents=True, exist_ok=True)

    if dest.exists():
        if expected_sha256 is None or _sha256(dest) == expected_sha256:
            print(f"[skip] {dest.name} already present")
            return dest
        print(f"[warn] {dest.name} exists but checksum mismatch — re-downloading")
        dest.unlink()

    print(f"[download] {url} -> {dest}")
    with requests.get(url, stream=True, timeout=60) as resp:
        resp.raise_for_status()
        total = int(resp.headers.get("content-length", 0))
        with open(dest, "wb") as f, tqdm(total=total, unit="B", unit_scale=True, desc=dest.name) as bar:
            for chunk in resp.iter_content(chunk_size=chunk_size):
                f.write(chunk)
                bar.update(len(chunk))

    if expected_sha256 is not None:
        actual = _sha256(dest)
        if actual != expected_sha256:
            dest.unlink()
            raise RuntimeError(f"Checksum mismatch for {dest.name}: expected {expected_sha256}, got {actual}")

    return dest


def _sha256(path: Path, chunk_size: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(chunk_size), b""):
            h.update(chunk)
    return h.hexdigest()


def extract_zip(zip_path: Path, dest_dir: Path, *, skip_if_exists: bool = True) -> Path:
    if skip_if_exists and dest_dir.exists() and any(dest_dir.iterdir()):
        print(f"[skip] {dest_dir} already extracted")
        return dest_dir

    dest_dir.mkdir(parents=True, exist_ok=True)
    print(f"[extract] {zip_path.name} -> {dest_dir}")
    with zipfile.ZipFile(zip_path) as zf:
        members = zf.namelist()
        for member in tqdm(members, desc=f"extracting {zip_path.name}"):
            zf.extract(member, dest_dir)
    return dest_dir


def fail_with_network_hint(dataset_name: str, url: str) -> None:
    print(
        f"\n[error] Could not reach {url} to download {dataset_name}.\n"
        "This script requires outbound network access to physionet.org / "
        "icbeb.org. If you're running inside a sandboxed environment, run "
        "this script on a machine with normal internet access instead — "
        "nothing else in this repo depends on network access at import time.",
        file=sys.stderr,
    )
