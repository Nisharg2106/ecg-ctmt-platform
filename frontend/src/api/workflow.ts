import { apiBlob, apiJson } from "./client";

// ---- processing status -------------------------------------------------------------------------------------------
export type OverallState =
  | "queued"
  | "processing"
  | "awaiting_clinician_review"
  | "approved"
  | "rejected_by_clinician"
  | "rejected"
  | "failed"
  | "no_reviewable_content";

export interface PdfJobBrief {
  job_id: string;
  file_index: number;
  status: string;
  attempts: number;
  page_count: number | null;
  error_code: string | null;
}

export interface ProcessingStatus {
  upload_id: string;
  overall_state: OverallState;
  pdf_jobs: PdfJobBrief[];
  documents_total: number;
  documents_by_status: Record<string, number>;
  draft_report_id: string | null;
  draft_status: string | null;
  requires_manual_review: boolean | null;
  clinical_predictions_enabled: boolean;
  notices: string[];
}

export const fetchProcessingStatus = (uploadId: string): Promise<ProcessingStatus> =>
  apiJson<ProcessingStatus>(`/uploads/${uploadId}/processing-status`);

export const isSettled = (s: OverallState): boolean => s !== "queued" && s !== "processing";

// ---- review queue / draft report ---------------------------------------------------------------------------------
export interface ReviewQueueItem {
  draft_report_id: string;
  upload_id: string;
  created_at: string;
  requires_manual_review: boolean;
  review_reasons: string[];
  pages_total: number | null;
  pages_ecg: number | null;
  pages_ctmt: number | null;
  pages_uncertain: number | null;
  pages_review_required: number | null;
  ctmt_stage_pages: number | null;
}

export interface ReviewQueuePage {
  items: ReviewQueueItem[];
  total: number;
}

export type QueueSort = "manual_review_first" | "oldest" | "newest";

export interface QueueParams {
  sort: QueueSort;
  manualOnly: boolean;
  limit: number;
  offset: number;
}

export const fetchReviewQueue = (p: QueueParams): Promise<ReviewQueuePage> => {
  const q = new URLSearchParams({ sort: p.sort, limit: String(p.limit), offset: String(p.offset) });
  if (p.manualOnly) q.set("requires_manual_review", "true");
  return apiJson<ReviewQueuePage>(`/review-queue/items?${q.toString()}`);
};

export interface ExtractionRunSummary {
  stage: "stage_b" | "stage_c" | string;
  extraction_id: string;
  page_index?: number;
  layout_type?: string;
  calibration_state?: string;
  extraction_status: string;
  review_required: boolean;
  lead_count?: number;
  template_name?: string;
  summary_measurements?: Record<string, { value: string | null; unit: string | null; status: string; source_page: number | null }>;
}

export interface DraftReportDetail {
  id: string;
  upload_id: string;
  status: "pending_review" | "approved" | "edited_and_approved" | "rejected" | string;
  narrative_text: string;
  requires_manual_review: boolean;
  review_reasons: string[];
  summary: Record<string, unknown>;
  notices: string[];
  created_at: string;
  approved_by: string | null;
  approved_at: string | null;
  clinical_predictions_enabled: boolean;
  extraction_snapshot_id?: string | null;
  stage_b_extraction_ids?: string[];
  stage_c_extraction_ids?: string[];
  extraction_runs?: ExtractionRunSummary[];
}

export const fetchDraftReport = (id: string): Promise<DraftReportDetail> => apiJson<DraftReportDetail>(`/draft-reports/${id}`);

export type ReviewActionName = "approve" | "reject" | "edit_and_approve";

export interface ReviewRequest {
  action: ReviewActionName;
  edited_text?: string;
  comment?: string;
  expected_snapshot_id?: string;
}

export const submitReview = (id: string, body: ReviewRequest): Promise<{ id: string; status: string }> =>
  apiJson<{ id: string; status: string }>(`/draft-reports/${id}/review`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });

// Mirrors backend app/orchestration/state.py REASON_TEXT (a test fails if the two drift apart).
export const REVIEW_REASON_TEXT: Record<string, string> = {
  pages_held_for_review: "Some pages were held back from analysis and need human review.",
  uncertain_pages: "Some pages could not be classified with enough evidence.",
  page_processing_error: "Some pages failed during page analysis.",
  documents_failed: "Some forwarded pages failed during processing and were not analysed.",
  documents_rejected: "Some pages were rejected as unreadable at preprocessing.",
  pdf_job_failed: "At least one PDF failed processing.",
  pdf_job_rejected: "At least one PDF was rejected (damaged, protected or over the page limit).",
  no_ecg_pages_detected: "No ECG page was detected (provisional: the page classifier has low ECG recall).",
  no_ctmt_pages_detected: "No CTMT page was detected.",
  stage_order_unverified: "CTMT stage order is based on page order, not verified phase labels.",
  stage_order_differs_from_page_order: "CTMT stage phases are not in page order.",
  duplicate_phase_labels: "Two or more pages carry the same CTMT phase label.",
  ecg_between_stage_captures: "A page classified as ECG sits between CTMT stage captures.",
};

export const reasonText = (code: string): string => REVIEW_REASON_TEXT[code] ?? code.replace(/_/g, " ");

// ---- dashboard ---------------------------------------------------------------------------------------------------
export interface DashboardMetrics {
  total_uploads: number;
  pending_review_count: number;
  pending_manual_review_count: number;
  drafts_by_status: Record<string, number>;
  pending_review_reasons: Record<string, number>;
  pdf_jobs_by_status: Record<string, number>;
  pages_by_type: Record<string, number>;
  pages_by_routing: Record<string, number>;
  pages_needing_review: number;
  turnaround: { reviewed_reports: number; median_seconds: number | null; p90_seconds: number | null; note: string };
  confidence_distributions: null;
  confidence_note: string;
  clinical_predictions_enabled: boolean;
}

export const fetchDashboard = (): Promise<DashboardMetrics> => apiJson<DashboardMetrics>("/dashboard/metrics");

// ---- upload history & approved report export (DEF-03) ------------------------------------------------------------
export interface UploadHistoryItem {
  upload_id: string;
  hospital_reference_key: string;
  source_format: string;
  data_origin: string;
  uploaded_at: string;
  uploaded_by: string;
  draft_report_id: string | null;
  draft_status: string | null;
  approved_at: string | null;
  requires_manual_review: boolean | null;
}

export interface UploadHistoryPage {
  items: UploadHistoryItem[];
  total: number;
}

export const fetchUploadHistory = (limit = 25, offset = 0): Promise<UploadHistoryPage> =>
  apiJson<UploadHistoryPage>(`/uploads?limit=${limit}&offset=${offset}`);

export type ReportStatusFilter = "all_approved" | "approved" | "edited_and_approved" | "rejected" | "pending_review";

export interface ApprovedReportItem {
  draft_report_id: string;
  upload_id: string;
  hospital_reference_key: string | null;
  status: string;
  requires_manual_review: boolean;
  extraction_snapshot_id: string | null;
  created_at: string;
  approved_by: string | null;
  approved_at: string | null;
  clinical_predictions_enabled: boolean;
}

export interface ApprovedReportPage {
  items: ApprovedReportItem[];
  total: number;
}

export const fetchApprovedReports = (
  status: ReportStatusFilter = "all_approved",
  limit = 25,
  offset = 0
): Promise<ApprovedReportPage> =>
  apiJson<ApprovedReportPage>(`/draft-reports?status=${status}&limit=${limit}&offset=${offset}`);

export const exportApprovedReport = (draftReportId: string, format: "json" | "pdf"): Promise<Blob> =>
  apiBlob(`/draft-reports/${draftReportId}/export?format=${format}`);

export function triggerBlobDownload(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

export function formatDuration(seconds: number | null): string {
  if (seconds === null) return "n/a";
  if (seconds < 90) return `${Math.round(seconds)} s`;
  if (seconds < 5400) return `${Math.round(seconds / 60)} min`;
  return `${(seconds / 3600).toFixed(1)} h`;
}

// ---- audit log ---------------------------------------------------------------------------------------------------
export interface AuditEntry {
  id: string;
  timestamp: string;
  actor_id: string | null;
  action: string;
  resource_type: string;
  resource_id: string;
  ip_address: string | null;
  details: Record<string, unknown> | null;
}

export interface AuditParams {
  action: string;
  resourceType: string;
  resourceId: string;
  limit: number;
  offset: number;
}

export const fetchAuditLog = (p: AuditParams): Promise<AuditEntry[]> => {
  const q = new URLSearchParams({ limit: String(p.limit), offset: String(p.offset) });
  if (p.action) q.set("action", p.action);
  if (p.resourceType) q.set("resource_type", p.resourceType);
  if (p.resourceId) q.set("resource_id", p.resourceId);
  return apiJson<AuditEntry[]>(`/audit-log?${q.toString()}`);
};
