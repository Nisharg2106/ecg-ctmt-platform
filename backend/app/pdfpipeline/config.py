from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class PipelineConfig:
    # --- upload safety limits ---
    max_pdf_bytes: int = 100 * 1024 * 1024
    max_pages: int = 100
    # --- rendering ---
    render_dpi: int = 110              # analysis render (OCR / orientation / rules)
    extract_dpi: int = 200             # higher-resolution render for pages forwarded to models
    max_render_pixels: int = 40_000_000  # guard against huge MediaBoxes (one sample is 1271x1800 pt)
    # --- text layer ---
    scanned_image_coverage: float = 0.8   # page is 'scanned' if one image covers >= this fraction
    min_embedded_chars: int = 40       # below this the embedded layer is treated as absent
    # --- orientation ---
    orientation_strong_words: int = 12     # >= this many confident words at 0 deg -> accept without trying others
    orientation_min_words: int = 4         # best rotation must have at least this many confident words
    orientation_min_ratio: float = 2.0     # ... and beat runner-up by this factor
    word_min_conf: float = 60.0
    # psm 6 (single uniform block) has no block-rotation handling, so exactly one
    # orientation reads well. psm 3 was measured to read two rotations equally.
    orientation_psm: int = 6
    fallback_psm: int = 11                 # sparse-text mode, second pass for unplaced pages
    text_psm: int = 3                      # layout-aware mode for the text used by the rules
    # --- rules ---
    min_rule_score: float = 0.55           # below -> uncertain
    blank_ink_ratio: float = 0.002         # fraction of dark pixels below which a page is blank
    # --- OCR ---
    ocr_engine: str = "tesseract"
    ocr_lang: str = "eng"
    ocr_timeout_s: int = 60
    # --- outputs ---
    write_images: bool = True
    write_previews: bool = True            # low-res JPEG of EVERY page so reviewers can inspect held pages
    preview_max_side: int = 1000
