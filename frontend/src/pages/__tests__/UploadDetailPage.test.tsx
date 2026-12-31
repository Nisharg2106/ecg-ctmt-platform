import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import * as pdfManifestApi from "../../api/pdfManifest";
import * as workflowApi from "../../api/workflow";
import { useAuth } from "../../state/auth";
import UploadDetailPage from "../UploadDetailPage";

vi.mock("../../api/pdfManifest", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../../api/pdfManifest")>();
  return {
    ...actual,
    fetchPdfManifests: vi.fn(),
    fetchModelResults: vi.fn(),
    fetchDemoModelResults: vi.fn(),
    fetchPagePreviewUrl: vi.fn(),
    fetchUploadExtractions: vi.fn(),
    fetchEcgWaveform: vi.fn(),
  };
});

vi.mock("../../api/workflow", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../../api/workflow")>();
  return { ...actual, fetchProcessingStatus: vi.fn() };
});

const mockUploadId = "3fa85f64-5717-4562-b3fc-2c963f66afa6";
const mockPatientId = "HOSP-REF-TEST-9901";

const mockManifests: pdfManifestApi.PdfManifest[] = [
  {
    job_id: "e5a85f64-5717-4562-b3fc-2c963f66afb7",
    upload_id: mockUploadId,
    file_index: 0,
    status: "completed",
    attempts: 1,
    page_count: 3,
    pipeline_version: "v1.0",
    error_code: null,
    hospital_reference_key: mockPatientId,
    document_flags: [],
    created_at: "2026-10-31T12:00:00Z",
    started_at: "2026-10-31T12:00:01Z",
    completed_at: "2026-10-31T12:00:05Z",
    clinical_predictions_enabled: false,
    summary: {
      pages_by_type: { ecg: 1, ctmt: 1, other: 1 },
      pages_by_routing: { extracted: 2, skipped: 1 },
      review_required: 0,
    },
    groups: {
      ecg_pages: [1],
      ctmt_summary_pages: [],
      ctmt_st_table_pages: [],
      ctmt_stage_pages: [{ page: 2, phase: "standing", phase_order: 1 }],
      ctmt_stage_order_source: "phase_labels",
      ctmt_stage_count: 1,
      other_pages: [3],
      uncertain_pages: [],
    },
    pages: [
      {
        page_number: 1,
        page_type: "ecg",
        ctmt_subtype: null,
        phase_name: null,
        phase_order: null,
        rule_score: 0.95,
        confidence_calibrated: false,
        text_source: "ocr",
        rotation_cw_deg: 0,
        orientation_reliable: true,
        extraction_status: "extracted",
        review_status: "not_required",
        review_reasons: [],
        signals: [],
        quality: { noise: 0.05 },
        has_preview: true,
        forwarded_to_pipeline: true,
      },
      {
        page_number: 2,
        page_type: "ctmt",
        ctmt_subtype: "stage",
        phase_name: "standing",
        phase_order: 1,
        rule_score: 0.9,
        confidence_calibrated: false,
        text_source: "ocr",
        rotation_cw_deg: 0,
        orientation_reliable: true,
        extraction_status: "extracted",
        review_status: "not_required",
        review_reasons: [],
        signals: [],
        quality: {},
        has_preview: true,
        forwarded_to_pipeline: true,
      },
    ],
  },
];

const mockModelResults: pdfManifestApi.MultimodalResultsSummary = {
  report_id: mockUploadId,
  patient_id: mockPatientId,
  clinical_predictions_enabled: false,
  is_synthetic_demo: false,
  ecg_result: {
    card_id: "ecg",
    title: "ECG result",
    model_name: "StandaloneEcgClassifier",
    model_version: "v1.0-pretrained-convnext",
    modality: "Resting 12-Lead ECG",
    report_id: mockUploadId,
    patient_id: mockPatientId,
    model_configured: true,
    weights_available: true,
    model_loaded: false,
    inference_executed: false,
    prediction_status: "predictions_disabled",
    status: "predictions_disabled",
    status_label: "Predictions Disabled (Policy Gate)",
    availability: "disabled",
    prediction: null,
    confidence: null,
    probabilities: null,
    input_evidence: {
      detected_ecg_pages: [1],
      page_count: 1,
      input_type: "resting_12_lead_document",
    },
    reasons: ["clinical_predictions_disabled_by_policy"],
    disclaimer: "Clinical predictions are disabled by policy.",
    is_synthetic_demo: false,
    taxonomy_status: "awaiting_clinical_approval",
    candidate_classes: [
      "normal_sinus_negative_stress",
      "provocable_myocardial_ischemia",
      "prior_infarction_fixed_defect",
      "conduction_chronotropic_impairment",
      "hypertensive_hypertrophic_response",
    ],
    action_link: "/ecg-viewer",
  },
  ctmt_result: {
    card_id: "ctmt",
    title: "CTMT result",
    model_name: "StandaloneCtmtClassifier",
    model_version: "v1.0-pretrained-convnext",
    modality: "Sequential CTMT (Bruce Protocol)",
    report_id: mockUploadId,
    patient_id: mockPatientId,
    model_configured: true,
    weights_available: true,
    model_loaded: false,
    inference_executed: false,
    prediction_status: "predictions_disabled",
    status: "predictions_disabled",
    status_label: "Predictions Disabled (Policy Gate)",
    availability: "disabled",
    prediction: null,
    confidence: null,
    probabilities: null,
    stages_processed: 1,
    input_evidence: {
      stage_count: 1,
      has_summary_table: false,
      summary_pages: [],
      input_type: "chronological_bruce_stages",
    },
    reasons: ["clinical_predictions_disabled_by_policy"],
    disclaimer: "Clinical predictions are disabled by policy.",
    is_synthetic_demo: false,
    taxonomy_status: "awaiting_clinical_approval",
    candidate_classes: [
      "normal_sinus_negative_stress",
      "provocable_myocardial_ischemia",
      "prior_infarction_fixed_defect",
      "conduction_chronotropic_impairment",
      "hypertensive_hypertrophic_response",
    ],
    action_link: null,
  },
  combined_result: {
    card_id: "combined",
    title: "Combined result",
    model_name: "MultimodalCardiacClassifier",
    model_version: "v1.0-pretrained-convnext",
    modality: "Multimodal Fusion (ECG + CTMT + Tabular)",
    report_id: mockUploadId,
    patient_id: mockPatientId,
    model_configured: true,
    weights_available: true,
    model_loaded: false,
    inference_executed: false,
    prediction_status: "predictions_disabled",
    status: "predictions_disabled",
    status_label: "Predictions Disabled (Policy Gate)",
    availability: "disabled",
    prediction: null,
    confidence: null,
    probabilities: null,
    input_evidence: {
      ecg_present: true,
      ctmt_present: true,
      same_patient_encounter_verified: true,
      joint_feature_dim: 576,
    },
    reasons: ["clinical_predictions_disabled_by_policy"],
    disclaimer: "Clinical predictions are disabled by policy.",
    is_synthetic_demo: false,
    taxonomy_status: "awaiting_clinical_approval",
    candidate_classes: [
      "normal_sinus_negative_stress",
      "provocable_myocardial_ischemia",
      "prior_infarction_fixed_defect",
      "conduction_chronotropic_impairment",
      "hypertensive_hypertrophic_response",
    ],
    action_link: null,
  },
};

const mockDemoResults: pdfManifestApi.MultimodalResultsSummary = {
  report_id: null,
  patient_id: null,
  clinical_predictions_enabled: false,
  is_synthetic_demo: true,
  ecg_result: {
    card_id: "ecg",
    title: "ECG result",
    model_name: "StandaloneEcgClassifier",
    model_version: "v1.0-demo-mock",
    modality: "Resting 12-Lead ECG",
    report_id: null,
    patient_id: null,
    model_configured: true,
    weights_available: true,
    model_loaded: false,
    inference_executed: false,
    prediction_status: "completed",
    status: "completed",
    status_label: "Completed (Demo Mock)",
    status_explanation: "Fixed synthetic demonstration output for UI verification.",
    availability: "available",
    prediction: "normal_sinus_negative_stress",
    confidence: 0.885,
    probabilities: {
      normal_sinus_negative_stress: 0.885,
      provocable_myocardial_ischemia: 0.052,
      prior_infarction_fixed_defect: 0.024,
      conduction_chronotropic_impairment: 0.021,
      hypertensive_hypertrophic_response: 0.018,
    },
    predicted_at: "2026-10-31T12:00:00Z",
    input_evidence: { detected_ecg_pages: [1] },
    reasons: ["synthetic_demo_fixture"],
    disclaimer: "SYNTHETIC DEMO ONLY — FOR UI TESTING",
    is_synthetic_demo: true,
    taxonomy_status: "awaiting_clinical_approval",
    candidate_classes: [
      "normal_sinus_negative_stress",
      "provocable_myocardial_ischemia",
      "prior_infarction_fixed_defect",
      "conduction_chronotropic_impairment",
      "hypertensive_hypertrophic_response",
    ],
    class_display_names: {
      normal_sinus_negative_stress: "Normal Sinus / Negative Stress",
      provocable_myocardial_ischemia: "Provocable Myocardial Ischemia",
      prior_infarction_fixed_defect: "Prior Infarction / Fixed Defect",
      conduction_chronotropic_impairment: "Conduction / Chronotropic Impairment",
      hypertensive_hypertrophic_response: "Hypertensive / Hypertrophic Response",
    },
    action_link: "/ecg-viewer",
  },
  ctmt_result: {
    card_id: "ctmt",
    title: "CTMT result",
    model_name: "StandaloneCtmtClassifier",
    model_version: "v1.0-demo-mock",
    modality: "Sequential CTMT (Bruce Protocol)",
    report_id: null,
    patient_id: null,
    model_configured: true,
    weights_available: true,
    model_loaded: false,
    inference_executed: false,
    prediction_status: "completed",
    status: "completed",
    status_label: "Completed (Demo Mock)",
    status_explanation: "Fixed synthetic demonstration output.",
    availability: "available",
    prediction: "provocable_myocardial_ischemia",
    confidence: 0.742,
    probabilities: {
      normal_sinus_negative_stress: 0.121,
      provocable_myocardial_ischemia: 0.742,
      prior_infarction_fixed_defect: 0.045,
      conduction_chronotropic_impairment: 0.058,
      hypertensive_hypertrophic_response: 0.034,
    },
    predicted_at: "2026-10-31T12:00:00Z",
    stages_processed: 7,
    input_evidence: { stage_count: 7 },
    reasons: ["synthetic_demo_fixture"],
    disclaimer: "SYNTHETIC DEMO ONLY — FOR UI TESTING",
    is_synthetic_demo: true,
    taxonomy_status: "awaiting_clinical_approval",
    candidate_classes: [
      "normal_sinus_negative_stress",
      "provocable_myocardial_ischemia",
      "prior_infarction_fixed_defect",
      "conduction_chronotropic_impairment",
      "hypertensive_hypertrophic_response",
    ],
    class_display_names: {
      normal_sinus_negative_stress: "Normal Sinus / Negative Stress",
      provocable_myocardial_ischemia: "Provocable Myocardial Ischemia",
      prior_infarction_fixed_defect: "Prior Infarction / Fixed Defect",
      conduction_chronotropic_impairment: "Conduction / Chronotropic Impairment",
      hypertensive_hypertrophic_response: "Hypertensive / Hypertrophic Response",
    },
    action_link: null,
  },
  combined_result: {
    card_id: "combined",
    title: "Combined result",
    model_name: "MultimodalCardiacClassifier",
    model_version: "v1.0-demo-mock",
    modality: "Multimodal Fusion (ECG + CTMT + Tabular)",
    report_id: null,
    patient_id: null,
    model_configured: true,
    weights_available: true,
    model_loaded: false,
    inference_executed: false,
    prediction_status: "completed",
    status: "completed",
    status_label: "Completed (Demo Mock)",
    status_explanation: "Fixed synthetic demonstration output.",
    availability: "available",
    prediction: "provocable_myocardial_ischemia",
    confidence: 0.916,
    probabilities: {
      normal_sinus_negative_stress: 0.038,
      provocable_myocardial_ischemia: 0.916,
      prior_infarction_fixed_defect: 0.018,
      conduction_chronotropic_impairment: 0.016,
      hypertensive_hypertrophic_response: 0.012,
    },
    predicted_at: "2026-10-31T12:00:00Z",
    stages_processed: 7,
    input_evidence: { ecg_present: true, ctmt_present: true },
    reasons: ["synthetic_demo_fixture"],
    disclaimer: "SYNTHETIC DEMO ONLY — FOR UI TESTING",
    is_synthetic_demo: true,
    taxonomy_status: "awaiting_clinical_approval",
    candidate_classes: [
      "normal_sinus_negative_stress",
      "provocable_myocardial_ischemia",
      "prior_infarction_fixed_defect",
      "conduction_chronotropic_impairment",
      "hypertensive_hypertrophic_response",
    ],
    class_display_names: {
      normal_sinus_negative_stress: "Normal Sinus / Negative Stress",
      provocable_myocardial_ischemia: "Provocable Myocardial Ischemia",
      prior_infarction_fixed_defect: "Prior Infarction / Fixed Defect",
      conduction_chronotropic_impairment: "Conduction / Chronotropic Impairment",
      hypertensive_hypertrophic_response: "Hypertensive / Hypertrophic Response",
    },
    action_link: null,
  },
};

function renderUploadDetailPage() {
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: {
        retry: false,
      },
    },
  });

  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[`/uploads/${mockUploadId}`]}>
        <Routes>
          <Route path="/uploads/:uploadId" element={<UploadDetailPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>
  );
}

describe("UploadDetailPage & Result Cards Integration", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    useAuth.setState({ role: "clinician", token: "t" });
    vi.mocked(pdfManifestApi.fetchPdfManifests).mockResolvedValue(mockManifests);
    vi.mocked(pdfManifestApi.fetchModelResults).mockResolvedValue(mockModelResults);
    vi.mocked(pdfManifestApi.fetchDemoModelResults).mockResolvedValue(mockDemoResults);
    vi.mocked(pdfManifestApi.fetchPagePreviewUrl).mockResolvedValue("blob:http://localhost/preview");
    vi.mocked(pdfManifestApi.fetchUploadExtractions).mockResolvedValue({
      upload_id: mockUploadId,
      clinical_predictions_enabled: false,
      ecg_status: "unavailable",
      ctmt_status: "unavailable",
      ecg_extractions: [],
      ctmt_extractions: [],
      approved_snapshot: null,
      latest_draft_report_id: null,
    });
    vi.mocked(pdfManifestApi.fetchEcgWaveform).mockResolvedValue({
      extraction_id: "ext-b-1",
      upload_id: mockUploadId,
      job_id: mockManifests[0].job_id,
      page_number: 1,
      lead_name: "II",
      status: "extracted",
      is_calibrated: true,
      sampling_rate_hz: 498.75,
      duration_s: 1.0,
      paper_speed_mm_s: 25,
      voltage_gain_mm_mv: 10,
      signal_quality_snr: 18.5,
      confidence: 0.92,
      x_unit: "s",
      y_unit: "mV",
      x_values: [0, 0.2, 0.4, 0.6, 0.8],
      y_values: [0.1, 0.5, null, 0.4, 0.1],
      total_samples: 5,
      returned_samples: 5,
      downsampled: false,
    });
    vi.mocked(workflowApi.fetchProcessingStatus).mockResolvedValue({
      upload_id: mockUploadId, overall_state: "awaiting_clinician_review", pdf_jobs: [], documents_total: 2,
      documents_by_status: { reported: 2 }, draft_report_id: "d1", draft_status: "pending_review",
      requires_manual_review: false, clinical_predictions_enabled: false, notices: [],
    });
  });

  it("shows unverified printed measurements even when no waveform was extracted", async () => {
    vi.mocked(pdfManifestApi.fetchUploadExtractions).mockResolvedValue({
      upload_id: mockUploadId,
      clinical_predictions_enabled: false,
      ecg_status: "needs_review",
      ctmt_status: "unavailable",
      ecg_extractions: [],
      ctmt_extractions: [],
      approved_snapshot: null,
      latest_draft_report_id: null,
      printed_ecg_pages: [{
        job_id: mockManifests[0].job_id,
        file_index: 0,
        page_number: 1,
        source: "ocr",
        fields: { heart_rate_bpm: 72, pr_ms: 160 },
      }],
    });
    renderUploadDetailPage();

    expect(await screen.findByText("Printed ECG measurements")).toBeInTheDocument();
    expect(screen.getByText("72 bpm")).toBeInTheDocument();
    expect(screen.getByText("160 ms")).toBeInTheDocument();
    expect(screen.getByText("Unverified")).toBeInTheDocument();
    expect(screen.getByText("No ECG extraction result is available for this upload.")).toBeInTheDocument();
    expect(pdfManifestApi.fetchEcgWaveform).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "PDF 1, page 1" }));
    await waitFor(() => expect(pdfManifestApi.fetchPagePreviewUrl).toHaveBeenCalled());
  });

  it("renders all three model result cards with correct model bindings", async () => {
    renderUploadDetailPage();

    await waitFor(() => {
      expect(screen.getByText("ECG result")).toBeInTheDocument();
    });

    expect(screen.getByText("CTMT result")).toBeInTheDocument();
    expect(screen.getByText("Combined result")).toBeInTheDocument();

    // Verify model interfaces
    expect(screen.getByText("StandaloneEcgClassifier")).toBeInTheDocument();
    expect(screen.getByText("StandaloneCtmtClassifier")).toBeInTheDocument();
    expect(screen.getByText("MultimodalCardiacClassifier")).toBeInTheDocument();

    // Verify modalities
    expect(screen.getByText("Resting 12-Lead ECG")).toBeInTheDocument();
    expect(screen.getByText("Sequential CTMT (Bruce Protocol)")).toBeInTheDocument();
    expect(screen.getByText("Multimodal Fusion (ECG + CTMT + Tabular)")).toBeInTheDocument();
  });

  it("synchronizes patient and report identifiers across all result cards", async () => {
    renderUploadDetailPage();

    await waitFor(() => {
      expect(screen.getByText("ECG result")).toBeInTheDocument();
    });

    // Patient ID must be rendered for all 3 cards
    const patientElements = screen.getAllByText(mockPatientId);
    // At least 3 occurrences (one in each card, plus header if present)
    expect(patientElements.length).toBeGreaterThanOrEqual(3);

    // Report ID prefix rendered
    const reportElements = screen.getAllByText(`${mockUploadId.slice(0, 8)}…`);
    expect(reportElements.length).toBe(3);
  });

  it("displays policy gate safety badges and null prediction states", async () => {
    renderUploadDetailPage();

    await waitFor(() => {
      expect(screen.getByText("ECG result")).toBeInTheDocument();
    });

    // Status badges
    const disabledBadges = screen.getAllByText("Predictions Disabled (Policy Gate)");
    expect(disabledBadges.length).toBe(3);

    // Blocked prediction text
    const unavailableTexts = screen.getAllByText("Unavailable · Withheld by policy gate");
    expect(unavailableTexts.length).toBe(3);

    // Memory / execution telemetry
    const executionDetails = screen.getAllByText(
      "Architecture configured: Yes · In-memory: No · Inference: Blocked"
    );
    expect(executionDetails.length).toBe(3);
  });

  it("flags candidate diagnostic taxonomy as awaiting clinical approval", async () => {
    renderUploadDetailPage();

    await waitFor(() => {
      expect(screen.getByText("ECG result")).toBeInTheDocument();
    });

    const taxonomyNotes = screen.getAllByText(/Candidate classes \(Awaiting clinical approval\)/i);
    expect(taxonomyNotes.length).toBe(3);
  });

  it("does not render probability bars or leading badges when predictions are disabled", async () => {
    renderUploadDetailPage();

    await waitFor(() => {
      expect(screen.getByText("ECG result")).toBeInTheDocument();
    });

    // When disabled, no probability bars or leading badge should appear
    expect(screen.queryByText(/Relative Model Score Distribution/i)).not.toBeInTheDocument();
    expect(screen.queryByText("Leading Candidate")).not.toBeInTheDocument();
    expect(screen.queryByText("Model score:")).not.toBeInTheDocument();
  });

  it("toggles synthetic demo mode, displays high-contrast persistent warning banner, and renders probability bars with null patient/report IDs", async () => {
    renderUploadDetailPage();

    await waitFor(() => {
      expect(screen.getByText("Preview with Synthetic Demo Data")).toBeInTheDocument();
    });

    // Click demo toggle button
    fireEvent.click(screen.getByText("Preview with Synthetic Demo Data"));

    // Verify fetchDemoModelResults was called
    await waitFor(() => {
      expect(pdfManifestApi.fetchDemoModelResults).toHaveBeenCalled();
    });

    // Verify persistent high-contrast demo warning banner
    expect(screen.getByText("SYNTHETIC DEMO ONLY — FOR UI TESTING")).toBeInTheDocument();
    expect(
      screen.getByText(/Fixed demonstration fixture data. Not associated with any real patient or clinical record./i)
    ).toBeInTheDocument();

    // Verify probability distributions render with leading badges and neutral model score label
    await waitFor(() => {
      const scoreDistributions = screen.getAllByText("Relative Model Score Distribution");
      expect(scoreDistributions.length).toBe(3);
    });

    // Neutral Model score label
    expect(screen.getByText("Model score: 88.5%")).toBeInTheDocument();
    expect(screen.getByText("Model score: 74.2%")).toBeInTheDocument();
    expect(screen.getByText("Model score: 91.6%")).toBeInTheDocument();

    // Verify patient_id and report_id display demo mock indicators
    const nullPatientIndicators = screen.getAllByText("None (Synthetic Demo)");
    expect(nullPatientIndicators.length).toBe(3);
    const nullReportIndicators = screen.getAllByText("None (Demo)");
    expect(nullReportIndicators.length).toBe(3);

    // Verify CTMT stages processed count
    expect(screen.getAllByText("7 Bruce stage(s)").length).toBeGreaterThanOrEqual(1);

    // Toggle back to clinical view
    fireEvent.click(screen.getByText("Return to actual patient view"));

    await waitFor(() => {
      expect(screen.queryByText("SYNTHETIC DEMO ONLY — FOR UI TESTING")).not.toBeInTheDocument();
    });
    expect(screen.getByText("Preview with Synthetic Demo Data")).toBeInTheDocument();
  });

  it("provides ECG Viewer action link exclusively on ECG Result card", async () => {
    renderUploadDetailPage();

    await waitFor(() => {
      expect(screen.getByText("ECG result")).toBeInTheDocument();
    });

    const ecgViewerLink = screen.getByRole("link", { name: /Open in ECG Viewer/i });
    expect(ecgViewerLink).toBeInTheDocument();
    expect(ecgViewerLink).toHaveAttribute("href", "/ecg-viewer");
  });

  // ---- Phase 8: Phase 7B processing-status panel integrated alongside the Phase 5 cards -----------------------------
  it("shows the processing-status panel next to the three result cards for a real upload", async () => {
    renderUploadDetailPage();
    expect(await screen.findByLabelText("Processing status")).toHaveTextContent(/awaiting clinician review/i);
    expect(workflowApi.fetchProcessingStatus).toHaveBeenCalledWith(mockUploadId);
    expect(await screen.findByText(/StandaloneEcgClassifier/)).toBeInTheDocument(); // Phase 5 cards still render
  });

  it("hides the status panel in synthetic demo mode (there is no real upload to track)", async () => {
    renderUploadDetailPage();
    fireEvent.click(await screen.findByText("Preview with Synthetic Demo Data"));
    await waitFor(() => expect(screen.queryByLabelText("Processing status")).not.toBeInTheDocument());
  });

  it("keeps refreshing the result cards until processing finishes (no stale 'Processing' cards)", async () => {
    const processing = {
      ...mockModelResults,
      ecg_result: { ...mockModelResults.ecg_result, prediction_status: "processing", status: "processing", status_label: "Processing" },
    } as pdfManifestApi.MultimodalResultsSummary;
    vi.mocked(pdfManifestApi.fetchModelResults).mockReset();
    vi.mocked(pdfManifestApi.fetchModelResults).mockResolvedValueOnce(processing).mockResolvedValue(mockModelResults);
    renderUploadDetailPage();
    await waitFor(() => expect(pdfManifestApi.fetchModelResults).toHaveBeenCalledTimes(2), { timeout: 6000 });
    await waitFor(() => expect(screen.getAllByText(/Predictions Disabled/i).length).toBeGreaterThan(0));
    await new Promise((r) => setTimeout(r, 2600));
    expect(pdfManifestApi.fetchModelResults).toHaveBeenCalledTimes(2); // settled: polling has stopped
  }, 15000);

  // ---- Phase 11 Stage F: Extracted ECG & CTMT inspection panel -----------------------------------------------
  it("renders extracted ECG waveform with fractional rate/gaps, CTMT recovery phases, source links, and approved snapshot", async () => {
    const jobId = mockManifests[0].job_id;
    vi.mocked(pdfManifestApi.fetchUploadExtractions).mockResolvedValue({
      upload_id: mockUploadId,
      clinical_predictions_enabled: false,
      ecg_status: "ready",
      ctmt_status: "needs_review",
      latest_draft_report_id: "draft-1",
      approved_snapshot: {
        draft_report_id: "draft-approved-1",
        status: "approved",
        extraction_snapshot_id: "snap-abc123",
        stage_b_extraction_ids: ["ext-b-old"],
        stage_c_extraction_ids: ["ext-c-1"],
        reviewed_at: "2026-12-10T10:00:00Z",
        is_superseded: true,
      },
      ecg_extractions: [
        {
          extraction_id: "ext-b-1",
          job_id: jobId,
          pdf_manifest_page_id: "page-1",
          page_number: 1,
          page_index: 0,
          layout_type: "standard_3x4_rhythm",
          calibration_state: "calibrated",
          paper_speed_mm_s: 25,
          voltage_gain_mm_mv: 10,
          px_per_mm: 10,
          extraction_status: "completed",
          review_required: false,
          review_reasons: [],
          warnings: [],
          errors: [],
          is_current: true,
          locked_by_review_id: null,
          created_at: "2026-12-10T11:00:00Z",
          leads: [
            {
              lead_name: "II",
              status: "extracted",
              is_calibrated: true,
              sampling_rate_hz: 498.75,
              duration_s: 1.0,
              signal_quality_snr: 18.5,
              confidence: 0.92,
              has_waveform: true,
              error_message: null,
            },
            {
              lead_name: "V1",
              status: "extracted",
              is_calibrated: false,
              sampling_rate_hz: 498.75,
              duration_s: null,
              signal_quality_snr: 11.2,
              confidence: 0.65,
              has_waveform: true,
              error_message: null,
            },
            {
              lead_name: "aVR",
              status: "missing",
              is_calibrated: false,
              sampling_rate_hz: null,
              duration_s: null,
              signal_quality_snr: null,
              confidence: null,
              has_waveform: false,
              error_message: "Lead not detected",
            },
          ],
        },
      ],
      ctmt_extractions: [
        {
          extraction_id: "ext-c-1",
          job_id: jobId,
          template_name: "alpha",
          extraction_methods_used: ["pdf_text"],
          extraction_status: "partial",
          review_required: true,
          review_reasons: ["missing_measurement"],
          warnings: [],
          errors: [],
          is_current: true,
          locked_by_review_id: null,
          created_at: "2026-12-10T11:00:00Z",
          measurements: [
            {
              id: "m1",
              job_id: jobId,
              scope: "summary",
              phase: "",
              field_name: "max_hr",
              value_text: "152",
              numeric_value: 152,
              systolic: null,
              diastolic: null,
              unit: "bpm",
              source_manifest_page_id: "page-2",
              source_page: 2,
              original_text: "Max HR: 152 bpm",
              extraction_method: "pdf_text",
              status: "extracted",
            },
            {
              id: "m2",
              job_id: jobId,
              scope: "summary",
              phase: "",
              field_name: "peak_bp",
              value_text: null,
              numeric_value: null,
              systolic: null,
              diastolic: null,
              unit: "mmHg",
              source_manifest_page_id: null,
              source_page: null,
              original_text: null,
              extraction_method: "pdf_text",
              status: "missing",
            },
            {
              id: "m3",
              job_id: jobId,
              scope: "stage",
              phase: "recovery_1",
              field_name: "speed",
              value_text: "-",
              numeric_value: null,
              systolic: null,
              diastolic: null,
              unit: "mph",
              source_manifest_page_id: "page-2",
              source_page: 2,
              original_text: "-",
              extraction_method: "pdf_text",
              status: "not_applicable",
            },
            {
              id: "m4",
              job_id: jobId,
              scope: "stage",
              phase: "recovery_1",
              field_name: "hr",
              value_text: "118?",
              numeric_value: null,
              systolic: null,
              diastolic: null,
              unit: "bpm",
              source_manifest_page_id: "page-2",
              source_page: 2,
              original_text: "118?",
              extraction_method: "ocr",
              status: "ambiguous",
            },
          ],
        },
      ],
    });

    renderUploadDetailPage();

    expect(await screen.findByText("Extracted Modality Measurements")).toBeInTheDocument();
    expect(screen.getAllByText(/498\.75 Hz/).length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText(/25 mm\/s/).length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText(/10 mm\/mV/).length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText(/1 missing sample gap shown/i)).toBeInTheDocument();
    expect(screen.getByText(/Missing\/incomplete leads: aVR/)).toBeInTheDocument();

    // Approved snapshot banner preserves exact approved review link even when superseded
    const approvedLink = screen.getByRole("link", { name: /View Approved Snapshot/i });
    expect(approvedLink).toHaveAttribute("href", "/review/draft-approved-1");
    expect(screen.getByText(/newer extraction rerun is shown below/i)).toBeInTheDocument();

    // CTMT recovery phase grouping + statuses + source link
    expect(screen.getByText("Recovery 1")).toBeInTheDocument();
    expect(screen.getByText("No source page")).toBeInTheDocument();
    const page2Links = screen.getAllByRole("button", { name: "Page 2" });
    fireEvent.click(page2Links[0]);
    expect(await screen.findByText("Page 2 Details")).toBeInTheDocument();

    // Switching to uncalibrated lead V1 fetches only V1 and shows uncalibrated label
    vi.mocked(pdfManifestApi.fetchEcgWaveform).mockResolvedValueOnce({
      extraction_id: "ext-b-1",
      upload_id: mockUploadId,
      job_id: jobId,
      page_number: 1,
      lead_name: "V1",
      status: "extracted",
      is_calibrated: false,
      sampling_rate_hz: 498.75,
      duration_s: null,
      paper_speed_mm_s: null,
      voltage_gain_mm_mv: null,
      signal_quality_snr: 11.2,
      confidence: 0.65,
      x_unit: "px",
      y_unit: "px",
      x_values: [0, 1, 2],
      y_values: [10, 15, 12],
      total_samples: 3,
      returned_samples: 3,
      downsampled: false,
    });
    fireEvent.click(screen.getByRole("button", { name: "V1" }));
    expect(await screen.findByText(/Uncalibrated \(pixel trace — not in seconds or mV\)/i)).toBeInTheDocument();

    // Synthetic demo mode hides patient extraction results
    fireEvent.click(screen.getByText("Preview with Synthetic Demo Data"));
    await waitFor(() => {
      expect(screen.queryByText("Extracted Modality Measurements")).not.toBeInTheDocument();
    });
  });

  it("refreshes extraction results from Processing to Ready without a reload and then stops polling", async () => {
    const baseExt: pdfManifestApi.UploadExtractionsResponse = {
      upload_id: mockUploadId,
      clinical_predictions_enabled: false,
      ecg_status: "processing",
      ctmt_status: "processing",
      ecg_extractions: [],
      ctmt_extractions: [],
      approved_snapshot: null,
      latest_draft_report_id: null,
    };
    const readyExt: pdfManifestApi.UploadExtractionsResponse = {
      ...baseExt,
      ecg_status: "ready",
      ctmt_status: "ready",
    };

    vi.mocked(pdfManifestApi.fetchUploadExtractions).mockReset();
    vi.mocked(pdfManifestApi.fetchUploadExtractions)
      .mockResolvedValueOnce(baseExt)
      .mockResolvedValue(readyExt);

    renderUploadDetailPage();

    expect(await screen.findByText("ECG: Processing")).toBeInTheDocument();
    expect(screen.getByText("CTMT: Processing")).toBeInTheDocument();

    await waitFor(() => expect(pdfManifestApi.fetchUploadExtractions).toHaveBeenCalledTimes(2), { timeout: 6000 });
    expect(await screen.findByText("ECG: Ready")).toBeInTheDocument();
    expect(screen.getByText("CTMT: Ready")).toBeInTheDocument();

    await new Promise((r) => setTimeout(r, 2600));
    expect(pdfManifestApi.fetchUploadExtractions).toHaveBeenCalledTimes(2); // stopped polling once terminal
  }, 15000);

  it("distinguishes no clinician-review draft from Stage C CTMT Needs review", async () => {
    vi.mocked(workflowApi.fetchProcessingStatus).mockResolvedValue({
      upload_id: mockUploadId,
      overall_state: "no_reviewable_content",
      pdf_jobs: [],
      documents_total: 3,
      documents_by_status: { rejected: 3 },
      draft_report_id: null,
      draft_status: null,
      requires_manual_review: false,
      clinical_predictions_enabled: false,
      notices: [],
    });
    vi.mocked(pdfManifestApi.fetchUploadExtractions).mockResolvedValue({
      upload_id: mockUploadId,
      clinical_predictions_enabled: false,
      ecg_status: "unavailable",
      ctmt_status: "needs_review",
      ecg_extractions: [],
      ctmt_extractions: [
        {
          extraction_id: "ctmt-ext-1",
          job_id: "e5a85f64-5717-4562-b3fc-2c963f66afb7",
          template_name: "unknown",
          extraction_methods_used: [],
          extraction_status: "unsupported",
          review_required: true,
          review_reasons: ["unsupported_or_non_alpha_template"],
          warnings: [],
          errors: [],
          is_current: true,
          locked_by_review_id: null,
          created_at: "2026-12-18T15:00:00Z",
          measurements: [],
        },
      ],
      approved_snapshot: null,
      latest_draft_report_id: null,
    });

    renderUploadDetailPage();

    expect(await screen.findByText("No clinician-review draft")).toBeInTheDocument();
    expect(
      screen.getByText("No draft was created for this upload. Check the extraction results and page details below.")
    ).toBeInTheDocument();
    expect(screen.getByText("CTMT: Needs review")).toBeInTheDocument();
    expect(screen.queryByText("Awaiting clinician review")).not.toBeInTheDocument();
  });

  it("shows ECG lead status counts beside Ready (extraction finished) and missing segments on clipped 12x1 leads", async () => {
    const jobId = "e5a85f64-5717-4562-b3fc-2c963f66afb7";
    const leads12 = ["I", "II", "III", "aVR", "aVL", "aVF", "V1", "V2", "V3", "V4", "V5", "V6"];
    const clippedSet = new Set(["V1", "V2"]);

    vi.mocked(pdfManifestApi.fetchUploadExtractions).mockResolvedValue({
      upload_id: mockUploadId,
      clinical_predictions_enabled: false,
      ecg_status: "ready",
      ctmt_status: "unavailable",
      approved_snapshot: null,
      latest_draft_report_id: null,
      ctmt_extractions: [],
      ecg_extractions: [
        {
          extraction_id: "ext-12x1-clip",
          job_id: jobId,
          pdf_manifest_page_id: "page-1",
          page_number: 1,
          page_index: 0,
          layout_type: "12x1",
          calibration_state: "DETECTED",
          paper_speed_mm_s: 25,
          voltage_gain_mm_mv: 5,
          px_per_mm: 7.87,
          extraction_status: "completed",
          review_required: true,
          review_reasons: ["lead_overlap_or_clipped"],
          warnings: [],
          errors: [],
          is_current: true,
          locked_by_review_id: null,
          created_at: "2026-12-21T12:00:00Z",
          leads: leads12.map((ld) => ({
            lead_name: ld,
            status: clippedSet.has(ld) ? "OVERLAP_OR_CLIPPED" : "SUCCESS",
            is_calibrated: true,
            sampling_rate_hz: 196.85,
            duration_s: 9.99,
            signal_quality_snr: 18.0,
            confidence: 0.95,
            has_waveform: true,
            error_message: clippedSet.has(ld) ? "vertical ROI boundary clipping/row collision" : null,
          })),
        },
      ],
    });

    vi.mocked(pdfManifestApi.fetchEcgWaveform).mockImplementation(async (_uid, _eid, leadName) => {
      if (leadName === "V2") {
        return {
          extraction_id: "ext-12x1-clip",
          upload_id: mockUploadId,
          job_id: jobId,
          page_number: 1,
          lead_name: "V2",
          status: "OVERLAP_OR_CLIPPED",
          is_calibrated: true,
          sampling_rate_hz: 196.85,
          duration_s: 9.99,
          paper_speed_mm_s: 25,
          voltage_gain_mm_mv: 5,
          signal_quality_snr: 14.0,
          confidence: 0.95,
          x_unit: "s",
          y_unit: "mV",
          x_values: [0, 0.01, 0.02, 0.03, 0.04],
          y_values: [0.1, 0.8, null, 0.7, 0.05],
          total_samples: 5,
          returned_samples: 5,
          downsampled: false,
        };
      }
      return {
        extraction_id: "ext-12x1-clip",
        upload_id: mockUploadId,
        job_id: jobId,
        page_number: 1,
        lead_name: leadName,
        status: "SUCCESS",
        is_calibrated: true,
        sampling_rate_hz: 196.85,
        duration_s: 9.99,
        paper_speed_mm_s: 25,
        voltage_gain_mm_mv: 5,
        signal_quality_snr: 18.0,
        confidence: 0.95,
        x_unit: "s",
        y_unit: "mV",
        x_values: [0, 0.01, 0.02],
        y_values: [0.0, 0.5, 0.0],
        total_samples: 3,
        returned_samples: 3,
        downsampled: false,
      };
    });

    const { container } = renderUploadDetailPage();

    expect(await screen.findByText("ECG: Ready")).toBeInTheDocument();
    expect(screen.getByText("(Ready = extraction finished)")).toBeInTheDocument();
    expect(screen.getByTestId("ecg-lead-status-counts")).toHaveTextContent(
      "10 verified (SUCCESS) · 0 PARTIAL · 2 OVERLAP_OR_CLIPPED"
    );
    expect(screen.getByText("Missing/incomplete leads: V1, V2")).toBeInTheDocument();
    // Legacy mock without source_page_box omits overlay cleanly
    expect(screen.queryByTestId("lead-region-overlay")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "V2 (OVERLAP_OR_CLIPPED)" }));
    expect(await screen.findByText(/1 missing sample gap shown/i)).toBeInTheDocument();
    expect(container.querySelector("canvas")).toBeInTheDocument();
  });

  it("renders lead extraction region overlay on page preview when source_page_box is present and labels clipped leads", async () => {
    const jobId = "e5a85f64-5717-4562-b3fc-2c963f66afb7";
    vi.mocked(pdfManifestApi.fetchPagePreviewUrl).mockResolvedValue("blob:http://localhost/preview-1");
    vi.mocked(pdfManifestApi.fetchUploadExtractions).mockResolvedValue({
      upload_id: mockUploadId,
      clinical_predictions_enabled: false,
      ecg_status: "ready",
      ctmt_status: "unavailable",
      approved_snapshot: null,
      latest_draft_report_id: null,
      ctmt_extractions: [],
      ecg_extractions: [
        {
          extraction_id: "ext-overlay-1",
          job_id: jobId,
          pdf_manifest_page_id: "page-1",
          page_number: 1,
          page_index: 0,
          layout_type: "12x1",
          calibration_state: "DETECTED",
          paper_speed_mm_s: 25,
          voltage_gain_mm_mv: 5,
          px_per_mm: 7.87,
          extraction_status: "completed",
          review_required: true,
          review_reasons: ["lead_overlap_or_clipped"],
          warnings: [],
          errors: [],
          is_current: true,
          locked_by_review_id: null,
          created_at: "2026-12-22T12:00:00Z",
          leads: [
            {
              lead_name: "I",
              status: "SUCCESS",
              is_calibrated: true,
              sampling_rate_hz: 196.85,
              duration_s: 9.99,
              signal_quality_snr: 18.0,
              confidence: 0.95,
              has_waveform: true,
              source_page_box: { x0: 0.05, y0: 0.1, x1: 0.95, y1: 0.17 },
              error_message: null,
            },
            {
              lead_name: "V2",
              status: "OVERLAP_OR_CLIPPED",
              is_calibrated: true,
              sampling_rate_hz: 196.85,
              duration_s: 9.99,
              signal_quality_snr: 14.0,
              confidence: 0.95,
              has_waveform: true,
              source_page_box: { x0: 0.05, y0: 0.52, x1: 0.95, y1: 0.6 },
              error_message: "vertical ROI boundary clipping/row collision",
            },
          ],
        },
      ],
    });
    vi.mocked(pdfManifestApi.fetchEcgWaveform).mockResolvedValue({
      extraction_id: "ext-overlay-1",
      upload_id: mockUploadId,
      job_id: jobId,
      page_number: 1,
      lead_name: "I",
      status: "SUCCESS",
      is_calibrated: true,
      sampling_rate_hz: 196.85,
      duration_s: 9.99,
      paper_speed_mm_s: 25,
      voltage_gain_mm_mv: 5,
      signal_quality_snr: 18.0,
      confidence: 0.95,
      x_unit: "s",
      y_unit: "mV",
      x_values: [0, 0.01, 0.02],
      y_values: [0.0, 0.5, 0.0],
      total_samples: 3,
      returned_samples: 3,
      downsampled: false,
    });

    renderUploadDetailPage();

    const overlay = await screen.findByTestId("lead-region-overlay");
    expect(overlay).toHaveTextContent("Extraction region · I (SUCCESS)");
    expect(overlay).toHaveStyle({ left: "5%", top: "10%" });

    fireEvent.click(screen.getByRole("button", { name: "V2 (OVERLAP_OR_CLIPPED)" }));
    expect(await screen.findByTestId("lead-region-overlay")).toHaveTextContent(
      "Extraction region · V2 (OVERLAP_OR_CLIPPED)"
    );

    const toggle = screen.getByLabelText("Show extraction region");
    fireEvent.click(toggle);
    expect(screen.queryByTestId("lead-region-overlay")).not.toBeInTheDocument();
  });

  it("navigates to CTMT source page and highlights normalized source_region bounding box", async () => {
    vi.mocked(pdfManifestApi.fetchPagePreviewUrl).mockResolvedValue("blob:http://localhost/ctmt-page-2");
    vi.mocked(pdfManifestApi.fetchUploadExtractions).mockResolvedValue({
      upload_id: mockUploadId,
      clinical_predictions_enabled: false,
      ecg_status: "unavailable",
      ctmt_status: "ready",
      ecg_extractions: [],
      ctmt_extractions: [
        {
          extraction_id: "ctmt-ext-region-1",
          job_id: "e5a85f64-5717-4562-b3fc-2c963f66afb7",
          template_name: "gemini_adx",
          extraction_methods_used: ["text"],
          extraction_status: "extracted",
          review_required: false,
          review_reasons: [],
          warnings: [],
          errors: [],
          is_current: true,
          locked_by_review_id: null,
          created_at: "2026-12-29T10:00:00Z",
          measurements: [
            {
              id: "meas-region-1",
              job_id: "e5a85f64-5717-4562-b3fc-2c963f66afb7",
              scope: "summary",
              phase: "summary",
              field_name: "peak_hr",
              value_text: "162",
              numeric_value: 162,
              systolic: null,
              diastolic: null,
              unit: "bpm",
              source_manifest_page_id: "page-2",
              source_page: 2,
              source_region: [0.12, 0.25, 0.62, 0.35],
              original_text: "Peak HR: 162 bpm",
              extraction_method: "text",
              status: "extracted",
            },
          ],
        },
      ],
      approved_snapshot: null,
      latest_draft_report_id: null,
    });

    renderUploadDetailPage();

    const pageBtn = await screen.findByRole("button", {
      name: "Page 2 (highlight Peak Hr region)",
    });
    fireEvent.click(pageBtn);

    expect(await screen.findByText("Page 2 Details")).toBeInTheDocument();
    const overlay = await screen.findByTestId("ctmt-region-overlay");
    expect(overlay).toHaveTextContent("Extraction region · Peak Hr (extracted)");
    expect(overlay).toHaveStyle({ left: "12%", top: "25%", width: "50%", height: "10%" });

    fireEvent.click(screen.getByLabelText("Show extraction region"));
    expect(screen.queryByTestId("ctmt-region-overlay")).not.toBeInTheDocument();
  });

  it("handles legacy null source_region without rendering a bounding box", async () => {
    vi.mocked(pdfManifestApi.fetchPagePreviewUrl).mockResolvedValue("blob:http://localhost/ctmt-page-2");
    vi.mocked(pdfManifestApi.fetchUploadExtractions).mockResolvedValue({
      upload_id: mockUploadId,
      clinical_predictions_enabled: false,
      ecg_status: "unavailable",
      ctmt_status: "ready",
      ecg_extractions: [],
      ctmt_extractions: [
        {
          extraction_id: "ctmt-ext-legacy-1",
          job_id: "e5a85f64-5717-4562-b3fc-2c963f66afb7",
          template_name: "alpha",
          extraction_methods_used: ["text"],
          extraction_status: "extracted",
          review_required: false,
          review_reasons: [],
          warnings: [],
          errors: [],
          is_current: true,
          locked_by_review_id: null,
          created_at: "2026-12-29T10:00:00Z",
          measurements: [
            {
              id: "meas-legacy-1",
              job_id: "e5a85f64-5717-4562-b3fc-2c963f66afb7",
              scope: "summary",
              phase: "summary",
              field_name: "peak_hr",
              value_text: "155",
              numeric_value: 155,
              systolic: null,
              diastolic: null,
              unit: "bpm",
              source_manifest_page_id: "page-2",
              source_page: 2,
              source_region: null,
              original_text: "Peak HR: 155 bpm",
              extraction_method: "text",
              status: "extracted",
            },
          ],
        },
      ],
      approved_snapshot: null,
      latest_draft_report_id: null,
    });

    renderUploadDetailPage();

    const pageBtn = await screen.findByRole("button", { name: "Page 2" });
    fireEvent.click(pageBtn);

    expect(await screen.findByText("Page 2 Details")).toBeInTheDocument();
    expect(screen.getByText("Source region coordinates unavailable for Peak Hr.")).toBeInTheDocument();
    expect(screen.queryByTestId("ctmt-region-overlay")).not.toBeInTheDocument();
  });

  it("handles invalid source_region coordinates gracefully", async () => {
    vi.mocked(pdfManifestApi.fetchPagePreviewUrl).mockResolvedValue("blob:http://localhost/ctmt-page-2");
    vi.mocked(pdfManifestApi.fetchUploadExtractions).mockResolvedValue({
      upload_id: mockUploadId,
      clinical_predictions_enabled: false,
      ecg_status: "unavailable",
      ctmt_status: "ready",
      ecg_extractions: [],
      ctmt_extractions: [
        {
          extraction_id: "ctmt-ext-invalid-1",
          job_id: "e5a85f64-5717-4562-b3fc-2c963f66afb7",
          template_name: "alpha",
          extraction_methods_used: ["text"],
          extraction_status: "extracted",
          review_required: false,
          review_reasons: [],
          warnings: [],
          errors: [],
          is_current: true,
          locked_by_review_id: null,
          created_at: "2026-12-29T10:00:00Z",
          measurements: [
            {
              id: "meas-invalid-oob",
              job_id: "e5a85f64-5717-4562-b3fc-2c963f66afb7",
              scope: "summary",
              phase: "summary",
              field_name: "peak_hr",
              value_text: "150",
              numeric_value: 150,
              systolic: null,
              diastolic: null,
              unit: "bpm",
              source_manifest_page_id: "page-2",
              source_page: 2,
              source_region: [1.2, 0.2, 1.5, 0.4],
              original_text: null,
              extraction_method: "text",
              status: "extracted",
            },
            {
              id: "meas-invalid-inverted",
              job_id: "e5a85f64-5717-4562-b3fc-2c963f66afb7",
              scope: "summary",
              phase: "summary",
              field_name: "mets",
              value_text: "8.5",
              numeric_value: 8.5,
              systolic: null,
              diastolic: null,
              unit: "METs",
              source_manifest_page_id: "page-2",
              source_page: 2,
              source_region: [0.6, 0.2, 0.3, 0.4],
              original_text: null,
              extraction_method: "text",
              status: "extracted",
            },
            {
              id: "meas-invalid-len",
              job_id: "e5a85f64-5717-4562-b3fc-2c963f66afb7",
              scope: "summary",
              phase: "summary",
              field_name: "bp",
              value_text: "130/80",
              numeric_value: null,
              systolic: 130,
              diastolic: 80,
              unit: "mmHg",
              source_manifest_page_id: "page-2",
              source_page: 2,
              source_region: [0.1, 0.2],
              original_text: null,
              extraction_method: "text",
              status: "extracted",
            },
          ],
        },
      ],
      approved_snapshot: null,
      latest_draft_report_id: null,
    });

    renderUploadDetailPage();

    const pageButtons = await screen.findAllByRole("button", { name: "Page 2" });
    expect(pageButtons).toHaveLength(3);
    fireEvent.click(pageButtons[0]);

    expect(await screen.findByText("Page 2 Details")).toBeInTheDocument();
    expect(screen.getByText("Source region coordinates unavailable for Peak Hr.")).toBeInTheDocument();
    expect(screen.queryByTestId("ctmt-region-overlay")).not.toBeInTheDocument();
  });
});
