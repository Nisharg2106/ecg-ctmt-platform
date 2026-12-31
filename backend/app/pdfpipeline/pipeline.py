"""End-to-end PDF -> page manifest pipeline."""
from __future__ import annotations

import logging
from dataclasses import asdict
from pathlib import Path

import cv2
import numpy as np

from app.pdfpipeline.config import PipelineConfig
from app.pdfpipeline.grouping import build_groups
from app.pdfpipeline.ocr import OcrEngine, make_engine
from app.pdfpipeline.printed_ecg import ECG_INTERVAL_FIELDS, parse_printed_ecg
from app.pdfpipeline.orientation import detect_orientation, rotate_cw
from app.pdfpipeline.pdf_io import PdfDocument, doc_id_from_bytes
from app.pdfpipeline.rules import classify_text, phase_order
from app.pdfpipeline.schema import (
    CtmtSubtype,
    DocumentManifest,
    ExtractionStatus,
    PageRecord,
    PageType,
    ReviewStatus,
    TextSource,
)
from app.pdfpipeline.visual import compute_visual_features, is_blank

PIPELINE_VERSION = "0.1.0"
logger = logging.getLogger(__name__)  # never log text, filenames or identifiers


def _finalise_status(rec: PageRecord) -> None:
    """Decide routing from classification + review reasons (single place, easy to audit)."""
    if rec.extraction_status == ExtractionStatus.failed:
        return
    if rec.page_type == PageType.other:
        rec.extraction_status = ExtractionStatus.skipped
        rec.review_status = ReviewStatus.not_required if not rec.review_reasons else ReviewStatus.required
        return
    blocking = {"insufficient_text_evidence", "orientation_unreliable", "low_rule_score",
                "conflicting_non_cardiac_signals", "multiple_phase_labels",
                "ecg_between_stage_captures"}
    if rec.page_type == PageType.uncertain or blocking & set(rec.review_reasons):
        rec.extraction_status = ExtractionStatus.held_for_review
        rec.review_status = ReviewStatus.required
    else:
        rec.extraction_status = ExtractionStatus.extracted
        rec.review_status = ReviewStatus.required if rec.review_reasons else ReviewStatus.not_required


def _write_preview(out: Path, page_number: int, upright: np.ndarray, max_side: int) -> str | None:
    img = upright
    if max(img.shape[:2]) > max_side:
        f = max_side / max(img.shape[:2])
        img = cv2.resize(img, None, fx=f, fy=f, interpolation=cv2.INTER_AREA)
    name = f"preview_p{page_number:03d}.jpg"
    ok = cv2.imwrite(str(out / name), img, [int(cv2.IMWRITE_JPEG_QUALITY), 70])
    return name if ok else None


def _process_page(doc: PdfDocument, idx: int, doc_id: str, cfg: PipelineConfig,
                  engine: OcrEngine, *,
                  printed_ecg: dict[int, dict[str, float]] | None = None,
                  ) -> tuple[PageRecord, np.ndarray | None]:
    rec = PageRecord(source_doc_id=doc_id, page_number=idx + 1)
    gray = doc.render_gray(idx, cfg.render_dpi)
    feats = compute_visual_features(gray, cfg)
    rec.quality.update(feats)

    embedded = doc.embedded_text(idx)
    scanned = doc.is_scanned(idx)
    rec.quality["scanned_page"] = float(scanned)
    if not scanned and embedded.n_chars >= cfg.min_embedded_chars:
        # Born-digital page: trust the text layer; PDFium already applied /Rotate.
        text, rec.text_source = embedded.text, TextSource.embedded
        rec.orientation_reliable = True
        upright = gray
    elif is_blank(feats, cfg):
        text, rec.text_source = "", TextSource.none
        rec.orientation_reliable = True
        upright = gray
        cls = classify_text("", cfg, is_blank=True)
        rec.page_type, rec.score, rec.signals = cls.page_type, cls.score, cls.signals
        _finalise_status(rec)
        return rec, upright
    else:
        ori = detect_orientation(gray, engine, cfg)
        rec.rotation_cw_deg, rec.orientation_reliable = ori.rotation_cw_deg, ori.reliable
        rec.quality["orientation_best_words"] = float(max(ori.scores.values()))
        upright = rotate_cw(gray, ori.rotation_cw_deg)
        text = engine.read(upright, psm=cfg.text_psm).text
        rec.text_source = TextSource.ocr
        if not ori.reliable:
            rec.review_reasons.append("orientation_unreliable")

    rec.quality["text_chars"] = float(len(text.strip()))
    cls = classify_text(text, cfg)
    if cls.page_type == PageType.uncertain and rec.text_source == TextSource.ocr:
        # Second, sparse-text OCR pass only for pages the first pass could not place.
        # Measured on the sample set it recovered scattered header text on some ECG pages.
        text = text + " " + engine.read(upright, psm=cfg.fallback_psm).text
        cls = classify_text(text, cfg)
        rec.quality["fallback_ocr_used"] = 1.0
    rec.page_type, rec.ctmt_subtype, rec.phase_name = cls.page_type, cls.ctmt_subtype, cls.phase_name
    rec.phase_order = phase_order(cls.phase_name) if cls.phase_name else None
    rec.score, rec.signals = cls.score, cls.signals
    for r in cls.review_reasons:
        if r not in rec.review_reasons:
            rec.review_reasons.append(r)
    if rec.page_type in (PageType.ecg, PageType.ctmt) and rec.score < cfg.min_rule_score:
        rec.review_reasons.append("low_rule_score")
    _finalise_status(rec)
    if printed_ecg is not None and rec.page_type != PageType.other:
        fields = parse_printed_ecg(text)
        is_capture = rec.page_type == PageType.ecg or rec.ctmt_subtype == CtmtSubtype.stage_capture
        # A held page may expose printed values for source verification without
        # being admitted to either the waveform or CTMT extraction pipeline.
        has_ecg_intervals = len(ECG_INTERVAL_FIELDS.intersection(fields)) >= 2
        if fields and (is_capture or (rec.page_type == PageType.uncertain and has_ecg_intervals)):
            printed_ecg[rec.page_number] = fields
    return rec, upright


def process_pdf_bytes(data: bytes, cfg: PipelineConfig | None = None, out_dir: str | Path | None = None,
                      engine: OcrEngine | None = None, *,
                      printed_ecg: dict[int, dict[str, float]] | None = None,
                      ) -> DocumentManifest:
    """Classify every page of a PDF. Raises PdfValidationError for rejected uploads.

    If ``out_dir`` is given, upright images of pages routed to a medical branch
    (status ``extracted``) are written there as ``p###_<type>.png``. Those images
    and optional printed measurements are PHI. The caller owns their storage,
    retention and deletion. Measurements are kept out of the returned manifest.
    """
    cfg = cfg or PipelineConfig()
    engine = engine or make_engine(cfg.ocr_engine, cfg.ocr_lang, cfg.ocr_timeout_s)
    doc_id = doc_id_from_bytes(data)
    manifest = DocumentManifest(
        source_doc_id=doc_id, page_count=0, pipeline_version=PIPELINE_VERSION,
        config={k: v for k, v in asdict(cfg).items()},
    )
    out = Path(out_dir) if out_dir else None
    if out:
        out.mkdir(parents=True, exist_ok=True)

    with PdfDocument(data, cfg) as doc:
        manifest.page_count = doc.page_count
        for idx in range(doc.page_count):
            try:
                rec, upright = _process_page(doc, idx, doc_id, cfg, engine, printed_ecg=printed_ecg)
            except Exception as exc:  # isolate per-page failures; never lose the rest of the file
                logger.error("pdfpipeline.page_failed page=%d error_type=%s", idx + 1, type(exc).__name__)
                rec = PageRecord(source_doc_id=doc_id, page_number=idx + 1,
                                 extraction_status=ExtractionStatus.failed,
                                 review_status=ReviewStatus.required, review_reasons=["processing_error"])
                upright = None
            manifest.pages.append(rec)
            if out and cfg.write_previews and upright is not None:
                rec.preview_file = _write_preview(out, rec.page_number, upright, cfg.preview_max_side)

        groups, flags = build_groups(manifest.pages)
        # Context checks may add review reasons after the fact; re-finalise routing.
        for rec in manifest.pages:
            _finalise_status(rec)
        manifest.groups, manifest.document_flags = groups, flags

        if out and cfg.write_images:
            for rec in manifest.pages:
                if rec.extraction_status != ExtractionStatus.extracted:
                    continue
                img = doc.render_gray(rec.page_number - 1, cfg.extract_dpi)
                img = rotate_cw(img, rec.rotation_cw_deg)
                name = f"p{rec.page_number:03d}_{rec.page_type.value}.png"
                cv2.imwrite(str(out / name), img)
                rec.image_file = name
    return manifest


def process_pdf(path: str | Path, cfg: PipelineConfig | None = None, out_dir: str | Path | None = None,
                engine: OcrEngine | None = None) -> DocumentManifest:
    return process_pdf_bytes(Path(path).read_bytes(), cfg, out_dir, engine)
