"""Read explicitly printed ECG measurements from an existing PDF text pass."""

import re

_NUMBER = r"([0-9]{1,3}(?:[.,][0-9]{1,2})?)"

# Keep explicit units so dates, demographic numbers, and protocol names cannot
# supply a value through an unlabeled numeric fallback.
_INTERVALS = {
    "pr_ms": r"PR(?:[ \t]+(?:interval|int\.?))?",
    "qrs_ms": r"QRS(?:[ \t]+(?:duration|dur\.?|width))?",
    "qt_ms": r"QT(?:[ \t]+interval)?",
    "qtc_ms": r"QTc(?:Baz|B|F|H)?(?:[ \t]+interval)?",
}
_PATTERNS = {
    "heart_rate_bpm": rf"\b(?:HR|vent(?:ricular)?[. ]+rate|heart[ \t]+rate)"
    rf"[ \t]*[:=]?[ \t]*{_NUMBER}(?:[ \t]*\([ \t]*(?:bpm|beats/min)[ \t]*\)|[ \t]*(?:bpm|beats/min)\b)",
    **{
        name: rf"(?<!/)\b{label}[ \t]*[:=]?[ \t]*{_NUMBER}[ \t]*ms\b"
        for name, label in _INTERVALS.items()
    },
    "paper_speed_mm_per_s": rf"(?<![\w.,/+-]){_NUMBER}[ \t]*mm[ \t]*/[ \t]*(?:sec|s)\b",
    "gain_mm_per_mV": rf"(?<![\w.,/+-]){_NUMBER}[ \t]*mm[ \t]*/[ \t]*mV(?![A-Za-z0-9])",
}
_QT_PAIR_LABEL = r"\bQT[ \t]*/[ \t]*QTc(?:Baz|B|F|H)?\b"
_QT_PAIR = re.compile(
    rf"{_QT_PAIR_LABEL}[ \t]*[:=]?[ \t]*{_NUMBER}[ \t]*/[ \t]*{_NUMBER}[ \t]*ms\b",
    re.IGNORECASE,
)
ECG_INTERVAL_FIELDS = frozenset(_INTERVALS)
LEGACY_ECG_FIELDS = ("heart_rate_bpm", "paper_speed_mm_per_s", "gain_mm_per_mV")


def parse_printed_ecg(text: str) -> dict[str, float]:
    """Return only unambiguous printed values. Missing and conflicting fields stay absent."""
    paired_values = _QT_PAIR.findall(text)
    # Keep a bare value following a combined label out of the single-field rules.
    single_fields_text = re.sub(_QT_PAIR_LABEL, "\n", text, flags=re.IGNORECASE)
    fields: dict[str, float] = {}
    for key, pattern in _PATTERNS.items():
        readings = {
            float(value.replace(",", "."))
            for value in re.findall(pattern, single_fields_text, re.IGNORECASE)
        }
        if key in ("qt_ms", "qtc_ms"):
            pair_index = 0 if key == "qt_ms" else 1
            readings.update(float(pair[pair_index].replace(",", ".")) for pair in paired_values)
        if len(readings) == 1:
            fields[key] = readings.pop()
    return fields
