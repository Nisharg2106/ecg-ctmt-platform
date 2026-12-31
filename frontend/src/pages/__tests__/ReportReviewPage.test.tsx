import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import * as workflow from "../../api/workflow";
import * as pdf from "../../api/pdfManifest";
import { useAuth } from "../../state/auth";
import ReportReviewPage from "../ReportReviewPage";

vi.mock("../../api/workflow", async (orig) => ({ ...(await orig<typeof import("../../api/workflow")>()), fetchDraftReport: vi.fn(), submitReview: vi.fn() }));
vi.mock("../../api/pdfManifest", async (orig) => ({ ...(await orig<typeof import("../../api/pdfManifest")>()), fetchPdfManifests: vi.fn() }));

const draft = (over: Partial<workflow.DraftReportDetail> = {}): workflow.DraftReportDetail => ({
  id: "d1", upload_id: "u1", status: "pending_review", narrative_text: "Templated summary of page analysis.",
  requires_manual_review: true, review_reasons: ["uncertain_pages"], summary: {}, notices: [], created_at: "2026-11-01T10:00:00Z",
  approved_by: null, approved_at: null, clinical_predictions_enabled: false, ...over,
});

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={["/review/d1"]}>
        <Routes>
          <Route path="/review/:draftReportId" element={<ReportReviewPage />} />
          <Route path="/review-queue" element={<p>QUEUE PAGE</p>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("ReportReviewPage (Phase 7B review workflow on the Phase 5 app)", () => {
  beforeEach(() => {
    vi.resetAllMocks();
    useAuth.setState({ role: "clinician", token: "t" });
    vi.mocked(workflow.fetchDraftReport).mockResolvedValue(draft());
    vi.mocked(pdf.fetchPdfManifests).mockResolvedValue([]);
  });

  it("is limited to clinicians and does not even request the draft for other roles", () => {
    useAuth.setState({ role: "viewer", token: "t" });
    renderPage();
    expect(screen.getByRole("alert")).toHaveTextContent(/requires one of these roles: clinician/i);
    expect(workflow.fetchDraftReport).not.toHaveBeenCalled();
  });

  it("shows the no-automated-findings notice and why the draft needs attention", async () => {
    renderPage();
    expect(await screen.findByRole("heading", { level: 1, name: /review draft report/i })).toBeInTheDocument();
    expect(screen.getByRole("note")).toHaveTextContent(/no automated clinical findings/i);
    expect(screen.getByText(workflow.reasonText("uncertain_pages"))).toBeInTheDocument();
  });

  it("keeps every decision button locked until the clinician attests, then approves as written", async () => {
    vi.mocked(workflow.submitReview).mockResolvedValue({ id: "d1", status: "approved" });
    renderPage();
    const approve = await screen.findByRole("button", { name: /approve as written/i });
    expect(approve).toBeDisabled();
    fireEvent.click(screen.getByRole("checkbox"));
    expect(approve).toBeEnabled();
    fireEvent.click(approve);
    await waitFor(() => expect(workflow.submitReview).toHaveBeenCalledWith("d1", { action: "approve", comment: undefined }));
    expect(await screen.findByText("QUEUE PAGE")).toBeInTheDocument();
  });

  it("switches from 'approve as written' to 'edit and approve' once the text is changed", async () => {
    vi.mocked(workflow.submitReview).mockResolvedValue({ id: "d1", status: "edited_and_approved" });
    renderPage();
    const box = await screen.findByLabelText(/draft report text/i);
    fireEvent.click(screen.getByRole("checkbox"));
    fireEvent.change(box, { target: { value: "Clinician-corrected wording." } });
    expect(screen.getByRole("button", { name: /approve as written/i })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: /edit and approve/i }));
    await waitFor(() => expect(workflow.submitReview).toHaveBeenCalledWith("d1", { action: "edit_and_approve", edited_text: "Clinician-corrected wording.", comment: undefined }));
  });

  it("requires a comment to reject", async () => {
    vi.mocked(workflow.submitReview).mockResolvedValue({ id: "d1", status: "rejected" });
    renderPage();
    const reject = await screen.findByRole("button", { name: /^reject$/i });
    expect(reject).toBeDisabled();
    fireEvent.change(screen.getByLabelText(/comment \(required to reject\)/i), { target: { value: "Wrong patient" } });
    fireEvent.click(reject);
    await waitFor(() => expect(workflow.submitReview).toHaveBeenCalledWith("d1", { action: "reject", comment: "Wrong patient" }));
  });

  it("is read-only after a decision", async () => {
    vi.mocked(workflow.fetchDraftReport).mockResolvedValue(draft({ status: "approved", approved_at: "2026-11-01T11:00:00Z" }));
    renderPage();
    const box = await screen.findByLabelText(/draft report text/i);
    expect(box).toBeDisabled();
    expect(screen.queryByRole("button", { name: /approve as written/i })).not.toBeInTheDocument();
  });

  it("surfaces a failed load instead of a blank page", async () => {
    vi.mocked(workflow.fetchDraftReport).mockRejectedValue(new Error("boom"));
    renderPage();
    expect(await screen.findByRole("alert")).toHaveTextContent(/could not load this draft report/i);
  });

  it("submits expected_snapshot_id, reloads on HTTP 409, and resets clinician confirmation", async () => {
    const { ApiError } = await import("../../api/client");
    vi.mocked(workflow.fetchDraftReport)
      .mockResolvedValueOnce(
        draft({
          extraction_snapshot_id: "snap-1",
          stage_b_extraction_ids: ["b1"],
          extraction_runs: [
            {
              stage: "stage_b",
              extraction_id: "b1",
              page_index: 0,
              layout_type: "3x4_rhythm",
              calibration_state: "DETECTED",
              extraction_status: "extracted",
              review_required: false,
              lead_count: 12,
            },
          ],
        }),
      )
      .mockResolvedValueOnce(
        draft({
          extraction_snapshot_id: "snap-2",
          stage_b_extraction_ids: ["b2"],
          extraction_runs: [
            {
              stage: "stage_b",
              extraction_id: "b2",
              page_index: 0,
              layout_type: "3x4_rhythm",
              calibration_state: "DETECTED",
              extraction_status: "extracted",
              review_required: false,
              lead_count: 12,
            },
          ],
        }),
      );
    vi.mocked(workflow.submitReview).mockRejectedValueOnce(new ApiError(409, "Superseded"));

    renderPage();
    expect(await screen.findByText(/Snapshot: snap-1/i)).toBeInTheDocument();
    const box = screen.getByRole("checkbox");
    fireEvent.click(box);
    expect(box).toBeChecked();

    fireEvent.click(screen.getByRole("button", { name: /approve as written/i }));
    await waitFor(() =>
      expect(workflow.submitReview).toHaveBeenCalledWith("d1", {
        action: "approve",
        comment: undefined,
        expected_snapshot_id: "snap-1",
      }),
    );

    expect(await screen.findByText(/Snapshot: snap-2/i)).toBeInTheDocument();
    expect(screen.getByRole("checkbox")).not.toBeChecked();
  });
});
