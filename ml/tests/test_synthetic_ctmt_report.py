"""Stage A tests: the synthetic CTMT report generator and its ground truth (Phase 11).

Everything is synthetic. Passing proves the fixtures are internally consistent and hard in the intended ways (missing values,
unit differences, combined cells, number-like distractors); it says nothing about real-world extraction accuracy.
"""
from __future__ import annotations

import json
import sys
from functools import lru_cache
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "datasets"))
import synthetic_ctmt_report as c

_COMMON = {"total_time", "speed_kmh", "grade_pct", "hr_bpm", "mets", "st_ii_mm", "st_v1_mm", "st_v5_mm", "bp_sys", "bp_dia"}
STAGE_COLUMNS = {"alpha": _COMMON | {"stage_time"}, "beta": _COMMON, "gamma": _COMMON}   # only alpha prints a stage-time column
SUMMARY_FIELDS = {"protocol", "exercise_duration", "resting_hr", "max_hr", "target_hr_pct", "resting_bp", "peak_bp", "max_mets",
                  "termination_reason", "symptoms", "st_observation", "test_conclusion"}


def _all_keys(o):
    if isinstance(o, dict):
        for k, v in o.items():
            yield str(k).lower()
            yield from _all_keys(v)
    elif isinstance(o, (list, tuple)):
        for v in o:
            yield from _all_keys(v)


@lru_cache(maxsize=16)
def _rep(style="alpha", seed=3, st_variant="small", missing=()):
    return c.make_report(style=style, seed=seed, st_variant=st_variant, missing=missing)


@pytest.mark.parametrize("style", c.STYLES)
def test_every_style_has_every_summary_and_stage_field_exactly_once(style):
    t = _rep(style).truth
    names = [f.name for f in t.fields]
    assert len(names) == len(set(names)), "duplicate field names"
    assert SUMMARY_FIELDS <= set(names)
    for phase in c.PHASE_LABELS:
        for col in STAGE_COLUMNS[style]:
            assert f"stage.{phase}.{col}" in names, (style, phase, col)
    assert t.n_pages == (2 if style == "gamma" else 1) and len(_rep(style).scenes) == t.n_pages


@pytest.mark.parametrize("style", c.STYLES)
def test_present_fields_carry_printed_text_and_a_bbox_on_the_page(style):
    t = _rep(style).truth
    W, H = t.page_mm
    present = t.by_status("present")
    assert len(present) > 100
    for f in present:
        assert f.printed_text and f.cell_text and f.printed_text in f.cell_text
        x0, y0, x1, y1 = f.bbox_mm
        assert 0 <= x0 < x1 <= W + 1 and 0 <= y0 < y1 <= H + 1 and 1 <= f.page <= t.n_pages


@pytest.mark.parametrize("style", c.STYLES)
def test_not_applicable_and_missing_fields_have_no_value(style):
    t = _rep(style, missing=("peak_bp", "peak_exercise.bp", "stage_2.st_v5_mm")).truth
    for f in t.fields:
        if f.status != "present":
            assert f.value is None and f.numeric is None and f.printed_text is None and f.bbox_mm is None
    assert t.field("stage.supine.speed_kmh").status == "not_applicable"          # no treadmill at rest
    assert t.field("peak_bp").status == "missing"
    assert t.field("stage.peak_exercise.bp_sys").status == "missing" and t.field("stage.peak_exercise.bp_dia").status == "missing"
    assert t.field("stage.stage_2.st_v5_mm").status == "missing"
    assert t.field("resting_bp").status == "present"                            # untouched neighbours stay present


def test_combined_cells_miss_together_in_the_gamma_style_only():
    g = _rep("gamma", missing=("stage_2.st_v5_mm",)).truth
    assert {g.field(f"stage.stage_2.{n}").status for n in ("st_ii_mm", "st_v1_mm", "st_v5_mm")} == {"missing"}
    a = _rep("alpha", missing=("stage_2.st_v5_mm",)).truth
    assert a.field("stage.stage_2.st_ii_mm").status == "present"


def test_beta_prints_mph_and_records_the_canonical_kmh():
    t = _rep("beta").truth
    f = t.field("stage.stage_3.speed_kmh")
    assert f.printed_unit == "mph" and f.unit == "mph"
    assert abs(float(f.printed_text) * c.KMH_PER_MPH - f.canonical_numeric) < 0.09      # one-decimal rounding of the printed mph
    assert _rep("alpha").truth.field("stage.stage_3.speed_kmh").printed_unit == "km/h"


def test_blood_pressure_is_printed_three_different_ways():
    shown = {s: _rep(s).truth.field("resting_bp").printed_text for s in c.STYLES}
    assert shown["alpha"] == shown["gamma"] and " / " in shown["beta"] and "/" in shown["alpha"]
    assert _rep("beta").truth.field("stage.stage_2.bp_sys").cell_text.isdigit()           # split into SBP / DBP columns
    assert "/" in _rep("alpha").truth.field("stage.stage_2.bp_sys").cell_text             # combined "142/88"


def test_distractors_are_number_like_and_flagged_not_to_be_extracted():
    for style in c.STYLES:
        d = _rep(style).truth.distractors
        assert any("Rev 03/11" == x["text"] for x in d)
        assert any(x["text"].startswith("Page ") and "blood_pressure" in x["must_not_be"] for x in d)
        assert any("mm/s" in x["text"] for x in d)


def test_no_negative_zero_is_ever_printed():
    for style in c.STYLES:
        for seed in range(6):
            for f in _rep(style, seed=seed).truth.fields:
                assert not (f.value or "").startswith("-0.0"), (style, seed, f.name)


# ------------------------------------------------------------------------------------------------ safety / determinism
def test_no_clinical_label_or_diagnosis_anywhere():
    for style in c.STYLES:
        for variant in ("small", "large"):
            t = _rep(style, st_variant=variant).truth
            d = t.to_json_dict()
            blob = json.dumps(d, default=str).lower()
            assert t.contains_clinical_label is False and t.is_synthetic is True
            assert not [k for k in _all_keys(d) if "ischem" in k or k in ("label", "labels", "diagnosis", "prediction", "probability")]
            for banned in ("ischemic", "ischaemic", "positive", "negative test", "diagnos", "abnormal", "probab"):
                assert banned not in blob, (style, variant, banned)
    # the neutral placeholder strings announce themselves as synthetic
    t = _rep("alpha").truth
    for n in ("termination_reason", "symptoms", "st_observation", "test_conclusion"):
        assert t.field(n).status == "present"
    assert "synthetic" in t.field("test_conclusion").value.lower() and "synthetic" in t.field("st_observation").value.lower()


def test_phi_like_lines_are_fake_flagged_and_optional():
    t = _rep("alpha").truth
    assert any("TEST SUBJECT" in l for l in t.phi_like_lines) and any("1900" in l for l in t.phi_like_lines)
    assert c.make_report(style="beta", phi_like_lines=False).truth.phi_like_lines == []


def test_deterministic_and_seed_sensitive():
    a, b, d = c.make_report(style="alpha", seed=2), c.make_report(style="alpha", seed=2), c.make_report(style="alpha", seed=7)
    assert a.truth.to_json_dict() == b.truth.to_json_dict()
    assert a.pdf_bytes() == b.pdf_bytes()
    assert [f.value for f in a.truth.fields] != [f.value for f in d.truth.fields]


def test_st_variant_changes_numbers_but_never_adds_a_label():
    s, l = _rep("alpha", st_variant="small").truth, _rep("alpha", st_variant="large").truth
    assert [f.value for f in s.fields if "st_" in f.name] != [f.value for f in l.fields if "st_" in f.name]
    assert s.contains_clinical_label is l.contains_clinical_label is False


def test_invalid_arguments_are_refused():
    with pytest.raises(ValueError):
        c.make_report(style="delta")
    with pytest.raises(ValueError):
        c.make_report(st_variant="huge")


@pytest.mark.parametrize("style", c.STYLES)
def test_raster_render_is_a4_and_has_ink(style):
    imgs = _rep(style).images(100)
    assert len(imgs) == _rep(style).truth.n_pages
    for im in imgs:
        assert abs(im.width / 100 * 25.4 - 210) < 1 and abs(im.height / 100 * 25.4 - 297) < 1
        a = np.asarray(im.convert("L"))
        assert 0.005 < (a < 128).mean() < 0.2
