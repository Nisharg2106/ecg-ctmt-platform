"""Tests for the merged PHI-free, read-only PDF census tool (Phase 11, Stage A).

Verifies:
- Existing --ocr and --json options and AggregateCensusReport fields are preserved.
- Output path inside input_dir (including pointing at a source PDF) is rejected even with --overwrite,
  and source PDF bytes remain byte-for-byte unchanged.
- Configurable --max-pdfs, --max-pages, --max-bytes, and --max-objects-per-page limits work and
  skipped/truncated counts are visible in JSON and summary output.
- Additive pilot metrics (effective DPI buckets, vector waveform candidates, image filters,
  allow-listed producer families) are populated accurately.
- Unavailable or failed Tesseract OCR runs are reported clearly without leaking paths or raw text.
- Zero source filenames, raw paths, fake PHI, or network calls occur.
"""
from __future__ import annotations

import ast
import hashlib
import json
import os
import socket
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "ml" / "datasets"))
sys.path.insert(0, str(ROOT / "backend"))

import synthetic_ctmt_report as c
import synthetic_ecg_report as e
import synthetic_render as sr
from scripts import pdf_census as census

FORBIDDEN_TOKENS = [
    "john",
    "doe",
    "12345",
    "syn-ecg",
    "syn-ctmt",
    "acme",
    "hospital",
    "patient_",
    "scan_a",
    "scan_b",
    "broken",
    "ctmt_vec",
    "weird",
    "mrn",
]


@pytest.fixture(scope="module")
def synthetic_corpus(tmp_path_factory) -> Path:
    d = tmp_path_factory.mktemp("pilot_corpus_PATIENT_JOHN_DOE")
    (d / "sub").mkdir()
    (d / "patient_JOHN_DOE_mrn12345.pdf").write_bytes(
        e.make_report(layout="3x4_rhythm", phi_like_lines=True, dpi=100).pdf_bytes(vector=True)
    )
    (d / "scan_a.pdf").write_bytes(
        e.make_report(layout="6x2", paper="gray", dpi=150).pdf_bytes()
    )
    (d / "sub" / "scan_b.pdf").write_bytes(
        e.make_report(
            layout="12x1",
            paper="green",
            dpi=200,
            degradations=(e.Degradation("jpeg", 60),),
        ).pdf_bytes(jpeg=True)
    )
    (d / "ctmt_vec.pdf").write_bytes(c.make_report(style="alpha").pdf_bytes(vector=True))
    (d / "ctmt_scan.pdf").write_bytes(c.make_report(style="gamma").pdf_bytes(vector=False, dpi=200))
    scenes = c.make_report(style="beta").scenes
    (d / "weird_producer.pdf").write_bytes(
        sr.build_pdf(
            [sr.scene_to_pdf_page(s) for s in scenes],
            producer="Acme Hospital John Doe Export v2 MRN 12345",
        )
    )
    (d / "broken.pdf").write_bytes(b"%PDF-1.4 this is not a pdf")
    return d


def _run_cli(tmp_path: Path, input_dir: Path, *extra: str, name: str = "census.json"):
    out = tmp_path / name
    code = census.main([str(input_dir), "--json", str(out), *extra])
    payload = json.loads(out.read_text(encoding="utf-8")) if out.exists() else None
    return code, payload, out


def test_preserves_existing_json_fields_and_adds_pilot_metrics(synthetic_corpus, tmp_path):
    code, r, _ = _run_cli(tmp_path, synthetic_corpus)
    assert code == 0
    assert r is not None

    # Existing Antigravity fields
    for key in (
        "total_files_scanned",
        "total_valid_pdfs",
        "total_unreadable_files",
        "total_pages_scanned",
        "pages_with_raster_images",
        "pages_with_vector_paths",
        "pages_with_embedded_text",
        "pages_raster_only",
        "pages_vector_only",
        "pages_hybrid",
        "pages_classified_via_embedded_text",
        "pages_classified_via_local_ocr",
        "pages_insufficient_text_requires_ocr",
        "feasibility_breakdown",
        "estimated_modality_tallies",
        "page_geometry_breakdown",
        "error_counts",
        "ocr_enabled",
        "disclaimer",
        "privacy_notice",
    ):
        assert key in r, f"Missing preserved field: {key}"

    assert r["total_files_scanned"] == 7
    assert r["total_valid_pdfs"] == 6
    assert r["total_unreadable_files"] == 1
    assert r["total_pages_scanned"] == 7
    assert r["pages_raster_only"] == 4
    assert r["pages_vector_only"] == 3
    assert r["vector_waveform_candidate_pages"] == 1
    assert r["effective_dpi_breakdown"] == {"150-199": 1, "200-299": 3}
    assert r["image_filters_breakdown"] == {"DCTDecode": 1, "FlateDecode": 3}
    assert r["producer_family_breakdown"] == {"synthetic_fixture": 5, "other": 1}


def test_rejects_output_inside_input_dir_and_over_source_pdf_even_with_overwrite(synthetic_corpus, tmp_path):
    # 1. Output inside input_dir
    inside_json = synthetic_corpus / "report.json"
    code1 = census.main([str(synthetic_corpus), "--json", str(inside_json), "--overwrite"])
    assert code1 == 1
    assert not inside_json.exists()

    # 2. Output pointing directly at a disposable synthetic source PDF, even with --overwrite
    source_pdf = synthetic_corpus / "scan_a.pdf"
    before_bytes = source_pdf.read_bytes()
    before_sha = hashlib.sha256(before_bytes).hexdigest()

    code2 = census.main([str(synthetic_corpus), "--json", str(source_pdf), "--overwrite"])
    assert code2 == 1
    after_bytes = source_pdf.read_bytes()
    assert after_bytes == before_bytes
    assert hashlib.sha256(after_bytes).hexdigest() == before_sha


def test_limits_and_truncation_are_visible_in_report_and_summary(synthetic_corpus, tmp_path, capsys):
    # max-pdfs
    code1, r1, _ = _run_cli(tmp_path, synthetic_corpus, "--max-pdfs", "3", name="maxpdfs.json")
    assert code1 == 0
    assert r1["total_files_scanned"] == 3
    assert r1["files_skipped_max_pdfs"] == 4
    out1 = capsys.readouterr().out
    assert "Files Skipped (max-pdfs):    4" in out1

    # max-pages (ctmt_scan.pdf has 2 pages)
    code2, r2, _ = _run_cli(tmp_path, synthetic_corpus, "--max-pages", "1", name="maxpages.json")
    assert code2 == 0
    assert r2["docs_truncated_max_pages"] == 1
    assert r2["total_pages_scanned"] == 6

    # max-bytes
    code3, r3, _ = _run_cli(tmp_path, synthetic_corpus, "--max-bytes", "100", name="maxbytes.json")
    assert code3 == 0
    assert r3["files_skipped_max_bytes"] == 6
    assert r3["error_counts"][census.ERR_TOO_LARGE] == 6

    # max-objects-per-page
    code4, r4, _ = _run_cli(tmp_path, synthetic_corpus, "--max-objects-per-page", "5", name="maxobjs.json")
    assert code4 == 0
    assert r4["pages_truncated_max_objects"] >= 1


def test_missing_or_failed_tesseract_ocr_is_reported_clearly(tmp_path, monkeypatch, capsys):
    in_dir = tmp_path / "raster_only"
    in_dir.mkdir()
    (in_dir / "ecg_scan.pdf").write_bytes(e.make_report(layout="6x2", dpi=150).pdf_bytes())

    class FakeTesseractNotFoundError(Exception):
        pass

    class FakePytesseract:
        TesseractNotFoundError = FakeTesseractNotFoundError

        @staticmethod
        def image_to_string(*args, **kwargs):
            raise FakeTesseractNotFoundError("tesseract is not installed or it's not in your PATH")

    monkeypatch.setitem(sys.modules, "pytesseract", FakePytesseract)

    code, r, _ = _run_cli(tmp_path, in_dir, "--ocr", name="ocr_missing.json")
    assert code == 0
    assert r["ocr_enabled"] is True
    assert r["ocr_unavailable"] is True
    assert r["ocr_failures"] == 1
    assert r["ocr_error_categories"] == {"tesseract_not_found": 1}

    captured = capsys.readouterr()
    assert "unavailable" in captured.out.lower() or "unavailable" in captured.err.lower()
    assert "PATH" not in captured.out and "PATH" not in captured.err


def test_no_phi_filenames_or_raw_text_in_output(synthetic_corpus, tmp_path, capsys):
    code, r, out = _run_cli(tmp_path, synthetic_corpus, "--ocr")
    assert code == 0
    captured = capsys.readouterr()
    blob = (out.read_text(encoding="utf-8") + captured.out + captured.err).lower()
    for bad in FORBIDDEN_TOKENS + [str(synthetic_corpus).lower(), synthetic_corpus.name.lower()]:
        assert bad not in blob, f"Leaked forbidden token: {bad!r}"
    assert r["privacy_notice"]


def test_directory_symlinks_are_not_followed(synthetic_corpus, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "hidden.pdf").write_bytes((synthetic_corpus / "ctmt_vec.pdf").read_bytes())

    root = tmp_path / "root"
    root.mkdir()
    (root / "own.pdf").write_bytes((synthetic_corpus / "ctmt_vec.pdf").read_bytes())
    try:
        os.symlink(outside, root / "link_to_outside", target_is_directory=True)
    except OSError:
        pytest.skip("Directory symlinks require elevated privileges on this Windows host")

    report = census.run_pdf_census(root)
    assert report.total_files_scanned == 1


def test_no_network_calls_or_imports(synthetic_corpus, tmp_path, monkeypatch):
    def blocked(*a, **k):
        raise AssertionError("network access attempted")

    for name in ("connect", "connect_ex", "bind", "sendto"):
        monkeypatch.setattr(socket.socket, name, blocked)
    monkeypatch.setattr(socket, "getaddrinfo", blocked)
    monkeypatch.setattr(socket, "create_connection", blocked)

    code, _, _ = _run_cli(tmp_path, synthetic_corpus)
    assert code == 0

    src = (ROOT / "backend" / "scripts" / "pdf_census.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    imported = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    imported |= {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
    assert not (imported & {"socket", "urllib", "urllib3", "http", "requests", "httpx", "aiohttp", "ftplib", "smtplib", "ssl", "xmlrpc"})
