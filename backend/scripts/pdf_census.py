#!/usr/bin/env python3
"""
PHI-Free Read-Only PDF Census & Technical Extraction Feasibility Tool.

Audits local PDF report collections to quantify document counts, page geometries,
vector/raster contents, effective image DPI, and cautious technical inspectability
classifications.

Strict Privacy Guarantees:
- Never exposes or logs patient names, identifiers, dates of birth, phone numbers,
  addresses, raw extracted text, OCR content, raw PDF metadata strings, or raw
  source filenames/paths that could contain PHI.
- Documents are represented solely by anonymous pseudonyms (e.g. DOC-0001-<hash>).
- /Producer metadata is reduced to an allow-listed software family ("other" otherwise).
- Sanitizes all exceptions into standardized categorical codes or class names only
  (no raw paths or error message strings leaked).
- Zero external transmissions (100% local, no network or cloud calls).
- Strictly read-only: opens source files in 'rb' mode only; refuses to write output
  inside the input directory or over an input file even when --overwrite is supplied.
- Prevents accidental overwriting of existing output reports unless --overwrite is given.

Feasibility Terminology Notice:
- Classifications assess technical format inspectability only.
- They DO NOT establish or guarantee numerical ECG extraction accuracy, CTMT measurement validity,
  or clinical diagnostic reliability.
- When an image-only PDF lacks an embedded text layer, modality is classified conservatively as
  'insufficient_text_requires_ocr' (unless --ocr is enabled to run local, offline Tesseract OCR).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_raw

# Cautious Feasibility Categories
FEASIBILITY_TECHNICALLY_INSPECTABLE = "technically_inspectable"
FEASIBILITY_POTENTIALLY_SUITABLE = "potentially_suitable"
FEASIBILITY_LIMITED_QUALITY = "limited_quality"
FEASIBILITY_UNREADABLE_OR_UNSUPPORTED = "unreadable_or_unsupported"

DISCLAIMER_TEXT = (
    "NOTICE: Feasibility classifications reflect technical document inspectability and structural "
    "properties only. They DO NOT establish or guarantee numerical ECG extraction accuracy, "
    "CTMT measurement validity, or clinical diagnostic reliability."
)

# Standardized Error Categories (PHI-safe)
ERR_EMPTY_FILE = "EMPTY_FILE"
ERR_NON_PDF_HEADER = "NON_PDF_HEADER"
ERR_PASSWORD_ENCRYPTED = "PASSWORD_ENCRYPTED"
ERR_MALFORMED_OR_CORRUPT = "MALFORMED_OR_CORRUPT"
ERR_IO_READ_FAILURE = "IO_READ_FAILURE"
ERR_TOO_LARGE = "TOO_LARGE"

# Pilot limits (matching Claude Stage A defaults)
DEFAULT_MAX_PDFS = 2000
DEFAULT_MAX_PAGES = 200
DEFAULT_MAX_BYTES = 200 * 1024 * 1024
DEFAULT_MAX_OBJECTS_PER_PAGE = 300_000

LONG_PATH_SEGMENTS = 200  # A single path this long is a likely vector waveform, not a grid line

PRODUCER_FAMILIES = (
    ("synthetic-fixture-generator", "synthetic_fixture"),
    ("pdfium", "pdfium_chrome"),
    ("skia", "skia"),
    ("cairo", "cairo"),
    ("itext", "itext"),
    ("reportlab", "reportlab"),
    ("pdflib", "pdflib"),
    ("ghostscript", "ghostscript"),
    ("wkhtml", "wkhtmltopdf"),
    ("libreoffice", "libreoffice"),
    ("microsoft", "microsoft"),
    ("adobe", "adobe"),
    ("qt", "qt"),
    ("fpdf", "fpdf"),
    ("tcpdf", "tcpdf"),
    ("pdf-lib", "pdf_lib"),
    ("pypdf", "pypdf"),
)
KNOWN_FILTERS = (
    "DCTDecode",
    "FlateDecode",
    "JPXDecode",
    "CCITTFaxDecode",
    "JBIG2Decode",
    "LZWDecode",
    "RunLengthDecode",
)


def _dpi_bucket(dpi: float) -> str:
    for lim, lab in ((100, "<100"), (150, "100-149"), (200, "150-199"), (300, "200-299"), (600, "300-599")):
        if dpi < lim:
            return lab
    return ">=600"


def _producer_family(producer: str | None) -> str:
    """Reduces raw /Producer metadata to an allow-listed software family (PHI-safe)."""
    if not producer:
        return "none"
    p = producer.lower()
    for sub, fam in PRODUCER_FAMILIES:
        if sub in p:
            return fam
    return "other"


def _is_inside(child: Path, parent: Path) -> bool:
    """Returns True if child resolves to parent or anywhere inside parent."""
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


@dataclass
class PageCensusSummary:
    pseudonymous_doc_id: str
    page_index: int
    width_pt: float
    height_pt: float
    is_landscape: bool
    has_raster_images: bool
    has_vector_paths: bool
    has_text_layer: bool
    text_source: str             # "embedded", "local_ocr", "none"
    estimated_modality_cue: str  # "ecg_cue", "ctmt_cue", "mixed_or_other_cue", "insufficient_text_requires_ocr", "other_or_unrecognized"
    feasibility_category: str    # technically_inspectable, potentially_suitable, limited_quality, unreadable_or_unsupported
    objects_truncated: bool = False
    has_long_vector_paths: bool = False
    image_dpis: list[str] = field(default_factory=list)
    image_filters: list[str] = field(default_factory=list)
    ocr_error_category: str | None = None


@dataclass
class AggregateCensusReport:
    total_files_scanned: int = 0
    total_valid_pdfs: int = 0
    total_unreadable_files: int = 0
    total_pages_scanned: int = 0

    # Page Structure Tallies
    pages_with_raster_images: int = 0
    pages_with_vector_paths: int = 0
    pages_with_embedded_text: int = 0
    pages_raster_only: int = 0
    pages_vector_only: int = 0
    pages_hybrid: int = 0

    # Text & OCR Inspection Sources
    pages_classified_via_embedded_text: int = 0
    pages_classified_via_local_ocr: int = 0
    pages_insufficient_text_requires_ocr: int = 0

    # Cautious Technical Feasibility Breakdown
    feasibility_breakdown: dict[str, int] = field(default_factory=lambda: {
        FEASIBILITY_POTENTIALLY_SUITABLE: 0,
        FEASIBILITY_TECHNICALLY_INSPECTABLE: 0,
        FEASIBILITY_LIMITED_QUALITY: 0,
        FEASIBILITY_UNREADABLE_OR_UNSUPPORTED: 0,
    })

    # Estimated Modality Cues (Informational Only)
    estimated_modality_tallies: dict[str, int] = field(default_factory=lambda: {
        "likely_ecg_pattern": 0,
        "likely_ctmt_pattern": 0,
        "mixed_or_multi_phase_pattern": 0,
        "insufficient_text_requires_ocr": 0,
        "other_or_unrecognized_pattern": 0,
    })

    # Page Dimensions
    page_geometry_breakdown: dict[str, int] = field(default_factory=lambda: {
        "standard_letter_portrait": 0,
        "standard_letter_landscape": 0,
        "standard_a4_portrait": 0,
        "standard_a4_landscape": 0,
        "wide_aspect_strip": 0,
        "other_custom_dimension": 0,
    })

    # Sanitized Error Counts
    error_counts: dict[str, int] = field(default_factory=lambda: {
        ERR_EMPTY_FILE: 0,
        ERR_NON_PDF_HEADER: 0,
        ERR_PASSWORD_ENCRYPTED: 0,
        ERR_MALFORMED_OR_CORRUPT: 0,
        ERR_IO_READ_FAILURE: 0,
        ERR_TOO_LARGE: 0,
    })

    # Additive Pilot Metrics (effective DPI, vector waveform candidates, producer family, limits, OCR health)
    effective_dpi_breakdown: dict[str, int] = field(default_factory=dict)
    image_filters_breakdown: dict[str, int] = field(default_factory=dict)
    vector_waveform_candidate_pages: int = 0
    producer_family_breakdown: dict[str, int] = field(default_factory=dict)

    limits_applied: dict[str, int] = field(default_factory=lambda: {
        "max_pdfs": DEFAULT_MAX_PDFS,
        "max_pages": DEFAULT_MAX_PAGES,
        "max_bytes": DEFAULT_MAX_BYTES,
        "max_objects_per_page": DEFAULT_MAX_OBJECTS_PER_PAGE,
    })
    files_skipped_max_pdfs: int = 0
    files_skipped_max_bytes: int = 0
    docs_truncated_max_pages: int = 0
    pages_truncated_max_objects: int = 0

    ocr_enabled: bool = False
    ocr_unavailable: bool = False
    ocr_failures: int = 0
    ocr_error_categories: dict[str, int] = field(default_factory=dict)

    disclaimer: str = DISCLAIMER_TEXT
    privacy_notice: str = "STRICTLY PHI-FREE: Zero patient identifiers, file paths, or text contents are stored."


def classify_page_geometry(w: float, h: float) -> str:
    """Classifies page dimensions into common technical formats (in points: 72 pt = 1 in)."""
    tol = 12.0
    if abs(w - 612.0) <= tol and abs(h - 792.0) <= tol:
        return "standard_letter_portrait"
    if abs(w - 792.0) <= tol and abs(h - 612.0) <= tol:
        return "standard_letter_landscape"
    if abs(w - 595.0) <= tol and abs(h - 842.0) <= tol:
        return "standard_a4_portrait"
    if abs(w - 842.0) <= tol and abs(h - 595.0) <= tol:
        return "standard_a4_landscape"
    if (w / max(h, 1.0)) >= 1.5:
        return "wide_aspect_strip"
    return "other_custom_dimension"


def evaluate_modality_cues(text: str) -> tuple[str, bool, bool]:
    """
    Evaluates clinical non-PHI keyword patterns for modality estimation.
    Returns: (cue_type, has_ecg_cues, has_ctmt_cues)
    """
    lower = text.lower()

    # High-confidence ECG cues
    ecg_patterns = [
        r"\b(ecg|ekg|electrocardiogram)\b",
        r"\d+\s*mm\s*/\s*s",
        r"mm\s*/\s*mv",
        r"\b(qrs|qtc?|pr\s*interval)\b",
        r"\b(bpm|heart\s*rate)\b",
        r"\baV[RLF]\b",
        r"\b(rhythm\s*strip)\b",
        r"\b(3x4|6x2|12x1)\b",
    ]
    # High-confidence CTMT cues
    ctmt_patterns = [
        r"\b(treadmill|c?tmt|stress\s*test|exercise\s*(test|tolerance))\b",
        r"\b(bruce(\s+protocol)?)\b",
        r"\b(stage\s*\d|recovery|mets?|rpp)\b",
        r"\b(speed|grade\s*%?)\b",
        r"\b(resting\s*(bp|hr)|peak\s*hr|target\s*hr)\b",
        r"\b(st\s*(level|slope|depression))\b",
    ]

    has_ecg = any(bool(re.search(p, lower)) for p in ecg_patterns)
    has_ctmt = any(bool(re.search(p, lower)) for p in ctmt_patterns)

    if has_ecg and has_ctmt:
        ecg_hits = sum(len(re.findall(p, lower)) for p in ecg_patterns)
        ctmt_hits = sum(len(re.findall(p, lower)) for p in ctmt_patterns)
        if ctmt_hits >= ecg_hits:
            return "ctmt_cue", has_ecg, has_ctmt
        return "ecg_cue", has_ecg, has_ctmt
    elif has_ecg:
        return "ecg_cue", has_ecg, has_ctmt
    elif has_ctmt:
        return "ctmt_cue", has_ecg, has_ctmt
    elif len(text.strip()) > 20:
        return "other_or_unrecognized", False, False
    return "other_or_unrecognized", False, False


def inspect_single_pdf(
    pdf_bytes: bytes,
    pseudo_id: str,
    enable_ocr: bool = False,
    verbose: bool = False,
    *,
    max_pages: int = DEFAULT_MAX_PAGES,
    max_objects_per_page: int = DEFAULT_MAX_OBJECTS_PER_PAGE,
    doc_meta_out: dict[str, Any] | None = None,
) -> tuple[list[PageCensusSummary], str | None]:
    """
    Safely inspects a single PDF file in memory.
    Returns list of page summaries, or an error code string if opening fails.
    Never exposes filenames, patient identifiers, or raw text.
    """
    if len(pdf_bytes) == 0:
        return [], ERR_EMPTY_FILE

    if b"%PDF-" not in pdf_bytes[:1024]:
        return [], ERR_NON_PDF_HEADER

    try:
        doc = pdfium.PdfDocument(pdf_bytes)
    except pdfium.PdfiumError as exc:
        exc_str = str(exc).lower()
        if "password" in exc_str or "encrypt" in exc_str:
            return [], ERR_PASSWORD_ENCRYPTED
        return [], ERR_MALFORMED_OR_CORRUPT
    except Exception:
        return [], ERR_IO_READ_FAILURE

    page_summaries: list[PageCensusSummary] = []

    try:
        n_pages = len(doc)
        if n_pages == 0:
            return [], ERR_MALFORMED_OR_CORRUPT

        try:
            raw_producer = doc.get_metadata_value("Producer")
        except pdfium.PdfiumError:
            raw_producer = None
        producer_fam = _producer_family(raw_producer)
        del raw_producer

        pages_to_scan = min(n_pages, max_pages) if max_pages > 0 else n_pages
        if doc_meta_out is not None:
            doc_meta_out["producer_family"] = producer_fam
            doc_meta_out["total_pages"] = n_pages
            doc_meta_out["pages_truncated"] = n_pages > pages_to_scan

        for p_idx in range(pages_to_scan):
            page = doc[p_idx]
            try:
                w, h = page.get_size()
                is_landscape = w > h

                has_raster = False
                has_vector = False
                has_long_paths = False
                objects_truncated = False
                image_dpis: list[str] = []
                image_filters: list[str] = []

                for obj_idx, obj in enumerate(page.get_objects(max_depth=3)):
                    if max_objects_per_page > 0 and obj_idx >= max_objects_per_page:
                        objects_truncated = True
                        break
                    obj_type = obj.type
                    if obj_type == pdfium_raw.FPDF_PAGEOBJ_IMAGE:
                        has_raster = True
                        try:
                            md = obj.get_metadata()
                            image_dpis.append(_dpi_bucket(float(md.horizontal_dpi)))
                            filters = [f for f in obj.get_filters() if f in KNOWN_FILTERS]
                            image_filters.extend(filters or ["none"])
                        except pdfium.PdfiumError:
                            image_dpis.append("unreadable")
                    elif obj_type == pdfium_raw.FPDF_PAGEOBJ_PATH:
                        has_vector = True
                        try:
                            segs = pdfium_raw.FPDFPath_CountSegments(obj.raw)
                            if segs >= LONG_PATH_SEGMENTS:
                                has_long_paths = True
                        except Exception:
                            pass

                # Step 1: Check embedded vector text layer first
                has_text = False
                text_source = "none"
                extracted_text = ""

                try:
                    textpage = page.get_textpage()
                    raw_text = textpage.get_text_bounded() or ""
                    textpage.close()
                    if len(raw_text.strip()) > 0:
                        has_text = True
                        text_source = "embedded"
                        extracted_text = raw_text
                except Exception:
                    has_text = False

                # Step 2: If image-only page and local OCR is explicitly enabled, run offline OCR
                ocr_error_cat: str | None = None
                if not has_text and has_raster and enable_ocr:
                    try:
                        import pytesseract
                        bitmap = page.render(scale=1.5, grayscale=True)
                        pil_img = bitmap.to_pil()
                        ocr_raw = pytesseract.image_to_string(pil_img, config="--psm 3")
                        if len(ocr_raw.strip()) > 0:
                            extracted_text = ocr_raw
                            text_source = "local_ocr"
                    except ImportError:
                        ocr_error_cat = "pytesseract_missing"
                    except Exception as exc:
                        exc_name = type(exc).__name__
                        if "TesseractNotFound" in exc_name:
                            ocr_error_cat = "tesseract_not_found"
                        else:
                            ocr_error_cat = f"ocr_error_{exc_name}"

                # Step 3: Modality classification rules
                if text_source in ("embedded", "local_ocr"):
                    cue_type, _, _ = evaluate_modality_cues(extracted_text)
                elif has_raster and not has_text:
                    cue_type = "insufficient_text_requires_ocr"
                else:
                    cue_type = "other_or_unrecognized"

                del extracted_text  # Never retain raw text

                # Step 4: Cautious Technical Feasibility Assessment
                if (has_raster or has_vector) and cue_type in ("ecg_cue", "ctmt_cue"):
                    feasibility = FEASIBILITY_POTENTIALLY_SUITABLE
                elif (has_raster or has_vector or has_text) and min(w, h) >= 300:
                    feasibility = FEASIBILITY_TECHNICALLY_INSPECTABLE
                else:
                    feasibility = FEASIBILITY_LIMITED_QUALITY

                summary = PageCensusSummary(
                    pseudonymous_doc_id=pseudo_id,
                    page_index=p_idx + 1,
                    width_pt=round(w, 1),
                    height_pt=round(h, 1),
                    is_landscape=is_landscape,
                    has_raster_images=has_raster,
                    has_vector_paths=has_vector,
                    has_text_layer=has_text,
                    text_source=text_source,
                    estimated_modality_cue=cue_type,
                    feasibility_category=feasibility,
                    objects_truncated=objects_truncated,
                    has_long_vector_paths=has_long_paths,
                    image_dpis=image_dpis,
                    image_filters=image_filters,
                    ocr_error_category=ocr_error_cat,
                )
                page_summaries.append(summary)

            finally:
                page.close()

    finally:
        doc.close()

    if verbose:
        print(f"[{pseudo_id}] Parsed {len(page_summaries)} pages safely.")

    return page_summaries, None


def _collect_pdf_files(in_path: Path) -> list[Path]:
    """Recursively collects PDF files without following directory symlinks."""
    found: list[Path] = []
    for root, dirs, files in os.walk(in_path, followlinks=False):
        dirs.sort()
        for fname in sorted(files):
            if fname.lower().endswith(".pdf"):
                found.append(Path(root) / fname)

    seen_paths: set[str] = set()
    unique_files: list[Path] = []
    for p in found:
        norm = str(p.resolve()).lower()
        if norm not in seen_paths:
            seen_paths.add(norm)
            unique_files.append(p)
    return unique_files


def run_pdf_census(
    input_dir: str | Path,
    enable_ocr: bool = False,
    verbose: bool = False,
    *,
    max_pdfs: int = DEFAULT_MAX_PDFS,
    max_pages: int = DEFAULT_MAX_PAGES,
    max_bytes: int = DEFAULT_MAX_BYTES,
    max_objects_per_page: int = DEFAULT_MAX_OBJECTS_PER_PAGE,
) -> AggregateCensusReport:
    """
    Recursively scans input_dir for PDF files, aggregates PHI-free statistics.
    Source files are accessed strictly in read-only binary mode.
    """
    in_path = Path(input_dir)
    if not in_path.exists():
        raise FileNotFoundError(f"Input directory does not exist: {input_dir}")
    if not in_path.is_dir():
        raise NotADirectoryError(f"Input path is not a directory: {input_dir}")

    report = AggregateCensusReport(
        ocr_enabled=enable_ocr,
        limits_applied={
            "max_pdfs": max_pdfs,
            "max_pages": max_pages,
            "max_bytes": max_bytes,
            "max_objects_per_page": max_objects_per_page,
        },
    )

    unique_files = _collect_pdf_files(in_path)
    if max_pdfs > 0 and len(unique_files) > max_pdfs:
        report.files_skipped_max_pdfs = len(unique_files) - max_pdfs
        unique_files = unique_files[:max_pdfs]

    report.total_files_scanned = len(unique_files)

    for idx, fpath in enumerate(unique_files, start=1):
        try:
            file_size = fpath.stat().st_size
            if max_bytes > 0 and file_size > max_bytes:
                report.files_skipped_max_bytes += 1
                report.total_unreadable_files += 1
                report.error_counts[ERR_TOO_LARGE] = report.error_counts.get(ERR_TOO_LARGE, 0) + 1
                report.feasibility_breakdown[FEASIBILITY_UNREADABLE_OR_UNSUPPORTED] += 1
                continue

            with open(fpath, "rb") as fp:
                data = fp.read()
            doc_hash = hashlib.sha256(data).hexdigest()[:8]
            pseudo_id = f"DOC-{idx:04d}-{doc_hash}"
        except Exception:
            report.total_unreadable_files += 1
            report.error_counts[ERR_IO_READ_FAILURE] += 1
            report.feasibility_breakdown[FEASIBILITY_UNREADABLE_OR_UNSUPPORTED] += 1
            continue

        doc_meta: dict[str, Any] = {}
        page_summaries, err_code = inspect_single_pdf(
            data,
            pseudo_id,
            enable_ocr=enable_ocr,
            verbose=verbose,
            max_pages=max_pages,
            max_objects_per_page=max_objects_per_page,
            doc_meta_out=doc_meta,
        )

        if err_code is not None:
            report.total_unreadable_files += 1
            report.error_counts[err_code] = report.error_counts.get(err_code, 0) + 1
            report.feasibility_breakdown[FEASIBILITY_UNREADABLE_OR_UNSUPPORTED] += 1
            continue

        report.total_valid_pdfs += 1
        report.total_pages_scanned += len(page_summaries)

        if doc_meta.get("pages_truncated"):
            report.docs_truncated_max_pages += 1
        prod_fam = doc_meta.get("producer_family", "none")
        report.producer_family_breakdown[prod_fam] = report.producer_family_breakdown.get(prod_fam, 0) + 1

        for page in page_summaries:
            if page.has_raster_images:
                report.pages_with_raster_images += 1
            if page.has_vector_paths:
                report.pages_with_vector_paths += 1
            if page.has_text_layer:
                report.pages_with_embedded_text += 1
            if page.has_long_vector_paths:
                report.vector_waveform_candidate_pages += 1
            if page.objects_truncated:
                report.pages_truncated_max_objects += 1

            for dpi_b in page.image_dpis:
                report.effective_dpi_breakdown[dpi_b] = report.effective_dpi_breakdown.get(dpi_b, 0) + 1
            for flt in page.image_filters:
                report.image_filters_breakdown[flt] = report.image_filters_breakdown.get(flt, 0) + 1

            if page.ocr_error_category:
                report.ocr_failures += 1
                report.ocr_error_categories[page.ocr_error_category] = (
                    report.ocr_error_categories.get(page.ocr_error_category, 0) + 1
                )
                if page.ocr_error_category in ("pytesseract_missing", "tesseract_not_found"):
                    report.ocr_unavailable = True

            if page.has_raster_images and not page.has_vector_paths:
                report.pages_raster_only += 1
            elif page.has_vector_paths and not page.has_raster_images:
                report.pages_vector_only += 1
            elif page.has_raster_images and page.has_vector_paths:
                report.pages_hybrid += 1

            if page.text_source == "embedded":
                report.pages_classified_via_embedded_text += 1
            elif page.text_source == "local_ocr":
                report.pages_classified_via_local_ocr += 1
            elif page.estimated_modality_cue == "insufficient_text_requires_ocr":
                report.pages_insufficient_text_requires_ocr += 1

            report.feasibility_breakdown[page.feasibility_category] = (
                report.feasibility_breakdown.get(page.feasibility_category, 0) + 1
            )

            if page.estimated_modality_cue == "ecg_cue":
                report.estimated_modality_tallies["likely_ecg_pattern"] += 1
            elif page.estimated_modality_cue == "ctmt_cue":
                report.estimated_modality_tallies["likely_ctmt_pattern"] += 1
            elif page.estimated_modality_cue == "mixed_or_other_cue":
                report.estimated_modality_tallies["mixed_or_multi_phase_pattern"] += 1
            elif page.estimated_modality_cue == "insufficient_text_requires_ocr":
                report.estimated_modality_tallies["insufficient_text_requires_ocr"] += 1
            else:
                report.estimated_modality_tallies["other_or_unrecognized_pattern"] += 1

            geom = classify_page_geometry(page.width_pt, page.height_pt)
            report.page_geometry_breakdown[geom] = (
                report.page_geometry_breakdown.get(geom, 0) + 1
            )

    return report


def print_formatted_summary(report: AggregateCensusReport) -> None:
    """Prints a structured, PHI-free summary table to standard output."""
    print("=" * 78)
    print("      PHI-FREE LOCAL PDF CENSUS & EXTRACTION FEASIBILITY REPORT      ")
    print("=" * 78)
    print(f"Total PDF Files Scanned:       {report.total_files_scanned}")
    print(f"Total Valid Inspectable PDFs:  {report.total_valid_pdfs}")
    print(f"Total Unreadable / Errored:    {report.total_unreadable_files}")
    print(f"Total Document Pages Scanned:  {report.total_pages_scanned}")
    if (
        report.files_skipped_max_pdfs > 0
        or report.files_skipped_max_bytes > 0
        or report.docs_truncated_max_pages > 0
        or report.pages_truncated_max_objects > 0
    ):
        print("-" * 78)
        print("LIMITS & TRUNCATION VISIBILITY:")
        print(f"  - Files Skipped (max-pdfs):    {report.files_skipped_max_pdfs}")
        print(f"  - Files Skipped (max-bytes):   {report.files_skipped_max_bytes}")
        print(f"  - Docs Truncated (max-pages):  {report.docs_truncated_max_pages}")
        print(f"  - Pages Truncated (max-objs):  {report.pages_truncated_max_objects}")
    print("-" * 78)
    print("PAGE OBJECT & STRUCTURAL ANALYSIS:")
    print(f"  - Pages with Raster Images:      {report.pages_with_raster_images}")
    print(f"  - Pages with Vector Paths:       {report.pages_with_vector_paths}")
    print(f"  - Pages with Embedded Text:      {report.pages_with_embedded_text}")
    print(f"  - Pure Raster Pages:             {report.pages_raster_only}")
    print(f"  - Pure Vector Pages:             {report.pages_vector_only}")
    print(f"  - Hybrid (Vector + Raster):      {report.pages_hybrid}")
    print(f"  - Vector Waveform Candidates:    {report.vector_waveform_candidate_pages}")
    if report.effective_dpi_breakdown:
        print("  - Effective Image DPI Buckets:")
        for bucket, count in sorted(report.effective_dpi_breakdown.items()):
            print(f"      * {bucket:28s}: {count}")
    if report.producer_family_breakdown:
        print("  - Producer Software Families:")
        for fam, count in sorted(report.producer_family_breakdown.items()):
            print(f"      * {fam:28s}: {count}")
    print("-" * 78)
    print("TEXT EXTRACTION & OCR SOURCE BREAKDOWN:")
    print(f"  - Pages with Embedded Text:      {report.pages_classified_via_embedded_text}")
    print(f"  - Pages via Local Offline OCR:   {report.pages_classified_via_local_ocr}")
    print(f"  - Insufficient Text (Needs OCR): {report.pages_insufficient_text_requires_ocr}")
    if report.ocr_unavailable:
        print("    [WARNING] Local Tesseract OCR was requested but is unavailable or not installed.")
    if report.ocr_failures > 0:
        print(f"    [WARNING] Local OCR failed on {report.ocr_failures} page(s): {report.ocr_error_categories}")
    if report.pages_insufficient_text_requires_ocr > 0 and not report.ocr_enabled:
        print("    [TIP] Run with --ocr to evaluate raster image pages using local Tesseract OCR.")
    print("-" * 78)
    print("CONSERVATIVE TECHNICAL FEASIBILITY CLASSIFICATIONS:")
    print(f"  - Potentially Suitable:          {report.feasibility_breakdown[FEASIBILITY_POTENTIALLY_SUITABLE]}")
    print(f"  - Technically Inspectable:       {report.feasibility_breakdown[FEASIBILITY_TECHNICALLY_INSPECTABLE]}")
    print(f"  - Limited Quality / Unknown:     {report.feasibility_breakdown[FEASIBILITY_LIMITED_QUALITY]}")
    print(f"  - Unreadable or Unsupported:     {report.feasibility_breakdown[FEASIBILITY_UNREADABLE_OR_UNSUPPORTED]}")
    print("-" * 78)
    print("ESTIMATED MODALITY PATTERNS (NON-CLINICAL CUES):")
    for pattern, count in report.estimated_modality_tallies.items():
        print(f"  - {pattern.replace('_', ' ').title():32s}: {count}")
    print("-" * 78)
    print("PAGE GEOMETRY DISTRIBUTION:")
    for geom, count in report.page_geometry_breakdown.items():
        print(f"  - {geom.replace('_', ' ').title():32s}: {count}")
    if report.total_unreadable_files > 0:
        print("-" * 78)
        print("SANITIZED ERROR CATEGORIES:")
        for err_cat, count in report.error_counts.items():
            if count > 0:
                print(f"  - {err_cat:32s}: {count}")
    print("=" * 78)
    print(f"NOTE: {report.disclaimer}")
    print("=" * 78)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Local, read-only, PHI-free PDF collection census and feasibility tool."
    )
    parser.add_argument("input_dir", help="Local directory containing PDF reports to inspect.")
    parser.add_argument("--ocr", action="store_true", help="Enable local offline OCR (via local Tesseract) for image-only pages.")
    parser.add_argument("--json", dest="json_out", default=None, help="Optional path to write aggregate JSON report.")
    parser.add_argument("--overwrite", action="store_true", help="Allow overwriting an existing JSON report file.")
    parser.add_argument("--verbose", action="store_true", help="Print anonymous progress tokens (strictly PHI-free).")
    parser.add_argument("--max-pdfs", type=int, default=DEFAULT_MAX_PDFS, help="Maximum number of PDFs to scan.")
    parser.add_argument("--max-pages", type=int, default=DEFAULT_MAX_PAGES, help="Maximum pages analysed per PDF.")
    parser.add_argument("--max-bytes", type=int, default=DEFAULT_MAX_BYTES, help="Skip PDFs larger than this byte size.")
    parser.add_argument("--max-objects-per-page", type=int, default=DEFAULT_MAX_OBJECTS_PER_PAGE, help="Maximum PDF objects inspected per page.")

    args = parser.parse_args(argv)
    in_path = Path(args.input_dir)

    if args.json_out:
        target_json = Path(args.json_out)
        if _is_inside(target_json, in_path):
            print(
                "ERROR: Output path must not be inside the input PDF directory "
                "(read-only protection applies even with --overwrite).",
                file=sys.stderr,
            )
            return 1
        if target_json.exists() and not args.overwrite:
            print(
                f"ERROR: Output file '{args.json_out}' already exists. "
                "Specify --overwrite to allow replacing it.",
                file=sys.stderr,
            )
            return 1

    try:
        report = run_pdf_census(
            args.input_dir,
            enable_ocr=args.ocr,
            verbose=args.verbose,
            max_pdfs=args.max_pdfs,
            max_pages=args.max_pages,
            max_bytes=args.max_bytes,
            max_objects_per_page=args.max_objects_per_page,
        )
    except Exception as exc:
        print(f"ERROR: Failed to run census: {type(exc).__name__}", file=sys.stderr)
        return 1

    if args.ocr and (report.ocr_unavailable or report.ocr_failures > 0):
        print(
            f"WARNING: OCR issues encountered (unavailable={report.ocr_unavailable}, "
            f"failures={report.ocr_failures}, categories={report.ocr_error_categories}).",
            file=sys.stderr,
        )

    print_formatted_summary(report)

    if args.json_out:
        target_json = Path(args.json_out)
        target_json.parent.mkdir(parents=True, exist_ok=True)
        with open(target_json, "w", encoding="utf-8") as fp:
            json.dump(asdict(report), fp, indent=2)
        print(f"\nAggregate census report saved to: {args.json_out}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
