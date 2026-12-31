import { render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi, beforeEach } from "vitest";
import EcgViewerPage from "../EcgViewerPage";
import * as ecgApi from "../../api/ecg";

vi.mock("../../api/ecg", () => ({
  fetchEcgScenarios: vi.fn(),
  fetchSyntheticEcg: vi.fn(),
  validateEcgSignal: vi.fn(),
}));

const mockScenarios: ecgApi.EcgScenarioInfo[] = [
  {
    id: "normal_sinus",
    name: "Normal Sinus Rhythm",
    description: "Standard adult sinus rhythm at 72 bpm.",
    default_hr_bpm: 72,
    has_ischemia: false,
    has_noise: false,
  },
  {
    id: "st_depression_ischemia",
    name: "Subendocardial Ischemia",
    description: "Ischemic changes with ST depression.",
    default_hr_bpm: 75,
    has_ischemia: true,
    has_noise: false,
  },
];

const mockEcgData: ecgApi.EcgSignalResponse = {
  scenario_id: "normal_sinus",
  scenario_name: "Normal Sinus Rhythm",
  sampling_rate_hz: 500,
  duration_seconds: 10,
  total_samples_per_lead: 5000,
  paper_speed_mm_s: 25,
  gain_mm_per_mv: 10,
  heart_rate_bpm: 72,
  is_synthetic: true,
  synthetic_disclaimer: "SYNTHETIC RESEARCH DATA — NOT CLINICAL EVIDENCE",
  normalizer_mode: "zscore",
  normalizer_parameter_hash: "mock_sha256_hash",
  lead_order: ["I", "II", "III", "aVR", "aVL", "aVF", "V1", "V2", "V3", "V4", "V5", "V6"],
  leads: [
    "I", "II", "III", "aVR", "aVL", "aVF",
    "V1", "V2", "V3", "V4", "V5", "V6",
  ].map((name) => ({
    lead_name: name,
    samples_mv: new Array(5000).fill(0.1),
    samples_preprocessed: new Array(5000).fill(0.0),
    sampling_rate_hz: 500,
    duration_seconds: 10,
    amplitude_min_mv: -0.2,
    amplitude_max_mv: 1.2,
    amplitude_peak_to_peak_mv: 1.4,
    snr_db: 32.5,
    is_flatline: false,
  })),
};

describe("EcgViewerPage Component", () => {
  beforeEach(() => {
    vi.resetAllMocks();
    vi.mocked(ecgApi.fetchEcgScenarios).mockResolvedValue(mockScenarios);
    vi.mocked(ecgApi.fetchSyntheticEcg).mockResolvedValue(mockEcgData);

    HTMLCanvasElement.prototype.getContext = vi.fn().mockReturnValue({
      clearRect: vi.fn(),
      fillRect: vi.fn(),
      beginPath: vi.fn(),
      moveTo: vi.fn(),
      lineTo: vi.fn(),
      stroke: vi.fn(),
      fillText: vi.fn(),
      save: vi.fn(),
      restore: vi.fn(),
      rect: vi.fn(),
      clip: vi.fn(),
      measureText: vi.fn().mockReturnValue({ width: 50 }),
      setLineDash: vi.fn(),
      scale: vi.fn(),
    }) as unknown as typeof HTMLCanvasElement.prototype.getContext;
  });

  it("renders page header and prominent non-clinical disclaimer banner", async () => {
    render(
      <MemoryRouter>
        <EcgViewerPage />
      </MemoryRouter>
    );

    expect(
      screen.getByRole("heading", { name: /ECG 12-Lead Diagnostic Waveform Viewer/i })
    ).toBeInTheDocument();

    expect(
      screen.getByText(/NON-CLINICAL RESEARCH PLATFORM/i)
    ).toBeInTheDocument();

    expect(
      screen.getByText(/SYNTHETIC RESEARCH DATA — NOT CLINICAL EVIDENCE/i)
    ).toBeInTheDocument();

    expect(await screen.findByText(/3x4 \+ Rhythm Strip/i)).toBeInTheDocument();
  });

  it("renders scenario controls and normalizer selectors", async () => {
    render(
      <MemoryRouter>
        <EcgViewerPage />
      </MemoryRouter>
    );

    expect(screen.getByLabelText(/Rhythm Scenario:/i)).toBeInTheDocument();
    expect(screen.getByLabelText(/Duration:/i)).toBeInTheDocument();
    expect(screen.getByLabelText(/Normalizer:/i)).toBeInTheDocument();
    expect(await screen.findByText(/3x4 \+ Rhythm Strip/i)).toBeInTheDocument();
  });

  it("loads and displays ECG waveform viewer and lead metrics", async () => {
    render(
      <MemoryRouter>
        <EcgViewerPage />
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByText(/3x4 \+ Rhythm Strip/i)).toBeInTheDocument();
      expect(screen.getByText(/12 Stacked Leads/i)).toBeInTheDocument();
      expect(screen.getByText(/Single Lead/i)).toBeInTheDocument();
    });

    expect(screen.getByText(/Signal Normalization & Quality Audit/i)).toBeInTheDocument();
    expect(screen.getByText(/Electrophysiological Scenario Context/i)).toBeInTheDocument();
    expect(screen.getByText(/mock_sha256_hash/i)).toBeInTheDocument();
  });
});
