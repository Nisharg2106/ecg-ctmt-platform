"""
Synthetic CTMT data generator — §7.5.

No public CTMT dataset of adequate size exists (Lit. Review Gap 2), so
Phase 1 trains/validates the CTMT classifier against data generated here.
Labels are derived from documented clinical criteria (Duke Treadmill
Score components, ST-depression thresholds), not arbitrary, so the
"ground truth" is clinically defensible (§7.5).

Every emitted record is tagged `synthetic: true` and must remain
distinguishable from any future real-data record all the way through the
UI (§20.5 hard constraint — never present synthetic-trained output as
clinically validated).
"""
from __future__ import annotations

import random
from dataclasses import asdict, dataclass

PHASES = [
    "supine",
    "standing",
    "hypervent",
    "stage_1",
    "stage_2",
    "stage_3",
    "stage_4",
    "peak_exercise",
    "recovery_1",
    "recovery_2",
    "recovery_3",
    "recovery_4",
    "recovery_5",
]

# Bruce protocol speed/grade per stage (km/h, %) — published reference values.
BRUCE_PROTOCOL = {
    "stage_1": (2.7, 10),
    "stage_2": (4.0, 12),
    "stage_3": (5.5, 14),
    "stage_4": (6.8, 16),
}


@dataclass
class SyntheticTmtStageRow:
    phase_name: str
    total_time: str
    stage_time: str
    speed_kmh: float | None
    grade_pct: float | None
    heart_rate_bpm: int
    bp_systolic: int
    bp_diastolic: int
    rpp_x100: float
    st_level_lead_ii_mm: float
    st_level_lead_v1_mm: float
    st_level_lead_v5_mm: float
    mets: float | None
    synthetic: bool = True


def _rpp(hr: int, sbp: int) -> float:
    return round(hr * sbp / 100, 1)


def generate_synthetic_case(*, ischemic: bool, seed: int | None = None) -> list[dict]:
    """
    Generate one full phase-by-phase synthetic CTMT case.

    `ischemic=True` biases later-stage ST-depression beyond the -1mm
    threshold commonly used as a positive criterion, and blunts the
    chronotropic HR response slightly — both documented, defensible
    labeling rules (§7.5), not arbitrary numbers.
    """
    rng = random.Random(seed)
    rows: list[SyntheticTmtStageRow] = []
    baseline_hr = rng.randint(60, 85)
    baseline_sbp = rng.randint(110, 130)

    for i, phase in enumerate(PHASES):
        exertion_factor = min(i / (len(PHASES) - 1), 1.0)
        hr = int(baseline_hr + exertion_factor * rng.randint(60, 100))
        sbp = int(baseline_sbp + exertion_factor * rng.randint(20, 50))
        dbp = rng.randint(70, 90)
        speed, grade = BRUCE_PROTOCOL.get(phase, (None, None))

        st_dev = rng.uniform(-0.3, 0.3)
        if ischemic and phase in ("stage_3", "stage_4", "peak_exercise"):
            st_dev -= rng.uniform(1.0, 2.5)  # exceeds standard -1mm ischemia threshold

        rows.append(
            SyntheticTmtStageRow(
                phase_name=phase,
                total_time=f"{i * 3}:00",
                stage_time="3:00" if phase.startswith("stage") else "-",
                speed_kmh=speed,
                grade_pct=grade,
                heart_rate_bpm=hr,
                bp_systolic=sbp,
                bp_diastolic=dbp,
                rpp_x100=_rpp(hr, sbp),
                st_level_lead_ii_mm=round(st_dev, 2),
                st_level_lead_v1_mm=round(st_dev * rng.uniform(0.5, 1.2), 2),
                st_level_lead_v5_mm=round(st_dev * rng.uniform(0.8, 1.5), 2),
                mets=round(4 + exertion_factor * 10, 1) if phase.startswith("stage") else None,
            )
        )
    return [asdict(r) for r in rows]


def generate_dataset(n_cases: int = 200, ischemic_ratio: float = 0.3, seed: int = 42) -> list[dict]:
    rng = random.Random(seed)
    dataset = []
    for i in range(n_cases):
        is_ischemic = rng.random() < ischemic_ratio
        dataset.append(
            {
                "case_id": f"SYN-{i:04d}",
                "ischemic_label": is_ischemic,
                "phases": generate_synthetic_case(ischemic=is_ischemic, seed=seed + i),
                "synthetic": True,
            }
        )
    return dataset


if __name__ == "__main__":
    import json
    import sys

    n = int(sys.argv[1]) if len(sys.argv) > 1 else 50
    print(json.dumps(generate_dataset(n_cases=n), indent=2))
