"""Map pdfpipeline page classes onto the platform's existing document vocabulary.

Pure string-in/string-out so it has no ORM dependency and is unit-testable
anywhere. The strings are the member names of ``DocumentType`` / ``PhaseName``
in ``app.models.enums``; a test in the repo asserts they stay in sync.

Pages with no legacy equivalent (e.g. ST/average tables) return ``None``: they
stay in the manifest for review but are NOT fed into the legacy downstream chain.
"""
from __future__ import annotations

from app.pdfpipeline.schema import CtmtSubtype, PageType

LEGACY_PHASE_NAMES = frozenset({
    "supine", "standing", "hypervent", "stage_1", "stage_2", "stage_3", "stage_4", "peak_exercise",
    "recovery_1", "recovery_2", "recovery_3", "recovery_4", "recovery_5", "recovery_6",
})


def to_legacy_document_type(page_type: PageType, subtype: CtmtSubtype | None) -> str | None:
    if page_type == PageType.ecg:
        return "ecg_rhythm_strip"
    if page_type == PageType.ctmt:
        if subtype == CtmtSubtype.stage_capture:
            return "tmt_stage_median_capture"
        if subtype == CtmtSubtype.summary_table:
            return "tmt_summary_table"
    return None


def to_legacy_phase_name(phase_name: str | None) -> str | None:
    """Only phases the legacy enum can represent; anything else is left for manual tagging."""
    return phase_name if phase_name in LEGACY_PHASE_NAMES else None
