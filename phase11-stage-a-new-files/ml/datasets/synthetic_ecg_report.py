"""Synthetic 12-lead ECG *report* generator with EXACT ground truth (Phase 11, Stage A).

Purpose: give the extraction engine (Stage B) and its evaluation harness known-answer inputs. A report is rendered from a
known numerical signal, a known layout, a known paper speed / gain and a known grid, and the generator returns everything
needed to score an extractor: the reference samples per lead and window, panel geometry, the true calibration, which
information the page actually PRINTS (so "unknown calibration" can be tested honestly), and any degradation applied.

What this is NOT:
* Not clinical data. The morphology is a crude parametric template (sum of Gaussians) with plausible but arbitrary
  per-lead amplitudes. It must never be used to train or evaluate a clinical model, and success on it must never be
  reported as real-world or clinical accuracy.
* Not real patient data. No identifiers are ever real; optional PHI-LIKE lines are obviously fake and exist only to test
  that downstream code does not store them.

Dependencies: numpy + Pillow only (via ``synthetic_render``). Deterministic for a given seed.
"""
from __future__ import annotations

import io
import math
from dataclasses import asdict, dataclass, field

import numpy as np
import synthetic_render as sr
from PIL import Image, ImageFilter

GENERATOR_VERSION = "1.0"
STANDARD_LEADS = ("I", "II", "III", "aVR", "aVL", "aVF", "V1", "V2", "V3", "V4", "V5", "V6")
SYNTHETIC_NOTICE = "SYNTHETIC TEST FIXTURE - NOT A REAL RECORD - NOT FOR CLINICAL USE"


# ===================================================================================================== known signals
@dataclass(frozen=True)
class SignalSpec:
    hr_bpm: float = 72.0
    duration_s: float = 12.0
    fs_hz: int = 500
    seed: int = 0
    rr_variability: float = 0.0       # std of RR as a fraction of the mean RR (0 = perfectly regular)
    amplitude_scale: float = 1.0
    st_shift_mv: float = 0.0          # constant ST-segment shift added to every lead (known-value tests; NOT clinical)
    baseline_wander_mv: float = 0.0   # slow sinusoidal drift amplitude, included in the reference
    wander_hz: float = 0.25
    noise_mv: float = 0.0             # white noise included in the reference (0 = clean)


# (P, Q, R, S, T) amplitudes in mV for the independent leads; arbitrary but plausible, NOT clinical.
_TEMPLATES = {
    "I": (0.08, -0.05, 0.65, -0.10, 0.20),
    "II": (0.12, -0.07, 1.05, -0.15, 0.30),
    "V1": (0.06, 0.0, 0.20, -0.85, -0.10),
    "V2": (0.07, 0.0, 0.45, -1.10, 0.35),
    "V3": (0.07, -0.03, 0.70, -0.80, 0.40),
    "V4": (0.08, -0.05, 1.10, -0.40, 0.40),
    "V5": (0.09, -0.06, 1.25, -0.20, 0.35),
    "V6": (0.08, -0.05, 1.00, -0.12, 0.28),
}
# wave centre (s relative to R) and width (s)
_WAVES = ((-0.16, 0.025), (-0.028, 0.010), (0.0, 0.011), (0.028, 0.011), (0.26, 0.045))


@dataclass(frozen=True)
class SyntheticSignals:
    spec: SignalSpec
    fs_hz: int
    duration_s: float
    signals_mv: dict               # lead -> float64 ndarray (mV)
    r_peak_times_s: np.ndarray     # true R-peak times (s)
    kind: str = "synthetic"

    @property
    def n_samples(self) -> int:
        return int(round(self.duration_s * self.fs_hz))

    def window(self, lead: str, t0: float, t1: float) -> np.ndarray:
        i0, i1 = int(round(t0 * self.fs_hz)), int(round(t1 * self.fs_hz))
        return self.signals_mv[lead][i0:i1]


def generate_signals(spec: SignalSpec = SignalSpec()) -> SyntheticSignals:
    """Twelve physically consistent leads: I, II and V1-V6 are generated, III/aVR/aVL/aVF are DERIVED (Einthoven /
    Goldberger), so ``III = II - I``, ``aVR = -(I+II)/2`` etc. hold exactly in the reference."""
    if not (20 <= spec.hr_bpm <= 220) or spec.fs_hz < 100 or spec.duration_s <= 0:
        raise ValueError("unreasonable SignalSpec")
    rng = np.random.default_rng(spec.seed)
    n = int(round(spec.duration_s * spec.fs_hz))
    t = np.arange(n) / spec.fs_hz
    rr = 60.0 / spec.hr_bpm
    beats, tb = [], 0.4
    while tb < spec.duration_s - 0.5:
        beats.append(tb)
        tb += rr * (1.0 + (rng.normal(0.0, spec.rr_variability) if spec.rr_variability else 0.0))
    r_times = np.asarray(beats)

    sig: dict[str, np.ndarray] = {}
    for lead, amps in _TEMPLATES.items():
        y = np.zeros(n)
        for tr in r_times:
            m = (t > tr - 0.5) & (t < tr + 0.7)
            dt = t[m] - tr
            for a, (c, w) in zip(amps, _WAVES):
                y[m] += a * spec.amplitude_scale * np.exp(-((dt - c) ** 2) / (2 * w * w))
            if spec.st_shift_mv:   # raised-cosine plateau from J-point to T onset
                s = (dt > 0.05) & (dt < 0.18)
                idx = np.nonzero(m)[0][s]
                y[idx] += spec.st_shift_mv * 0.5 * (1 - np.cos(2 * np.pi * (dt[s] - 0.05) / 0.13))
        if spec.baseline_wander_mv:
            y += spec.baseline_wander_mv * np.sin(2 * np.pi * spec.wander_hz * t + rng.uniform(0, 2 * np.pi))
        if spec.noise_mv:
            y += rng.normal(0.0, spec.noise_mv, n)
        sig[lead] = y
    i_, ii = sig["I"], sig["II"]
    sig["III"] = ii - i_
    sig["aVR"] = -(i_ + ii) / 2.0
    sig["aVL"] = i_ - ii / 2.0
    sig["aVF"] = ii - i_ / 2.0
    ordered = {k: np.asarray(sig[k], dtype=np.float64) for k in STANDARD_LEADS}
    return SyntheticSignals(spec, spec.fs_hz, spec.duration_s, ordered, r_times)


# ======================================================================================================= layouts / paper
@dataclass(frozen=True)
class Layout:
    name: str
    grid: tuple            # rows x cols of lead names
    rhythm_lead: str | None = None


LAYOUTS = {
    "3x4_rhythm": Layout("3x4_rhythm", (("I", "aVR", "V1", "V4"), ("II", "aVL", "V2", "V5"), ("III", "aVF", "V3", "V6")), "II"),
    "3x4": Layout("3x4", (("I", "aVR", "V1", "V4"), ("II", "aVL", "V2", "V5"), ("III", "aVF", "V3", "V6"))),
    "6x2": Layout("6x2", (("I", "V1"), ("II", "V2"), ("III", "V3"), ("aVR", "V4"), ("aVL", "V5"), ("aVF", "V6"))),
    "12x1": Layout("12x1", tuple((lead,) for lead in STANDARD_LEADS)),
}


@dataclass(frozen=True)
class PaperStyle:
    name: str
    fine: sr.Color
    bold: sr.Color
    trace: sr.Color = (0, 0, 0)
    background: sr.Color = (255, 255, 255)


PAPER_STYLES = {
    "pink": PaperStyle("pink", (255, 214, 214), (250, 170, 170)),
    "gray": PaperStyle("gray", (222, 222, 222), (170, 170, 170)),
    "green": PaperStyle("green", (205, 235, 205), (150, 210, 150)),
    "blue_on_blue": PaperStyle("blue_on_blue", (214, 226, 255), (165, 190, 240), trace=(0, 0, 110)),
}


@dataclass(frozen=True)
class PageSpec:
    width_mm: float = 297.0     # A4 landscape
    height_mm: float = 210.0
    margin_mm: float = 10.0
    header_mm: float = 28.0
    gutter_mm: float = 12.0     # left gutter holding the calibration pulse


@dataclass(frozen=True)
class Degradation:
    kind: str                  # rotate | blur | noise | jpeg | contrast
    value: float = 0.0
    seed: int = 0


# =========================================================================================================== truth
@dataclass
class PanelTruth:
    lead: str
    kind: str                  # standard | rhythm
    row: int
    col: int
    present: bool              # a trace was drawn
    labelled: bool             # the lead name is printed
    t_start_s: float
    t_end_s: float
    sample_start: int
    sample_end: int
    baseline_y_mm: float
    x_start_mm: float
    x_end_mm: float
    cell_mm: tuple             # (x0, y0, x1, y1) of the panel's nominal cell
    trace_extent_mm: tuple | None
    overflow_top_mm: float
    overflow_bottom_mm: float
    label_bbox_mm: tuple | None
    breaks_s: list = field(default_factory=list)


@dataclass
class EcgGroundTruth:
    generator_version: str
    is_synthetic: bool
    seed: int
    layout: str
    page_mm: tuple
    dpi: int
    px_per_mm: float
    image_size_px: tuple
    paper_speed_mm_s: float
    gain_mm_per_mV: float
    calibration_text_printed: bool
    printed_calibration_text: str | None
    calibration_pulse_drawn: bool
    pulse_boxes_mm: list
    grid_drawn: bool
    grid_fine_mm: float
    grid_bold_mm: float
    paper_style: str
    fs_hz: int
    signal_spec: dict
    panels: list
    header_lines: list
    phi_like_lines: list
    omitted_leads: list
    degradations: list
    affine_original_to_image: list       # 2x3, maps original-render pixel coords -> final image pixel coords
    notice: str = SYNTHETIC_NOTICE
    header_size_mm: float = 3.2

    def to_json_dict(self) -> dict:
        return asdict(self)

    def panel(self, lead: str, kind: str | None = None) -> PanelTruth:
        for p in self.panels:
            if p.lead == lead and (kind is None or p.kind == kind):
                return p
        raise KeyError(lead)


@dataclass
class SyntheticEcgReport:
    image: Image.Image
    truth: EcgGroundTruth
    signals: SyntheticSignals
    scene: sr.Scene

    def png_bytes(self) -> bytes:
        b = io.BytesIO()
        self.image.save(b, "PNG")
        return b.getvalue()

    def pdf_bytes(self, *, vector: bool = False, jpeg: bool = False, jpeg_quality: int = 85) -> bytes:
        """vector=True: real path/text objects, exact, NO degradations. Otherwise the (possibly degraded) raster is embedded."""
        if vector:
            if self.truth.degradations:
                raise ValueError("a vector PDF cannot carry raster degradations")
            return sr.build_pdf([sr.scene_to_pdf_page(self.scene)])
        return sr.build_pdf([sr.raster_pdf_page(self.image, self.truth.dpi, jpeg=jpeg, jpeg_quality=jpeg_quality)])

    def reference(self, lead: str, kind: str | None = None) -> np.ndarray:
        """Exact reference samples (mV) printed in this lead's panel."""
        p = self.truth.panel(lead, kind)
        return self.signals.signals_mv[lead][p.sample_start:p.sample_end]


# ======================================================================================================== scene build
def required_duration_s(layout: Layout, page: PageSpec, speed_mm_s: float) -> float:
    usable = page.width_mm - 2 * page.margin_mm - page.gutter_mm
    return usable / speed_mm_s


def make_report(
    *,
    layout: str = "3x4_rhythm",
    signals: SyntheticSignals | None = None,
    signal_spec: SignalSpec | None = None,
    paper_speed_mm_s: float = 25.0,
    gain_mm_per_mV: float = 10.0,
    paper: str = "pink",
    dpi: int = 200,
    page: PageSpec = PageSpec(),
    label_leads: bool = True,
    print_calibration_text: bool = True,
    calibration_pulse: bool = True,
    draw_grid: bool = True,
    column_separators: bool = True,
    omit_leads: tuple = (),
    trace_breaks: dict | None = None,
    phi_like_lines: bool = False,
    degradations: tuple = (),
    trace_width_mm: float = 0.30,
    header_size_mm: float = 3.2,
) -> SyntheticEcgReport:
    """Render one synthetic ECG page and return image + exact ground truth.

    ``print_calibration_text=False`` and ``calibration_pulse=False`` produce a page whose speed/gain CANNOT be read from
    its content (only the grid, if drawn): the truth still records the real values, so a correct extractor must report
    the calibration as unknown/uncalibrated rather than guess.
    """
    if not (0 < paper_speed_mm_s <= 100 and 0 < gain_mm_per_mV <= 50):
        raise ValueError("unreasonable speed/gain")
    if layout not in LAYOUTS or paper not in PAPER_STYLES:
        raise ValueError(f"unknown layout/paper: {layout!r}/{paper!r}")
    if not (2.0 <= header_size_mm <= 6.0):
        raise ValueError("header_size_mm must be within 2..6 (6 mm is ~17 pt)")
    lay = LAYOUTS[layout]
    style = PAPER_STYLES[paper]
    need = required_duration_s(lay, page, paper_speed_mm_s)
    if signals is None:
        base = signal_spec or SignalSpec()
        if base.duration_s < need:
            base = SignalSpec(**{**asdict(base), "duration_s": math.ceil(need) + 0.5})
        signals = generate_signals(base)
    if signals.duration_s + 1e-9 < need:
        raise ValueError(f"signal too short: {signals.duration_s:.2f}s < {need:.2f}s required by layout/speed")
    unknown = [l for l in omit_leads if l not in STANDARD_LEADS]
    if unknown:
        raise ValueError(f"unknown leads {unknown}")
    breaks = {k: list(v) for k, v in (trace_breaks or {}).items()}

    W, H = page.width_mm, page.height_mm
    scene = sr.Scene(W, H, style.background)
    ppm = dpi / sr.MM_PER_INCH

    # ---- paper grid (1 mm fine, 5 mm bold), origin at the page corner
    if draw_grid:
        for kx in range(int(W) + 1):
            scene.add(sr.Line(((float(kx), 0.0), (float(kx), H)), style.bold if kx % 5 == 0 else style.fine,
                              0.25 if kx % 5 == 0 else 0.12))
        for ky in range(int(H) + 1):
            scene.add(sr.Line(((0.0, float(ky)), (W, float(ky))), style.bold if ky % 5 == 0 else style.fine,
                              0.25 if ky % 5 == 0 else 0.12))

    # ---- header text
    header_lines = [SYNTHETIC_NOTICE, "Synthetic ID: SYN-ECG-0001"]
    cal_text = f"{paper_speed_mm_s:g} mm/s  {gain_mm_per_mV:g} mm/mV  0.05-150 Hz"
    if print_calibration_text:
        header_lines.append(cal_text)
    phi_lines: list[str] = []
    if phi_like_lines:
        phi_lines = ["Name: TEST SUBJECT SYNTHETIC", "DOB: 01/01/1900", "MRN: 0000000"]
        header_lines += phi_lines
    y = page.margin_mm + 4.0
    for i, line in enumerate(header_lines):
        scene.add(sr.Text(page.margin_mm + page.gutter_mm, y + i * header_size_mm * 1.25, line, header_size_mm, style.trace, bold=(i == 0)))
    hr_line = f"HR: {signals.spec.hr_bpm:g} bpm"
    scene.add(sr.Text(W - page.margin_mm - 40, page.margin_mm + 4.0, hr_line, 3.4, style.trace))
    header_lines.append(hr_line)

    # ---- geometry
    x_sig0 = page.margin_mm + page.gutter_mm
    x_sig1 = W - page.margin_mm
    usable_w = x_sig1 - x_sig0
    top = page.margin_mm + page.header_mm
    bottom = H - page.margin_mm
    n_rows = len(lay.grid) + (1 if lay.rhythm_lead else 0)
    row_h = (bottom - top) / n_rows
    n_cols = len(lay.grid[0])
    col_w = usable_w / n_cols
    col_dur = col_w / paper_speed_mm_s
    fs = signals.fs_hz

    panels: list[PanelTruth] = []
    pulse_boxes: list = []

    def baseline_for(row: int) -> float:
        return float(round(top + (row + 0.5) * row_h))   # integer mm so the baseline lies on a grid line

    def add_panel(lead: str, kind: str, row: int, col: int, x0: float, x1: float, t0: float, t1: float) -> None:
        base_y = baseline_for(row)
        present = lead not in omit_leads
        sample0, sample1 = int(round(t0 * fs)), int(round(t1 * fs))
        extent = None
        over_top = over_bot = 0.0
        pbreaks = sorted(breaks.get(lead, []))
        if present:
            v = signals.signals_mv[lead][sample0:sample1]
            t = np.arange(sample0, sample1) / fs
            xs = x0 + (t - t0) * paper_speed_mm_s
            ys = base_y - v * gain_mm_per_mV
            keep = np.ones(len(t), bool)
            for b0, b1 in pbreaks:
                keep &= ~((t >= b0) & (t < b1))
            runs, cur = [], []
            for i in range(len(t)):                       # split into continuous runs at breaks
                if keep[i]:
                    cur.append((float(xs[i]), float(ys[i])))
                elif cur:
                    runs.append(cur)
                    cur = []
            if cur:
                runs.append(cur)
            for r in runs:
                scene.add(sr.Line(tuple(r), style.trace, trace_width_mm))
            kx = xs[keep]
            ky = ys[keep]
            if len(kx):
                extent = (float(kx.min()), float(ky.min()), float(kx.max()), float(ky.max()))
                cell_top, cell_bot = top + row * row_h, top + (row + 1) * row_h
                over_top = float(max(0.0, cell_top - ky.min()))
                over_bot = float(max(0.0, ky.max() - cell_bot))
        label_bbox = None
        if label_leads:
            lw = sr.text_width_mm(lead, 3.2, True)
            lx, ly = x0 + 1.0, top + row * row_h + 4.2
            scene.add(sr.Text(lx, ly, lead, 3.2, style.trace, bold=True))
            label_bbox = (lx, ly - 3.2, lx + lw, ly + 0.8)
        panels.append(PanelTruth(
            lead=lead, kind=kind, row=row, col=col, present=present, labelled=bool(label_leads),
            t_start_s=t0, t_end_s=t1, sample_start=sample0, sample_end=sample1, baseline_y_mm=base_y,
            x_start_mm=x0, x_end_mm=x1, cell_mm=(x0, top + row * row_h, x1, top + (row + 1) * row_h),
            trace_extent_mm=extent, overflow_top_mm=over_top, overflow_bottom_mm=over_bot,
            label_bbox_mm=label_bbox, breaks_s=[list(b) for b in pbreaks],
        ))

    for r, row_leads in enumerate(lay.grid):
        for c, lead in enumerate(row_leads):
            x0 = x_sig0 + c * col_w
            t0 = c * col_dur if layout in ("3x4", "3x4_rhythm", "6x2") else 0.0   # columns are consecutive windows
            add_panel(lead, "standard", r, c, x0, x0 + col_w, t0, t0 + col_dur)
    if lay.rhythm_lead:
        add_panel(lay.rhythm_lead, "rhythm", len(lay.grid), 0, x_sig0, x_sig1, 0.0, usable_w / paper_speed_mm_s)

    # ---- column separators (small ticks at lead-block boundaries) and calibration pulses
    if column_separators and n_cols > 1:
        for c in range(1, n_cols):
            xs_ = x_sig0 + c * col_w
            for r in range(len(lay.grid)):
                by = baseline_for(r)
                scene.add(sr.Line(((xs_, by - 2.0), (xs_, by + 2.0)), style.trace, 0.25))
    if calibration_pulse:
        pw = 0.2 * paper_speed_mm_s                       # 0.2 s wide (5 mm at 25 mm/s)
        for r in range(n_rows):
            by = baseline_for(r)
            x0 = page.margin_mm + 1.0
            x1 = min(x0 + pw, x_sig0 - 1.0)
            h = 1.0 * gain_mm_per_mV                       # 1 mV tall
            scene.add(sr.Line(((x0 - 1.0, by), (x0, by), (x0, by - h), (x1, by - h), (x1, by), (x1 + 1.0, by)),
                              style.trace, trace_width_mm))
            pulse_boxes.append((x0, by - h, x1, by))

    # ---- rasterise and apply degradations
    base_img = sr.render_raster(scene, dpi)
    img, affine = _apply_degradations(base_img, degradations, style.background)

    truth = EcgGroundTruth(
        generator_version=GENERATOR_VERSION, is_synthetic=True, seed=signals.spec.seed, layout=layout,
        page_mm=(W, H), dpi=dpi, px_per_mm=ppm, image_size_px=(img.width, img.height),
        paper_speed_mm_s=paper_speed_mm_s, gain_mm_per_mV=gain_mm_per_mV,
        calibration_text_printed=bool(print_calibration_text),
        printed_calibration_text=cal_text if print_calibration_text else None,
        calibration_pulse_drawn=bool(calibration_pulse), pulse_boxes_mm=pulse_boxes, grid_drawn=bool(draw_grid),
        grid_fine_mm=1.0, grid_bold_mm=5.0, paper_style=style.name, fs_hz=fs, signal_spec=asdict(signals.spec),
        panels=panels, header_lines=header_lines, phi_like_lines=phi_lines, omitted_leads=list(omit_leads),
        degradations=[asdict(d) for d in degradations], affine_original_to_image=affine, header_size_mm=header_size_mm,
    )
    return SyntheticEcgReport(img, truth, signals, scene)


# ============================================================================================================ degrade
def _apply_degradations(img: Image.Image, specs: tuple, bg: sr.Color):
    affine = [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]]
    for d in specs:
        if d.kind == "rotate":
            a = math.radians(d.value)
            cx, cy = img.width / 2.0, img.height / 2.0
            img = img.rotate(d.value, resample=Image.BICUBIC, expand=False, fillcolor=bg)
            ca, sa = math.cos(a), math.sin(a)
            # PIL rotates counter-clockwise (visually, y down): x' = cx + dx*cos + dy*sin ; y' = cy - dx*sin + dy*cos
            rot = [[ca, sa, cx - ca * cx - sa * cy], [-sa, ca, cy + sa * cx - ca * cy]]
            affine = _compose(rot, affine)
        elif d.kind == "blur":
            img = img.filter(ImageFilter.GaussianBlur(radius=d.value))
        elif d.kind == "noise":
            rng = np.random.default_rng(d.seed)
            arr = np.asarray(img).astype(np.float32)
            arr += rng.normal(0.0, d.value, arr.shape[:2])[..., None]
            img = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))
        elif d.kind == "jpeg":
            b = io.BytesIO()
            img.save(b, "JPEG", quality=int(d.value))
            img = Image.open(io.BytesIO(b.getvalue())).convert("RGB")
        elif d.kind == "contrast":
            arr = np.asarray(img).astype(np.float32)
            arr = 255 - (255 - arr) * float(d.value)          # <1 fades ink/grid toward white
            img = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))
        else:
            raise ValueError(f"unknown degradation {d.kind!r}")
    return img, affine


def _compose(a, b):
    """Return a∘b for 2x3 affine matrices (apply b first, then a)."""
    A = np.vstack([np.asarray(a, float), [0, 0, 1]])
    B = np.vstack([np.asarray(b, float), [0, 0, 1]])
    return (A @ B)[:2].tolist()


def mm_to_px(truth: EcgGroundTruth, x_mm: float, y_mm: float) -> tuple:
    """Ground-truth page position (mm) -> pixel in the FINAL (possibly rotated) image."""
    x, y = x_mm * truth.px_per_mm, y_mm * truth.px_per_mm
    m = np.asarray(truth.affine_original_to_image, float)
    return float(m[0, 0] * x + m[0, 1] * y + m[0, 2]), float(m[1, 0] * x + m[1, 1] * y + m[1, 2])


def trace_points_px(report: SyntheticEcgReport, lead: str, kind: str | None = None, step: int = 1) -> np.ndarray:
    """Exact ground-truth trace positions (N x 2 array of x, y pixels) for one lead in the FINAL image, skipping samples
    inside deliberate trace breaks. Empty array for an omitted lead. Used to score extractors pixel-by-pixel."""
    tr = report.truth
    p = tr.panel(lead, kind)
    if not p.present:
        return np.zeros((0, 2))
    idx = np.arange(p.sample_start, p.sample_end, step)
    t = idx / tr.fs_hz
    keep = np.ones(len(t), bool)
    for b0, b1 in p.breaks_s:
        keep &= ~((t >= b0) & (t < b1))
    idx, t = idx[keep], t[keep]
    v = report.signals.signals_mv[lead][idx]
    x_mm = p.x_start_mm + (t - p.t_start_s) * tr.paper_speed_mm_s
    y_mm = p.baseline_y_mm - v * tr.gain_mm_per_mV
    m = np.asarray(tr.affine_original_to_image, float)
    x, y = x_mm * tr.px_per_mm, y_mm * tr.px_per_mm
    return np.column_stack([m[0, 0] * x + m[0, 1] * y + m[0, 2], m[1, 0] * x + m[1, 1] * y + m[1, 2]])


if __name__ == "__main__":  # pragma: no cover - manual: write a few SYNTHETIC samples to a NEW directory
    import argparse
    import json
    from pathlib import Path

    ap = argparse.ArgumentParser(description="write synthetic ECG report samples (never overwrites)")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=False)
    for name, kw in {"vector_3x4": dict(layout="3x4_rhythm"), "raster_6x2": dict(layout="6x2", paper="gray")}.items():
        rep = make_report(**kw)
        sr.write_bytes_safely(out / f"{name}.pdf", rep.pdf_bytes(vector=name.startswith("vector")))
        sr.write_bytes_safely(out / f"{name}.truth.json", json.dumps(rep.truth.to_json_dict(), default=str).encode())
    print(f"wrote synthetic samples to {out}")
