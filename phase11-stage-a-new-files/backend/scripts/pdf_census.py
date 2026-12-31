#!/usr/bin/env python3
"""PHI-free, READ-ONLY census of a folder of PDF reports (Phase 11, Stage A).

Run it locally on your pilot PDFs; share only the JSON it writes. It answers the questions that decide how extraction is
built: are the ECG traces VECTOR paths (exactly recoverable) or RASTER images (must be traced), at what effective DPI, with
or without a text layer, which paper speed / gain values are printed, how many lead labels are present, which page types the
existing classifier assigns.

Privacy design (verified by tests/test_pdf_census.py):
* Read-only: PDFs are opened ``rb`` only; nothing is written next to them; output refuses to land inside an input folder
  and never overwrites an existing file unless ``--overwrite`` is given.
* NO file names, paths, page text, PDF metadata strings, dates, names or identifiers are emitted. The only metadata read is
  /Producer, reported as a coarse software FAMILY from a fixed allow-list (anything else -> "other").
* Printed text is used in memory to derive hints (counts, allow-listed numeric values) and discarded.
* Optional ``--per-document`` rows carry only an anonymous sequence number (the sorted input order) and the same coarse
  features; nothing that identifies a patient.
* No network access (stdlib + pypdfium2; ``--classify`` additionally uses the local Tesseract through the existing pipeline).
* Errors are reported by class name only (never message text, which could echo a path).

Usage:
    python backend/scripts/pdf_census.py PATH [PATH ...] --out census.json [--classify] [--per-document]
                                         [--suppress-below K] [--max-pdfs N] [--max-pages N] [--overwrite]
Exit codes: 0 ok; 2 usage / input error; 3 no readable PDF.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import Counter
from pathlib import Path

import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_raw

CENSUS_VERSION = "1.0"
PHI_POLICY = ("No filenames, paths, page text, metadata strings or identifiers are recorded. Only coarse counts, allow-listed "
              "numeric calibration values and an allow-listed software family are reported.")

SPEED_WHITELIST = {"5", "10", "12.5", "25", "50"}          # mm/s
GAIN_WHITELIST = {"2.5", "5", "10", "20"}                  # mm/mV
UNAMBIGUOUS_LEADS = {"aVR", "aVL", "aVF", "V1", "V2", "V3", "V4", "V5", "V6"}
_SPEED_RE = re.compile(r"(\d+(?:\.\d+)?)\s*mm\s*/\s*s\b", re.IGNORECASE)
_GAIN_RE = re.compile(r"(\d+(?:\.\d+)?)\s*mm\s*/\s*mV\b", re.IGNORECASE)
_TOKEN_RE = re.compile(r"[A-Za-z0-9]+")
PRODUCER_FAMILIES = (   # (substring lower-case, family)
    ("synthetic-fixture-generator", "synthetic_fixture"), ("pdfium", "pdfium_chrome"), ("skia", "skia"), ("cairo", "cairo"),
    ("itext", "itext"), ("reportlab", "reportlab"), ("pdflib", "pdflib"), ("ghostscript", "ghostscript"),
    ("wkhtml", "wkhtmltopdf"), ("libreoffice", "libreoffice"), ("microsoft", "microsoft"), ("adobe", "adobe"),
    ("qt", "qt"), ("fpdf", "fpdf"), ("tcpdf", "tcpdf"), ("pdf-lib", "pdf_lib"), ("pypdf", "pypdf"),
)
KNOWN_FILTERS = ("DCTDecode", "FlateDecode", "JPXDecode", "CCITTFaxDecode", "JBIG2Decode", "LZWDecode", "RunLengthDecode")
LONG_PATH_SEGMENTS = 200      # a single path this long is almost certainly a waveform, not a grid line


# ------------------------------------------------------------------------------------------------------------- helpers
def _bucket(n: int, edges=(1, 10, 100, 1000)) -> str:
    if n <= 0:
        return "0"
    prev = edges[0]
    for e in edges[1:]:
        if n < e:
            return f"{prev}-{e - 1}"
        prev = e
    return f"{edges[-1]}+"


def _dpi_bucket(dpi: float) -> str:
    for lim, lab in ((100, "<100"), (150, "100-149"), (200, "150-199"), (300, "200-299"), (600, "300-599")):
        if dpi < lim:
            return lab
    return ">=600"


def _size_class(w: float, h: float) -> str:
    a, b = sorted((w, h))
    for name, (sw, sh) in (("A4", (595.3, 841.9)), ("Letter", (612.0, 792.0)), ("A3", (841.9, 1190.6)), ("A5", (419.5, 595.3))):
        if abs(a - sw) <= 8 and abs(b - sh) <= 8:
            return f"{name}_{'landscape' if w > h else 'portrait'}"
    return "other_landscape" if w > h else "other_portrait"


def _family(producer: str | None) -> str:
    if not producer:
        return "none"
    p = producer.lower()
    for sub, fam in PRODUCER_FAMILIES:
        if sub in p:
            return fam
    return "other"


def _norm_num(s: str) -> str:
    f = float(s)
    return str(int(f)) if f == int(f) else str(f)


def _is_inside(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


# ----------------------------------------------------------------------------------------------------- page / doc analysis
def analyze_page(page, *, max_objects: int) -> dict:
    w, h = page.get_width(), page.get_height()
    n_text = n_path = n_img = n_other = 0
    long_paths = line_like = 0
    images: list[dict] = []
    truncated = False
    for i, obj in enumerate(page.get_objects(max_depth=2)):
        if i >= max_objects:
            truncated = True
            break
        t = obj.type
        if t == pdfium_raw.FPDF_PAGEOBJ_TEXT:
            n_text += 1
        elif t == pdfium_raw.FPDF_PAGEOBJ_PATH:
            n_path += 1
            segs = pdfium_raw.FPDFPath_CountSegments(obj.raw)
            if segs >= LONG_PATH_SEGMENTS:
                long_paths += 1
            elif segs <= 2:
                line_like += 1
        elif t == pdfium_raw.FPDF_PAGEOBJ_IMAGE:
            n_img += 1
            info = {"dpi": 0.0, "bpp": 0, "colorspace": -1, "filters": [], "cover": 0.0, "metadata_ok": True}
            try:
                md = obj.get_metadata()
                info.update(dpi=float(md.horizontal_dpi), bpp=int(md.bits_per_pixel), colorspace=int(md.colorspace))
                info["filters"] = list(obj.get_filters())
                l, b, r, tp = obj.get_bounds()
                info["cover"] = max(0.0, (r - l) * (tp - b)) / max(1.0, w * h)
            except pdfium.PdfiumError:     # only pdfium's own failures are tolerated; anything else is a real bug
                info["metadata_ok"] = False
            images.append(info)
        else:
            n_other += 1

    text, chars = "", 0
    try:
        tp_ = page.get_textpage()
        chars = int(tp_.count_chars())
        if chars:
            text = tp_.get_text_range()
    except pdfium.PdfiumError:
        pass
    tokens = set(_TOKEN_RE.findall(text))
    leads = len(tokens & UNAMBIGUOUS_LEADS)
    speeds = {_norm_num(x) if _norm_num(x) in SPEED_WHITELIST else "other" for x in _SPEED_RE.findall(text)}
    gains = {_norm_num(x) if _norm_num(x) in GAIN_WHITELIST else "other" for x in _GAIN_RE.findall(text)}
    del text, tokens  # never retained

    cover = max((i["cover"] for i in images), default=0.0)
    if n_img == 0 and n_path == 0 and chars == 0:
        mode = "blank"
    elif cover >= 0.8 and n_path < 20:
        mode = "raster_only" if chars == 0 else "raster_with_text_layer"
    elif long_paths >= 1 or n_path >= 100:
        mode = "vector_graphics"
    elif chars > 0 and n_path < 100 and n_img == 0:
        mode = "text_only"
    else:
        mode = "mixed"
    return {
        "size_class": _size_class(w, h), "rotation": int(page.get_rotation()), "content_mode": mode,
        "text_chars": _bucket(chars, (1, 40, 400, 4000)), "text_objects": _bucket(n_text), "path_objects": _bucket(n_path),
        "image_objects": _bucket(n_img), "other_objects": _bucket(n_other),
        "long_paths_waveform_candidates": _bucket(long_paths), "line_like_paths_grid_candidates": _bucket(line_like),
        "objects_truncated": truncated, "image_metadata_unreadable": sum(1 for i in images if not i["metadata_ok"]),
        "unambiguous_lead_labels": _bucket(leads, (1, 5, 9)), "speed_mm_s_printed": sorted(speeds), "gain_mm_mV_printed": sorted(gains),
        "images": [{"effective_dpi": _dpi_bucket(i["dpi"]), "bits_per_pixel": i["bpp"], "colorspace_id": i["colorspace"],
                    "filters": [f for f in i["filters"] if f in KNOWN_FILTERS],
                    "page_coverage": ">=80%" if i["cover"] >= 0.8 else ("20-79%" if i["cover"] >= 0.2 else "<20%")}
                   for i in images],
    }


def analyze_document(data: bytes, *, max_pages: int, max_objects: int) -> dict:
    doc = pdfium.PdfDocument(data)
    try:
        n = len(doc)
        try:
            prod = doc.get_metadata_value("Producer")
        except pdfium.PdfiumError:
            prod = None
        pages = [analyze_page(doc[i], max_objects=max_objects) for i in range(min(n, max_pages))]
        return {"page_count": n, "analyzed_pages": len(pages), "producer_family": _family(prod), "pages": pages}
    finally:
        doc.close()


def classify_document(data: bytes) -> dict:
    """Existing page classifier (local Tesseract OCR allowed; no images written, nothing leaves the machine)."""
    from app.pdfpipeline.config import PipelineConfig
    from app.pdfpipeline.pipeline import process_pdf_bytes

    m = process_pdf_bytes(data, PipelineConfig(write_images=False))
    return {
        "pages": [{"page_type": r.page_type.value, "review": r.review_status.value, "orientation_reliable": bool(r.orientation_reliable),
                   "review_reasons": sorted(set(r.review_reasons))} for r in m.pages],
        "document_flags": sorted(set(m.document_flags)),
    }


# --------------------------------------------------------------------------------------------------------- aggregation
_PAGE_KEYS = ("size_class", "rotation", "content_mode", "text_chars", "text_objects", "path_objects", "image_objects",
              "long_paths_waveform_candidates", "line_like_paths_grid_candidates", "unambiguous_lead_labels")
_CLASS_KEYS = ("class_page_type", "class_review", "class_orientation_reliable", "class_document_flags", "class_review_reasons")


class Census:
    def __init__(self) -> None:
        self.docs = Counter()
        self.pages = Counter()
        names = ("page_count", "bytes", "producer_family", "speed_mm_s_printed", "gain_mm_mV_printed", "effective_dpi",
                 "image_filters", "image_colorspace_id", "image_page_coverage", "doc_has_vector_graphics", "doc_has_raster_pages",
                 "errors") + _PAGE_KEYS + _CLASS_KEYS
        self.cnt: dict[str, Counter] = {k: Counter() for k in names}
        self.rows: list[dict] = []

    def add_doc(self, idx: int, size_bytes: int, res: dict | None, err: str | None, cls: dict | None, per_doc: bool) -> None:
        self.docs["total"] += 1
        self.cnt["bytes"][_bucket(size_bytes // 1024, (1, 100, 1000, 10000)) + " KiB"] += 1
        if err or res is None:
            self.docs["unreadable_or_failed"] += 1
            self.cnt["errors"][err or "unknown"] += 1
            if per_doc:
                self.rows.append({"index": idx, "error": err or "unknown"})
            return
        self.docs["readable"] += 1
        self.cnt["page_count"][_bucket(res["page_count"], (1, 2, 4, 11, 51))] += 1
        self.cnt["producer_family"][res["producer_family"]] += 1
        if res["analyzed_pages"] < res["page_count"]:
            self.docs["page_limit_reached"] += 1
        modes = {p["content_mode"] for p in res["pages"]}
        if "vector_graphics" in modes:
            self.docs["has_vector_graphics_pages"] += 1
            self.cnt["doc_has_vector_graphics"]["yes"] += 1
        if modes & {"raster_only", "raster_with_text_layer"}:
            self.docs["has_raster_pages"] += 1
            self.cnt["doc_has_raster_pages"]["yes"] += 1
        for p in res["pages"]:
            self.pages["total"] += 1
            for k in _PAGE_KEYS:
                self.cnt[k][str(p[k])] += 1
            for s in p["speed_mm_s_printed"]:
                self.cnt["speed_mm_s_printed"][s] += 1
            for g in p["gain_mm_mV_printed"]:
                self.cnt["gain_mm_mV_printed"][g] += 1
            if p["objects_truncated"]:
                self.pages["object_limit_reached"] += 1
            if p["image_metadata_unreadable"]:
                self.pages["pages_with_unreadable_image_metadata"] += 1
            for im in p["images"]:
                self.cnt["effective_dpi"][im["effective_dpi"]] += 1
                self.cnt["image_colorspace_id"][str(im["colorspace_id"])] += 1
                self.cnt["image_page_coverage"][im["page_coverage"]] += 1
                for f in im["filters"] or ["none"]:
                    self.cnt["image_filters"][f] += 1
        if cls:
            for p in cls["pages"]:
                self.cnt["class_page_type"][p["page_type"]] += 1
                self.cnt["class_review"][p["review"]] += 1
                self.cnt["class_orientation_reliable"][str(p["orientation_reliable"])] += 1
                for r in p["review_reasons"]:
                    self.cnt["class_review_reasons"][r] += 1
            for f in cls["document_flags"]:
                self.cnt["class_document_flags"][f] += 1
        if per_doc:
            self.rows.append({"index": idx, "page_count": res["page_count"], "producer_family": res["producer_family"],
                              "pages": res["pages"], **({"classification": cls} if cls else {})})

    def to_report(self, *, classify: bool, per_doc: bool, suppress_below: int, limits: dict) -> dict:
        def sup(c) -> dict:
            return {k: (v if (not isinstance(v, int) or v >= suppress_below) else f"<{suppress_below}")
                    for k, v in sorted(c.items(), key=lambda kv: str(kv[0]))}
        rep = {
            "census_schema": ["pdf_census", CENSUS_VERSION], "phi_policy": PHI_POLICY, "limits": limits,
            "documents": sup(self.docs),
            "document_features": {k: sup(self.cnt[k]) for k in ("page_count", "bytes", "producer_family", "errors",
                                                                 "doc_has_vector_graphics", "doc_has_raster_pages")},
            "pages": sup(self.pages),
            "page_features": {k: sup(self.cnt[k]) for k in _PAGE_KEYS + ("speed_mm_s_printed", "gain_mm_mV_printed")},
            "raster_images": {k: sup(self.cnt[k]) for k in ("effective_dpi", "image_filters", "image_colorspace_id",
                                                             "image_page_coverage")},
            "classification": ({k.removeprefix("class_"): sup(self.cnt[k]) for k in _CLASS_KEYS} if classify else None),
            "interpretation_hints": {
                "vector_traces_likely_when": "content_mode=vector_graphics and long_paths_waveform_candidates>=1 (exact waveform recovery possible)",
                "raster_tracing_needed_when": "content_mode in {raster_only, raster_with_text_layer} (waveform must be traced from pixels)",
                "effective_dpi": "below 150 limits trace and calibration precision",
            },
        }
        if per_doc:
            rep["per_document"] = self.rows
        return rep


# ----------------------------------------------------------------------------------------------------------------- CLI
def _collect(inputs: list[str]) -> list[Path]:
    found: list[Path] = []
    for raw in inputs:
        p = Path(raw)
        if p.is_file():
            found.append(p)
        elif p.is_dir():
            for root, dirs, files in os.walk(p, followlinks=False):
                dirs.sort()
                found += [Path(root) / f for f in sorted(files) if f.lower().endswith(".pdf")]
    seen, out = set(), []
    for f in found:
        k = f.resolve()
        if k not in seen:
            seen.add(k)
            out.append(f)
    return sorted(out, key=lambda x: str(x))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("inputs", nargs="+", help="PDF files and/or folders (searched recursively; directory symlinks are not followed)")
    ap.add_argument("--out", required=True, help="JSON report to create (refuses to overwrite without --overwrite)")
    ap.add_argument("--classify", action="store_true", help="also run the existing page classifier (local OCR)")
    ap.add_argument("--per-document", action="store_true", help="add anonymous per-document rows (sequence number only)")
    ap.add_argument("--suppress-below", type=int, default=1, metavar="K", help="show counts < K as '<K' (default 1 = off)")
    ap.add_argument("--max-pdfs", type=int, default=2000)
    ap.add_argument("--max-pages", type=int, default=200, help="pages analysed per document")
    ap.add_argument("--max-bytes", type=int, default=200 * 1024 * 1024, help="skip files larger than this")
    ap.add_argument("--max-objects-per-page", type=int, default=300_000)
    ap.add_argument("--overwrite", action="store_true")
    a = ap.parse_args(argv)

    out = Path(a.out)
    files = _collect(a.inputs)
    if not files:
        print("error: no PDF files found", file=sys.stderr)
        return 2
    for raw in a.inputs:
        pi = Path(raw)
        if (pi.is_dir() and _is_inside(out, pi)) or (pi.is_file() and out.resolve() == pi.resolve()):
            print("error: --out must not be inside an input folder or equal an input file (read-only tool)", file=sys.stderr)
            return 2
    if out.exists() and not a.overwrite:
        print("error: output exists (use --overwrite to replace)", file=sys.stderr)
        return 2
    if len(files) > a.max_pdfs:
        print(f"note: only the first {a.max_pdfs} of {len(files)} PDFs are analysed", file=sys.stderr)
        files = files[: a.max_pdfs]

    census = Census()
    for idx, f in enumerate(files, start=1):
        err = res = cls = None
        size = 0
        try:
            size = f.stat().st_size
            if size > a.max_bytes:
                err = "too_large"
            else:
                with open(f, "rb") as fh:          # read-only
                    data = fh.read()
                try:
                    res = analyze_document(data, max_pages=a.max_pages, max_objects=a.max_objects_per_page)
                except pdfium.PdfiumError:
                    err = "unreadable_or_encrypted"
                except Exception as exc:  # noqa: BLE001 - class name only, never the message
                    err = f"analysis_error_{type(exc).__name__}"
                if res is not None and a.classify:
                    try:
                        cls = classify_document(data)
                    except Exception as exc:  # noqa: BLE001
                        census.cnt["errors"][f"classify_error_{type(exc).__name__}"] += 1
        except OSError as exc:
            err = f"io_error_{type(exc).__name__}"
        census.add_doc(idx, size, res, err, cls, a.per_document)

    limits = {"max_pdfs": a.max_pdfs, "max_pages_per_document": a.max_pages, "max_bytes": a.max_bytes,
              "max_objects_per_page": a.max_objects_per_page, "suppress_below": a.suppress_below}
    report = census.to_report(classify=a.classify, per_doc=a.per_document, suppress_below=a.suppress_below, limits=limits)
    payload = json.dumps(report, indent=2, sort_keys=True)
    with open(out, "w" if a.overwrite else "x", encoding="utf-8") as fh:
        fh.write(payload + "\n")
    d = census.docs
    print(f"census complete: {d['total']} documents ({d['readable']} readable, {d['unreadable_or_failed']} unreadable), "
          f"{census.pages['total']} pages analysed; report written to the --out path")
    return 0 if d["readable"] else 3


if __name__ == "__main__":
    raise SystemExit(main())
