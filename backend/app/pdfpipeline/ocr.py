"""OCR abstraction. Tesseract is the shipped engine; PaddleOCR can be added
behind the same ``OcrEngine`` protocol once evaluated (not installed/benchmarked
in this repo yet — see docs/PDF_PIPELINE.md)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Protocol

import numpy as np
import pytesseract
from pytesseract import Output


@dataclass
class OcrResult:
    text: str
    words: list[tuple[str, float]] = field(default_factory=list)  # (token, confidence 0-100)

    def confident_alpha_words(self, min_conf: float, min_len: int = 3) -> int:
        n = 0
        for tok, conf in self.words:
            t = tok.strip()
            if conf >= min_conf and len(t) >= min_len and sum(c.isalpha() for c in t) >= 0.8 * len(t):
                n += 1
        return n


class OcrEngine(Protocol):
    name: str

    def read(self, gray: np.ndarray, psm: int | None = None) -> OcrResult: ...


class TesseractEngine:
    name = "tesseract"

    def __init__(self, lang: str = "eng", psm: int = 3, timeout_s: int = 60) -> None:
        # Tesseract's own OpenMP threading oversubscribes CPUs when several
        # workers run in parallel; one thread per call is the documented fix.
        os.environ.setdefault("OMP_THREAD_LIMIT", "1")
        self._psm = psm
        self._lang = lang
        self._timeout = timeout_s

    def read(self, gray: np.ndarray, psm: int | None = None) -> OcrResult:
        config = f"--psm {psm if psm is not None else self._psm}"
        try:
            data = pytesseract.image_to_data(
                gray, lang=self._lang, config=config, output_type=Output.DICT, timeout=self._timeout
            )
        except RuntimeError:  # tesseract timeout
            return OcrResult(text="", words=[])
        words: list[tuple[str, float]] = []
        for tok, conf in zip(data["text"], data["conf"], strict=False):
            tok = (tok or "").strip()
            if not tok:
                continue
            try:
                c = float(conf)
            except (TypeError, ValueError):
                continue
            if c < 0:
                continue
            words.append((tok, c))
        return OcrResult(text=" ".join(t for t, _ in words), words=words)


def make_engine(name: str, lang: str = "eng", timeout_s: int = 60) -> OcrEngine:
    if name == "tesseract":
        return TesseractEngine(lang=lang, timeout_s=timeout_s)
    raise ValueError(f"unknown OCR engine {name!r} (available: tesseract)")
