import { apiBlob, apiJson } from "./client";

export type PageType = "ecg" | "ctmt" | "other" | "uncertain";
export type RoutingStatus = "extracted" | "skipped" | "held_for_review" | "failed";
export type ReviewStatus = "not_required" | "required";
export type JobStatus = "queued" | "processing" | "completed" | "failed" | "rejected";

export interface PdfPage {
  page_number: number;
  page_type: PageType;
  ctmt_subtype: string | null;
  phase_name: string | null;
  phase_order: number | null;
  rule_score: number;
  confidence_calibrated: boolean;
  text_source: string;
  rotation_cw_deg: number;
  orientation_reliable: boolean;
  extraction_status: RoutingStatus;
  review_status: ReviewStatus;
  review_reasons: string[];
  signals: string[];
  quality: Record<string, number>;
  has_preview: boolean;
  forwarded_to_pipeline: boolean;
}

export interface StagePageRef {
  page: number;
  phase: string | null;
  phase_order: number | null;
}

export interface PdfGroups {
  ecg_pages: number[];
  ctmt_summary_pages: number[];
  ctmt_st_table_pages: number[];
  ctmt_stage_pages: StagePageRef[];
  ctmt_stage_order_source: "phase_labels" | "page_order" | "none";
  ctmt_stage_count: number;
  other_pages: number[];
  uncertain_pages: number[];
}

export type PredictionStatus =
  | "not_processed"
  | "processing"
  | "completed"
  | "failed"
  | "awaiting_clinician_review"
  | "predictions_disabled"
  | "model_unavailable";

export interface ModelResultCard {
  card_id: "ecg" | "ctmt" | "combined";
  title: string;
  model_name: string;
  model_version: string;
  modality: string;
  report_id: string | null;
  patient_id: string | null;
  prediction_status: PredictionStatus;
  status: string;
  status_label: string;
  status_explanation?: string;
  availability: "disabled" | "unavailable_no_input" | "available";
  model_configured: boolean;
  weights_available: boolean;
  registered_model_version?: string | null;
  model_loaded: boolean;
  inference_executed: boolean;
  prediction: string | null;
  confidence: number | null;
  probabilities: Record<string, number> | null;
  predicted_at?: string | null;
  stages_processed?: number | null;
  input_evidence: Record<string, unknown>;
  reasons: string[];
  disclaimer: string;
  is_synthetic_demo?: boolean;
  taxonomy_status: string;
  candidate_classes: string[];
  class_display_names?: Record<string, string>;
  action_link: string | null;
}

export interface MultimodalResultsSummary {
  report_id: string | null;
  patient_id: string | null;
  clinical_predictions_enabled: boolean;
  is_synthetic_demo?: boolean;
  ecg_result: ModelResultCard;
  ctmt_result: ModelResultCard;
  combined_result: ModelResultCard;
}

export interface PdfManifest {
  job_id: string;
  upload_id: string;
  hospital_reference_key?: string | null;
  file_index: number;
  status: JobStatus;
  attempts: number;
  page_count: number | null;
  pipeline_version: string | null;
  error_code: string | null;
  document_flags: string[];
  groups: PdfGroups | null;
  summary: { pages_by_type: Record<string, number>; pages_by_routing: Record<string, number>; review_required: number };
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
  clinical_predictions_enabled: boolean;
  pages: PdfPage[];
}

export const fetchPdfManifests = (uploadId: string): Promise<PdfManifest[]> =>
  apiJson<PdfManifest[]>(`/uploads/${uploadId}/pdf-manifests`);

export const fetchModelResults = (uploadId: string): Promise<MultimodalResultsSummary> =>
  apiJson<MultimodalResultsSummary>(`/uploads/${uploadId}/model-results`);

export const fetchDemoModelResults = (): Promise<MultimodalResultsSummary> =>
  apiJson<MultimodalResultsSummary>("/demo/multimodal-results");

export const fetchPagePreviewUrl = async (
  uploadId: string,
  jobId: string,
  pageNumber: number,
  signal?: AbortSignal
): Promise<string> => {
  const blob = await apiBlob(`/uploads/${uploadId}/pdf-manifests/${jobId}/pages/${pageNumber}/preview`, signal);
  return URL.createObjectURL(blob);
};

export const previewPath = (m: PdfManifest, pageNumber: number): string =>
  `/uploads/${m.upload_id}/pdf-manifests/${m.job_id}/pages/${pageNumber}/preview`;

export type ModalityStatus = "processing" | "ready" | "failed" | "needs_review" | "unavailable";

export interface StageBLeadSummary {
  lead_name: string;
  status: string;
  is_calibrated: boolean;
  sampling_rate_hz: number | null;
  duration_s: number | null;
  signal_quality_snr: number | null;
  confidence: number | null;
  has_waveform: boolean;
  source_page_box?: { x0: number; y0: number; x1: number; y1: number } | null;
  error_message: string | null;
}

export interface StageBEcgExtraction {
  extraction_id: string;
  job_id: string;
  pdf_manifest_page_id: string;
  page_number: number;
  page_index: number;
  layout_type: string;
  calibration_state: string;
  paper_speed_mm_s: number | null;
  voltage_gain_mm_mv: number | null;
  px_per_mm: number | null;
  extraction_status: string;
  review_required: boolean;
  review_reasons: string[];
  warnings: string[];
  errors: string[];
  is_current: boolean;
  locked_by_review_id: string | null;
  created_at: string;
  leads: StageBLeadSummary[];
}

export interface NormalizedSourceBox {
  x0: number;
  y0: number;
  x1: number;
  y1: number;
}

export interface SourcePageHighlight {
  label: string;
  status: string;
  sourceRegion: NormalizedSourceBox | null;
}

/** Validate normalized [x0, y0, x1, y1] coordinates in [0, 1] with positive area. */
export function parseNormalizedSourceRegion(region: unknown): NormalizedSourceBox | null {
  if (!Array.isArray(region) || region.length !== 4) return null;
  const [x0, y0, x1, y1] = region;
  if (
    typeof x0 !== "number" ||
    typeof y0 !== "number" ||
    typeof x1 !== "number" ||
    typeof y1 !== "number" ||
    !Number.isFinite(x0) ||
    !Number.isFinite(y0) ||
    !Number.isFinite(x1) ||
    !Number.isFinite(y1)
  ) {
    return null;
  }
  if (x0 < 0 || y0 < 0 || x1 > 1 || y1 > 1 || x1 <= x0 || y1 <= y0) {
    return null;
  }
  return { x0, y0, x1, y1 };
}

export interface StageCCtmtMeasurement {
  id: string;
  job_id: string;
  scope: string;
  phase: string;
  field_name: string;
  value_text: string | null;
  numeric_value: number | null;
  systolic: number | null;
  diastolic: number | null;
  unit: string | null;
  source_manifest_page_id: string | null;
  source_page: number | null;
  source_region?: number[] | null;
  original_text: string | null;
  extraction_method: string;
  status: string;
}

export interface StageCCtmtExtraction {
  extraction_id: string;
  job_id: string;
  template_name: string;
  extraction_methods_used: string[];
  extraction_status: string;
  review_required: boolean;
  review_reasons: string[];
  warnings: string[];
  errors: string[];
  is_current: boolean;
  locked_by_review_id: string | null;
  created_at: string;
  measurements: StageCCtmtMeasurement[];
}

export interface ApprovedSnapshotSummary {
  draft_report_id: string;
  status: string;
  extraction_snapshot_id: string | null;
  stage_b_extraction_ids: string[];
  stage_c_extraction_ids: string[];
  reviewed_at: string | null;
  is_superseded: boolean;
}

export interface PrintedEcgPage {
  job_id: string;
  file_index: number;
  page_number: number;
  source: "embedded" | "ocr";
  fields: Record<string, number>;
}

export interface UploadExtractionsResponse {
  upload_id: string;
  clinical_predictions_enabled: boolean;
  ecg_status: ModalityStatus;
  ctmt_status: ModalityStatus;
  ecg_extractions: StageBEcgExtraction[];
  ctmt_extractions: StageCCtmtExtraction[];
  approved_snapshot: ApprovedSnapshotSummary | null;
  latest_draft_report_id: string | null;
  printed_ecg_pages?: PrintedEcgPage[];
}

export interface EcgWaveformResponse {
  extraction_id: string;
  upload_id: string;
  job_id: string;
  page_number: number;
  lead_name: string;
  status: string;
  is_calibrated: boolean;
  sampling_rate_hz: number | null;
  duration_s: number | null;
  paper_speed_mm_s: number | null;
  voltage_gain_mm_mv: number | null;
  signal_quality_snr: number | null;
  confidence: number | null;
  x_unit: "s" | "px";
  y_unit: "mV" | "px";
  x_values: number[];
  y_values: (number | null)[];
  total_samples: number;
  returned_samples: number;
  downsampled: boolean;
}

export const fetchUploadExtractions = (uploadId: string): Promise<UploadExtractionsResponse> =>
  apiJson<UploadExtractionsResponse>(`/uploads/${uploadId}/extractions`);

export const fetchEcgWaveform = (
  uploadId: string,
  extractionId: string,
  leadName: string,
  maxPoints = 2500
): Promise<EcgWaveformResponse> => {
  const qs = new URLSearchParams({ lead_name: leadName, max_points: String(maxPoints) });
  return apiJson<EcgWaveformResponse>(
    `/uploads/${uploadId}/extractions/ecg/${extractionId}/waveform?${qs.toString()}`
  );
};

export const isActive = (s: JobStatus): boolean => s === "queued" || s === "processing";

export const REVIEW_REASON_LABELS: Record<string, string> = {
  insufficient_text_evidence: "Not enough readable evidence to classify this page",
  orientation_unreliable: "Page orientation could not be determined reliably",
  low_rule_score: "Weak classification evidence",
  conflicting_non_cardiac_signals: "Contains signs of a non-cardiac report",
  multiple_phase_labels: "More than one exercise phase detected",
  phase_label_not_found: "Exercise phase not identified (order unverified)",
  ecg_between_stage_captures: "Classified ECG but sits between stage captures",
  stage_order_differs_from_page_order: "Phase order differs from page order",
  processing_error: "Processing error on this page",
};

export const DOCUMENT_FLAG_LABELS: Record<string, string> = {
  no_ecg_pages_detected: "No ECG page detected",
  no_ctmt_pages_detected: "No CTMT page detected",
  no_ctmt_summary_table_detected: "No CTMT summary table detected",
  stage_order_unverified: "Stage order is based on page order, not verified phase labels",
  stage_order_differs_from_page_order: "Stage phases are not in page order",
  duplicate_phase_labels: "Two or more pages share the same phase label",
  ecg_between_stage_captures: "An ECG-classified page sits between stage captures",
};
