"""Page orientation by OCR evidence.

Tesseract's built-in OSD (``--psm 0``) was measured on the sample reports and
found unreliable (fails on sparse pages, wrong on low-confidence ones), so
orientation is chosen by trying the four rotations and counting confidently
recognised alphabetic words. Upright pages short-circuit after one OCR call.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from app.pdfpipeline.config import PipelineConfig
from app.pdfpipeline.ocr import OcrEngine, OcrResult


def rotate_cw(gray: np.ndarray, deg: int) -> np.ndarray:
    """Rotate an image clockwise by 0/90/180/270 degrees."""
    if deg % 360 == 0:
        return gray
    return np.ascontiguousarray(np.rot90(gray, k=-(deg // 90) % 4))


@dataclass
class OrientationResult:
    rotation_cw_deg: int
    reliable: bool
    scores: dict[int, int]          # confident-word counts per tried rotation
    ocr: OcrResult                  # OCR of the chosen (upright) orientation
    n_ocr_calls: int


def detect_orientation(gray: np.ndarray, engine: OcrEngine, cfg: PipelineConfig) -> OrientationResult:
    scores: dict[int, int] = {}
    results: dict[int, OcrResult] = {}

    def score(deg: int) -> int:
        res = engine.read(rotate_cw(gray, deg), psm=cfg.orientation_psm)
        results[deg] = res
        scores[deg] = res.confident_alpha_words(cfg.word_min_conf)
        return scores[deg]

    if score(0) >= cfg.orientation_strong_words:
        return OrientationResult(0, True, scores, results[0], 1)

    for deg in (90, 270, 180):
        score(deg)
    ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
    (best_deg, best), (_, second) = ranked[0], ranked[1]
    reliable = best >= cfg.orientation_min_words and best >= cfg.orientation_min_ratio * max(second, 1)
    if not reliable:
        # Not enough evidence to rotate: keep the page as scanned and say so.
        best_deg = 0
    return OrientationResult(best_deg, reliable, scores, results[best_deg], len(results))
