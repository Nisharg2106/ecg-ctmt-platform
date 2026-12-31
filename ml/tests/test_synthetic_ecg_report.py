"""Stage A tests: the synthetic 12-lead ECG report generator and its ground truth (Phase 11).

These prove the *yardstick* is right before any extractor is scored against it: the known signals obey the 12-lead
relationships, the layout/time geometry is self-consistent, and - most importantly - the ground-truth coordinates land on the
rendered trace pixels. Everything here is synthetic; passing says nothing about real-world or clinical accuracy.
"""
from __future__ import annotations

import json
import sys
from functools import lru_cache
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "datasets"))
import synthetic_ecg_report as e
import synthetic_render as sr

DPI = 150   # fast; geometry tests do not need 200


@lru_cache(maxsize=32)
def _rep(**kw):
    return e.make_report(dpi=kw.pop("dpi", DPI), **kw)


def _dark_fraction(report, lead, kind=None, radius=2, thresh=100, step=5):
    g = np.asarray(report.image.convert("L")).astype(int)
    pts = e.trace_points_px(report, lead, kind, step=step)
    if len(pts) == 0:
        return float("nan")
    ok = 0
    for x, y in pts:
        xi, yi = int(round(x)), int(round(y))
        win = g[max(0, yi - radius): yi + radius + 1, max(0, xi - radius): xi + radius + 1]
        ok += win.size > 0 and win.min() < thresh
    return ok / len(pts)


# ----------------------------------------------------------------------------------------------------- known signals
def test_twelve_lead_relationships_hold_exactly():
    s = e.generate_signals(e.SignalSpec(noise_mv=0.01, baseline_wander_mv=0.1, seed=4)).signals_mv
    assert set(s) == set(e.STANDARD_LEADS)
    assert np.allclose(s["III"], s["II"] - s["I"], atol=1e-12)
    assert np.allclose(s["aVR"], -(s["I"] + s["II"]) / 2, atol=1e-12)
    assert np.allclose(s["aVL"], s["I"] - s["II"] / 2, atol=1e-12)
    assert np.allclose(s["aVF"], s["II"] - s["I"] / 2, atol=1e-12)
    assert np.allclose(s["I"] + s["III"], s["II"], atol=1e-12)   # Einthoven


def test_deterministic_per_seed_and_seed_sensitive():
    a = e.generate_signals(e.SignalSpec(seed=1, rr_variability=0.05, noise_mv=0.02))
    b = e.generate_signals(e.SignalSpec(seed=1, rr_variability=0.05, noise_mv=0.02))
    c = e.generate_signals(e.SignalSpec(seed=2, rr_variability=0.05, noise_mv=0.02))
    assert all(np.array_equal(a.signals_mv[k], b.signals_mv[k]) for k in e.STANDARD_LEADS)
    assert not np.array_equal(a.signals_mv["II"], c.signals_mv["II"])


def test_r_peaks_are_where_the_truth_says():
    sg = e.generate_signals(e.SignalSpec(hr_bpm=75, rr_variability=0.03, seed=9))
    ii = sg.signals_mv["II"]
    for tr in sg.r_peak_times_s:
        i0, i1 = int((tr - 0.03) * sg.fs_hz), int((tr + 0.03) * sg.fs_hz)
        assert abs(i0 + int(np.argmax(ii[i0:i1])) - tr * sg.fs_hz) <= 2          # within 4 ms
    assert abs(np.mean(np.diff(sg.r_peak_times_s)) - 0.8) < 0.1


def test_known_st_shift_is_exactly_what_was_requested():
    base = e.generate_signals(e.SignalSpec(seed=0)).signals_mv["V5"]
    shifted = e.generate_signals(e.SignalSpec(seed=0, st_shift_mv=0.2)).signals_mv["V5"]
    d = shifted - base
    assert abs(d.max() - 0.2) < 1e-3 and d.min() >= -1e-12
    assert abs(d[int(0.4 * 500)]) < 1e-12        # nothing at the R peak


def test_unreasonable_specs_are_rejected():
    for bad in (e.SignalSpec(hr_bpm=5), e.SignalSpec(fs_hz=50), e.SignalSpec(duration_s=0)):
        with pytest.raises(ValueError):
            e.generate_signals(bad)


# -------------------------------------------------------------------------------------------------- layout / geometry
@pytest.mark.parametrize("layout,n_panels", [("3x4_rhythm", 13), ("3x4", 12), ("6x2", 12), ("12x1", 12)])
def test_every_standard_lead_appears_exactly_once(layout, n_panels):
    t = _rep(layout=layout).truth
    standard = [p.lead for p in t.panels if p.kind == "standard"]
    assert sorted(standard) == sorted(e.STANDARD_LEADS) and len(t.panels) == n_panels


def test_column_windows_are_consecutive_and_rhythm_spans_the_page():
    t = _rep(layout="3x4_rhythm").truth
    cols = {}
    for p in t.panels:
        if p.kind == "standard":
            cols.setdefault(p.col, set()).add((round(p.t_start_s, 6), round(p.t_end_s, 6)))
    assert all(len(v) == 1 for v in cols.values())                          # simultaneous within a column
    wins = [next(iter(cols[c])) for c in sorted(cols)]
    assert all(abs(wins[i][1] - wins[i + 1][0]) < 1e-9 for i in range(3)) and wins[0][0] == 0.0
    r = t.panel("II", "rhythm")
    assert r.t_start_s == 0.0 and abs((r.t_end_s - r.t_start_s) - (r.x_end_mm - r.x_start_mm) / t.paper_speed_mm_s) < 1e-9


@pytest.mark.parametrize("speed", [25.0, 50.0])
def test_time_axis_follows_paper_speed(speed):
    t = _rep(paper_speed_mm_s=speed).truth
    for p in t.panels:
        assert abs((p.t_end_s - p.t_start_s) * speed - (p.x_end_mm - p.x_start_mm)) < 1e-6
    assert t.paper_speed_mm_s == speed


def test_baselines_sit_on_whole_mm_grid_lines():
    for p in _rep().truth.panels:
        assert p.baseline_y_mm == round(p.baseline_y_mm)


def test_too_short_signal_and_bad_parameters_are_refused():
    short = e.generate_signals(e.SignalSpec(duration_s=3.0))
    with pytest.raises(ValueError, match="too short"):
        e.make_report(signals=short)
    for kw in ({"paper_speed_mm_s": 0}, {"gain_mm_per_mV": 99}, {"omit_leads": ("X9",)}, {"layout": "nope"}, {"paper": "nope"}):
        with pytest.raises(ValueError):
            e.make_report(dpi=100, **kw)
    with pytest.raises(ValueError):
        sr.render_raster(sr.Scene(100, 100), dpi=20)


# ----------------------------------------------------------- ground truth lands on the rendered pixels (the key check)
@pytest.mark.parametrize("layout", ["3x4_rhythm", "6x2", "12x1"])
@pytest.mark.parametrize("paper", ["pink", "gray", "green", "blue_on_blue"])
def test_truth_trace_positions_are_dark_pixels_for_all_leads(layout, paper):
    rep = _rep(layout=layout, paper=paper)
    for lead in e.STANDARD_LEADS:
        assert _dark_fraction(rep, lead, "standard") >= 0.98, (layout, paper, lead)


@pytest.mark.parametrize("speed,gain", [(25.0, 5.0), (25.0, 20.0), (50.0, 10.0), (12.5, 10.0)])
def test_truth_holds_for_other_speeds_and_gains(speed, gain):
    rep = _rep(paper_speed_mm_s=speed, gain_mm_per_mV=gain)
    assert all(_dark_fraction(rep, l, "standard") >= 0.97 for l in ("I", "V2", "V5"))
    assert _dark_fraction(rep, "II", "rhythm") >= 0.97


def test_grid_lines_are_where_the_truth_says_and_bold_is_darker():
    rep = _rep(paper="pink", dpi=200, print_calibration_text=False)
    g = np.asarray(rep.image.convert("RGB")).astype(int)
    t, ppm = rep.truth, rep.truth.px_per_mm
    y = int(round(1.5 * ppm))                     # above everything: grid only
    line = g[y, :, 1]                             # green channel carries the pink grid contrast
    fine_ks = [k for k in range(2, 290) if k % 5]
    fine_hits = sum(line[int(round(k * ppm))] < line[int(round((k + 0.5) * ppm))] for k in fine_ks)
    assert fine_hits / len(fine_ks) > 0.95
    bold = np.mean([line[int(round(k * ppm))] for k in range(5, 290, 5)])
    fine = np.mean([line[int(round(k * ppm))] for k in fine_ks])
    assert bold < fine - 5                         # bold lines are darker than fine lines
    assert t.grid_fine_mm == 1.0 and t.grid_bold_mm == 5.0


def test_calibration_pulse_matches_gain_and_speed():
    rep = _rep(gain_mm_per_mV=10.0, paper_speed_mm_s=25.0)
    t = rep.truth
    assert t.calibration_pulse_drawn and len(t.pulse_boxes_mm) == 4
    g = np.asarray(rep.image.convert("L")).astype(int)
    for x0, y0, x1, y1 in t.pulse_boxes_mm:
        assert abs((y1 - y0) - 10.0) < 1e-9 and abs((x1 - x0) - 5.0) < 1e-9          # 1 mV tall, 0.2 s wide
        px, py = int(round((x0 + (x1 - x0) / 2) * t.px_per_mm)), int(round(y0 * t.px_per_mm))
        assert g[py - 2: py + 3, px - 2: px + 3].min() < 100


# --------------------------------------------------------------------------------- honesty about what the page prints
def test_unknown_calibration_pages_print_nothing_that_reveals_speed_or_gain():
    rep = _rep(print_calibration_text=False, calibration_pulse=False, dpi=100)
    t = rep.truth
    assert t.calibration_text_printed is False and t.printed_calibration_text is None
    assert t.calibration_pulse_drawn is False and t.pulse_boxes_mm == []
    assert not any("mm/s" in l or "mm/mV" in l for l in t.header_lines)
    assert t.paper_speed_mm_s == 25.0 and t.gain_mm_per_mV == 10.0     # the TRUTH is still known to the test only


def test_calibration_text_is_printed_when_requested():
    t = _rep(paper_speed_mm_s=50.0, gain_mm_per_mV=20.0, dpi=100).truth
    assert t.printed_calibration_text.startswith("50 mm/s  20 mm/mV") and t.calibration_text_printed


def test_no_grid_scenario():
    rep = _rep(draw_grid=False, dpi=100)
    assert rep.truth.grid_drawn is False
    g = np.asarray(rep.image.convert("RGB")).astype(int)
    assert (g[20:60, 20:60] == 255).all()                              # blank paper where the grid would be


# -------------------------------------------------------------------------------------------- degradations and defects
def test_omitted_lead_has_no_trace_but_truth_still_lists_the_panel():
    rep = _rep(omit_leads=("V3",))
    p = rep.truth.panel("V3")
    assert p.present is False and p.trace_extent_mm is None and rep.truth.omitted_leads == ["V3"]
    assert len(e.trace_points_px(rep, "V3")) == 0
    g = np.asarray(rep.image.convert("L")).astype(int)
    x0, x1 = int((p.x_start_mm + 8) * rep.truth.px_per_mm), int((p.x_end_mm - 2) * rep.truth.px_per_mm)
    y0, y1 = int((p.baseline_y_mm - 8) * rep.truth.px_per_mm), int((p.baseline_y_mm + 8) * rep.truth.px_per_mm)
    assert g[y0:y1, x0:x1].min() > 100                                  # nothing dark in the empty panel


def test_trace_breaks_leave_a_real_gap():
    rep = e.make_report(dpi=DPI, trace_breaks={"II": [(2.0, 2.4)]})   # dict argument: not cacheable
    p = rep.truth.panel("II", "rhythm")
    assert p.breaks_s == [[2.0, 2.4]]
    assert _dark_fraction(rep, "II", "rhythm") >= 0.98                  # points exclude the gap
    g = np.asarray(rep.image.convert("L")).astype(int)
    t = rep.truth
    xa = int((p.x_start_mm + (2.1 - p.t_start_s) * t.paper_speed_mm_s) * t.px_per_mm)
    xb = int((p.x_start_mm + (2.3 - p.t_start_s) * t.paper_speed_mm_s) * t.px_per_mm)
    ya, yb = int((p.baseline_y_mm - 25) * t.px_per_mm), int((p.baseline_y_mm + 25) * t.px_per_mm)
    assert g[ya:yb, xa:xb].min() > 100                                  # no trace pixels inside the gap


def test_high_gain_overflow_is_recorded_not_hidden():
    low = _rep(gain_mm_per_mV=10.0).truth
    high = _rep(gain_mm_per_mV=40.0).truth
    assert max(p.overflow_top_mm + p.overflow_bottom_mm for p in low.panels) == 0.0
    assert max(p.overflow_top_mm + p.overflow_bottom_mm for p in high.panels) > 5.0


@pytest.mark.parametrize("angle", [2.0, -3.0])
def test_rotation_affine_maps_truth_onto_the_rotated_trace(angle):
    rep = _rep(degradations=(e.Degradation("rotate", angle),))
    assert rep.truth.affine_original_to_image != [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]]
    for lead in ("II", "V5", "aVR"):
        assert _dark_fraction(rep, lead, "standard", radius=3, thresh=140) >= 0.93, (angle, lead)


def test_blur_noise_jpeg_contrast_are_recorded_and_applied():
    clean = _rep(dpi=100)
    deg = e.make_report(dpi=100, degradations=(e.Degradation("blur", 1.2), e.Degradation("noise", 8.0, seed=3),
                                                 e.Degradation("jpeg", 40), e.Degradation("contrast", 0.7)))
    assert [d["kind"] for d in deg.truth.degradations] == ["blur", "noise", "jpeg", "contrast"]
    assert np.abs(np.asarray(clean.image).astype(int) - np.asarray(deg.image).astype(int)).mean() > 1.0
    with pytest.raises(ValueError):
        e.make_report(dpi=100, degradations=(e.Degradation("sepia", 1),))


def test_vector_pdf_cannot_carry_raster_degradations():
    rep = _rep(degradations=(e.Degradation("blur", 1.0),), dpi=100)
    with pytest.raises(ValueError, match="vector"):
        rep.pdf_bytes(vector=True)


# ------------------------------------------------------------------------------------------- reference / determinism
def test_reference_samples_match_the_printed_window():
    rep = _rep()
    p = rep.truth.panel("V4", "standard")
    ref = rep.reference("V4", "standard")
    assert len(ref) == p.sample_end - p.sample_start
    assert np.array_equal(ref, rep.signals.signals_mv["V4"][p.sample_start:p.sample_end])
    # rhythm strip lead II is the full-width version of the same signal
    assert np.array_equal(rep.reference("II", "rhythm")[: len(rep.reference("II", "standard"))], rep.reference("II", "standard"))


def test_rendering_is_deterministic():
    a = e.make_report(dpi=100, signal_spec=e.SignalSpec(seed=5, noise_mv=0.01))
    b = e.make_report(dpi=100, signal_spec=e.SignalSpec(seed=5, noise_mv=0.01))
    assert a.png_bytes() == b.png_bytes()


# ------------------------------------------------------------------------------------------------ safety / labelling
def test_ground_truth_is_json_serialisable_and_marked_synthetic():
    t = _rep(phi_like_lines=True, dpi=100).truth
    d = json.loads(json.dumps(t.to_json_dict()))
    assert d["is_synthetic"] is True and "NOT FOR CLINICAL USE" in d["notice"]
    assert not any(k in d for k in ("diagnosis", "label", "prediction", "probability"))


def test_phi_like_lines_are_obviously_fake_and_flagged_only_when_requested():
    assert _rep(dpi=100).truth.phi_like_lines == []
    lines = _rep(phi_like_lines=True, dpi=100).truth.phi_like_lines
    assert lines and any("SYNTHETIC" in l for l in lines) and any("1900" in l for l in lines) and any("0000000" in l for l in lines)


def test_every_page_carries_the_synthetic_notice():
    assert any("NOT A REAL RECORD" in l for l in _rep(dpi=100).truth.header_lines)


def test_header_size_is_validated_recorded_and_changes_the_page():
    small = _rep(dpi=100)
    big = e.make_report(dpi=100, header_size_mm=5.0)
    assert small.truth.header_size_mm == 3.2 and big.truth.header_size_mm == 5.0
    assert np.abs(np.asarray(small.image).astype(int) - np.asarray(big.image).astype(int)).mean() > 0.05
    for bad in (1.0, 9.0):
        with pytest.raises(ValueError, match="header_size_mm"):
            e.make_report(dpi=100, header_size_mm=bad)
    # the trace ground truth does not depend on the header size
    assert big.truth.panel("II", "rhythm").baseline_y_mm == small.truth.panel("II", "rhythm").baseline_y_mm
