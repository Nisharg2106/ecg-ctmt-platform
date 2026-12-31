import { apiJson } from "./client";

export interface EcgLeadData {
  lead_name: string;
  samples_mv: number[];
  samples_preprocessed?: number[] | null;
  sampling_rate_hz: number;
  duration_seconds: number;
  amplitude_min_mv: number;
  amplitude_max_mv: number;
  amplitude_peak_to_peak_mv: number;
  snr_db: number;
  is_flatline: boolean;
}

export interface EcgScenarioInfo {
  id: string;
  name: string;
  description: string;
  default_hr_bpm: number;
  has_ischemia: boolean;
  has_noise: boolean;
}

export interface EcgSignalResponse {
  scenario_id: string;
  scenario_name: string;
  sampling_rate_hz: number;
  duration_seconds: number;
  total_samples_per_lead: number;
  paper_speed_mm_s: number;
  gain_mm_per_mv: number;
  leads: EcgLeadData[];
  heart_rate_bpm: number;
  is_synthetic: boolean;
  synthetic_disclaimer: string;
  normalizer_mode: string;
  normalizer_parameter_hash?: string | null;
  lead_order: string[];
}

export interface EcgValidationRequest {
  signal_matrix: number[][];
  lead_names?: string[];
  sampling_rate_hz?: number;
  normalizer_mode?: "zscore" | "robust";
}

export interface EcgValidationResponse {
  valid: boolean;
  n_leads: number;
  n_samples: number;
  duration_seconds: number;
  sampling_rate_hz: number;
  anomalies: string[];
  flatline_leads: string[];
  snr_per_lead: Record<string, number>;
  preprocessed_leads?: EcgLeadData[] | null;
}

export async function fetchEcgScenarios(): Promise<EcgScenarioInfo[]> {
  return await apiJson<EcgScenarioInfo[]>("/ecg/scenarios");
}

export async function fetchSyntheticEcg(params?: {
  scenario?: string;
  durationSeconds?: number;
  samplingRateHz?: number;
  paperSpeedMmS?: number;
  gainMmPerMv?: number;
  normalizerMode?: "zscore" | "robust";
}): Promise<EcgSignalResponse> {
  const query = new URLSearchParams();
  if (params?.scenario) query.set("scenario", params.scenario);
  if (params?.durationSeconds) query.set("duration_seconds", String(params.durationSeconds));
  if (params?.samplingRateHz) query.set("sampling_rate_hz", String(params.samplingRateHz));
  if (params?.paperSpeedMmS) query.set("paper_speed_mm_s", String(params.paperSpeedMmS));
  if (params?.gainMmPerMv) query.set("gain_mm_per_mv", String(params.gainMmPerMv));
  if (params?.normalizerMode) query.set("normalizer_mode", params.normalizerMode);

  const qs = query.toString();
  return await apiJson<EcgSignalResponse>(`/ecg/synthetic${qs ? `?${qs}` : ""}`);
}

export async function validateEcgSignal(
  payload: EcgValidationRequest
): Promise<EcgValidationResponse> {
  return await apiJson<EcgValidationResponse>("/ecg/validate", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}
