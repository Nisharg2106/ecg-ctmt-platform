import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { EcgWaveformResponse } from "../../api/pdfManifest";
import EcgCanvasViewer from "../EcgCanvasViewer";

function makeCanvasCtxMock() {
  return {
    clearRect: vi.fn(),
    fillRect: vi.fn(),
    beginPath: vi.fn(),
    moveTo: vi.fn(),
    lineTo: vi.fn(),
    stroke: vi.fn(),
    strokeRect: vi.fn(),
    fillText: vi.fn(),
    save: vi.fn(),
    restore: vi.fn(),
    rect: vi.fn(),
    clip: vi.fn(),
    arc: vi.fn(),
    fill: vi.fn(),
    measureText: vi.fn().mockReturnValue({ width: 60 }),
    setLineDash: vi.fn(),
    scale: vi.fn(),
    resetTransform: vi.fn(),
  };
}

const calibratedWaveform: EcgWaveformResponse = {
  extraction_id: "ext-1",
  upload_id: "up-1",
  job_id: "job-1",
  page_number: 2,
  lead_name: "II",
  status: "PARTIAL",
  is_calibrated: true,
  sampling_rate_hz: 500,
  duration_s: 2.5,
  paper_speed_mm_s: 25,
  voltage_gain_mm_mv: 10,
  signal_quality_snr: 22.1,
  confidence: 0.94,
  x_unit: "s",
  y_unit: "mV",
  x_values: [0.0, 0.002, 0.004, 0.006, 0.008],
  y_values: [0.0, 0.4, null, 0.2, 0.0],
  total_samples: 5,
  returned_samples: 5,
  downsampled: false,
};

const uncalibratedWaveform: EcgWaveformResponse = {
  ...calibratedWaveform,
  lead_name: "V1",
  is_calibrated: false,
  paper_speed_mm_s: null,
  voltage_gain_mm_mv: null,
  x_unit: "px",
  y_unit: "px",
  x_values: [10, 20, 30, 40],
  y_values: [100, 140, 110, 105],
};

describe("EcgCanvasViewer (extracted uploaded waveforms)", () => {
  let ctxMock: ReturnType<typeof makeCanvasCtxMock>;

  beforeEach(() => {
    ctxMock = makeCanvasCtxMock();
    HTMLCanvasElement.prototype.getContext = vi.fn().mockReturnValue(
      ctxMock
    ) as unknown as typeof HTMLCanvasElement.prototype.getContext;
  });

  it("renders calibrated extracted trace with source-page watermark, calibration controls, and gap breaks", () => {
    render(<EcgCanvasViewer extractedWaveform={calibratedWaveform} compact />);

    expect(screen.getByText(/Interactive Trace · Lead II/)).toBeInTheDocument();
    expect(screen.getByText("25 mm/s")).toBeInTheDocument();
    expect(screen.getByText("50 mm/s")).toBeInTheDocument();
    expect(screen.getByText(/25 mm\/s · 10 mm\/mV · 500 Hz/)).toBeInTheDocument();

    const fillTexts = ctxMock.fillText.mock.calls.map((c) => String(c[0]));
    expect(fillTexts.some((t) => t.includes("EXTRACTED ECG TRACE · PAGE 2"))).toBe(true);
    expect(fillTexts.some((t) => t.includes("SYNTHETIC RESEARCH DATA"))).toBe(false);
    // At least one moveTo for the segment before null and a second moveTo after null
    expect(ctxMock.moveTo.mock.calls.length).toBeGreaterThanOrEqual(4);
  });

  it("omits Speed/Gain controls and preserves pixel coordinates when uncalibrated", () => {
    render(<EcgCanvasViewer extractedWaveform={uncalibratedWaveform} compact />);

    expect(screen.getByText(/Uncalibrated · raw pixel trace \(px\)/)).toBeInTheDocument();
    expect(screen.queryByText("25 mm/s")).not.toBeInTheDocument();
    expect(screen.queryByText("mm/mV")).not.toBeInTheDocument();
  });

  it("supports zoom buttons, pan drag, reset, and caliper measurements", () => {
    const { container } = render(<EcgCanvasViewer extractedWaveform={calibratedWaveform} compact />);
    const canvas = container.querySelector("canvas")!;

    fireEvent.click(screen.getByRole("button", { name: "Zoom in" }));
    expect(screen.getByRole("button", { name: /Reset \(120%\)/ })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Zoom out" }));
    expect(screen.getByRole("button", { name: /Reset \(100%\)/ })).toBeInTheDocument();

    // Pan drag
    fireEvent.mouseDown(canvas, { clientX: 100, clientY: 100 });
    fireEvent.mouseMove(canvas, { clientX: 140, clientY: 120 });
    fireEvent.mouseUp(canvas, { clientX: 140, clientY: 120 });

    // Caliper measurement: two clicks produce Δt / ΔV readout
    fireEvent.click(screen.getByRole("button", { name: "Measure" }));
    expect(screen.getByRole("button", { name: "Measure: On" })).toBeInTheDocument();

    fireEvent.mouseDown(canvas, { clientX: 50, clientY: 100 });
    fireEvent.mouseUp(canvas, { clientX: 50, clientY: 100 });
    fireEvent.mouseDown(canvas, { clientX: 150, clientY: 80 });
    fireEvent.mouseUp(canvas, { clientX: 150, clientY: 80 });

    expect(screen.getByTestId("ecg-caliper-delta")).toHaveTextContent(/Δt: .* ms · ΔV: .* mV/);

    fireEvent.click(screen.getByRole("button", { name: /Reset/ }));
    expect(screen.getByRole("button", { name: /Reset \(100%\)/ })).toBeInTheDocument();
  });

  it("reports caliper delta in px for uncalibrated waveforms", () => {
    const { container } = render(<EcgCanvasViewer extractedWaveform={uncalibratedWaveform} compact />);
    const canvas = container.querySelector("canvas")!;

    fireEvent.click(screen.getByRole("button", { name: "Measure" }));
    fireEvent.mouseDown(canvas, { clientX: 40, clientY: 100 });
    fireEvent.mouseUp(canvas, { clientX: 40, clientY: 100 });
    fireEvent.mouseDown(canvas, { clientX: 120, clientY: 70 });
    fireEvent.mouseUp(canvas, { clientX: 120, clientY: 70 });

    expect(screen.getByTestId("ecg-caliper-delta")).toHaveTextContent(/Δx: .* px · Δy: .* px/);
  });
});
