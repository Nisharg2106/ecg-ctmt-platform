"""Source loader and image rendering engine for ECG PDF digitization.

Enforces memory safety, resolution limits, SHA-256 provenance tracking,
and guarantees non-destructive read-only access.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Union

import cv2
import numpy as np
import pypdfium2 as pdfium

MAX_PDF_BYTES = 50 * 1024 * 1024  # 50 MB
MAX_RENDER_PIXELS = 15_000_000    # 15 megapixels


class SourceLoaderError(Exception):
    """Exception raised for errors during source loading or rendering."""
    pass


@dataclass
class RenderedPage:
    """Rendered page bitmap and provenance metadata."""
    bgr: np.ndarray
    gray: np.ndarray
    page_width_pt: float
    page_height_pt: float
    width_px: int
    height_px: int
    dpi: int
    page_index: int
    source_sha256: str
    source_path: Optional[str] = None


def compute_sha256(data_or_path: Union[str, Path, bytes]) -> str:
    """Compute SHA-256 hash of bytes or file contents."""
    h = hashlib.sha256()
    if isinstance(data_or_path, (str, Path)):
        p = Path(data_or_path)
        if not p.is_file():
            raise SourceLoaderError(f"File not found: {p}")
        with open(p, "rb") as f:
            while chunk := f.read(65536):
                h.update(chunk)
    elif isinstance(data_or_path, (bytes, bytearray)):
        h.update(data_or_path)
    else:
        raise SourceLoaderError(f"Unsupported input type: {type(data_or_path)}")
    return h.hexdigest()


def load_ecg_page(
    source: Union[str, Path, bytes],
    page_index: int = 0,
    dpi: int = 150,
) -> RenderedPage:
    """Safely load and render an ECG PDF page at target DPI.

    Args:
        source: File path or raw bytes of PDF.
        page_index: 0-indexed page number to render.
        dpi: Target rendering resolution (default 150 DPI).

    Returns:
        RenderedPage containing BGR and grayscale image arrays with metadata.
    """
    if isinstance(source, (str, Path)):
        path = Path(source)
        if not path.is_file():
            raise SourceLoaderError(f"PDF file does not exist: {path}")
        size = path.stat().st_size
        if size > MAX_PDF_BYTES:
            raise SourceLoaderError(f"PDF exceeds size limit: {size} > {MAX_PDF_BYTES}")
        source_sha256 = compute_sha256(path)
        source_path_str = str(path.resolve())
        pdf = pdfium.PdfDocument(path)
    elif isinstance(source, (bytes, bytearray)):
        if len(source) > MAX_PDF_BYTES:
            raise SourceLoaderError(f"PDF bytes exceed size limit: {len(source)} > {MAX_PDF_BYTES}")
        source_sha256 = compute_sha256(source)
        source_path_str = None
        pdf = pdfium.PdfDocument(source)
    else:
        raise SourceLoaderError(f"Unsupported source type: {type(source)}")

    if page_index < 0 or page_index >= len(pdf):
        raise SourceLoaderError(
            f"Requested page_index {page_index} out of range (total pages: {len(pdf)})"
        )

    page = pdf[page_index]
    width_pt, height_pt = page.get_size()

    # Scale factor for target DPI (PDF base is 72 points per inch)
    scale = dpi / 72.0
    target_w = int(round(width_pt * scale))
    target_h = int(round(height_pt * scale))

    if target_w * target_h > MAX_RENDER_PIXELS:
        raise SourceLoaderError(
            f"Rendered dimensions ({target_w}x{target_h} = {target_w*target_h} px) "
            f"exceed max pixel limit {MAX_RENDER_PIXELS}"
        )

    # Render page directly to bitmap
    pil_image = page.render(scale=scale).to_pil()
    rgb_arr = np.array(pil_image)

    # Convert to standard OpenCV BGR and Grayscale arrays
    if len(rgb_arr.shape) == 2:
        gray = rgb_arr
        bgr = cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)
    elif rgb_arr.shape[2] == 4:
        # RGBA -> BGR & Gray
        bgr = cv2.cvtColor(rgb_arr, cv2.COLOR_RGBA2BGR)
        gray = cv2.cvtColor(rgb_arr, cv2.COLOR_RGBA2GRAY)
    else:
        # RGB -> BGR & Gray
        bgr = cv2.cvtColor(rgb_arr, cv2.COLOR_RGB2BGR)
        gray = cv2.cvtColor(rgb_arr, cv2.COLOR_RGB2GRAY)

    h_px, w_px = gray.shape

    return RenderedPage(
        bgr=bgr,
        gray=gray,
        page_width_pt=float(width_pt),
        page_height_pt=float(height_pt),
        width_px=w_px,
        height_px=h_px,
        dpi=dpi,
        page_index=page_index,
        source_sha256=source_sha256,
        source_path=source_path_str,
    )
