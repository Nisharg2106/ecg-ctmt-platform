import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import * as ecgResearchApi from "../../api/ecgResearch";
import * as workflowApi from "../../api/workflow";
import { useAuth } from "../../state/auth";
import DashboardPage from "../DashboardPage";

vi.mock("../../api/workflow", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../../api/workflow")>();
  return { ...actual, fetchDashboard: vi.fn() };
});

vi.mock("../../api/ecgResearch", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../../api/ecgResearch")>();
  return {
    ...actual,
    fetchEcgResearchDemoRecords: vi.fn(),
    fetchEcgResearchUploads: vi.fn(),
    runEcgResearchDemo: vi.fn(),
    runEcgResearchUpload: vi.fn(),
  };
});

function renderDashboard() {
  useAuth.setState({ role: "clinician" });
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <DashboardPage />
      </MemoryRouter>
    </QueryClientProvider>
  );
}

describe("DashboardPage ECG Research Model panel", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(workflowApi.fetchDashboard).mockResolvedValue({
      total_uploads: 1,
      pending_review_count: 0,
      pending_manual_review_count: 0,
      pages_needing_review: 0,
      drafts_by_status: {},
      pdf_jobs_by_status: {},
      pages_by_type: {},
      pages_by_routing: {},
      pending_review_reasons: {},
      turnaround: { reviewed_reports: 0, median_seconds: null, p90_seconds: null, note: "n/a" },
      confidence_distributions: null,
      confidence_note: "No clinical predictions.",
      clinical_predictions_enabled: false,
    });
    vi.mocked(ecgResearchApi.fetchEcgResearchDemoRecords).mockResolvedValue({
      threshold: 0.56,
      records: [
        { record_id: "00001_hr", ecg_id: 1, diag_superclasses: "NORM", sample_rate_hz: 100 },
        { record_id: "00040_hr", ecg_id: 40, diag_superclasses: "NORM", sample_rate_hz: 100 },
      ],
    });
    vi.mocked(ecgResearchApi.fetchEcgResearchUploads).mockResolvedValue({
      uploads: [{ upload_id: "up-1", hospital_reference_key: "PTBXL-DEMO-01", created_at: "2026-12-21T12:00:00Z" }],
    });
  });

  it("runs ECG research model on public PTB-XL demo record and displays score + 0.56 threshold status", async () => {
    vi.mocked(ecgResearchApi.runEcgResearchDemo).mockResolvedValue({
      label: "ECG-only research output",
      record_id: "00040_hr",
      input_source: "PTB-XL v1.0.3 100 Hz digital waveform (public demo)",
      scored: true,
      score: 0.6162,
      raw_score: 0.6162,
      threshold: 0.56,
      threshold_status: "above",
      withholding_reasons: [],
      clinical_predictions_enabled: false,
    });

    renderDashboard();

    await screen.findByRole("option", { name: /00040_hr/ });
    const select = screen.getByLabelText("Public PTB-XL demo record");
    fireEvent.change(select, { target: { value: "00040_hr" } });
    fireEvent.click(screen.getByRole("button", { name: "Run ECG research model" }));

    const resultCard = await screen.findByTestId("ecg-research-result");
    expect(resultCard).toHaveTextContent("ECG-only research output");
    expect(resultCard).toHaveTextContent("00040_hr");
    expect(resultCard).toHaveTextContent("PTB-XL v1.0.3 100 Hz digital waveform (public demo)");
    expect(resultCard).toHaveTextContent("0.6162");
    expect(resultCard).toHaveTextContent("Above 0.56");
  });

  it("shows exact withholding reasons when uploaded PDF fails Stage B 12-lead checks", async () => {
    vi.mocked(ecgResearchApi.runEcgResearchUpload).mockResolvedValue({
      label: "ECG-only research output",
      record_id: "up-1 (page 1)",
      input_source: "Stage B PDF-extracted 12-lead waveform",
      scored: false,
      score: null,
      raw_score: null,
      threshold: 0.56,
      threshold_status: null,
      withholding_reasons: ["lead_not_success:V2:OVERLAP_OR_CLIPPED"],
      clinical_predictions_enabled: false,
    });

    renderDashboard();

    await screen.findByRole("option", { name: /PTBXL-DEMO-01/ });
    fireEvent.click(screen.getByRole("button", { name: "Run ECG research model on PDF" }));

    const resultCard = await screen.findByTestId("ecg-research-result");
    expect(resultCard).toHaveTextContent("Withheld");
    expect(resultCard).toHaveTextContent("lead_not_success:V2:OVERLAP_OR_CLIPPED");
  });
});
