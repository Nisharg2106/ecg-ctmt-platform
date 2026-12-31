"""Stage A tests: the PHI-free, read-only PDF census CLI (Phase 11).

The census is meant to be run on REAL pilot PDFs by the data owner, so these tests concentrate on what must never happen:
leaking names / paths / text / metadata, modifying inputs, touching the network. Corpora are synthetic and contain
deliberately identifying-looking file names, producer strings and fake PHI lines to prove none of it reaches the output.
"""
from __future__ import annotations

import ast
import hashlib
import json
import os
import shutil
import socket
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "ml" / "datasets"))
sys.path.insert(0, str(ROOT / "backend" / "scripts"))
import pdf_census as census
import synthetic_ctmt_report as c
import synthetic_ecg_report as e
import synthetic_render as sr

FORBIDDEN = ["john", "doe", "12345", "syn-ecg", "syn-ctmt", "test subject", "1900", "0000000", "acme", "hospital",
             "patient_", "scan_a", "scan_b", "broken", "ctmt_vec", "weird", "mrn"]


@pytest.fixture(scope="module")
def corpus(tmp_path_factory) -> Path:
    d = tmp_path_factory.mktemp("pilot_corpus_PATIENT_JOHN_DOE")
    (d / "sub").mkdir()
    (d / "patient_JOHN_DOE_mrn12345.pdf").write_bytes(e.make_report(layout="3x4_rhythm", phi_like_lines=True, dpi=100).pdf_bytes(vector=True))
    (d / "scan_a.pdf").write_bytes(e.make_report(layout="6x2", paper="gray", dpi=150).pdf_bytes())
    (d / "sub" / "scan_b.pdf").write_bytes(e.make_report(layout="12x1", paper="green", dpi=200,
                                                         degradations=(e.Degradation("jpeg", 60),)).pdf_bytes(jpeg=True))
    (d / "ctmt_vec.pdf").write_bytes(c.make_report(style="alpha").pdf_bytes(vector=True))
    (d / "ctmt_scan.pdf").write_bytes(c.make_report(style="gamma").pdf_bytes(vector=False, dpi=200))
    scenes = c.make_report(style="beta").scenes
    (d / "weird_producer.pdf").write_bytes(sr.build_pdf([sr.scene_to_pdf_page(s) for s in scenes],
                                                        producer="Acme Hospital John Doe Export v2 MRN 12345"))
    (d / "broken.pdf").write_bytes(b"%PDF-1.4 this is not a pdf")
    return d


def run(tmp_path, inputs, *extra, name="census.json"):
    out = tmp_path / name
    code = census.main([*map(str, inputs), "--out", str(out), *extra])
    return code, (json.loads(out.read_text()) if out.exists() else None), out


def snapshot(root: Path) -> dict:
    return {str(p.relative_to(root)): (p.stat().st_size, p.stat().st_mtime_ns, hashlib.sha256(p.read_bytes()).hexdigest())
            for p in sorted(root.rglob("*")) if p.is_file()} | {"__dirs__": sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_dir())}


# ------------------------------------------------------------------------------------------------------- correctness
def test_counts_and_content_modes_for_every_pdf_flavour(corpus, tmp_path):
    code, r, _ = run(tmp_path, [corpus])
    assert code == 0
    assert r["documents"] == {"has_raster_pages": 3, "has_vector_graphics_pages": 1, "readable": 6, "total": 7, "unreadable_or_failed": 1}
    assert r["pages"] == {"total": 7}
    pf = r["page_features"]
    assert pf["content_mode"] == {"raster_only": 4, "text_only": 2, "vector_graphics": 1}
    assert pf["long_paths_waveform_candidates"] == {"0": 6, "10-99": 1}          # 13 waveform paths on the vector ECG page only
    # CTMT pages legitimately mention V1/V5 ("ST V1", "ST V5" columns) -> bucket 1-4; only the real ECG page has all nine labels
    assert pf["unambiguous_lead_labels"] == {"0": 4, "1-4": 2, "9+": 1}
    assert pf["speed_mm_s_printed"] == {"25": 3} and pf["gain_mm_mV_printed"] == {"10": 3}
    assert pf["size_class"]["A4_landscape"] == 3 and pf["size_class"]["A4_portrait"] == 4
    ri = r["raster_images"]
    assert ri["effective_dpi"] == {"150-199": 1, "200-299": 3}
    assert ri["image_filters"] == {"DCTDecode": 1, "FlateDecode": 3}
    assert ri["image_colorspace_id"] == {"1": 2, "2": 2}                           # gray (CTMT scans) / RGB (ECG scans)
    assert ri["image_page_coverage"] == {">=80%": 4}
    assert r["document_features"]["errors"] == {"unreadable_or_encrypted": 1}
    assert r["document_features"]["producer_family"] == {"other": 1, "synthetic_fixture": 5}
    assert r["classification"] is None and "per_document" not in r


def test_classify_mode_uses_the_existing_page_classifier(corpus, tmp_path):
    only = tmp_path / "vec"
    only.mkdir()
    shutil.copy(corpus / "patient_JOHN_DOE_mrn12345.pdf", only / "a.pdf")
    shutil.copy(corpus / "ctmt_vec.pdf", only / "b.pdf")
    code, r, _ = run(tmp_path, [only], "--classify")
    assert code == 0
    assert r["classification"]["page_type"].get("ecg") == 1 and r["classification"]["page_type"].get("ctmt") == 1
    assert set(r["classification"]) == {"page_type", "review", "orientation_reliable", "document_flags", "review_reasons"}


def test_page_limit_and_size_limit_are_reported_not_hidden(corpus, tmp_path):
    only = tmp_path / "two"
    only.mkdir()
    shutil.copy(corpus / "ctmt_scan.pdf", only / "x.pdf")                          # 2 pages
    _, r, _ = run(tmp_path, [only], "--max-pages", "1", name="limited.json")
    assert r["documents"]["page_limit_reached"] == 1 and r["pages"] == {"total": 1}
    code, r2, _ = run(tmp_path, [only], "--max-bytes", "100", name="toolarge.json")
    assert code == 3 and r2["document_features"]["errors"] == {"too_large": 1}


def test_truncated_and_empty_inputs_never_crash_the_census(corpus, tmp_path):
    d = tmp_path / "bad"
    d.mkdir()
    data = (corpus / "ctmt_vec.pdf").read_bytes()
    (d / "cut.pdf").write_bytes(data[: len(data) // 2])
    (d / "empty.pdf").write_bytes(b"")
    (d / "text.pdf").write_bytes(b"just some text, not a pdf")
    code, r, _ = run(tmp_path, [d])
    assert code in (0, 3) and r["documents"]["total"] == 3
    assert sum(r["document_features"]["errors"].values()) >= 2


def test_exit_codes(corpus, tmp_path):
    empty = tmp_path / "nothing"
    empty.mkdir()
    assert census.main([str(empty), "--out", str(tmp_path / "o1.json")]) == 2
    only_bad = tmp_path / "onlybad"
    only_bad.mkdir()
    (only_bad / "b.pdf").write_bytes(b"nope")
    code, r, _ = run(tmp_path, [only_bad], name="o2.json")
    assert code == 3 and r["documents"].get("readable", 0) == 0 and r["documents"]["unreadable_or_failed"] == 1


def test_deterministic_output(corpus, tmp_path):
    _, a, _ = run(tmp_path, [corpus], "--per-document", name="a.json")
    _, b, _ = run(tmp_path, [corpus], "--per-document", name="b.json")
    assert a == b


# ------------------------------------------------------------------------------------------------------------ privacy
def test_output_contains_no_names_paths_text_metadata_or_phi(corpus, tmp_path, capsys):
    code, r, out = run(tmp_path, [corpus], "--classify", "--per-document")
    assert code == 0
    blob = (out.read_text() + capsys.readouterr().out + capsys.readouterr().err).lower()
    for bad in FORBIDDEN + [str(corpus).lower(), str(tmp_path).lower(), corpus.name.lower()]:
        assert bad not in blob, f"leaked {bad!r}"
    assert r["phi_policy"]


def test_output_is_independent_of_file_names_and_folder_layout(corpus, tmp_path):
    flat = tmp_path / "flat"
    flat.mkdir()
    for i, p in enumerate(sorted(corpus.rglob("*.pdf"))):
        shutil.copy(p, flat / f"zz_random_{len(p.name) * 7 + i}.pdf")
    _, a, _ = run(tmp_path, [corpus], name="orig.json")
    _, b, _ = run(tmp_path, [flat], name="renamed.json")
    assert a == b


def test_producer_string_is_reduced_to_an_allow_listed_family():
    assert census._family("Acme Hospital John Doe Export v2") == "other"
    assert census._family(None) == "none" and census._family("") == "none"
    assert census._family("Skia/PDF m120") == "skia" and census._family("iText 5.5") == "itext"


def test_only_allow_listed_calibration_numbers_are_ever_reported():
    assert {census._norm_num(x) for x in ["25", "25.0", "12.50"]} == {"25", "12.5"}
    assert "12345" not in census.SPEED_WHITELIST and "987" not in census.GAIN_WHITELIST


def test_suppress_below_hides_small_counts(corpus, tmp_path):
    _, r, _ = run(tmp_path, [corpus], "--suppress-below", "3")
    assert r["documents"]["total"] == 7 and r["documents"]["has_vector_graphics_pages"] == "<3"
    assert r["page_features"]["content_mode"]["vector_graphics"] == "<3" and r["page_features"]["content_mode"]["raster_only"] == 4


def test_per_document_rows_are_anonymous(corpus, tmp_path):
    _, r, out = run(tmp_path, [corpus], "--per-document")
    rows = r["per_document"]
    assert [x["index"] for x in rows] == list(range(1, 8))
    assert {k for x in rows for k in x} <= {"index", "error", "page_count", "producer_family", "pages", "classification"}
    assert all(k not in out.read_text().lower() for k in ('"path"', '"name"', '"file"', '"filename"'))


# -------------------------------------------------------------------------------------------- read-only / no network
def test_inputs_are_never_modified_and_nothing_is_written_beside_them(corpus, tmp_path):
    before = snapshot(corpus)
    run(tmp_path, [corpus], "--classify", "--per-document")
    assert snapshot(corpus) == before


def test_refuses_output_inside_input_folder_or_over_an_input_file_or_existing_output(corpus, tmp_path, capsys):
    inside = corpus / "report.json"
    assert census.main([str(corpus), "--out", str(inside)]) == 2 and not inside.exists()
    pdf = corpus / "scan_a.pdf"
    h = hashlib.sha256(pdf.read_bytes()).hexdigest()
    assert census.main([str(pdf), "--out", str(pdf), "--overwrite"]) == 2
    assert hashlib.sha256(pdf.read_bytes()).hexdigest() == h
    out = tmp_path / "exists.json"
    out.write_text("old")
    assert census.main([str(corpus), "--out", str(out)]) == 2 and out.read_text() == "old"
    assert census.main([str(corpus), "--out", str(out), "--overwrite"]) == 0 and out.read_text() != "old"


def test_directory_symlinks_are_not_followed(corpus, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "hidden.pdf").write_bytes((corpus / "ctmt_vec.pdf").read_bytes())
    root = tmp_path / "root"
    root.mkdir()
    (root / "own.pdf").write_bytes((corpus / "ctmt_vec.pdf").read_bytes())
    os.symlink(outside, root / "link_to_outside")
    _, r, _ = run(tmp_path, [root])
    assert r["documents"]["total"] == 1


def test_no_network_access_is_attempted(corpus, tmp_path, monkeypatch):
    def blocked(*a, **k):
        raise AssertionError("network access attempted")
    for name in ("connect", "connect_ex", "bind", "sendto"):
        monkeypatch.setattr(socket.socket, name, blocked)
    monkeypatch.setattr(socket, "getaddrinfo", blocked)
    monkeypatch.setattr(socket, "create_connection", blocked)
    code, _, _ = run(tmp_path, [corpus], "--classify")
    assert code == 0


def test_census_module_imports_no_network_libraries():
    tree = ast.parse((ROOT / "backend" / "scripts" / "pdf_census.py").read_text())
    imported = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    imported |= {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
    assert not imported & {"socket", "urllib", "urllib3", "http", "requests", "httpx", "aiohttp", "ftplib", "smtplib", "ssl", "xmlrpc"}
    assert "open(f, \"rb\")" in (ROOT / "backend" / "scripts" / "pdf_census.py").read_text()          # inputs are opened read-only
