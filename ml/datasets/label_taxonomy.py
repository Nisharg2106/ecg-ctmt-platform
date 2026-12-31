"""
Configurable label taxonomy — §7.4.

"Label taxonomy must be configurable, not hard-coded — brief explicitly
states the label set is finalized against the hospital's own diagnostic
taxonomy, not assumed a priori. Build a label-mapping config file, not a
hard-coded class list."

This module is that config file. It ships with a sensible default
mapping from PTB-XL's SCP-ECG diagnostic statement codes to a small set
of internal finding labels, but nothing downstream should import literal
class names — always go through `load_taxonomy()` / `TAXONOMY_PATH` so a
hospital-specific taxonomy can be swapped in later (Final Phase,
hospital-data-adapter, §1.4) without touching model code.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

TAXONOMY_PATH = Path(__file__).parent / "label_taxonomy.json"

# Default taxonomy: PTB-XL's 71 SCP-ECG statement codes collapsed into a
# clinically coherent set of internal finding labels, grouped by the
# five PTB-XL diagnostic superclasses (NORM/MI/STTC/CD/HYP) plus a
# handful of rhythm labels pulled from PTB-XL's separate rhythm
# statements. This is a starting point, not a final clinical taxonomy —
# per §7.4, the real taxonomy must eventually be finalized against the
# partner hospital's own reporting conventions.
DEFAULT_TAXONOMY: dict[str, Any] = {
    "taxonomy_version": "ptbxl-default-v1",
    "source": "PTB-XL scp_statements.csv, collapsed to internal labels",
    "labels": {
        "sinus_rhythm_normal": {
            "scp_codes": ["NORM", "SR"],
            "description": "Normal sinus rhythm, no diagnostic abnormality",
        },
        "myocardial_infarction": {
            "scp_codes": ["MI", "IMI", "AMI", "LMI", "PMI", "IPLMI", "IPMI", "ALMI", "ASMI", "INJAS", "INJAL", "INJIN", "INJLA"],
            "description": "Myocardial infarction (any territory)",
        },
        "st_t_changes": {
            "scp_codes": ["STTC", "NDT", "NST_", "DIG", "LNGQT", "ISC_", "ISCAL", "ISCAN", "ISCAS", "ISCIL", "ISCIN", "ISCLA"],
            "description": "ST/T wave changes, ischemia-suggestive",
        },
        "conduction_disturbance": {
            "scp_codes": ["CD", "LAFB", "IRBBB", "CRBBB", "CLBBB", "ILBBB", "1AVB", "2AVB", "3AVB", "WPW"],
            "description": "Conduction disturbance (bundle branch block, AV block, WPW)",
        },
        "hypertrophy": {
            "scp_codes": ["HYP", "LVH", "RVH", "LAO/LAE", "RAO/RAE", "SEHYP"],
            "description": "Chamber hypertrophy (ventricular or atrial)",
        },
        "atrial_fibrillation_flutter": {
            "scp_codes": ["AFIB", "AFLT"],
            "description": "Atrial fibrillation or flutter",
        },
        "other_rhythm_abnormality": {
            "scp_codes": ["SVARR", "BIGU", "PACE", "PSVT", "PVC", "SVTAC", "TRIGU"],
            "description": "Other rhythm abnormality not covered above",
        },
    },
    # Anything not matched above falls into this bucket rather than being
    # dropped silently — surfaced in the review UI so a clinician can see
    # an unmapped code was present, per the FHIR-mapping principle in §10.1
    # ("document any unmapped labels explicitly — do not fabricate").
    "unmapped_label": "unmapped_scp_code",
}


def load_taxonomy(path: Path | None = None) -> dict[str, Any]:
    """
    Load the active taxonomy. Falls back to DEFAULT_TAXONOMY (and writes
    it to TAXONOMY_PATH) if no config file exists yet — so a fresh clone
    of this repo has a working default without a manual setup step, while
    still allowing `label_taxonomy.json` to be edited/replaced later
    without any code change.
    """
    target = path or TAXONOMY_PATH
    if not target.exists():
        target.write_text(json.dumps(DEFAULT_TAXONOMY, indent=2))
        return DEFAULT_TAXONOMY
    return json.loads(target.read_text())


def scp_code_to_label(scp_code: str, taxonomy: dict[str, Any] | None = None) -> str:
    """Map a single PTB-XL SCP-ECG code to its internal finding label."""
    taxonomy = taxonomy or load_taxonomy()
    for label, spec in taxonomy["labels"].items():
        if scp_code in spec["scp_codes"]:
            return label
    return taxonomy["unmapped_label"]


def all_labels(taxonomy: dict[str, Any] | None = None) -> list[str]:
    """The ordered list of internal label names — this is what
    `train_ecg_classifier.py`'s output layer size and the sigmoid head's
    label order are driven by. Never hard-code this list in model code."""
    taxonomy = taxonomy or load_taxonomy()
    return list(taxonomy["labels"].keys())


if __name__ == "__main__":
    t = load_taxonomy()
    print(f"Taxonomy version: {t['taxonomy_version']}")
    print(f"Labels ({len(all_labels(t))}):")
    for label, spec in t["labels"].items():
        print(f"  {label}: {spec['description']} <- {spec['scp_codes']}")
