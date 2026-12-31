import { useState } from "react";
import PagePreview from "./PagePreview";
import {
  DOCUMENT_FLAG_LABELS,
  REVIEW_REASON_LABELS,
  isActive,
  previewPath,
  type PageType,
  type PdfManifest,
  type PdfPage,
} from "../api/pdfManifest";

const TYPE_STYLE: Record<PageType, string> = {
  ecg: "bg-blue-100 text-blue-800",
  ctmt: "bg-emerald-100 text-emerald-800",
  other: "bg-slate-200 text-slate-700",
  uncertain: "bg-amber-100 text-amber-800",
};
const TYPE_LABEL: Record<PageType, string> = { ecg: "ECG", ctmt: "CTMT", other: "Other", uncertain: "Uncertain" };
const ROUTING_LABEL: Record<string, string> = {
  extracted: "Sent to analysis",
  skipped: "Not relevant, skipped",
  held_for_review: "Held for review",
  failed: "Processing failed",
};
type Filter = "all" | PageType | "review";

const label = (map: Record<string, string>, key: string): string => map[key] ?? key.replace(/_/g, " ");

function StatusChip({ manifest }: { manifest: PdfManifest }) {
  const style: Record<string, string> = {
    queued: "bg-slate-200 text-slate-700",
    processing: "bg-blue-100 text-blue-800",
    completed: "bg-emerald-100 text-emerald-800",
    failed: "bg-red-100 text-red-800",
    rejected: "bg-red-100 text-red-800",
  };
  return <span className={`rounded px-2 py-0.5 text-xs font-medium ${style[manifest.status] ?? ""}`}>{manifest.status}</span>;
}

export default function ManifestCard({ manifest }: { manifest: PdfManifest }) {
  const [filter, setFilter] = useState<Filter>("all");
  const [selected, setSelected] = useState<PdfPage | null>(null);
  const counts = manifest.summary.pages_by_type;
  const pages = manifest.pages.filter((p) =>
    filter === "all" ? true : filter === "review" ? p.review_status === "required" : p.page_type === filter,
  );
  const groups = manifest.groups;

  return (
    <section className="space-y-4 rounded-lg border border-slate-200 bg-white p-5">
      <div className="flex flex-wrap items-center gap-3">
        <h2 className="font-semibold">PDF {manifest.file_index + 1}</h2>
        <StatusChip manifest={manifest} />
        <span className="text-xs text-slate-500">
          {manifest.page_count ?? "?"} pages · pipeline {manifest.pipeline_version ?? "n/a"} · attempts {manifest.attempts}
        </span>
      </div>

      {isActive(manifest.status) && <p className="text-sm text-slate-600">Analysing pages… this view refreshes automatically.</p>}
      {manifest.status === "rejected" && (
        <p role="alert" className="text-sm text-red-700">
          This PDF could not be processed (damaged, password-protected, or over the page limit). Please upload a valid PDF.
        </p>
      )}
      {manifest.status === "failed" && (
        <p role="alert" className="text-sm text-red-700">Processing failed unexpectedly. Please try uploading again.</p>
      )}

      {manifest.status === "completed" && (
        <>
          <div className="grid grid-cols-2 gap-3 text-center text-sm sm:grid-cols-5">
            {(["ecg", "ctmt", "other", "uncertain"] as PageType[]).map((t) => (
              <div key={t} className="rounded border border-slate-200 p-2">
                <div className="text-lg font-semibold">{counts[t] ?? 0}</div>
                <div className="text-xs text-slate-500">{TYPE_LABEL[t]} pages</div>
              </div>
            ))}
            <div className="rounded border border-slate-200 p-2">
              <div className="text-lg font-semibold">{manifest.summary.review_required}</div>
              <div className="text-xs text-slate-500">Need review</div>
            </div>
          </div>

          {manifest.document_flags.length > 0 && (
            <ul className="list-disc space-y-1 pl-5 text-sm text-amber-900">
              {manifest.document_flags.map((f) => <li key={f}>{label(DOCUMENT_FLAG_LABELS, f)}</li>)}
            </ul>
          )}

          <div className="grid gap-3 sm:grid-cols-3">
            {["ECG result", "CTMT result", "Combined result"].map((title) => (
              <div key={title} className="rounded border border-dashed border-slate-300 p-3 text-sm">
                <div className="font-medium">{title}</div>
                <p className="mt-1 text-slate-500">
                  Not available. {manifest.clinical_predictions_enabled
                    ? "No validated model is registered."
                    : "Clinical predictions are disabled until the target, ground truth and models are validated."}
                </p>
              </div>
            ))}
          </div>

          {groups && groups.ctmt_stage_pages.length > 0 && (
            <div>
              <h3 className="mb-1 text-sm font-semibold">
                CTMT stages detected: {groups.ctmt_stage_count}{" "}
                <span className="font-normal text-slate-500">
                  (order from {groups.ctmt_stage_order_source === "phase_labels" ? "detected phase labels" : "page order — unverified"})
                </span>
              </h3>
              <ol className="flex flex-wrap gap-2 text-xs">
                {groups.ctmt_stage_pages.map((s, i) => (
                  <li key={s.page} className="rounded border border-slate-200 px-2 py-1">
                    {i + 1}. {s.phase ? s.phase.replace(/_/g, " ") : "phase unknown"} · p.{s.page}
                  </li>
                ))}
              </ol>
            </div>
          )}

          <div className="flex flex-wrap gap-2 text-sm">
            {(["all", "ecg", "ctmt", "other", "uncertain", "review"] as Filter[]).map((f) => (
              <button
                key={f}
                type="button"
                onClick={() => setFilter(f)}
                aria-pressed={filter === f}
                className={`rounded border px-3 py-1 ${filter === f ? "border-slate-900 bg-slate-900 text-white" : "border-slate-300"}`}
              >
                {f === "all" ? "All" : f === "review" ? "Needs review" : TYPE_LABEL[f]}
              </button>
            ))}
          </div>

          <ul className="grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-4">
            {pages.map((p) => (
              <li key={p.page_number} className="rounded border border-slate-200 p-2 text-xs">
                <button type="button" className="block w-full" onClick={() => setSelected(p)} aria-label={`Open page ${p.page_number}`}>
                  <PagePreview
                    path={p.has_preview ? previewPath(manifest, p.page_number) : null}
                    alt={`Page ${p.page_number}`}
                    className="h-40 w-full"
                  />
                </button>
                <div className="mt-2 flex items-center justify-between">
                  <span className="font-medium">Page {p.page_number}</span>
                  <span className={`rounded px-1.5 py-0.5 ${TYPE_STYLE[p.page_type]}`}>{TYPE_LABEL[p.page_type]}</span>
                </div>
                {p.ctmt_subtype && <div className="text-slate-600">{p.ctmt_subtype.replace(/_/g, " ")}</div>}
                {p.phase_name && <div className="text-slate-600">Phase: {p.phase_name.replace(/_/g, " ")}</div>}
                <div className="text-slate-600">{label(ROUTING_LABEL, p.extraction_status)}</div>
                <div className="text-slate-500" title="Heuristic rule score, not a calibrated probability">
                  Rule score {p.rule_score.toFixed(2)} (uncalibrated)
                </div>
                {p.review_status === "required" && (
                  <div className="mt-1 rounded bg-amber-50 p-1 text-amber-900">
                    Needs review
                    <ul className="list-disc pl-4">
                      {p.review_reasons.map((r) => <li key={r}>{label(REVIEW_REASON_LABELS, r)}</li>)}
                    </ul>
                  </div>
                )}
              </li>
            ))}
          </ul>
          {pages.length === 0 && <p className="text-sm text-slate-500">No pages match this filter.</p>}
        </>
      )}

      {selected && (
        <div
          className="fixed inset-0 z-10 flex items-center justify-center bg-black/60 p-6"
          role="dialog"
          aria-modal="true"
          aria-label={`Page ${selected.page_number} preview`}
          onClick={() => setSelected(null)}
        >
          <div className="max-h-full max-w-3xl overflow-auto rounded bg-white p-3" onClick={(e) => e.stopPropagation()}>
            <div className="mb-2 flex justify-between text-sm">
              <span>Original page {selected.page_number}</span>
              <button type="button" onClick={() => setSelected(null)} className="underline">Close</button>
            </div>
            <PagePreview path={previewPath(manifest, selected.page_number)} alt={`Page ${selected.page_number}`} className="max-h-[80vh] w-full" />
          </div>
        </div>
      )}
    </section>
  );
}
