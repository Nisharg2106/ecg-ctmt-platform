import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { BrowserRouter } from "react-router-dom";
import { describe, expect, it, vi, beforeEach } from "vitest";
import UploadPage from "../UploadPage";
import * as client from "../../api/client";
import { useAuth } from "../../state/auth";

const mockNavigate = vi.fn();

vi.mock("react-router-dom", async () => {
  const actual = await vi.importActual("react-router-dom");
  return {
    ...actual,
    useNavigate: () => mockNavigate,
  };
});

describe("UploadPage Component", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    useAuth.setState({ role: "clinician", token: "t" });
  });

  const renderComponent = () =>
    render(
      <BrowserRouter>
        <UploadPage />
      </BrowserRouter>
    );

  it("renders upload form fields and instructions correctly", () => {
    renderComponent();
    expect(screen.getByRole("heading", { name: /upload report/i })).toBeInTheDocument();
    expect(screen.getByLabelText(/hospital reference key/i)).toBeInTheDocument();
    expect(screen.getByLabelText(/files/i)).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /upload and analyse pages/i })
    ).toBeInTheDocument();
    expect(
      screen.getByText(/never enter a patient name or date of birth/i)
    ).toBeInTheDocument();
  });

  it("displays validation error when submitting with 0 files", async () => {
    renderComponent();

    const refInput = screen.getByLabelText(/hospital reference key/i);
    fireEvent.change(refInput, { target: { value: "REF-12345" } });

    const form = screen.getByRole("button", { name: /upload and analyse pages/i }).closest("form")!;
    fireEvent.submit(form);

    expect(await screen.findByRole("alert")).toHaveTextContent("Choose at least one file.");
    expect(mockNavigate).not.toHaveBeenCalled();
  });

  it("displays validation error when file exceeds 100 MB limit", async () => {
    renderComponent();

    const refInput = screen.getByLabelText(/hospital reference key/i);
    fireEvent.change(refInput, { target: { value: "REF-12345" } });

    const oversizedFile = new File(["dummy content"], "large.pdf", {
      type: "application/pdf",
    });
    Object.defineProperty(oversizedFile, "size", {
      value: 101 * 1024 * 1024, // 101 MB
    });

    const fileInput = screen.getByLabelText(/files/i) as HTMLInputElement;
    fireEvent.change(fileInput, { target: { files: [oversizedFile] } });

    const form = screen.getByRole("button", { name: /upload and analyse pages/i }).closest("form")!;
    fireEvent.submit(form);

    expect(await screen.findByRole("alert")).toHaveTextContent("A file exceeds the 100 MB limit.");
    expect(mockNavigate).not.toHaveBeenCalled();
  });

  it("shows loading state and button disabled during active upload", async () => {
    let resolveUpload: (val: client.UploadCreateResponse) => void = () => {};
    const uploadPromise = new Promise<client.UploadCreateResponse>((resolve) => {
      resolveUpload = resolve;
    });

    vi.spyOn(client, "createUpload").mockReturnValue(uploadPromise);

    renderComponent();

    fireEvent.change(screen.getByLabelText(/hospital reference key/i), {
      target: { value: "REF-PROGRESS" },
    });
    const validFile = new File(["content"], "report.pdf", { type: "application/pdf" });
    fireEvent.change(screen.getByLabelText(/files/i), {
      target: { files: [validFile] },
    });

    const form = screen.getByRole("button", { name: /upload and analyse pages/i }).closest("form")!;
    fireEvent.submit(form);

    // During upload
    expect(screen.getByRole("button")).toHaveTextContent("Uploading…");
    expect(screen.getByRole("button")).toBeDisabled();

    // Resolve upload
    resolveUpload({ upload_id: "up-999", status: "queued", documents_enqueued: 0, pdf_jobs_enqueued: 1 });
    await waitFor(() => {
      expect(mockNavigate).toHaveBeenCalledWith("/uploads/up-999");
    });
  });

  it("displays server ApiError message when upload is rejected", async () => {
    vi.spyOn(client, "createUpload").mockRejectedValue(
      new client.ApiError(422, "Reference key format is invalid")
    );

    renderComponent();

    fireEvent.change(screen.getByLabelText(/hospital reference key/i), {
      target: { value: "BAD KEY" },
    });
    const validFile = new File(["content"], "test.pdf", { type: "application/pdf" });
    fireEvent.change(screen.getByLabelText(/files/i), {
      target: { files: [validFile] },
    });

    const form = screen.getByRole("button", { name: /upload and analyse pages/i }).closest("form")!;
    fireEvent.submit(form);

    expect(await screen.findByRole("alert")).toHaveTextContent("Reference key format is invalid");
    expect(mockNavigate).not.toHaveBeenCalled();
  });

  it("navigates to /uploads/:id on successful upload", async () => {
    const createUploadSpy = vi.spyOn(client, "createUpload").mockResolvedValue({
      upload_id: "test-upload-uuid-42",
      status: "queued",
      documents_enqueued: 1,
      pdf_jobs_enqueued: 1,
    });

    renderComponent();

    fireEvent.change(screen.getByLabelText(/hospital reference key/i), {
      target: { value: "  HOSP-REF-001  " },
    });
    const validFile = new File(["pdf binary"], "sample.pdf", { type: "application/pdf" });
    fireEvent.change(screen.getByLabelText(/files/i), {
      target: { files: [validFile] },
    });

    const form = screen.getByRole("button", { name: /upload and analyse pages/i }).closest("form")!;
    fireEvent.submit(form);

    await waitFor(() => {
      expect(createUploadSpy).toHaveBeenCalledWith("HOSP-REF-001", [validFile]);
      expect(mockNavigate).toHaveBeenCalledWith("/uploads/test-upload-uuid-42");
    });
  });

  it("denies upload page access to viewer role and allows admin", () => {
    useAuth.setState({ role: "viewer", token: "t" });
    const first = renderComponent();
    expect(screen.getByRole("alert")).toHaveTextContent("This page requires one of these roles: clinician, admin.");
    expect(screen.queryByRole("heading", { name: /upload report/i })).not.toBeInTheDocument();
    first.unmount();

    useAuth.setState({ role: "admin", token: "t" });
    renderComponent();
    expect(screen.getByRole("heading", { name: /upload report/i })).toBeInTheDocument();
  });
});
