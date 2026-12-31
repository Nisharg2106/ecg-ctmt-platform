import { useQuery } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import EcgCanvasViewer from "./EcgCanvasViewer";
import {
  EcgWaveformResponse,
  fetchEcgWaveform,
  fetchPagePreviewUrl,
  fetchUploadExtractions,
  ModalityStatus,
  parseNormalizedSourceRegion,
  PrintedEcgPage,
  SourcePageHighlight,
  StageBEcgExtraction,
  StageCCtmtMeasurement,
} from "../api/pdfManifest";

const MODALITY_STATUS_STYLE: Record<ModalityStatus, string> = {
  processing: "bg-blue-100 text-blue-800 border-blue-200",
  ready: "bg-emerald-100 text-emerald-800 border-emerald-200",
  failed: "bg-red-100 text-red-800 border-red-200",
  needs_review: "bg-amber-100 text-amber-900 border-amber-200",
  unavailable: "bg-slate-100 text-slate-600 border-slate-200",
};

const MODALITY_STATUS_LABEL: Record<ModalityStatus, string> = {
  processing: "Processing",
  ready: "Ready",
  failed: "Failed",
  needs_review: "Needs review",
  unavailable: "Unavailable",
};

const MEAS_STATUS_STYLE: Record<string, string> = {
  extracted: "bg-emerald-50 text-emerald-800 border-emerald-200",
  missing: "bg-amber-50 text-amber-900 border-amber-200",
  not_applicable: "bg-slate-100 text-slate-600 border-slate-200",
  ambiguous: "bg-orange-100 text-orange-900 border-orange-300",
  unreadable: "bg-red-50 text-red-800 border-red-200",
};

function formatPhaseLabel(phase: string): string {
  if (!phase) return "Unspecified phase";
  return phase.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
}

function formatFieldName(name: string): string {
  return name.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
}

function formatMeasurementValue(m: StageCCtmtMeasurement): string {
  if (m.status === "missing") return "Missing (-- )";
  if (m.status === "not_applicable") return "Not applicable (-)";
  if (m.status === "unreadable") return "Unreadable";
  if (m.value_text) return m.value_text;
  if (m.systolic !== null && m.diastolic !== null) return `${m.systolic}/${m.diastolic}`;
  if (m.numeric_value !== null) return String(m.numeric_value);
  return "—";
}

function summarizeWaveformRange(xValues: number[], yValues: (number | null)[]): {
  hasSamples: boolean;
  xMin: number;
  xMax: number;
  yMin: number;
  yMax: number;
  gapCount: number;
} {
  const finitePairs: Array<[number, number]> = [];
  let gapCount = 0;
  let inGap = false;
  for (let i = 0; i < xValues.length; i += 1) {
    const y = yValues[i];
    if (y === null || !Number.isFinite(y) || !Number.isFinite(xValues[i])) {
      if (!inGap && i > 0) {
        gapCount += 1;
        inGap = true;
      }
      continue;
    }
    inGap = false;
    finitePairs.push([xValues[i], y]);
  }
  if (finitePairs.length === 0) {
    return { hasSamples: false, xMin: 0, xMax: 1, yMin: -1, yMax: 1, gapCount };
  }

  let xMin = finitePairs[0][0];
  let xMax = finitePairs[0][0];
  let yMin = finitePairs[0][1];
  let yMax = finitePairs[0][1];
  for (const [x, y] of finitePairs) {
    if (x < xMin) xMin = x;
    if (x > xMax) xMax = x;
    if (y < yMin) yMin = y;
    if (y > yMax) yMax = y;
  }
  return { hasSamples: true, xMin, xMax, yMin, yMax, gapCount };
}

function ExtractedWaveformPlot({ waveform }: { waveform: EcgWaveformResponse }) {
  const { hasSamples, xMin, xMax, yMin, yMax, gapCount } = useMemo(
    () => summarizeWaveformRange(waveform.x_values, waveform.y_values),
    [waveform.x_values, waveform.y_values]
  );

  return (
    <div className="space-y-2 rounded border border-slate-200 bg-white p-3">
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-semibold text-slate-900">Lead {waveform.lead_name}</span>
          {waveform.is_calibrated ? (
            <span className="rounded bg-emerald-100 px-2 py-0.5 text-[11px] font-medium text-emerald-800">
              Calibrated ({waveform.x_unit} / {waveform.y_unit})
            </span>
          ) : (
            <span className="rounded bg-amber-100 px-2 py-0.5 text-[11px] font-semibold text-amber-900">
              Uncalibrated (pixel trace — not in seconds or mV)
            </span>
          )}
          {gapCount > 0 && (
            <span className="rounded bg-slate-100 px-2 py-0.5 text-[11px] text-slate-700">
              {gapCount} missing sample gap{gapCount > 1 ? "s" : ""} shown
            </span>
          )}
        </div>
        <div className="text-[11px] text-slate-500">
          {waveform.returned_samples}/{waveform.total_samples} pts{waveform.downsampled ? " (bounded)" : ""}
        </div>
      </div>

      <div className="flex flex-wrap gap-3 text-[11px] text-slate-600">
        <span>
          Sampling rate: <strong>{waveform.sampling_rate_hz !== null ? `${waveform.sampling_rate_hz} Hz` : "Unknown"}</strong>
        </span>
        <span>
          Paper speed: <strong>{waveform.paper_speed_mm_s !== null ? `${waveform.paper_speed_mm_s} mm/s` : "Unknown"}</strong>
        </span>
        <span>
          Gain: <strong>{waveform.voltage_gain_mm_mv !== null ? `${waveform.voltage_gain_mm_mv} mm/mV` : "Unknown"}</strong>
        </span>
        {waveform.signal_quality_snr !== null && (
          <span>
            SNR: <strong>{waveform.signal_quality_snr.toFixed(1)} dB</strong>
          </span>
        )}
        {waveform.confidence !== null && (
          <span>
            Confidence: <strong>{(waveform.confidence * 100).toFixed(0)}%</strong>
          </span>
        )}
      </div>

      {!hasSamples ? (
        <div className="flex h-40 items-center justify-center rounded border border-dashed border-slate-300 bg-slate-50 text-xs text-slate-500">
          No plottable samples for Lead {waveform.lead_name}.
        </div>
      ) : (
        <div className="space-y-1">
          <EcgCanvasViewer extractedWaveform={waveform} compact />
          <div className="flex justify-between text-[10px] text-slate-500">
            <span>
              X: {xMin.toFixed(2)} – {xMax.toFixed(2)} {waveform.x_unit}
            </span>
            <span>
              Y: {yMin.toFixed(2)} – {yMax.toFixed(2)} {waveform.y_unit}
            </span>
          </div>
        </div>
      )}
    </div>
  );
}

function EcgInspectionSection({
  uploadId,
  extractions,
}: {
  uploadId: string;
  extractions: StageBEcgExtraction[];
}) {
  const [selectedExtractionId, setSelectedExtractionId] = useState<string>(
    extractions[0]?.extraction_id ?? ""
  );
  const selectedExtraction =
    extractions.find((e) => e.extraction_id === selectedExtractionId) ?? extractions[0];

  const defaultLead = useMemo(() => {
    if (!selectedExtraction) return "";
    const withWaveform = selectedExtraction.leads.find((l) => l.has_waveform);
    return withWaveform?.lead_name ?? selectedExtraction.leads[0]?.lead_name ?? "";
  }, [selectedExtraction]);

  const [selectedLead, setSelectedLead] = useState<string>(defaultLead);
  const [showRegionOverlay, setShowRegionOverlay] = useState<boolean>(true);

  useEffect(() => {
    if (!selectedExtraction) return;
    const stillExists = selectedExtraction.leads.some((l) => l.lead_name === selectedLead);
    if (!stillExists) {
      setSelectedLead(defaultLead);
    }
  }, [selectedExtraction, selectedLead, defaultLead]);

  const selectedLeadMeta = selectedExtraction?.leads.find((l) => l.lead_name === selectedLead);

  const previewQuery = useQuery({
    queryKey: ["ecg-page-preview", uploadId, selectedExtraction?.job_id, selectedExtraction?.page_number],
    queryFn: () =>
      fetchPagePreviewUrl(uploadId, selectedExtraction!.job_id, selectedExtraction!.page_number),
    enabled: Boolean(selectedExtraction),
  });

  const waveformQuery = useQuery({
    queryKey: ["ecg-waveform", uploadId, selectedExtraction?.extraction_id, selectedLead],
    queryFn: () => fetchEcgWaveform(uploadId, selectedExtraction!.extraction_id, selectedLead),
    enabled: Boolean(selectedExtraction && selectedLead && selectedLeadMeta?.has_waveform),
  });

  if (!selectedExtraction) {
    return (
      <div className="rounded border border-dashed border-slate-300 bg-slate-50 p-4 text-sm text-slate-600">
        No ECG extraction result is available for this upload.
      </div>
    );
  }

  const isCompleteLeadStatus = (status: string) => status === "SUCCESS" || status === "extracted";
  const missingLeads = selectedExtraction.leads.filter((l) => !isCompleteLeadStatus(l.status));

  return (
    <div className="space-y-3">
      {extractions.length > 1 && (
        <div className="flex flex-wrap gap-2">
          {extractions.map((ext) => (
            <button
              key={ext.extraction_id}
              type="button"
              onClick={() => setSelectedExtractionId(ext.extraction_id)}
              className={`rounded border px-2.5 py-1 text-xs font-medium ${
                ext.extraction_id === selectedExtraction.extraction_id
                  ? "border-slate-900 bg-slate-900 text-white"
                  : "border-slate-300 bg-white text-slate-700 hover:bg-slate-50"
              }`}
            >
              ECG Page {ext.page_number} ({ext.calibration_state})
            </button>
          ))}
        </div>
      )}

      <div className="flex flex-wrap items-center gap-2 text-xs text-slate-600">
        <span className="rounded bg-slate-100 px-2 py-0.5 font-medium text-slate-800">
          Page {selectedExtraction.page_number}
        </span>
        <span className="rounded bg-slate-100 px-2 py-0.5">
          Layout: {selectedExtraction.layout_type}
        </span>
        <span className="rounded bg-slate-100 px-2 py-0.5">
          Calibration: {selectedExtraction.calibration_state}
        </span>
        {missingLeads.length > 0 && (
          <span className="rounded bg-amber-100 px-2 py-0.5 font-medium text-amber-900">
            Missing/incomplete leads: {missingLeads.map((l) => l.lead_name).join(", ")}
          </span>
        )}
      </div>

      <div className="flex flex-wrap gap-1.5" role="group" aria-label="ECG lead selector">
        {selectedExtraction.leads.map((ld) => {
          const isSelected = ld.lead_name === selectedLead;
          const isMissing = !isCompleteLeadStatus(ld.status) || !ld.has_waveform;
          return (
            <button
              key={ld.lead_name}
              type="button"
              onClick={() => setSelectedLead(ld.lead_name)}
              className={`rounded border px-2.5 py-1 text-xs font-medium ${
                isSelected
                  ? "border-rose-700 bg-rose-700 text-white"
                  : isMissing
                  ? "border-amber-300 bg-amber-50 text-amber-900"
                  : "border-slate-300 bg-white text-slate-700 hover:bg-slate-50"
              }`}
            >
              {ld.lead_name}
              {isMissing ? ` (${ld.status})` : ""}
            </button>
          );
        })}
      </div>

      <div className="grid gap-4 lg:grid-cols-2">
        <div className="rounded border border-slate-200 bg-slate-50 p-3">
          <div className="mb-2 flex flex-wrap items-center justify-between gap-2 text-xs font-semibold text-slate-700">
            <span>Original ECG PDF Page {selectedExtraction.page_number}</span>
            {selectedLeadMeta?.source_page_box && (
              <label className="flex cursor-pointer items-center gap-1.5 font-normal text-slate-600">
                <input
                  type="checkbox"
                  checked={showRegionOverlay}
                  onChange={(e) => setShowRegionOverlay(e.target.checked)}
                />
                Show extraction region
              </label>
            )}
          </div>
          {previewQuery.isLoading && <p className="text-xs text-slate-500">Loading page preview…</p>}
          {previewQuery.isError && (
            <p className="text-xs text-slate-500">Original page preview unavailable.</p>
          )}
          {previewQuery.data && (
            <div className="relative inline-block max-w-full">
              <img
                src={previewQuery.data}
                alt={`Original ECG PDF page ${selectedExtraction.page_number}`}
                className="block max-h-72 w-auto max-w-full rounded border border-slate-200 bg-white"
              />
              {showRegionOverlay && selectedLeadMeta?.source_page_box && (
                <div
                  data-testid="lead-region-overlay"
                  aria-label={`Extraction region for ${selectedLeadMeta.lead_name} (${selectedLeadMeta.status})`}
                  style={{
                    left: `${selectedLeadMeta.source_page_box.x0 * 100}%`,
                    top: `${selectedLeadMeta.source_page_box.y0 * 100}%`,
                    width: `${(selectedLeadMeta.source_page_box.x1 - selectedLeadMeta.source_page_box.x0) * 100}%`,
                    height: `${(selectedLeadMeta.source_page_box.y1 - selectedLeadMeta.source_page_box.y0) * 100}%`,
                  }}
                  className={`pointer-events-none absolute border-2 ${
                    isCompleteLeadStatus(selectedLeadMeta.status)
                      ? "border-emerald-600 bg-emerald-500/10"
                      : "border-amber-600 bg-amber-500/15"
                  }`}
                >
                  <span
                    className={`absolute -top-5 left-0 whitespace-nowrap rounded px-1.5 py-0.5 text-[10px] font-semibold text-white shadow ${
                      isCompleteLeadStatus(selectedLeadMeta.status) ? "bg-emerald-700" : "bg-amber-700"
                    }`}
                  >
                    Extraction region · {selectedLeadMeta.lead_name} ({selectedLeadMeta.status})
                  </span>
                </div>
              )}
            </div>
          )}
        </div>

        <div>
          {selectedLeadMeta && !selectedLeadMeta.has_waveform ? (
            <div className="flex h-full min-h-[12rem] flex-col items-center justify-center rounded border border-dashed border-amber-300 bg-amber-50 p-4 text-center text-xs text-amber-900">
              <p className="font-semibold">
                Lead {selectedLeadMeta.lead_name} waveform unavailable ({selectedLeadMeta.status})
              </p>
              {selectedLeadMeta.error_message && <p className="mt-1">{selectedLeadMeta.error_message}</p>}
            </div>
          ) : waveformQuery.isLoading ? (
            <div className="rounded border border-slate-200 bg-white p-4 text-xs text-slate-500">
              Loading Lead {selectedLead} waveform…
            </div>
          ) : waveformQuery.isError ? (
            <div className="rounded border border-red-200 bg-red-50 p-4 text-xs text-red-800">
              Could not load Lead {selectedLead} waveform.
            </div>
          ) : waveformQuery.data ? (
            <ExtractedWaveformPlot waveform={waveformQuery.data} />
          ) : null}
        </div>
      </div>
    </div>
  );
}

function CtmtMeasurementRow({
  m,
  onOpenSourcePage,
}: {
  m: StageCCtmtMeasurement;
  onOpenSourcePage: (jobId: string, pageNumber: number, highlight?: SourcePageHighlight) => void;
}) {
  const validRegion = parseNormalizedSourceRegion(m.source_region);
  const fieldLabel = formatFieldName(m.field_name);
  return (
    <tr className="border-t border-slate-100 text-xs">
      <td className="py-1.5 pr-3 font-medium text-slate-800">{fieldLabel}</td>
      <td className="py-1.5 pr-3 font-mono text-slate-900">
        {formatMeasurementValue(m)}
        {m.unit && m.status === "extracted" ? ` ${m.unit}` : ""}
        {m.unit && m.status !== "extracted" ? ` (${m.unit})` : ""}
      </td>
      <td className="py-1.5 pr-3">
        <span
          className={`inline-block rounded border px-1.5 py-0.5 text-[10px] font-semibold uppercase ${
            MEAS_STATUS_STYLE[m.status] ?? "bg-slate-100 text-slate-700 border-slate-200"
          }`}
        >
          {m.status.replace(/_/g, " ")}
        </span>
      </td>
      <td className="py-1.5 pr-3 text-slate-500">{m.extraction_method}</td>
      <td className="py-1.5">
        {m.source_page !== null ? (
          <button
            type="button"
            onClick={() =>
              onOpenSourcePage(m.job_id, m.source_page!, {
                label: fieldLabel,
                status: m.status,
                sourceRegion: validRegion,
              })
            }
            aria-label={
              validRegion
                ? `Page ${m.source_page} (highlight ${fieldLabel} region)`
                : `Page ${m.source_page}`
            }
            className="text-indigo-700 underline hover:text-indigo-900"
          >
            Page {m.source_page}
            {validRegion ? " · region" : ""}
          </button>
        ) : (
          <span className="text-slate-400">No source page</span>
        )}
      </td>
    </tr>
  );
}

const PRINTED_ECG_FIELDS = [
  ["heart_rate_bpm", "Heart rate", "bpm"],
  ["pr_ms", "PR interval", "ms"],
  ["qrs_ms", "QRS duration", "ms"],
  ["qt_ms", "QT interval", "ms"],
  ["qtc_ms", "QTc interval", "ms"],
  ["paper_speed_mm_per_s", "Paper speed", "mm/s"],
  ["gain_mm_per_mV", "Voltage gain", "mm/mV"],
] as const;

function PrintedEcgSection({
  pages,
  isProcessing,
  onOpenSourcePage,
}: {
  pages: PrintedEcgPage[];
  isProcessing: boolean;
  onOpenSourcePage: (jobId: string, pageNumber: number) => void;
}) {
  return (
    <section className="space-y-3" aria-labelledby="printed-ecg-heading">
      <div>
        <h3 id="printed-ecg-heading" className="text-sm font-semibold text-slate-900">
          Printed ECG measurements
        </h3>
        <p className="text-xs text-slate-600">
          Values read from the report. Verify them against the source page.
        </p>
      </div>
      {pages.length === 0 && (
        <p className="text-sm text-slate-600">
          {isProcessing ? "Reading the PDF…" : "No printed ECG measurements are available."}
        </p>
      )}
      {pages.map((page) => (
        <article
          key={`${page.job_id}:${page.page_number}`}
          className="space-y-2 rounded border border-slate-200 p-3"
        >
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <button
              type="button"
              className="font-semibold text-indigo-700 underline underline-offset-2"
              onClick={() => onOpenSourcePage(page.job_id, page.page_number)}
            >
              PDF {page.file_index + 1}, page {page.page_number}
            </button>
            <span className="text-slate-600">{page.source === "embedded" ? "PDF text" : "OCR"}</span>
            <span className="rounded bg-amber-50 px-2 py-0.5 font-medium text-amber-900">
              Unverified
            </span>
          </div>
          <dl className="grid grid-cols-2 gap-x-4 gap-y-2 text-xs sm:grid-cols-4">
            {PRINTED_ECG_FIELDS.map(([key, label, unit]) => (
              <div key={key}>
                <dt className="text-slate-600">{label}</dt>
                <dd className="font-medium text-slate-900">
                  {page.fields[key] == null ? "Not available" : `${page.fields[key]} ${unit}`}
                </dd>
              </div>
            ))}
          </dl>
        </article>
      ))}
    </section>
  );
}

export default function UploadExtractionPanel({
  uploadId,
  isClassifying = false,
  onOpenSourcePage,
}: {
  uploadId: string;
  isClassifying?: boolean;
  onOpenSourcePage: (jobId: string, pageNumber: number, highlight?: SourcePageHighlight) => void;
}) {
  const query = useQuery({
    queryKey: ["upload-extractions", uploadId],
    queryFn: () => fetchUploadExtractions(uploadId),
    enabled: uploadId !== "",
    refetchInterval: (q) => {
      if (q.state.status === "error") return false;
      const d = q.state.data;
      if (!d) return 2000;
      if (isClassifying || d.ecg_status === "processing" || d.ctmt_status === "processing") {
        return 2000;
      }
      return false;
    },
  });

  if (query.isLoading) {
    return (
      <section className="rounded-lg border border-slate-200 bg-white p-5 text-sm text-slate-600">
        Loading extracted ECG and CTMT measurements…
      </section>
    );
  }

  if (query.isError) {
    return (
      <section role="alert" className="rounded-lg border border-red-200 bg-red-50 p-4 text-sm text-red-800">
        Could not load extraction details:{" "}
        {query.error instanceof Error ? query.error.message : "unknown error"}
      </section>
    );
  }

  const data = query.data;
  if (!data) return null;

  const allEcgLeads = data.ecg_extractions.flatMap((ext) => ext.leads);
  const successLeadCount = allEcgLeads.filter((l) => l.status === "SUCCESS").length;
  const partialLeadCount = allEcgLeads.filter((l) => l.status === "PARTIAL").length;
  const overlapClippedLeadCount = allEcgLeads.filter((l) => l.status === "OVERLAP_OR_CLIPPED").length;

  return (
    <section className="space-y-5 rounded-lg border border-slate-200 bg-white p-5">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 pb-3">
        <div>
          <h2 className="text-base font-semibold text-slate-900">Extracted Modality Measurements</h2>
          <p className="text-xs text-slate-500">
            Latest extraction runs (`is_current`) for clinician verification
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <span className={`rounded border px-2.5 py-1 font-semibold ${MODALITY_STATUS_STYLE[data.ecg_status]}`}>
            ECG: {MODALITY_STATUS_LABEL[data.ecg_status]}
          </span>
          {data.ecg_status === "ready" && (
            <span className="text-slate-600">(Ready = extraction finished)</span>
          )}
          {allEcgLeads.length > 0 && (
            <span
              data-testid="ecg-lead-status-counts"
              className="rounded border border-slate-200 bg-slate-50 px-2.5 py-1 font-medium text-slate-700"
            >
              {successLeadCount} verified (SUCCESS) · {partialLeadCount} PARTIAL · {overlapClippedLeadCount} OVERLAP_OR_CLIPPED
            </span>
          )}
          <span className={`rounded border px-2.5 py-1 font-semibold ${MODALITY_STATUS_STYLE[data.ctmt_status]}`}>
            CTMT: {MODALITY_STATUS_LABEL[data.ctmt_status]}
          </span>
        </div>
      </div>

      {data.approved_snapshot && (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded border border-emerald-300 bg-emerald-50 p-3 text-xs text-emerald-950">
          <div className="space-y-0.5">
            <div className="font-semibold">
              Approved Review Snapshot ({data.approved_snapshot.status.replace(/_/g, " ")})
              {data.approved_snapshot.extraction_snapshot_id
                ? ` · Snapshot ${data.approved_snapshot.extraction_snapshot_id}`
                : ""}
            </div>
            <div>
              {data.approved_snapshot.is_superseded
                ? "A newer extraction rerun is shown below. The approved review link preserves the exact runs the clinician approved."
                : "Matches the latest extraction runs shown below."}
            </div>
          </div>
          <Link
            to={`/review/${data.approved_snapshot.draft_report_id}`}
            className="rounded border border-emerald-700 bg-white px-2.5 py-1 font-semibold text-emerald-800 hover:bg-emerald-100"
          >
            View Approved Snapshot
          </Link>
        </div>
      )}

      <PrintedEcgSection
        pages={data.printed_ecg_pages ?? []}
        isProcessing={isClassifying || data.ecg_status === "processing"}
        onOpenSourcePage={onOpenSourcePage}
      />

      <div className="space-y-3 border-t border-slate-200 pt-4">
        <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-500">
          Stage B — ECG Digitization
        </h3>
        <EcgInspectionSection uploadId={uploadId} extractions={data.ecg_extractions} />
      </div>

      <div className="space-y-3 border-t border-slate-200 pt-4">
        <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-500">
          Stage C — CTMT Measurements
        </h3>
        {data.ctmt_extractions.length === 0 ? (
          <div className="rounded border border-dashed border-slate-300 bg-slate-50 p-4 text-sm text-slate-600">
            No CTMT extraction result is available for this upload.
          </div>
        ) : (
          data.ctmt_extractions.map((ctmt) => {
            const summaryMeas = ctmt.measurements.filter((m) => m.scope === "summary");
            const stageGroups = new Map<string, StageCCtmtMeasurement[]>();
            for (const m of ctmt.measurements.filter((x) => x.scope !== "summary")) {
              const key = m.phase || "unspecified";
              const list = stageGroups.get(key) ?? [];
              list.push(m);
              stageGroups.set(key, list);
            }

            return (
              <div key={ctmt.extraction_id} className="space-y-4 rounded border border-slate-200 p-4">
                <div className="flex flex-wrap items-center gap-2 text-xs text-slate-600">
                  <span className="font-semibold text-slate-900">Template: {ctmt.template_name}</span>
                  <span className="rounded bg-slate-100 px-2 py-0.5">Status: {ctmt.extraction_status}</span>
                  {ctmt.review_required && (
                    <span className="rounded bg-amber-100 px-2 py-0.5 font-semibold text-amber-900">
                      Review required
                    </span>
                  )}
                </div>

                {summaryMeas.length > 0 && (
                  <div className="space-y-1">
                    <h4 className="text-xs font-semibold text-slate-700">Summary Measurements</h4>
                    <div className="overflow-x-auto">
                      <table className="w-full text-left">
                        <thead>
                          <tr className="text-[11px] text-slate-500">
                            <th className="py-1 pr-3">Measurement</th>
                            <th className="py-1 pr-3">Value</th>
                            <th className="py-1 pr-3">Status</th>
                            <th className="py-1 pr-3">Method</th>
                            <th className="py-1">Source</th>
                          </tr>
                        </thead>
                        <tbody>
                          {summaryMeas.map((m) => (
                            <CtmtMeasurementRow key={m.id} m={m} onOpenSourcePage={onOpenSourcePage} />
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </div>
                )}

                {Array.from(stageGroups.entries()).map(([phase, rows]) => (
                  <div key={phase} className="space-y-1">
                    <h4 className="text-xs font-semibold text-slate-700">{formatPhaseLabel(phase)}</h4>
                    <div className="overflow-x-auto">
                      <table className="w-full text-left">
                        <thead>
                          <tr className="text-[11px] text-slate-500">
                            <th className="py-1 pr-3">Measurement</th>
                            <th className="py-1 pr-3">Value</th>
                            <th className="py-1 pr-3">Status</th>
                            <th className="py-1 pr-3">Method</th>
                            <th className="py-1">Source</th>
                          </tr>
                        </thead>
                        <tbody>
                          {rows.map((m) => (
                            <CtmtMeasurementRow key={m.id} m={m} onOpenSourcePage={onOpenSourcePage} />
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </div>
                ))}
              </div>
            );
          })
        )}
      </div>
    </section>
  );
}
