"""Cheap, deterministic image-quality features. No ML, no text."""
from __future__ import annotations

import cv2
import numpy as np

from app.pdfpipeline.config import PipelineConfig


def compute_visual_features(gray: np.ndarray, cfg: PipelineConfig) -> dict[str, float]:
    small = gray
    if max(gray.shape) > 1400:
        f = 1400 / max(gray.shape)
        small = cv2.resize(gray, None, fx=f, fy=f, interpolation=cv2.INTER_AREA)
    # Otsu on a blurred copy: robust to scanner background tint.
    blur = cv2.GaussianBlur(small, (3, 3), 0)
    _, bw = cv2.threshold(blur, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    ink_ratio = float((bw > 0).mean())
    # Guard: on an almost uniform page Otsu splits noise; treat low contrast as blank.
    contrast = float(small.std())
    lap_var = float(cv2.Laplacian(small, cv2.CV_64F).var())
    return {
        "ink_ratio": round(ink_ratio, 5),
        "contrast_std": round(contrast, 3),
        "laplacian_var": round(lap_var, 2),
        "mean_intensity": round(float(small.mean()), 2),
    }


def is_blank(features: dict[str, float], cfg: PipelineConfig) -> bool:
    return features["contrast_std"] < 6.0 or features["ink_ratio"] < cfg.blank_ink_ratio
