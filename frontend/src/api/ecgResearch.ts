import { apiJson } from "./client";

export interface EcgResearchDemoRecord {
  record_id: string;
  ecg_id: number;
  diag_superclasses: string;
  sample_rate_hz: number;
}

export interface EcgResearchUploadItem {
  upload_id: string;
  hospital_reference_key: string;
  created_at: string | null;
}

export interface EcgResearchResult {
  label: string;
  record_id: string;
  input_source: string;
  scored: boolean;
  score: number | null;
  raw_score: number | null;
  threshold: number;
  threshold_status: "above" | "below" | null;
  withholding_reasons: string[];
  clinical_predictions_enabled: boolean;
}

export async function fetchEcgResearchDemoRecords(): Promise<{
  records: EcgResearchDemoRecord[];
  threshold: number;
}> {
  return apiJson("/ecg-research/demo-records");
}

export async function runEcgResearchDemo(recordId: string): Promise<EcgResearchResult> {
  return apiJson("/ecg-research/run-demo", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ record_id: recordId }),
  });
}

export async function fetchEcgResearchUploads(): Promise<{ uploads: EcgResearchUploadItem[] }> {
  return apiJson("/ecg-research/uploads");
}

export async function runEcgResearchUpload(uploadId: string): Promise<EcgResearchResult> {
  return apiJson(`/ecg-research/run-upload/${encodeURIComponent(uploadId)}`, {
    method: "POST",
  });
}
