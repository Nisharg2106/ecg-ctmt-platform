import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import * as workflowApi from "../../api/workflow";
import { useAuth } from "../../state/auth";
import ReportsHistoryPage from "../ReportsHistoryPage";

vi.mock("../../api/workflow", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../../api/workflow")>();
  return {
    ...actual,
    fetchApprovedReports: vi.fn(),
    fetchUploadHistory: vi.fn(),
    exportApprovedReport: vi.fn(),
    triggerBlobDownload: vi.fn(),
  };
});

function renderPage(role: "clinician" | "admin" | "viewer") {
  useAuth.setState({ role });
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <ReportsHistoryPage />
      </MemoryRouter>
    </QueryClientProvider>
  );
}

describe("ReportsHistoryPage", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(workflowApi.fetchApprovedReports).mockResolvedValue({
      total: 1,
      items: [
        {
          draft_report_id: "draft-1111",
          upload_id: "upload-2222",
          hospital_reference_key: "REF-APP-01",
          status: "edited_and_approved",
          requires_manual_review: false,
          extraction_snapshot_id: "snap_xyz",
          created_at: "2026-12-28T10:00:00Z",
          approved_by: "clin-1",
          approved_at: "2026-12-28T10:05:00Z",
          clinical_predictions_enabled: false,
        },
      ],
    });
    vi.mocked(workflowApi.fetchUploadHistory).mockResolvedValue({
      total: 1,
      items: [
        {
          upload_id: "upload-2222",
          hospital_reference_key: "REF-APP-01",
          source_format: "pdf",
          data_origin: "synthetic",
          uploaded_at: "2026-12-28T09:55:00Z",
          uploaded_by: "clin-1",
          draft_report_id: "draft-1111",
          draft_status: "edited_and_approved",
          approved_at: "2026-12-28T10:05:00Z",
          requires_manual_review: false,
        },
      ],
    });
  });

  it("blocks viewer role from reports and upload history", () => {
    renderPage("viewer");
    expect(screen.queryByText("Reports & Upload History")).not.toBeInTheDocument();
  });

  it("renders approved reports and triggers PDF/JSON exports", async () => {
    const fakeBlob = new Blob(["%PDF-1.4"], { type: "application/pdf" });
    vi.mocked(workflowApi.exportApprovedReport).mockResolvedValue(fakeBlob);

    renderPage("clinician");
    expect(await screen.findByText("REF-APP-01")).toBeInTheDocument();
    expect(screen.getByText(/Snapshot: snap_xyz/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Export PDF" }));
    await waitFor(() => {
      expect(workflowApi.exportApprovedReport).toHaveBeenCalledWith("draft-1111", "pdf");
      expect(workflowApi.triggerBlobDownload).toHaveBeenCalledWith(fakeBlob, "report-draft-1111.pdf");
    });

    fireEvent.click(screen.getByRole("button", { name: "Export JSON" }));
    await waitFor(() => {
      expect(workflowApi.exportApprovedReport).toHaveBeenCalledWith("draft-1111", "json");
      expect(workflowApi.triggerBlobDownload).toHaveBeenCalledWith(fakeBlob, "report-draft-1111.json");
    });
  });

  it("switches to Upload history tab and lists past uploads", async () => {
    renderPage("admin");
    fireEvent.click(screen.getByRole("button", { name: "Upload history" }));
    expect(await screen.findByText("REF-APP-01")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open upload" })).toHaveAttribute("href", "/uploads/upload-2222");
  });
});
