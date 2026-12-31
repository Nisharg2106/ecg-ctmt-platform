"""Safe PDF opening, validation, text-layer access and rendering (pypdfium2).

pypdfium2 (Apache-2.0 / BSD-3, bundles PDFium) is used instead of PyMuPDF
because PyMuPDF is AGPL-3.0 unless a commercial licence is bought, which is
a real constraint for a hosted medical product.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass

import numpy as np
import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_raw

from app.pdfpipeline.config import PipelineConfig


class PdfValidationError(ValueError):
    """Raised for uploads that must be rejected (not a PDF, too big, encrypted, ...)."""


def doc_id_from_bytes(data: bytes) -> str:
    """Pseudonymous, content-derived document id (never derived from the filename)."""
    return hashlib.sha256(data).hexdigest()[:16]


def validate_pdf_bytes(data: bytes, cfg: PipelineConfig) -> None:
    if not data:
        raise PdfValidationError("empty file")
    if len(data) > cfg.max_pdf_bytes:
        raise PdfValidationError(f"file larger than {cfg.max_pdf_bytes} bytes")
    # %PDF- may be preceded by a few junk bytes per spec; look in the first 1 KiB.
    if b"%PDF-" not in data[:1024]:
        raise PdfValidationError("not a PDF (missing %PDF- header)")


@dataclass
class PageText:
    text: str
    n_chars: int


class PdfDocument:
    def __init__(self, data: bytes, cfg: PipelineConfig) -> None:
        validate_pdf_bytes(data, cfg)
        self._cfg = cfg
        try:
            self._pdf = pdfium.PdfDocument(data)
        except pdfium.PdfiumError as exc:  # encrypted-with-password, corrupt, ...
            raise PdfValidationError(f"cannot open PDF: {exc}") from exc
        self.page_count = len(self._pdf)
        if self.page_count == 0:
            raise PdfValidationError("PDF has no pages")
        if self.page_count > cfg.max_pages:
            raise PdfValidationError(f"PDF has {self.page_count} pages (limit {cfg.max_pages})")

    def close(self) -> None:
        self._pdf.close()

    def __enter__(self) -> PdfDocument:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def embedded_text(self, index: int) -> PageText:
        page = self._pdf[index]
        try:
            tp = page.get_textpage()
            text = tp.get_text_bounded() or ""
            tp.close()
        finally:
            page.close()
        return PageText(text=text, n_chars=len(text.strip()))

    def is_scanned(self, index: int) -> bool:
        """True when one raster image covers most of the page (a scan / photo).

        Scanners and apps often add a hidden OCR text layer to such pages. That
        layer says nothing about the *visual* orientation of the raster, so it
        must not be trusted as proof of a born-digital, upright page.
        """
        page = self._pdf[index]
        try:
            w, h = page.get_size()
            best = 0.0
            for obj in page.get_objects(filter=(pdfium_raw.FPDF_PAGEOBJ_IMAGE,), max_depth=3):
                left, bottom, right, top = obj.get_bounds()
                best = max(best, max(0.0, right - left) * max(0.0, top - bottom) / max(w * h, 1.0))
        finally:
            page.close()
        return best >= self._cfg.scanned_image_coverage

    def render_gray(self, index: int, dpi: int) -> np.ndarray:
        """Render page `index` (0-based) to an 8-bit grayscale array, honouring /Rotate."""
        page = self._pdf[index]
        try:
            w_pt, h_pt = page.get_size()
            scale = dpi / 72.0
            # Cap pixel count so a pathological MediaBox cannot exhaust memory.
            if w_pt * h_pt * scale * scale > self._cfg.max_render_pixels:
                scale = (self._cfg.max_render_pixels / (w_pt * h_pt)) ** 0.5
            bitmap = page.render(scale=scale, grayscale=True)
            arr = bitmap.to_numpy()
        finally:
            page.close()
        if arr.ndim == 3:
            arr = arr[..., 0]
        return np.ascontiguousarray(arr)
