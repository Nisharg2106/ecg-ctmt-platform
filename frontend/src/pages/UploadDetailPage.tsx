import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import ProcessingStatusPanel from "../components/ProcessingStatusPanel";
import RoleGate from "../components/RoleGate";
import UploadExtractionPanel from "../components/UploadExtractionPanel";
import {
  DOCUMENT_FLAG_LABELS,
  fetchDemoModelResults,
  fetchModelResults,
  fetchPdfManifests,
  fetchPagePreviewUrl,
  isActive,
  ModelResultCard,
  MultimodalResultsSummary,
  PageType,
  PdfManifest,
  PdfPage,
  PredictionStatus,
  REVIEW_REASON_LABELS,
  SourcePageHighlight,
} from "../api/pdfManifest";

const TYPE_LABEL: Record<PageType, string> = {
  ecg: "ECG rhythm",
  ctmt: "CTMT capture",
  other: "Other",
  uncertain: "Uncertain",
};

const EXTRACTION_LABEL: Record<string, string> = {
  extracted: "Extracted",
  skipped: "Skipped",
  held_for_review: "Held for review",
  failed: "Processing failed",
};
type Filter = "all" | PageType | "review";

const label = (map: Record<string, string>, key: string): string => map[key] ?? key.replace(/_/g, " ");

function UploadDetailContent() {
  const { uploadId = "" } = useParams<{ uploadId: string }>();
  const [demoMode, setDemoMode] = useState<boolean>(false);
  const [sourcePageTarget, setSourcePageTarget] = useState<{
    jobId: string;
    pageNumber: number;
    highlight?: SourcePageHighlight;
  } | null>(null);

  const query = useQuery({
    queryKey: ["pdf-manifests", uploadId],
    queryFn: () => fetchPdfManifests(uploadId),
    enabled: uploadId !== "",
    refetchInterval: (q) => {
      const data = q.state.data;
      if (!data) return 2000;
      return data.some((m) => isActive(m.status)) ? 2000 : false;
    },
  });

  const resultsQuery = useQuery({
    queryKey: ["model-results", uploadId],
    queryFn: () => fetchModelResults(uploadId),
    enabled: uploadId !== "" && !demoMode,
    // The page is usually opened right after upload, while the PDF job is still running: keep polling until no card is
    // in the "processing" state, otherwise the cards stay stale ("Processing") after the pipeline has finished.
    refetchInterval: (q) => {
      const d = q.state.data;
      if (!d) return 2000;
      return [d.ecg_result, d.ctmt_result, d.combined_result].some((c) => c?.prediction_status === "processing") ? 2000 : false;
    },
  });

  const demoQuery = useQuery({
    queryKey: ["demo-model-results"],
    queryFn: () => fetchDemoModelResults(),
    enabled: demoMode,
  });

  const activeModelResults = demoMode ? (demoQuery.data ?? null) : (resultsQuery.data ?? null);

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold">Page analysis</h1>
          <p className="text-xs text-slate-500">Document breakdown, evidence verification & classification results</p>
        </div>
        <div className="flex items-center gap-3">
          <button
            type="button"
            onClick={() => setDemoMode((prev) => !prev)}
            className={`rounded border px-3 py-1.5 text-xs font-semibold shadow-sm transition-colors ${
              demoMode
                ? "border-purple-800 bg-purple-700 text-white hover:bg-purple-800"
                : "border-slate-300 bg-white text-slate-700 hover:bg-slate-50"
            }`}
          >
            {demoMode ? "Exit Synthetic Demo Mode" : "Preview with Synthetic Demo Data"}
          </button>
          <Link to="/" className="text-sm text-slate-600 underline">New upload</Link>
        </div>
      </div>

      {demoMode && (
        <div
          role="alert"
          className="flex items-center justify-between rounded-lg border-2 border-purple-400 bg-purple-50 p-3.5 text-xs text-purple-950 shadow-sm"
        >
          <div>
            <span className="mr-2 rounded bg-purple-200 px-2 py-0.5 font-bold uppercase tracking-wider text-purple-900">
              SYNTHETIC DEMO ONLY — FOR UI TESTING
            </span>
            <span>
              Fixed demonstration fixture data. Not associated with any real patient or clinical record.
              Model scores are simulated outputs and do not represent verified diagnostic likelihoods.
            </span>
          </div>
          <button
            type="button"
            onClick={() => setDemoMode(false)}
            className="ml-4 font-semibold text-purple-800 underline hover:text-purple-950"
          >
            Return to actual patient view
          </button>
        </div>
      )}

      <div className="rounded border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900" role="note">
        <strong>Clinical predictions are disabled.</strong> This view only shows which pages were found and how they were
        routed. No diagnosis, risk score or health advice is produced, and nothing here replaces a clinician&apos;s review.
      </div>

      {!demoMode && <ProcessingStatusPanel uploadId={uploadId} />}

      {!demoMode && uploadId !== "" && (
        <UploadExtractionPanel
          uploadId={uploadId}
          isClassifying={query.isLoading || (query.data?.some((m) => isActive(m.status)) ?? false)}
          onOpenSourcePage={(jobId, pageNumber, highlight) =>
            setSourcePageTarget({ jobId, pageNumber, highlight })
          }
        />
      )}

      {sourcePageTarget && (() => {
        const targetManifest = query.data?.find((m) => m.job_id === sourcePageTarget.jobId);
        const targetPage = targetManifest?.pages.find((p) => p.page_number === sourcePageTarget.pageNumber);
        if (!targetManifest || !targetPage) return null;
        return (
          <PageDetailDrawer
            manifest={targetManifest}
            page={targetPage}
            highlight={sourcePageTarget.highlight}
            onClose={() => setSourcePageTarget(null)}
          />
        );
      })()}

      {query.isLoading && <p className="text-sm text-slate-600">Loading…</p>}
      {query.isError && (
        <p role="alert" className="text-sm text-red-700">
          Could not load results: {query.error instanceof Error ? query.error.message : "unknown error"}
        </p>
      )}
      {query.data && query.data.length === 0 && (
        <p className="text-sm text-slate-600">This upload has no PDF files (page images follow the existing review flow).</p>
      )}
      {query.data?.map((m) => (
        <ManifestCard
          key={m.job_id}
          manifest={m}
          modelResults={activeModelResults}
        />
      ))}
    </div>
  );
}

export default function UploadDetailPage() {
  return (
    <RoleGate allow={["clinician", "admin"]}>
      <UploadDetailContent />
    </RoleGate>
  );
}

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

function PredictionStatusBadge({ status, labelText }: { status: PredictionStatus; labelText: string }) {
  const styles: Record<PredictionStatus, string> = {
    completed: "bg-emerald-100 text-emerald-800 border-emerald-300",
    awaiting_clinician_review: "bg-amber-100 text-amber-900 border-amber-300",
    processing: "bg-blue-100 text-blue-800 border-blue-300 animate-pulse",
    not_processed: "bg-slate-100 text-slate-700 border-slate-300",
    failed: "bg-red-100 text-red-800 border-red-300",
    predictions_disabled: "bg-amber-100 text-amber-900 border-amber-300",
    model_unavailable: "bg-purple-100 text-purple-900 border-purple-300",
  };

  return (
    <span className={`rounded border px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wide ${styles[status] ?? styles.not_processed}`}>
      {labelText}
    </span>
  );
}

function ProbabilityDistributionView({
  probabilities,
  predictedClass,
  classNames,
}: {
  probabilities: Record<string, number>;
  predictedClass: string | null;
  classNames?: Record<string, string>;
}) {
  const entries = Object.entries(probabilities);
  if (entries.length === 0) return null;

  return (
    <div className="space-y-2 rounded border border-slate-200 bg-white p-2.5">
      <div className="flex items-center justify-between border-b border-slate-100 pb-1 text-[11px] font-semibold text-slate-700">
        <span>Relative Model Score Distribution</span>
        <span className="text-[10px] font-normal text-slate-400">Uncalibrated output</span>
      </div>
      <div className="space-y-1.5 pt-0.5">
        {entries.map(([classKey, prob]) => {
          const isHighest = classKey === predictedClass;
          const pct = Math.max(0, Math.min(100, Math.round(prob * 1000) / 10));
          const displayName = classNames?.[classKey] ?? classKey.replace(/_/g, " ");

          return (
            <div key={classKey} className="space-y-0.5">
              <div className="flex items-center justify-between text-[10px]">
                <span className={`truncate pr-2 ${isHighest ? "font-bold text-slate-900" : "font-medium text-slate-600"}`}>
                  {displayName}
                  {isHighest && (
                    <span className="ml-1.5 rounded bg-indigo-100 px-1 py-0.2 text-[9px] font-semibold text-indigo-700">
                      Leading
                    </span>
                  )}
                </span>
                <span className={`font-mono ${isHighest ? "font-bold text-indigo-700" : "text-slate-500"}`}>
                  {pct.toFixed(1)}%
                </span>
              </div>
              <div className="h-1.5 w-full overflow-hidden rounded-full bg-slate-100">
                <div
                  className={`h-full rounded-full transition-all duration-300 ${
                    isHighest ? "bg-indigo-600" : "bg-slate-300"
                  }`}
                  style={{ width: `${pct}%` }}
                />
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}

function ResultCardView({ card }: { card: ModelResultCard }) {
  const hasPredictions = card.prediction !== null && card.probabilities !== null;
  const isPendingReview = card.prediction_status === "awaiting_clinician_review";
  const displayPredicted = card.class_display_names?.[card.prediction ?? ""] ?? (card.prediction ? card.prediction.replace(/_/g, " ") : null);

  return (
    <div className="flex flex-col justify-between rounded-lg border border-slate-200 bg-slate-50/70 p-3.5 shadow-sm text-xs">
      <div>
        <div className="flex items-center justify-between gap-1.5 border-b border-slate-200 pb-2">
          <span className="font-semibold text-slate-900 text-sm">{card.title}</span>
          <PredictionStatusBadge
            status={card.prediction_status}
            labelText={card.status_label}
          />
        </div>

        <div className="mt-2.5 space-y-2 text-slate-600">
          <div>
            <span className="font-semibold text-slate-700">Model Interface: </span>
            <span className="font-mono text-slate-800 font-medium">
              {card.model_name}
            </span>
            <span className="ml-1 text-[11px] text-slate-500">
              ({card.registered_model_version ?? card.model_version})
            </span>
          </div>

          <div>
            <span className="font-semibold text-slate-700">Modality: </span>
            <span>{card.modality}</span>
          </div>

          <div className="grid grid-cols-2 gap-1.5 rounded bg-white p-2 border border-slate-200/80 font-mono text-[11px]">
            <div>
              <span className="text-slate-400">PATIENT: </span>
              <span className="font-semibold text-slate-800 break-all">
                {card.patient_id ?? "None (Synthetic Demo)"}
              </span>
            </div>
            <div>
              <span className="text-slate-400">REPORT: </span>
              <span className="font-semibold text-slate-700">
                {card.report_id ? `${card.report_id.slice(0, 8)}…` : "None (Demo)"}
              </span>
            </div>
          </div>

          {card.stages_processed !== undefined && card.stages_processed !== null && (
            <div className="rounded bg-slate-100 p-1.5 text-[11px] text-slate-700">
              <span className="font-semibold text-slate-800">CTMT Stages Processed: </span>
              <span>{card.stages_processed} Bruce stage(s)</span>
            </div>
          )}

          {/* Predictions Display or Safety Gate Message */}
          {hasPredictions ? (
            <div className="space-y-2 rounded bg-indigo-50/60 p-2.5 border border-indigo-200/70">
              <div className="flex items-center justify-between">
                <div>
                  <span className="text-[10px] font-semibold uppercase text-indigo-700 tracking-wide">
                    {isPendingReview ? "Candidate Finding (Unreviewed)" : "Leading Candidate"}
                  </span>
                  <div className="text-xs font-bold text-slate-900 mt-0.5">
                    {displayPredicted}
                  </div>
                </div>
                {card.confidence !== null && (
                  <span className="rounded bg-indigo-100 px-2 py-0.5 text-xs font-bold text-indigo-800">
                    Model score: {(card.confidence * 100).toFixed(1)}%
                  </span>
                )}
              </div>

              {card.predicted_at && (
                <div className="text-[10px] text-slate-500">
                  Timestamp: {new Date(card.predicted_at).toUTCString()}
                </div>
              )}

              {isPendingReview && (
                <div className="rounded bg-amber-50 p-1.5 text-[10px] text-amber-800 border border-amber-200">
                  ⚠️ Candidate finding is pending mandatory clinician review. Not approved for clinical reliance.
                </div>
              )}

              {card.probabilities && (
                <ProbabilityDistributionView
                  probabilities={card.probabilities}
                  predictedClass={card.prediction}
                  classNames={card.class_display_names}
                />
              )}
            </div>
          ) : (
            <div className="rounded bg-amber-50 p-2 text-amber-900 border border-amber-200/60 leading-relaxed text-[11px]">
              <div className="font-semibold">Prediction & Model Score:</div>
              <div className="italic text-slate-600">Unavailable · Withheld by policy gate</div>
              <div className="mt-1 text-[10px] text-amber-800/80 border-t border-amber-200/40 pt-1">
                Architecture configured: Yes · In-memory: {card.model_loaded ? "Loaded" : "No"} · Inference: {card.inference_executed ? "Executed" : "Blocked"}
              </div>
              {card.status_explanation && (
                <div className="mt-1 text-[10px] text-slate-600">
                  {card.status_explanation}
                </div>
              )}
            </div>
          )}

          <div className="text-[11px]">
            <span className="font-semibold text-slate-700">Taxonomy: </span>
            <span className="text-slate-500">
              {card.taxonomy_status === "awaiting_clinical_approval"
                ? "Candidate classes (Awaiting clinical approval). Not approved clinical diagnostic ground truth."
                : card.taxonomy_status}
            </span>
          </div>
        </div>
      </div>

      <div className="mt-3 pt-2 border-t border-slate-200 flex items-center justify-between text-[11px]">
        <span className="text-slate-500 font-medium">
          {card.card_id === "ecg"
            ? `${(card.input_evidence.detected_ecg_pages as number[])?.length ?? 0} resting ECG page(s)`
            : card.card_id === "ctmt"
            ? `${card.stages_processed ?? card.input_evidence.stage_count ?? 0} Bruce stage(s)`
            : "Paired modalities verified"}
        </span>
        {card.action_link && (
          <Link
            to={card.action_link}
            className="font-semibold text-indigo-600 hover:text-indigo-800"
          >
            Open in ECG Viewer &rarr;
          </Link>
        )}
      </div>
    </div>
  );
}

function ManifestCard({
  manifest,
  modelResults,
}: {
  manifest: PdfManifest;
  modelResults: MultimodalResultsSummary | null;
}) {
  const [filter, setFilter] = useState<Filter>("all");
  const [selected, setSelected] = useState<PdfPage | null>(null);
  const counts = manifest.summary.pages_by_type;
  const pages = manifest.pages.filter((p) =>
    filter === "all" ? true : filter === "review" ? p.review_status === "required" : p.page_type === filter,
  );
  const groups = manifest.groups;

  // Fallback cards if dedicated model-results endpoint is loading
  const ecgPages = groups?.ecg_pages ?? [];
  const ctmtStages = groups?.ctmt_stage_pages ?? [];
  const patientId = modelResults?.patient_id ?? manifest.hospital_reference_key ?? null;
  const reportId = manifest.upload_id;

  const fallbackEcgCard: ModelResultCard = {
    card_id: "ecg",
    title: "ECG result",
    model_name: "StandaloneEcgClassifier",
    model_version: "unversioned",
    modality: "Resting 12-Lead ECG",
    report_id: reportId,
    patient_id: patientId,
    prediction_status: ecgPages.length > 0 ? "predictions_disabled" : "not_processed",
    status: ecgPages.length > 0 ? "predictions_disabled" : "not_processed",
    status_label: ecgPages.length > 0 ? "Predictions Disabled (Policy Gate)" : "Input Missing (No ECG Page)",
    status_explanation: ecgPages.length > 0 ? "Clinical predictions disabled by policy gate." : "No resting ECG pages detected.",
    availability: ecgPages.length > 0 ? "disabled" : "unavailable_no_input",
    model_configured: true,
    weights_available: true,
    model_loaded: false,
    inference_executed: false,
    prediction: null,
    confidence: null,
    probabilities: null,
    input_evidence: { detected_ecg_pages: ecgPages },
    reasons: ["clinical_predictions_disabled_by_policy"],
    disclaimer: "Clinical predictions disabled by policy gate.",
    taxonomy_status: "awaiting_clinical_approval",
    candidate_classes: [],
    action_link: "/ecg-viewer",
  };

  const fallbackCtmtCard: ModelResultCard = {
    card_id: "ctmt",
    title: "CTMT result",
    model_name: "StandaloneCtmtClassifier",
    model_version: "unversioned",
    modality: "Sequential CTMT (Bruce Protocol)",
    report_id: reportId,
    patient_id: patientId,
    prediction_status: ctmtStages.length > 0 ? "predictions_disabled" : "not_processed",
    status: ctmtStages.length > 0 ? "predictions_disabled" : "not_processed",
    status_label: ctmtStages.length > 0 ? "Predictions Disabled (Policy Gate)" : "Input Missing (No CTMT Stages)",
    status_explanation: ctmtStages.length > 0 ? "Clinical predictions disabled by policy gate." : "No CTMT stage pages detected.",
    availability: ctmtStages.length > 0 ? "disabled" : "unavailable_no_input",
    model_configured: true,
    weights_available: true,
    model_loaded: false,
    inference_executed: false,
    prediction: null,
    confidence: null,
    probabilities: null,
    stages_processed: groups?.ctmt_stage_count ?? ctmtStages.length,
    input_evidence: { stage_count: groups?.ctmt_stage_count ?? ctmtStages.length },
    reasons: ["clinical_predictions_disabled_by_policy"],
    disclaimer: "Clinical predictions disabled by policy gate.",
    taxonomy_status: "awaiting_clinical_approval",
    candidate_classes: [],
    action_link: null,
  };

  const fallbackCombinedCard: ModelResultCard = {
    card_id: "combined",
    title: "Combined result",
    model_name: "MultimodalCardiacClassifier",
    model_version: "unversioned",
    modality: "Multimodal Fusion (ECG + CTMT + Tabular)",
    report_id: reportId,
    patient_id: patientId,
    prediction_status: ecgPages.length > 0 && ctmtStages.length > 0 ? "predictions_disabled" : "not_processed",
    status: ecgPages.length > 0 && ctmtStages.length > 0 ? "predictions_disabled" : "not_processed",
    status_label: ecgPages.length > 0 && ctmtStages.length > 0 ? "Predictions Disabled (Policy Gate)" : "Input Incomplete",
    status_explanation: ecgPages.length > 0 && ctmtStages.length > 0 ? "Clinical predictions disabled by policy gate." : "Missing required modalities.",
    availability: ecgPages.length > 0 && ctmtStages.length > 0 ? "disabled" : "unavailable_no_input",
    model_configured: true,
    weights_available: true,
    model_loaded: false,
    inference_executed: false,
    prediction: null,
    confidence: null,
    probabilities: null,
    input_evidence: { ecg_present: ecgPages.length > 0, ctmt_present: ctmtStages.length > 0 },
    reasons: ["clinical_predictions_disabled_by_policy"],
    disclaimer: "Clinical predictions disabled by policy gate.",
    taxonomy_status: "awaiting_clinical_approval",
    candidate_classes: [],
    action_link: null,
  };

  const ecgCard = modelResults?.ecg_result ?? fallbackEcgCard;
  const ctmtCard = modelResults?.ctmt_result ?? fallbackCtmtCard;
  const combinedCard = modelResults?.combined_result ?? fallbackCombinedCard;

  return (
    <section className="space-y-4 rounded-lg border border-slate-200 bg-white p-5">
      <div className="flex flex-wrap items-center gap-3">
        <h2 className="font-semibold">PDF {manifest.file_index + 1}</h2>
        <StatusChip manifest={manifest} />
        <span className="text-xs text-slate-500">
          {manifest.page_count ?? "?"} pages · pipeline {manifest.pipeline_version ?? "n/a"} · attempts {manifest.attempts}
        </span>
      </div>

      <div className="space-y-2">
        <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-500">Multimodal Classification Results</h3>
        <div className="grid gap-3 sm:grid-cols-3">
          <ResultCardView card={ecgCard} />
          <ResultCardView card={ctmtCard} />
          <ResultCardView card={combinedCard} />
        </div>
      </div>

      <div className="border-t border-slate-200 pt-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap gap-1">
            {(["all", "ecg", "ctmt", "other", "review"] as const).map((t) => (
              <button
                key={t}
                type="button"
                onClick={() => setFilter(t)}
                className={`rounded px-2.5 py-1 text-xs font-medium ${
                  filter === t ? "bg-slate-900 text-white" : "bg-slate-100 text-slate-700 hover:bg-slate-200"
                }`}
              >
                {t === "all" ? "All pages" : t === "review" ? "Needs review" : TYPE_LABEL[t]}
                {t !== "all" && t !== "review" && ` (${counts[t] ?? 0})`}
                {t === "review" && ` (${manifest.summary.review_required})`}
              </button>
            ))}
          </div>

          <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
            {(["ecg", "ctmt", "other"] as const).map((t) => (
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

          {(manifest.document_flags?.length ?? 0) > 0 && (
            <ul className="list-disc space-y-1 pl-5 text-sm text-amber-900">
              {manifest.document_flags.map((f) => <li key={f}>{label(DOCUMENT_FLAG_LABELS, f)}</li>)}
            </ul>
          )}

          <div className="grid w-full gap-3 sm:grid-cols-2 lg:grid-cols-3 pt-2">
            {pages.map((p) => (
              <PageTile
                key={p.page_number}
                page={p}
                onSelect={() => setSelected(p)}
                selected={selected?.page_number === p.page_number}
              />
            ))}
          </div>
        </div>
      </div>

      {selected && (
        <PageDetailDrawer
          manifest={manifest}
          page={selected}
          onClose={() => setSelected(null)}
        />
      )}
    </section>
  );
}

function PageTile({
  page,
  onSelect,
  selected,
}: {
  page: PdfPage;
  onSelect: () => void;
  selected: boolean;
}) {
  return (
    <button
      type="button"
      onClick={onSelect}
      className={`flex flex-col items-start rounded border p-3 text-left transition-colors ${
        selected ? "border-slate-900 bg-slate-50" : "border-slate-200 hover:border-slate-400"
      }`}
    >
      <div className="flex w-full items-center justify-between">
        <span className="font-semibold text-sm">Page {page.page_number}</span>
        <span className={`rounded px-1.5 py-0.5 text-[10px] font-semibold uppercase ${
          page.page_type === "ecg"
            ? "bg-rose-100 text-rose-800"
            : page.page_type === "ctmt"
            ? "bg-blue-100 text-blue-800"
            : "bg-slate-100 text-slate-700"
        }`}>
          {page.page_type}
        </span>
      </div>

      <div className="mt-1 text-xs text-slate-600">
        Status: <span className="font-medium">{EXTRACTION_LABEL[page.extraction_status] ?? page.extraction_status}</span>
      </div>

      {page.phase_name && (
        <div className="text-xs text-slate-600">
          Phase: <span className="font-medium capitalize">{page.phase_name.replace(/_/g, " ")}</span>
        </div>
      )}

      {page.review_status === "required" && (
        <div className="mt-2 text-[11px] font-semibold text-amber-700">
          ⚠️ Clinician review required
        </div>
      )}
    </button>
  );
}

function PageDetailDrawer({
  manifest,
  page,
  highlight,
  onClose,
}: {
  manifest: PdfManifest;
  page: PdfPage;
  highlight?: SourcePageHighlight;
  onClose: () => void;
}) {
  const [showRegionOverlay, setShowRegionOverlay] = useState(true);
  const previewQuery = useQuery({
    queryKey: ["preview-url", manifest.upload_id, manifest.job_id, page.page_number],
    queryFn: () => fetchPagePreviewUrl(manifest.upload_id, manifest.job_id, page.page_number),
    enabled: page.has_preview,
  });

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-end bg-black/40 backdrop-blur-sm">
      <div className="h-full w-full max-w-lg overflow-y-auto bg-white p-6 shadow-xl">
        <div className="flex items-center justify-between border-b pb-3">
          <h3 className="text-lg font-bold">Page {page.page_number} Details</h3>
          <button
            type="button"
            onClick={onClose}
            className="rounded p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-600"
          >
            ✕
          </button>
        </div>

        <div className="mt-4 space-y-4">
          {highlight?.sourceRegion && (
            <div className="flex items-center justify-between text-xs text-slate-600">
              <span className="font-medium text-slate-700">
                Highlighted: {highlight.label} ({highlight.status.replace(/_/g, " ")})
              </span>
              <label className="flex cursor-pointer items-center gap-1.5">
                <input
                  type="checkbox"
                  checked={showRegionOverlay}
                  onChange={(e) => setShowRegionOverlay(e.target.checked)}
                />
                Show extraction region
              </label>
            </div>
          )}

          {highlight && !highlight.sourceRegion && (
            <p className="text-xs text-slate-500">
              Source region coordinates unavailable for {highlight.label}.
            </p>
          )}

          {page.has_preview && previewQuery.data && (
            <div className="overflow-hidden rounded border border-slate-200 bg-slate-50 p-2 text-center">
              <div className="relative inline-block max-w-full">
                <img
                  src={previewQuery.data}
                  alt={`Preview page ${page.page_number}`}
                  className="block max-h-80 w-auto max-w-full bg-white object-contain"
                />
                {showRegionOverlay && highlight?.sourceRegion && (
                  <div
                    data-testid="ctmt-region-overlay"
                    aria-label={`Extraction region for ${highlight.label} (${highlight.status})`}
                    style={{
                      left: `${Number((highlight.sourceRegion.x0 * 100).toFixed(4))}%`,
                      top: `${Number((highlight.sourceRegion.y0 * 100).toFixed(4))}%`,
                      width: `${Number(((highlight.sourceRegion.x1 - highlight.sourceRegion.x0) * 100).toFixed(4))}%`,
                      height: `${Number(((highlight.sourceRegion.y1 - highlight.sourceRegion.y0) * 100).toFixed(4))}%`,
                    }}
                    className={`pointer-events-none absolute border-2 ${
                      highlight.status === "extracted"
                        ? "border-emerald-600 bg-emerald-500/10"
                        : "border-amber-600 bg-amber-500/15"
                    }`}
                  >
                    <span
                      className={`absolute -top-5 left-0 whitespace-nowrap rounded px-1.5 py-0.5 text-[10px] font-semibold text-white shadow ${
                        highlight.status === "extracted" ? "bg-emerald-700" : "bg-amber-700"
                      }`}
                    >
                      Extraction region · {highlight.label} ({highlight.status})
                    </span>
                  </div>
                )}
              </div>
            </div>
          )}

          <div className="space-y-1.5 text-xs">
            <div><strong>Type:</strong> {TYPE_LABEL[page.page_type] ?? page.page_type}</div>
            <div><strong>Status:</strong> {EXTRACTION_LABEL[page.extraction_status] ?? page.extraction_status}</div>
            <div><strong>Orientation reliable:</strong> {page.orientation_reliable ? "Yes" : "No"} ({page.rotation_cw_deg}° CW)</div>
            <div><strong>Classification score:</strong> {(page.rule_score * 100).toFixed(0)}%</div>
            {page.phase_name && (
              <div><strong>CTMT Phase:</strong> {page.phase_name.replace(/_/g, " ")} (Order: {page.phase_order ?? "n/a"})</div>
            )}
          </div>

          {page.review_reasons.length > 0 && (
            <div className="rounded bg-amber-50 p-3 text-xs text-amber-900 border border-amber-200">
              <strong>Review reasons:</strong>
              <ul className="mt-1 list-disc pl-4 space-y-0.5">
                {page.review_reasons.map((r) => (
                  <li key={r}>{label(REVIEW_REASON_LABELS, r)}</li>
                ))}
              </ul>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
