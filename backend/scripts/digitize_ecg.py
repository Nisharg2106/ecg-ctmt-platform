"""CLI Tool for Phase 11 Stage B ECG PDF Digitization.

Non-destructive, strictly local, offline digitization of ECG PDF pages.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

# Allow running directly as python backend/scripts/digitize_ecg.py from repo root
_BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from digitization.pipeline import (  # noqa: E402
    build_export_base_name,
    digitize_ecg_pdf,
    sanitize_doc_id,
    save_digitization_outputs,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Phase 11 Stage B: Digitize an ECG PDF page into calibrated numerical waveforms."
    )
    parser.add_argument("input_pdf", type=str, help="Path to the input ECG PDF file.")
    parser.add_argument("--page", type=int, default=0, help="0-indexed PDF page number (default: 0).")
    parser.add_argument("--dpi", type=int, default=150, help="Rendering DPI (default: 150).")
    parser.add_argument("--speed", type=float, default=None, help="Optional user-supplied paper speed (mm/s).")
    parser.add_argument("--gain", type=float, default=None, help="Optional user-supplied voltage gain (mm/mV).")
    parser.add_argument("--ground-truth", type=str, default=None, help="Optional Stage A ground-truth JSON file.")
    parser.add_argument("--noisy-gt", action="store_true", help="Benchmark against noisy_signals in ground truth.")
    parser.add_argument("--out", type=str, default=None, help="Directory to write JSON report and NPZ waveforms.")
    parser.add_argument("--doc-id", type=str, default=None, help="Optional opaque internal document ID (e.g. UUID) for export naming.")
    parser.add_argument("--overwrite", action="store_true", help="Allow overwriting existing export files.")
    parser.add_argument("--json", action="store_true", help="Print structured JSON summary to stdout.")

    args = parser.parse_args(argv)

    if args.doc_id is not None:
        try:
            sanitize_doc_id(args.doc_id)
        except ValueError as exc:
            print(f"ERROR: Invalid --doc-id: {exc}", file=sys.stderr)
            return 2

    result = digitize_ecg_pdf(
        source=args.input_pdf,
        page_index=args.page,
        dpi=args.dpi,
        user_speed_mm_s=args.speed,
        user_gain_mm_mv=args.gain,
        ground_truth_json_path=args.ground_truth,
        use_noisy_ground_truth=args.noisy_gt,
        doc_id=args.doc_id,
    )

    paths: dict[str, str] = {}
    if args.out and not result.errors:
        base_name = build_export_base_name(result, doc_id=args.doc_id)
        try:
            paths = save_digitization_outputs(
                result,
                args.out,
                base_name=base_name,
                overwrite=args.overwrite,
            )
        except FileExistsError as exc:
            print(f"ERROR: Export collision: {exc}", file=sys.stderr)
            return 1

    if args.json:
        summary = result.to_dict()
        for ld in summary.get("leads", {}).values():
            ld.pop("time_seconds", None)
            ld.pop("voltage_mv", None)
            ld.pop("raw_x_pixels", None)
            ld.pop("raw_y_pixels", None)
        if paths:
            summary["output_files"] = paths
        print(json.dumps(summary, indent=2))
    else:
        print(f"Source:       {result.source_file} (SHA-256: {result.source_sha256[:16]}...)")
        print(f"Layout:       {result.layout.value}")
        print(f"Grid:         {result.grid.grid_style} (has_grid={result.grid.has_grid}, px/mm={result.grid.px_per_mm})")
        print(
            f"Calibration:  {result.calibration.state.value} "
            f"(speed={result.calibration.paper_speed_mm_s} mm/s, gain={result.calibration.voltage_gain_mm_mv} mm/mV)"
        )
        print(f"Leads Found:  {len(result.leads)}")
        if result.validation:
            print("\nGround-Truth Per-Lead Validation Metrics (No Aggregate Masking):")
            passed_cnt = 0
            for name, m in result.validation.items():
                r_str = f"{m.pearson_r:.4f}" if m.pearson_r is not None else "N/A"
                r_al_val = m.details.get("pearson_r_aligned")
                r_al_str = f"{r_al_val:.4f}" if r_al_val is not None else "N/A"
                mae_str = f"{m.mae_mv:.4f} mV" if m.mae_mv is not None else "N/A"
                rmse_str = f"{m.rmse_mv:.4f} mV" if m.rmse_mv is not None else "N/A"
                dt_str = f"{m.time_offset_s:+.4f} s" if m.time_offset_s is not None else "N/A"
                if m.meets_criteria:
                    passed_cnt += 1
                print(
                    f"  {name:10s}: r0={r_str} | ral={r_al_str} | MAE={mae_str} | "
                    f"RMSE={rmse_str} | dt={dt_str} | status={m.acceptance_status}"
                )
            print(f"\nStrict Zero-Lag Lead Pass Count: {passed_cnt}/{len(result.validation)}")
        if result.warnings:
            print("\nWarnings:")
            for w in result.warnings:
                print(f"  - {w}")
        if result.errors:
            print("\nErrors:")
            for e in result.errors:
                print(f"  - {e}")
        if paths:
            print(f"\nSaved outputs: {paths}")

    return 0 if not result.errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
