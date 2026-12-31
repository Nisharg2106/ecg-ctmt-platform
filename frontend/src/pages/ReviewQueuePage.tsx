import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import RoleGate from "../components/RoleGate";
import { fetchReviewQueue, reasonText, type QueueSort } from "../api/workflow";

const PAGE_SIZE = 25;

function Queue() {
  const [sort, setSort] = useState<QueueSort>("manual_review_first");
  const [manualOnly, setManualOnly] = useState(false);
  const [offset, setOffset] = useState(0);
  const q = useQuery({
    queryKey: ["review-queue", sort, manualOnly, offset],
    queryFn: () => fetchReviewQueue({ sort, manualOnly, limit: PAGE_SIZE, offset }),
    refetchInterval: 15000,
  });
  const total = q.data?.total ?? 0;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <h1 className="text-xl font-semibold">Review queue</h1>
        <div className="flex flex-wrap items-center gap-3 text-sm">
          <label className="flex items-center gap-2">
            Sort
            <select
              className="rounded border border-slate-300 px-2 py-1"
              value={sort}
              onChange={(e) => {
                setSort(e.target.value as QueueSort);
                setOffset(0);
              }}
            >
              <option value="manual_review_first">Needs attention first</option>
              <option value="oldest">Oldest first</option>
              <option value="newest">Newest first</option>
            </select>
          </label>
          <label className="flex items-center gap-2">
            <input
              type="checkbox"
              checked={manualOnly}
              onChange={(e) => {
                setManualOnly(e.target.checked);
                setOffset(0);
              }}
            />
            Only items needing attention
          </label>
        </div>
      </div>

      <p className="text-sm text-slate-600">
        One draft per upload. Drafts are templated summaries of the page analysis; no automated clinical findings exist. Nothing is
        released until a clinician approves it.
      </p>

      {q.isLoading && <p className="text-sm text-slate-600">Loading…</p>}
      {q.isError && <p role="alert" className="text-sm text-red-700">Could not load the review queue.</p>}
      {q.data && q.data.items.length === 0 && <p className="text-sm text-slate-600">Nothing is waiting for review.</p>}

      <ul className="space-y-3">
        {q.data?.items.map((it) => (
          <li key={it.draft_report_id} className="rounded-lg border border-slate-200 bg-white p-4">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="space-y-1">
                <div className="flex items-center gap-2">
                  <span className="font-medium">Upload {it.upload_id.slice(0, 8)}</span>
                  {it.requires_manual_review && (
                    <span className="rounded bg-amber-100 px-2 py-0.5 text-xs font-medium text-amber-800">Needs attention</span>
                  )}
                </div>
                <p className="text-xs text-slate-600">
                  Created {new Date(it.created_at).toLocaleString()} · {it.pages_total ?? "?"} pages ({it.pages_ecg ?? "?"} ECG,{" "}
                  {it.pages_ctmt ?? "?"} CTMT, {it.pages_uncertain ?? "?"} uncertain) · {it.ctmt_stage_pages ?? "?"} CTMT stage pages ·{" "}
                  {it.pages_review_required ?? "?"} page(s) need review
                </p>
                {it.review_reasons.length > 0 && (
                  <ul className="list-disc pl-5 text-xs text-amber-900">
                    {it.review_reasons.map((r) => <li key={r}>{reasonText(r)}</li>)}
                  </ul>
                )}
              </div>
              <Link to={`/review/${it.draft_report_id}`} className="rounded bg-slate-900 px-3 py-1.5 text-sm text-white">
                Review
              </Link>
            </div>
          </li>
        ))}
      </ul>

      {total > PAGE_SIZE && (
        <div className="flex items-center justify-between text-sm">
          <button type="button" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}
                  className="rounded border border-slate-300 px-3 py-1 disabled:opacity-40">Previous</button>
          <span>{offset + 1}–{Math.min(offset + PAGE_SIZE, total)} of {total}</span>
          <button type="button" disabled={offset + PAGE_SIZE >= total} onClick={() => setOffset(offset + PAGE_SIZE)}
                  className="rounded border border-slate-300 px-3 py-1 disabled:opacity-40">Next</button>
        </div>
      )}
    </div>
  );
}

export default function ReviewQueuePage() {
  return (
    <RoleGate allow={["clinician"]}>
      <Queue />
    </RoleGate>
  );
}
