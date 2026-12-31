"""CLI:  python -m app.pdfpipeline.cli process <pdf> --out <dir>

Writes manifest.json (no OCR text, no identifiers) and, for pages routed to a
medical branch, upright page images. Output directories contain PHI images:
keep them outside the repository (see .gitignore) and delete per retention policy.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from app.pdfpipeline.config import PipelineConfig
from app.pdfpipeline.pdf_io import PdfValidationError
from app.pdfpipeline.pipeline import process_pdf


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="pdfpipeline")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("process", help="classify every page of one PDF")
    p.add_argument("pdf")
    p.add_argument("--out", required=True, help="output directory (will contain PHI images)")
    p.add_argument("--no-images", action="store_true")
    a = ap.parse_args(argv)

    cfg = PipelineConfig(write_images=not a.no_images)
    try:
        m = process_pdf(a.pdf, cfg, a.out)
    except PdfValidationError as exc:
        print(f"rejected: {exc}", file=sys.stderr)
        return 2
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "manifest.json").write_text(json.dumps(m.to_dict(), indent=2, default=str))
    counts: dict[str, int] = {}
    for rec in m.pages:
        counts[rec.page_type.value] = counts.get(rec.page_type.value, 0) + 1
    needs_review = sum(1 for r in m.pages if r.review_status.value == "required")
    print(f"doc {m.source_doc_id}: {m.page_count} pages {counts}; review required on {needs_review}; "
          f"flags={m.document_flags}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
