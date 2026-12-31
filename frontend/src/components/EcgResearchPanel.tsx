import { useMutation, useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import {
  EcgResearchResult,
  fetchEcgResearchDemoRecords,
  fetchEcgResearchUploads,
  runEcgResearchDemo,
  runEcgResearchUpload,
} from "../api/ecgResearch";

export default function EcgResearchPanel() {
  const demoQuery = useQuery({
    queryKey: ["ecg-research-demo-records"],
    queryFn: fetchEcgResearchDemoRecords,
  });
  const uploadsQuery = useQuery({
    queryKey: ["ecg-research-uploads"],
    queryFn: fetchEcgResearchUploads,
  });

  const [selectedRecordId, setSelectedRecordId] = useState<string>("");
  const [selectedUploadId, setSelectedUploadId] = useState<string>("");
  const [result, setResult] = useState<EcgResearchResult | null>(null);

  useEffect(() => {
    const first = demoQuery.data?.records[0]?.record_id;
    if (!selectedRecordId && first) {
      setSelectedRecordId(first);
    }
  }, [demoQuery.data, selectedRecordId]);

  useEffect(() => {
    const firstUpload = uploadsQuery.data?.uploads[0]?.upload_id;
    if (!selectedUploadId && firstUpload) {
      setSelectedUploadId(firstUpload);
    }
  }, [uploadsQuery.data, selectedUploadId]);

  const demoMutation = useMutation({
    mutationFn: (recordId: string) => runEcgResearchDemo(recordId),
    onSuccess: (res) => setResult(res),
  });

  const uploadMutation = useMutation({
    mutationFn: (uploadId: string) => runEcgResearchUpload(uploadId),
    onSuccess: (res) => setResult(res),
  });

  const records = demoQuery.data?.records ?? [];
  const uploads = uploadsQuery.data?.uploads ?? [];
  const activeRecordId = selectedRecordId || records[0]?.record_id || "";
  const activeUploadId = selectedUploadId || uploads[0]?.upload_id || "";
  const isRunning = demoMutation.isPending || uploadMutation.isPending;
  const errorObj = demoMutation.error ?? uploadMutation.error;

  return (
    <section
      aria-labelledby="ecg-research-heading"
      className="space-y-4 rounded-lg border border-indigo-200 bg-white p-5"
    >
      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-slate-200 pb-3">
        <div>
          <h2 id="ecg-research-heading" className="text-base font-semibold text-slate-900">
            ECG Research Model (Offline PTB-XL Checkpoint)
          </h2>
          <p className="text-xs text-slate-600">
            Runs the frozen 62-feature PTB-XL v1.0.3 logistic-regression checkpoint (threshold 0.56). Separate from
            clinical prediction cards and patient reports.
          </p>
        </div>
        <span className="rounded border border-indigo-200 bg-indigo-50 px-2.5 py-1 text-xs font-semibold text-indigo-900">
          ECG-only research output
        </span>
      </div>

      <div className="grid gap-4 md:grid-cols-2">
        <div className="space-y-2 rounded border border-slate-200 bg-slate-50 p-3">
          <div className="text-xs font-semibold text-slate-800">1. Public PTB-XL 100 Hz Digital Demo</div>
          <div className="flex flex-wrap items-center gap-2">
            <select
              aria-label="Public PTB-XL demo record"
              value={activeRecordId}
              onChange={(e) => setSelectedRecordId(e.target.value)}
              className="rounded border border-slate-300 bg-white px-2.5 py-1.5 text-sm"
            >
              {records.map((r) => (
                <option key={r.record_id} value={r.record_id}>
                  {r.record_id} ({r.diag_superclasses}, {r.sample_rate_hz} Hz)
                </option>
              ))}
            </select>
            <button
              type="button"
              disabled={!activeRecordId || isRunning}
              onClick={() => demoMutation.mutate(activeRecordId)}
              className="rounded bg-indigo-700 px-3 py-1.5 text-xs font-semibold text-white hover:bg-indigo-800 disabled:opacity-50"
            >
              Run ECG research model
            </button>
          </div>
        </div>

        <div className="space-y-2 rounded border border-slate-200 bg-slate-50 p-3">
          <div className="text-xs font-semibold text-slate-800">2. Uploaded 12-Lead PDF (Stage B Check)</div>
          <div className="flex flex-wrap items-center gap-2">
            <select
              aria-label="Uploaded PDF for ECG research model"
              value={activeUploadId}
              onChange={(e) => setSelectedUploadId(e.target.value)}
              className="max-w-xs rounded border border-slate-300 bg-white px-2.5 py-1.5 text-sm"
            >
              {uploads.length === 0 && <option value="">No uploads yet</option>}
              {uploads.map((u) => (
                <option key={u.upload_id} value={u.upload_id}>
                  {u.hospital_reference_key} ({u.upload_id.slice(0, 8)})
                </option>
              ))}
            </select>
            <button
              type="button"
              disabled={!activeUploadId || isRunning}
              onClick={() => uploadMutation.mutate(activeUploadId)}
              className="rounded border border-indigo-700 bg-white px-3 py-1.5 text-xs font-semibold text-indigo-800 hover:bg-indigo-50 disabled:opacity-50"
            >
              Run ECG research model on PDF
            </button>
          </div>
        </div>
      </div>

      {errorObj && (
        <p role="alert" className="rounded border border-red-200 bg-red-50 p-2 text-xs text-red-800">
          Could not run ECG research model: {errorObj instanceof Error ? errorObj.message : "unknown error"}
        </p>
      )}

      {result && (
        <div
          data-testid="ecg-research-result"
          className="space-y-2 rounded border border-slate-200 bg-slate-50 p-4 text-sm"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="font-semibold text-slate-900">{result.label}</span>
            {result.scored && result.threshold_status && (
              <span
                className={`rounded px-2 py-0.5 text-xs font-semibold ${
                  result.threshold_status === "above"
                    ? "bg-amber-100 text-amber-900"
                    : "bg-emerald-100 text-emerald-900"
                }`}
              >
                {result.threshold_status === "above" ? "Above 0.56" : "Below 0.56"}
              </span>
            )}
          </div>
          <div className="grid gap-1 text-xs text-slate-700 sm:grid-cols-2">
            <div>
              <span className="font-medium text-slate-900">Record ID:</span> {result.record_id}
            </div>
            <div>
              <span className="font-medium text-slate-900">Input source:</span> {result.input_source}
            </div>
            <div>
              <span className="font-medium text-slate-900">Model score:</span>{" "}
              {result.scored && result.score !== null ? result.score.toFixed(4) : "Withheld"}
            </div>
            <div>
              <span className="font-medium text-slate-900">Frozen threshold:</span> {result.threshold.toFixed(2)}
            </div>
          </div>
          {!result.scored && result.withholding_reasons.length > 0 && (
            <div className="rounded border border-amber-200 bg-amber-50 p-2 text-xs text-amber-900">
              <div className="font-semibold">Scoring withheld — missing or unverified Stage B inputs:</div>
              <ul className="mt-1 list-inside list-disc">
                {result.withholding_reasons.map((r) => (
                  <li key={r}>{r}</li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}
    </section>
  );
}
