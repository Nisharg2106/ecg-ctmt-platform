import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate, useParams } from "react-router-dom";
import RoleGate from "../components/RoleGate";
import ManifestCard from "../components/PdfManifestView";
import { ApiError } from "../api/client";
import { fetchPdfManifests } from "../api/pdfManifest";
import {
  exportApprovedReport,
  fetchDraftReport,
  reasonText,
  submitReview,
  triggerBlobDownload,
  type ReviewRequest,
} from "../api/workflow";

function Review({ draftReportId }: { draftReportId: string }) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const draft = useQuery({ queryKey: ["draft-report", draftReportId], queryFn: () => fetchDraftReport(draftReportId) });
  const manifests = useQuery({
    queryKey: ["pdf-manifests", draft.data?.upload_id],
    queryFn: () => fetchPdfManifests(draft.data?.upload_id ?? ""),
    enabled: draft.data !== undefined,
  });
  const [edited, setEdited] = useState<string | null>(null);
  const [comment, setComment] = useState("");
  const [reviewed, setReviewed] = useState(false);
  const [seenSnapshot, setSeenSnapshot] = useState<string | null>(null);
  const [staleNotice, setStaleNotice] = useState<string | null>(null);
  const [exportError, setExportError] = useState<string | null>(null);
  const [exporting, setExporting] = useState<"json" | "pdf" | null>(null);

  const currentSnapshotId = draft.data?.extraction_snapshot_id ?? null;
  useEffect(() => {
    if (draft.data && currentSnapshotId !== seenSnapshot) {
      if (seenSnapshot !== null) {
        setReviewed(false);
      }
      setSeenSnapshot(currentSnapshotId);
    }
  }, [draft.data, currentSnapshotId, seenSnapshot]);

  const mutation = useMutation({
    mutationFn: (body: ReviewRequest) => submitReview(draftReportId, body),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ["review-queue"] });
      navigate("/review-queue");
    },
    onError: async (error) => {
      if (error instanceof ApiError && error.status === 409) {
        setReviewed(false);
        setStaleNotice("Extraction results changed while this screen was open. Reloaded latest results; please review and confirm again.");
        await queryClient.invalidateQueries({ queryKey: ["draft-report", draftReportId] });
        if (draft.data?.upload_id) {
          await queryClient.invalidateQueries({ queryKey: ["pdf-manifests", draft.data.upload_id] });
        }
      }
    },
  });

  if (draft.isLoading) return <p className="text-sm text-slate-600">Loading…</p>;
  if (draft.isError || !draft.data) {
    return <p role="alert" className="text-sm text-red-700">Could not load this draft report.</p>;
  }
  const d = draft.data;
  const text = edited ?? d.narrative_text;
  const changed = text.trim() !== d.narrative_text.trim();
  const pending = d.status === "pending_review";
  const isApproved = d.status === "approved" || d.status === "edited_and_approved";
  const busy = mutation.isPending;
  const err = mutation.error instanceof ApiError ? mutation.error.message : mutation.isError ? "Request failed" : null;

  async function handleExport(format: "json" | "pdf") {
    setExportError(null);
    setExporting(format);
    try {
      const blob = await exportApprovedReport(draftReportId, format);
      triggerBlobDownload(blob, `report-${draftReportId}.${format}`);
    } catch (e) {
      setExportError(e instanceof ApiError ? e.message : "Export failed");
    } finally {
      setExporting(null);
    }
  }

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-baseline justify-between gap-3">
        <h1 className="text-xl font-semibold">Review draft report</h1>
        <div className="flex flex-wrap items-center gap-2 print:hidden">
          {isApproved && (
            <>
              <button
                type="button"
                disabled={exporting !== null}
                onClick={() => handleExport("pdf")}
                className="rounded bg-slate-900 px-3 py-1 text-xs font-medium text-white disabled:opacity-40"
              >
                {exporting === "pdf" ? "Exporting…" : "Export PDF"}
              </button>
              <button
                type="button"
                disabled={exporting !== null}
                onClick={() => handleExport("json")}
                className="rounded border border-slate-300 bg-white px-3 py-1 text-xs font-medium text-slate-800 hover:bg-slate-50 disabled:opacity-40"
              >
                {exporting === "json" ? "Exporting…" : "Export JSON"}
              </button>
              <button
                type="button"
                onClick={() => window.print()}
                className="rounded border border-slate-300 bg-white px-3 py-1 text-xs font-medium text-slate-800 hover:bg-slate-50"
              >
                Print summary
              </button>
            </>
          )}
          <Link to="/review-queue" className="text-sm text-slate-600 underline">Back to queue</Link>
        </div>
      </div>
      {exportError && <p role="alert" className="text-sm text-red-700 print:hidden">{exportError}</p>}

      <div className="rounded border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900" role="note">
        <strong>No automated clinical findings.</strong> Clinical predictions are disabled; this draft is a templated summary of the page
        analysis, not LLM-generated and not a diagnosis. Review the original pages below before approving anything.
      </div>

      {d.requires_manual_review && (
        <div className="rounded border border-amber-400 bg-white p-3" role="alert">
          <p className="text-sm font-semibold text-amber-900">This draft needs attention</p>
          <ul className="mt-1 list-disc pl-5 text-sm text-amber-900">
            {d.review_reasons.map((r) => <li key={r}>{reasonText(r)}</li>)}
          </ul>
        </div>
      )}

      <section className="space-y-2 rounded-lg border border-slate-200 bg-white p-4">
        <h2 className="font-semibold">Draft text {pending ? "" : `(${d.status.replace(/_/g, " ")})`}</h2>
        <textarea
          aria-label="Draft report text"
          className="h-48 w-full rounded border border-slate-300 p-2 font-mono text-sm disabled:bg-slate-50"
          value={text}
          readOnly={!pending}
          disabled={!pending}
          onChange={(e) => setEdited(e.target.value)}
        />
        {pending && (
          <>
            <label className="block text-sm">
              Comment (required to reject)
              <textarea className="mt-1 h-16 w-full rounded border border-slate-300 p-2 text-sm" value={comment}
                        onChange={(e) => setComment(e.target.value)} />
            </label>
            <label className="flex items-start gap-2 text-sm">
              <input type="checkbox" className="mt-1" checked={reviewed} onChange={(e) => setReviewed(e.target.checked)} />
              <span>I have reviewed the original pages below and take clinical responsibility for this decision.</span>
            </label>
            {staleNotice && <p role="alert" className="text-sm font-medium text-amber-900">{staleNotice}</p>}
            {err && !staleNotice && <p role="alert" className="text-sm text-red-700">{err}</p>}
            <div className="flex flex-wrap gap-2">
              <button type="button" disabled={busy || !reviewed || changed}
                      onClick={() => {
                        setStaleNotice(null);
                        mutation.mutate({
                          action: "approve",
                          comment: comment.trim() || undefined,
                          ...(d.extraction_snapshot_id ? { expected_snapshot_id: d.extraction_snapshot_id } : {}),
                        });
                      }}
                      className="rounded bg-emerald-700 px-3 py-1.5 text-sm text-white disabled:opacity-40"
                      title={changed ? "The text was edited: use Edit and approve" : undefined}>
                Approve as written
              </button>
              <button type="button" disabled={busy || !reviewed || !changed || text.trim() === ""}
                      onClick={() => {
                        setStaleNotice(null);
                        mutation.mutate({
                          action: "edit_and_approve",
                          edited_text: text,
                          comment: comment.trim() || undefined,
                          ...(d.extraction_snapshot_id ? { expected_snapshot_id: d.extraction_snapshot_id } : {}),
                        });
                      }}
                      className="rounded bg-slate-900 px-3 py-1.5 text-sm text-white disabled:opacity-40">
                Edit and approve
              </button>
              <button type="button" disabled={busy || comment.trim() === ""}
                      onClick={() => {
                        setStaleNotice(null);
                        mutation.mutate({
                          action: "reject",
                          comment: comment.trim(),
                          ...(d.extraction_snapshot_id ? { expected_snapshot_id: d.extraction_snapshot_id } : {}),
                        });
                      }}
                      className="rounded border border-red-600 px-3 py-1.5 text-sm text-red-700 disabled:opacity-40">
                Reject
              </button>
            </div>
          </>
        )}
        {!pending && d.approved_at && <p className="text-xs text-slate-600">Decided {new Date(d.approved_at).toLocaleString()}.</p>}
      </section>

      {(d.extraction_snapshot_id || (d.extraction_runs && d.extraction_runs.length > 0)) && (
        <section className="space-y-2 rounded-lg border border-slate-200 bg-white p-4" aria-label="Extraction snapshot">
          <div className="flex items-baseline justify-between">
            <h2 className="font-semibold">Extraction results</h2>
            {d.extraction_snapshot_id && (
              <span className="font-mono text-xs text-slate-600">Snapshot: {d.extraction_snapshot_id}</span>
            )}
          </div>
          <ul className="space-y-2 text-sm text-slate-800">
            {d.extraction_runs?.map((run) => (
              <li key={run.extraction_id} className="rounded border border-slate-100 bg-slate-50 p-2">
                {run.stage === "stage_b" ? (
                  <span>
                    ECG Page {(run.page_index ?? 0) + 1}: {run.layout_type} ({run.calibration_state}, {run.lead_count ?? 0} leads) —{" "}
                    <strong>{run.extraction_status}</strong>
                  </span>
                ) : (
                  <div>
                    <span>
                      CTMT ({run.template_name}): <strong>{run.extraction_status}</strong>
                    </span>
                    {run.summary_measurements && (
                      <div className="mt-1 flex flex-wrap gap-x-4 gap-y-1 text-xs text-slate-700">
                        {Object.entries(run.summary_measurements).map(([k, v]) => (
                          <span key={k}>
                            {k}: {v.value ?? v.status}
                            {v.unit ? ` ${v.unit}` : ""}
                          </span>
                        ))}
                      </div>
                    )}
                  </div>
                )}
              </li>
            ))}
          </ul>
        </section>
      )}

      <section className="space-y-3">
        <h2 className="font-semibold">Original pages</h2>
        {manifests.isLoading && <p className="text-sm text-slate-600">Loading pages…</p>}
        {manifests.isError && <p role="alert" className="text-sm text-red-700">Could not load the page analysis.</p>}
        {manifests.data?.length === 0 && (
          <p className="text-sm text-slate-600">This report came from page images; there is no PDF page manifest to show.</p>
        )}
        {manifests.data?.map((m) => <ManifestCard key={m.job_id} manifest={m} />)}
      </section>
    </div>
  );
}

export default function ReportReviewPage() {
  const { draftReportId = "" } = useParams<{ draftReportId: string }>();
  return (
    <RoleGate allow={["clinician"]}>
      <Review draftReportId={draftReportId} />
    </RoleGate>
  );
}
