import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { fetchProcessingStatus, isSettled, type OverallState } from "../api/workflow";
import { useAuth } from "../state/auth";

const STATE_LABEL: Record<OverallState, string> = {
  queued: "Queued",
  processing: "Analysing pages",
  awaiting_clinician_review: "Awaiting clinician review",
  approved: "Approved by a clinician",
  rejected_by_clinician: "Rejected by a clinician",
  rejected: "PDF rejected",
  failed: "Processing failed",
  no_reviewable_content: "No clinician-review draft",
};
const STATE_HELP: Partial<Record<OverallState, string>> = {
  rejected: "The PDF could not be used (damaged, password-protected, or over the page limit). Upload a valid PDF.",
  failed: "Processing failed unexpectedly. Please upload again; the failure has been recorded.",
  no_reviewable_content: "No draft was created for this upload. Check the extraction results and page details below.",
};
const STATE_STYLE: Record<OverallState, string> = {
  queued: "bg-slate-200 text-slate-700",
  processing: "bg-blue-100 text-blue-800",
  awaiting_clinician_review: "bg-amber-100 text-amber-800",
  approved: "bg-emerald-100 text-emerald-800",
  rejected_by_clinician: "bg-red-100 text-red-800",
  rejected: "bg-red-100 text-red-800",
  failed: "bg-red-100 text-red-800",
  no_reviewable_content: "bg-slate-200 text-slate-700",
};

export default function ProcessingStatusPanel({ uploadId }: { uploadId: string }) {
  const role = useAuth((s) => s.role);
  const q = useQuery({
    queryKey: ["processing-status", uploadId],
    queryFn: () => fetchProcessingStatus(uploadId),
    enabled: uploadId !== "",
    refetchInterval: (query) => {
      const d = query.state.data;
      return d && isSettled(d.overall_state) ? false : 2000; // stop polling once the upload has settled
    },
  });

  if (q.isError) {
    return <p role="alert" className="text-sm text-red-700">Could not load processing status.</p>;
  }
  const s = q.data;
  if (!s) return <p className="text-sm text-slate-600">Loading status…</p>;

  const counts = Object.entries(s.documents_by_status);
  return (
    <section className="space-y-2 rounded-lg border border-slate-200 bg-white p-4" aria-label="Processing status">
      <div className="flex flex-wrap items-center gap-3">
        <h2 className="font-semibold">Status</h2>
        <span className={`rounded px-2 py-0.5 text-xs font-medium ${STATE_STYLE[s.overall_state]}`}>{STATE_LABEL[s.overall_state]}</span>
        {s.requires_manual_review === true && (
          <span className="rounded bg-amber-100 px-2 py-0.5 text-xs font-medium text-amber-800">Flagged for manual review</span>
        )}
      </div>
      {STATE_HELP[s.overall_state] && <p className="text-sm text-slate-700">{STATE_HELP[s.overall_state]}</p>}
      {counts.length > 0 && (
        <p className="text-xs text-slate-600">
          Pages in the analysis chain: {s.documents_total} (
          {counts.map(([k, n]) => `${n} ${k.replace(/_/g, " ")}`).join(", ")})
        </p>
      )}
      {s.draft_report_id && role === "clinician" && s.draft_status === "pending_review" && (
        <Link to={`/review/${s.draft_report_id}`} className="inline-block rounded bg-slate-900 px-3 py-1 text-sm text-white">
          Open for clinician review
        </Link>
      )}
    </section>
  );
}
