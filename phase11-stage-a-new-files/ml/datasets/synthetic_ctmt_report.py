"""Synthetic CTMT (treadmill / cardiac stress test) REPORT generator with exact ground truth (Phase 11, Stage A).

Three INVENTED vendor styles (not modelled on any real manufacturer) print the same kind of content in different layouts,
labels, units and table structures, so the Stage C extractor cannot be tuned to a single format:

* ``alpha``  - one page, ruled stage table, key/value summary ("Resting HR: 72 bpm").
* ``beta``   - one page, unruled zebra-shaded table, different labels, speed in MPH, BP split into SBP / DBP columns.
* ``gamma``  - two pages, dotted-leader summary, combined cells ("4.0/12", "-0.4 / 0.1 / -0.3").

Ground truth records, for every printable field: canonical value, numeric value, printed unit, the exact printed text,
page and bounding box, and whether it is ``present`` / ``missing`` / ``not_applicable``. Fields can be deliberately omitted
(``missing=...``) to test missing-data handling, and DISTRACTORS (page numbers such as "Page 1/2", revision strings such as
"Rev 03/11", filter bands) are printed so that a naive "NN/NN is a blood pressure" rule fails.

NOT a clinical dataset: stage values come from ``ml/synthetic_ctmt/generator.py`` (arbitrary, rule-shaped numbers; their
time course is not physiological). NO diagnostic label of any kind is produced - the generator's own ``ischemic_label`` is
never exposed - and the ST / conclusion strings are neutral placeholders that say they are synthetic. All identifiers are
obviously fake. Bounding boxes are approximate for vector pages (PDF base-14 font metrics differ from the raster font).
"""
from __future__ import annotations

import importlib.util
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

import synthetic_render as sr

GENERATOR_VERSION = "1.0"
STYLES = ("alpha", "beta", "gamma")
SYNTHETIC_NOTICE = "SYNTHETIC TEST FIXTURE - NOT A REAL RECORD - NOT FOR CLINICAL USE"
KMH_PER_MPH = 1.609344

PHASE_LABELS = {
    "supine": "Supine", "standing": "Standing", "hypervent": "Hyperventilation",
    "stage_1": "Stage 1", "stage_2": "Stage 2", "stage_3": "Stage 3", "stage_4": "Stage 4",
    "peak_exercise": "Peak Exercise", "recovery_1": "Recovery 1", "recovery_2": "Recovery 2",
    "recovery_3": "Recovery 3", "recovery_4": "Recovery 4", "recovery_5": "Recovery 5",
}
_TERMINATION = ("Target heart rate reached", "Fatigue", "Protocol completed (synthetic)", "Leg discomfort")
_SYMPTOMS = ("None reported", "Mild dyspnea", "Mild fatigue")
_ST_TEXT = ("ST levels listed per stage (synthetic text)", "ST values recorded in table (synthetic text)")
_CONCLUSION = ("Conclusion placeholder A (synthetic text)", "Conclusion placeholder B (synthetic text)")


def _load_value_generator():
    path = Path(__file__).resolve().parents[1] / "synthetic_ctmt" / "generator.py"
    name = "_syn_ctmt_values"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod            # required before exec: @dataclass resolves its own module via sys.modules
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    return mod


# ====================================================================================================== ground truth
@dataclass
class FieldTruth:
    name: str                      # e.g. "resting_hr" or "stage.peak_exercise.hr_bpm"
    phase: str | None
    page: int                      # 1-based
    status: str                    # present | missing | not_applicable
    value: str | None              # canonical string value
    numeric: float | None
    unit: str | None               # canonical unit
    printed_text: str | None       # the exact text printed for this value
    printed_unit: str | None
    cell_text: str | None          # whole cell/line it was printed in (differs for combined cells)
    bbox_mm: tuple | None          # (x0, y0, x1, y1), approximate for vector pages (font metrics differ)
    canonical_numeric: float | None = None   # numeric converted to canonical units (e.g. mph -> km/h)


@dataclass
class CtmtGroundTruth:
    generator_version: str
    is_synthetic: bool
    style: str
    seed: int
    n_pages: int
    page_mm: tuple
    fields: list
    phases: list
    missing: list
    distractors: list
    phi_like_lines: list
    contains_clinical_label: bool = False
    notice: str = SYNTHETIC_NOTICE

    def to_json_dict(self) -> dict:
        return asdict(self)

    def field(self, name: str) -> FieldTruth:
        for f in self.fields:
            if f.name == name:
                return f
        raise KeyError(name)

    def by_status(self, status: str) -> list:
        return [f for f in self.fields if f.status == status]


@dataclass
class SyntheticCtmtReport:
    scenes: list
    truth: CtmtGroundTruth

    def images(self, dpi: int = 200) -> list:
        return [sr.render_raster(s, dpi) for s in self.scenes]

    def pdf_bytes(self, *, vector: bool = True, dpi: int = 200, jpeg: bool = False, jpeg_quality: int = 85) -> bytes:
        if vector:
            return sr.build_pdf([sr.scene_to_pdf_page(s) for s in self.scenes])
        return sr.build_pdf([sr.raster_pdf_page(im, dpi, jpeg=jpeg, jpeg_quality=jpeg_quality, gray=True)
                             for im in self.images(dpi)])


# ============================================================================================================ build
class _Page:
    def __init__(self, idx: int, scene: sr.Scene):
        self.idx, self.scene = idx, scene

    def text(self, x: float, y: float, s: str, size: float = 3.0, bold: bool = False) -> tuple:
        self.scene.add(sr.Text(x, y, s, size, (0, 0, 0), bold))
        w = sr.text_width_mm(s, size, bold)
        return (x, y - size, x + w, y + 0.25 * size)

    def rule(self, x0, y0, x1, y1, w=0.2, color=(90, 90, 90)):
        self.scene.add(sr.Line(((x0, y0), (x1, y1)), color, w))

    def shade(self, x0, y0, x1, y1, color=(236, 236, 236)):
        self.scene.add(sr.Rect(x0, y0, x1, y1, fill=color))


def make_report(*, style: str = "alpha", seed: int = 0, st_variant: str = "small", missing: tuple = (),
                phi_like_lines: bool = True) -> SyntheticCtmtReport:
    """Render one synthetic CTMT report. ``missing`` entries: a summary field name (``"peak_bp"``) or
    ``"<phase>.<column>"`` (``"peak_exercise.bp"``, ``"stage_2.st_v5_mm"``). ``st_variant`` only changes the arbitrary
    ST-level numbers (``small`` / ``large``); it is NOT a diagnosis."""
    if style not in STYLES:
        raise ValueError(f"style must be one of {STYLES}")
    if st_variant not in ("small", "large"):
        raise ValueError("st_variant must be 'small' or 'large'")
    gen = _load_value_generator()
    rows = gen.generate_synthetic_case(ischemic=(st_variant == "large"), seed=seed)   # values only; label discarded
    by_phase = {r["phase_name"]: r for r in rows}
    W, H = 210.0, 297.0
    miss = set(missing)
    fields: list[FieldTruth] = []
    distractors: list[dict] = []
    n_pages = 2 if style == "gamma" else 1
    pages = [_Page(i + 1, sr.Scene(W, H)) for i in range(n_pages)]
    p1 = pages[0]
    p_tab = pages[-1]

    # -------- summary values
    hr_all = [r["heart_rate_bpm"] for r in rows]
    max_hr = max(hr_all)
    peak = by_phase["peak_exercise"]
    sup = by_phase["supine"]
    mets_all = [r["mets"] for r in rows if r["mets"] is not None]
    summary = {
        "protocol": ("Bruce", None, None),
        "exercise_duration": (peak["total_time"], None, None),
        "resting_hr": (str(sup["heart_rate_bpm"]), float(sup["heart_rate_bpm"]), "bpm"),
        "max_hr": (str(max_hr), float(max_hr), "bpm"),
        "target_hr_pct": (str(round(max_hr / 170 * 100)), float(round(max_hr / 170 * 100)), "%"),
        "resting_bp": (f"{sup['bp_systolic']}/{sup['bp_diastolic']}", None, "mmHg"),
        "peak_bp": (f"{peak['bp_systolic']}/{peak['bp_diastolic']}", None, "mmHg"),
        "max_mets": (f"{max(mets_all):.1f}", float(max(mets_all)), "METs"),
        "termination_reason": (_TERMINATION[seed % len(_TERMINATION)], None, None),
        "symptoms": (_SYMPTOMS[seed % len(_SYMPTOMS)], None, None),
        "st_observation": (_ST_TEXT[seed % len(_ST_TEXT)], None, None),
        "test_conclusion": (_CONCLUSION[seed % len(_CONCLUSION)], None, None),
    }
    labels = _SUMMARY_LABELS[style]

    # -------- header (fake identifiers on purpose, flagged in the truth)
    phi_lines: list[str] = []
    title = {"alpha": "TREADMILL EXERCISE TEST REPORT", "beta": "Stress Test Summary", "gamma": "CARDIAC STRESS TEST"}[style]
    p1.text(10, 14, title, 5.0, True)
    p1.text(10, 20, SYNTHETIC_NOTICE, 2.8)
    p1.text(10, 25, "Synthetic ID: SYN-CTMT-0001", 3.0)
    if phi_like_lines:
        phi_lines = ["Name: TEST SUBJECT SYNTHETIC", "DOB: 01/01/1900", "MRN: 0000000", "Test date: 02/03/1900"]
        for i, l in enumerate(phi_lines):
            p1.text(140, 14 + i * 4.5, l, 3.0)

    # -------- summary block
    y = 38.0
    for key, (val, num, unit) in summary.items():
        if key in miss:
            fields.append(FieldTruth(key, None, 1, "missing", None, None, unit, None, None, None, None))
            continue
        line, printed, printed_unit = _summary_line(style, key, val, unit, labels)
        if style == "gamma":
            bb = p1.text(10, y, line[0], 3.0, True)
            dot_w = sr.text_width_mm(".", 3.0)
            p1.text(bb[2] + 1.5, y, "." * max(3, int((92.0 - bb[2] - 1.5) / dot_w)), 3.0)   # leader dots (distractor text)
            bbox = p1.text(95, y, line[1], 3.0)
            cell = line[1]
        else:
            bbox = p1.text(10, y, line, 3.0)
            cell = line
        fields.append(FieldTruth(key, None, 1, "present", val, num, unit, printed, printed_unit, cell, _r(bbox)))
        y += 6.0

    # -------- distractors
    for text, pg, x_, y_ in (("Rev 03/11", p1, 10, 288), ("Filter: 0.5-40 Hz   25 mm/s   10 mm/mV", p1, 60, 288)):
        bb = pg.text(x_, y_, text, 2.6)
        distractors.append({"text": text, "page": pg.idx, "bbox_mm": _r(bb), "must_not_be": ["blood_pressure", "heart_rate"]})
    for pg in pages:
        t = f"Page {pg.idx}/{n_pages}"
        bb = pg.text(170, 288, t, 2.6)
        distractors.append({"text": t, "page": pg.idx, "bbox_mm": _r(bb), "must_not_be": ["blood_pressure"]})

    # -------- stage table
    _stage_table(style, p_tab, by_phase, miss, fields, y_start=(38.0 if n_pages == 2 else y + 6.0))

    truth = CtmtGroundTruth(
        generator_version=GENERATOR_VERSION, is_synthetic=True, style=style, seed=seed, n_pages=n_pages,
        page_mm=(W, H), fields=fields, phases=list(PHASE_LABELS), missing=sorted(miss), distractors=distractors,
        phi_like_lines=phi_lines,
    )
    return SyntheticCtmtReport([p.scene for p in pages], truth)


def _r(bb: tuple) -> tuple:
    return tuple(round(v, 2) for v in bb)


_SUMMARY_LABELS = {
    "alpha": {"protocol": "Protocol", "exercise_duration": "Exercise time", "resting_hr": "Resting HR", "max_hr": "Max HR",
              "target_hr_pct": "Trgt HR", "resting_bp": "Resting BP", "peak_bp": "Peak BP", "max_mets": "Max METs",
              "termination_reason": "Reason for termination", "symptoms": "Symptoms", "st_observation": "ST observation",
              "test_conclusion": "Conclusion"},
    "beta": {"protocol": "Test protocol", "exercise_duration": "Duration", "resting_hr": "Rest pulse", "max_hr": "Peak pulse",
             "target_hr_pct": "Percent of target", "resting_bp": "BP at rest", "peak_bp": "BP at peak",
             "max_mets": "Peak workload (METs)", "termination_reason": "Stopped because", "symptoms": "Complaints",
             "st_observation": "ST comment", "test_conclusion": "Summary"},
    "gamma": {"protocol": "PROTOCOL", "exercise_duration": "TOTAL EXERCISE TIME", "resting_hr": "HR REST", "max_hr": "HR MAX",
              "target_hr_pct": "% MAX PRED HR", "resting_bp": "BP REST", "peak_bp": "BP PEAK", "max_mets": "MAX METS",
              "termination_reason": "END POINT", "symptoms": "SYMPTOMS", "st_observation": "ST", "test_conclusion": "IMPRESSION"},
}


def _summary_line(style: str, key: str, val: str, unit: str | None, labels: dict):
    """-> (line or (label, value) for gamma, printed_text_of_the_value, printed_unit)."""
    lab = labels[key]
    if key in ("resting_bp", "peak_bp"):
        sys_, dia = val.split("/")
        if style == "alpha":
            printed = f"{sys_}/{dia}"; text = f"{printed} mmHg"; pu = "mmHg"
        elif style == "beta":
            printed = f"{sys_} / {dia}"; text = f"{printed} mmHg"; pu = "mmHg"
        else:
            printed = f"{sys_}/{dia}"; text = printed; pu = None
    elif key == "target_hr_pct":
        if style == "alpha":
            printed = val; text = f"{val}% of 170"; pu = "%"
        else:
            printed = val; text = f"{val} %"; pu = "%"
    elif key in ("resting_hr", "max_hr"):
        pu = {"alpha": "bpm", "beta": "/min", "gamma": None}[style]
        printed = val; text = f"{val} {pu}" if pu else val
    else:
        printed = val; text = val; pu = None   # no unit is printed for these (e.g. METs lives in the label)
    if style == "alpha":
        return f"{lab}: {text}", printed, pu
    if style == "beta":
        return f"{lab} = {text}", printed, pu
    return (lab, text), printed, pu


_TABLE_COLS = {
    "alpha": [("Phase", 29, "phase"), ("Time", 15, "total_time"), ("Stage", 15, "stage_time"), ("Speed km/h", 22, "speed_kmh"),
              ("Grade %", 17, "grade_pct"), ("HR bpm", 15, "hr"), ("BP mmHg", 21, "bp"), ("METs", 12, "mets"),
              ("ST II", 12, "st_ii_mm"), ("ST V1", 12, "st_v1_mm"), ("ST V5", 12, "st_v5_mm")],
    "beta": [("Stg", 30, "phase"), ("Elapsed", 17, "total_time"), ("Speed mph", 20, "speed_kmh"), ("Incline %", 18, "grade_pct"),
             ("Pulse", 14, "hr"), ("SBP", 14, "bp_sys"), ("DBP", 14, "bp_dia"), ("MET", 14, "mets"),
             ("ST-II", 15, "st_ii_mm"), ("ST-V1", 15, "st_v1_mm"), ("ST-V5", 15, "st_v5_mm")],
    "gamma": [("PHASE", 32, "phase"), ("TIME", 20, "total_time"), ("SPD/GRD", 28, "spd_grd"), ("HR", 16, "hr"),
              ("BP", 24, "bp"), ("METS", 16, "mets"), ("ST  II / V1 / V5", 54, "st_combo")],
}


def _fmt(v, nd=1):
    t = f"{v:.{nd}f}"
    return t[1:] if t.startswith("-") and float(t) == 0.0 else t     # never print "-0.0"


def _stage_table(style, pg: _Page, by_phase: dict, miss: set, fields: list, y_start: float) -> None:
    cols = _TABLE_COLS[style]
    xs = [10.0]
    for _, w, _k in cols:
        xs.append(xs[-1] + w)
    row_h = 6.5
    y = y_start + 4.0
    pg.text(10, y_start, "Stage data" if style != "gamma" else "STAGE DATA", 3.2, True)
    for (h, w, _k), cx in zip(cols, xs):
        pg.text(cx + 0.8, y + 3.5, h, 2.8, True)
    if style == "alpha":
        pg.rule(10, y, xs[-1], y, 0.3)
        pg.rule(10, y + row_h, xs[-1], y + row_h, 0.3)
    y += row_h
    for ri, phase in enumerate(PHASE_LABELS):
        r = by_phase[phase]
        top, base = y, y + 4.2
        if style == "beta" and ri % 2 == 0:
            pg.shade(10, top, xs[-1], top + row_h)
        if style == "alpha":
            pg.rule(10, top + row_h, xs[-1], top + row_h, 0.12, (150, 150, 150))
        cells = _row_cells(style, phase, r, miss)
        for (h, w, key), cx in zip(cols, xs):
            if key == "phase":
                pg.text(cx + 0.8, base, PHASE_LABELS[phase], 3.0)
                continue
            for text, parts in cells[key]:
                bb = pg.text(cx + 0.8, base, text, 3.0)
                for fname, status, val, num, unit, printed, pu, canon in parts:
                    ok = status == "present"
                    fields.append(FieldTruth(f"stage.{phase}.{fname}", phase, pg.idx, status, val, num, unit,
                                             printed if ok else None, pu if ok else None, text if ok else None,
                                             _r(bb) if ok else None, canon))
        y += row_h


def _row_cells(style: str, phase: str, r: dict, miss: set) -> dict:
    """column key -> list of (printed_text, [field tuples]); field tuple = (fname,status,value,numeric,unit,printed,printed_unit,canonical)."""
    def is_miss(col: str) -> bool:
        return f"{phase}.{col}" in miss

    def one(fname, value, nd, unit, col, printed_fmt=None, *, mph=False):
        if value is None:
            return ("-", [(fname, "not_applicable", None, None, unit, None, None, None)])
        if is_miss(col):
            return ("--", [(fname, "missing", None, None, unit, None, None, None)])
        if mph:
            t = _fmt(value / KMH_PER_MPH, 1)
            return (t, [(fname, "present", t, float(t), "mph", t, "mph", float(value))])
        t = printed_fmt(value) if printed_fmt else _fmt(value, nd)
        return (t, [(fname, "present", t, float(t), unit, t, unit, float(value))])

    def simple_str(fname, text, unit=None):
        return (text, [(fname, "present", text, None, unit, text, unit, None)])

    out: dict = {}
    out["total_time"] = [simple_str("total_time", r["total_time"])]
    out["stage_time"] = ([simple_str("stage_time", r["stage_time"])] if r["stage_time"] != "-"
                         else [("-", [("stage_time", "not_applicable", None, None, None, None, None, None)])])
    out["speed_kmh"] = [one("speed_kmh", r["speed_kmh"], 1, "km/h", "speed_kmh", mph=(style == "beta"))]
    out["grade_pct"] = [one("grade_pct", r["grade_pct"], 0, "%", "grade_pct", printed_fmt=lambda v: str(int(v)))]
    out["hr"] = [one("hr_bpm", r["heart_rate_bpm"], 0, "bpm", "hr", printed_fmt=lambda v: str(int(v)))]
    out["mets"] = [one("mets", r["mets"], 1, "METs", "mets")]
    for k in ("st_ii_mm", "st_v1_mm", "st_v5_mm"):
        out[k] = [one(k, r[k.replace("_mm", "").replace("st_", "st_level_lead_") + "_mm"], 1, "mm", k)]
    s, d = r["bp_systolic"], r["bp_diastolic"]
    miss_s = ("bp_sys", "missing", None, None, "mmHg", None, None, None)
    miss_d = ("bp_dia", "missing", None, None, "mmHg", None, None, None)
    ok_s = ("bp_sys", "present", str(s), float(s), "mmHg", str(s), "mmHg", float(s))
    ok_d = ("bp_dia", "present", str(d), float(d), "mmHg", str(d), "mmHg", float(d))
    if is_miss("bp"):
        out["bp"] = [("--", [miss_s, miss_d])]
        out["bp_sys"], out["bp_dia"] = [("--", [miss_s])], [("--", [miss_d])]
    else:
        out["bp"] = [(f"{s}/{d}", [ok_s, ok_d])]
        out["bp_sys"], out["bp_dia"] = [(str(s), [ok_s])], [(str(d), [ok_d])]
    if style == "gamma":      # combined cells: a missing member makes the whole cell print "--"
        sp, gr = r["speed_kmh"], r["grade_pct"]
        if sp is None:
            out["spd_grd"] = [("-", [("speed_kmh", "not_applicable", None, None, "km/h", None, None, None),
                                     ("grade_pct", "not_applicable", None, None, "%", None, None, None)])]
        elif is_miss("speed_kmh") or is_miss("grade_pct"):
            out["spd_grd"] = [("--", [("speed_kmh", "missing", None, None, "km/h", None, None, None),
                                      ("grade_pct", "missing", None, None, "%", None, None, None)])]
        else:
            a, b = _fmt(sp, 1), str(int(gr))
            out["spd_grd"] = [(f"{a}/{b}", [("speed_kmh", "present", a, float(a), "km/h", a, "km/h", float(sp)),
                                            ("grade_pct", "present", b, float(b), "%", b, "%", float(gr))])]
        vals = [r["st_level_lead_ii_mm"], r["st_level_lead_v1_mm"], r["st_level_lead_v5_mm"]]
        names = ("st_ii_mm", "st_v1_mm", "st_v5_mm")
        if any(is_miss(n) for n in names):
            out["st_combo"] = [("--", [(n, "missing", None, None, "mm", None, None, None) for n in names])]
        else:
            ts = [_fmt(v, 1) for v in vals]
            out["st_combo"] = [(" / ".join(ts), [(n, "present", t, float(t), "mm", t, "mm", float(v))
                                                  for n, t, v in zip(names, ts, vals)])]
    return out


if __name__ == "__main__":  # pragma: no cover - manual: write SYNTHETIC samples to a NEW directory
    import argparse
    import json

    ap = argparse.ArgumentParser(description="write synthetic CTMT report samples (never overwrites)")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=False)
    for st in STYLES:
        rep = make_report(style=st, seed=1)
        sr.write_bytes_safely(out / f"ctmt_{st}.pdf", rep.pdf_bytes())
        sr.write_bytes_safely(out / f"ctmt_{st}.truth.json", json.dumps(rep.truth.to_json_dict(), default=str).encode())
    print(f"wrote synthetic samples to {out}")
