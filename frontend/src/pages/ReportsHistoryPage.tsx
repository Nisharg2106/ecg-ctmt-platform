import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import RoleGate from "../components/RoleGate";
import { ApiError } from "../api/client";
import {
  exportApprovedReport,
  fetchApprovedReports,
  fetchUploadHistory,
  triggerBlobDownload,
} from "../api/workflow";
import { useAuth } from "../state/auth";

const PAGE_SIZE = 25;

function ReportsHistory() {
  const role = useAuth((s) => s.role);
  const [tab, setTab] = useState<"reports" | "uploads">("reports");
  const [reportsOffset, setReportsOffset] = useState(0);
  const [uploadsOffset, setUploadsOffset] = useState(0);
  const [exportError, setExportError] = useState<string | null>(null);
  const [exportingId, setExportingId] = useState<string | null>(null);

  const reportsQuery = useQuery({
    queryKey: ["approved-reports", reportsOffset],
    queryFn: () => fetchApprovedReports("all_approved", PAGE_SIZE, reportsOffset),
    enabled: tab === "reports",
  });

  const uploadsQuery = useQuery({
    queryKey: ["upload-history", uploadsOffset],
    queryFn: () => fetchUploadHistory(PAGE_SIZE, uploadsOffset),
    enabled: tab === "uploads",
  });

  async function handleExport(draftReportId: string, format: "json" | "pdf") {
    setExportError(null);
    setExportingId(`${draftReportId}:${format}`);
    try {
      const blob = await exportApprovedReport(draftReportId, format);
      triggerBlobDownload(blob, `report-${draftReportId}.${format}`);
    } catch (err) {
      setExportError(err instanceof ApiError ? err.message : "Export failed");
    } finally {
      setExportingId(null);
    }
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold">Reports &amp; Upload History</h1>
          <p className="text-sm text-slate-600">
            Browse clinician-approved reports and past uploads. Only approved snapshots can be exported.
          </p>
        </div>
        <div className="flex rounded-lg border border-slate-300 bg-white p-0.5 text-sm">
          <button
            type="button"
            onClick={() => setTab("reports")}
            className={`rounded-md px-3 py-1 font-medium ${
              tab === "reports" ? "bg-slate-900 text-white" : "text-slate-700 hover:bg-slate-100"
            }`}
          >
            Approved reports
          </button>
          <button
            type="button"
            onClick={() => setTab("uploads")}
            className={`rounded-md px-3 py-1 font-medium ${
              tab === "uploads" ? "bg-slate-900 text-white" : "text-slate-700 hover:bg-slate-100"
            }`}
          >
            Upload history
          </button>
        </div>
      </div>

      {exportError && (
        <p role="alert" className="rounded border border-red-200 bg-red-50 p-3 text-sm text-red-700">
          {exportError}
        </p>
      )}

      {tab === "reports" && (
        <section className="space-y-3" aria-label="Approved reports">
          {reportsQuery.isLoading && <p className="text-sm text-slate-600">Loading approved reports…</p>}
          {reportsQuery.isError && (
            <p role="alert" className="text-sm text-red-700">Could not load approved reports.</p>
          )}
          {reportsQuery.data && reportsQuery.data.items.length === 0 && (
            <p className="text-sm text-slate-600">No clinician-approved reports yet.</p>
          )}
          <ul className="space-y-3">
            {reportsQuery.data?.items.map((item) => (
              <li key={item.draft_report_id} className="rounded-lg border border-slate-200 bg-white p-4">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div className="space-y-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-medium">
                        {item.hospital_reference_key ?? `Upload ${item.upload_id.slice(0, 8)}`}
                      </span>
                      <span className="rounded bg-emerald-100 px-2 py-0.5 text-xs font-medium text-emerald-800">
                        {item.status.replace(/_/g, " ")}
                      </span>
                      {item.extraction_snapshot_id && (
                        <span className="font-mono text-xs text-slate-500">
                          Snapshot: {item.extraction_snapshot_id}
                        </span>
                      )}
                    </div>
                    <p className="text-xs text-slate-600">
                      Approved {item.approved_at ? new Date(item.approved_at).toLocaleString() : "N/A"} · Upload{" "}
                      <Link to={`/uploads/${item.upload_id}`} className="text-indigo-700 underline">
                        {item.upload_id.slice(0, 8)}
                      </Link>
                    </p>
                  </div>
                  <div className="flex flex-wrap items-center gap-2">
                    {role === "clinician" && (
                      <Link
                        to={`/review/${item.draft_report_id}`}
                        className="rounded border border-slate-300 px-3 py-1.5 text-xs font-medium text-slate-800 hover:bg-slate-50"
                      >
                        View report
                      </Link>
                    )}
                    <button
                      type="button"
                      disabled={exportingId !== null}
                      onClick={() => handleExport(item.draft_report_id, "pdf")}
                      className="rounded bg-slate-900 px-3 py-1.5 text-xs font-medium text-white disabled:opacity-40"
                    >
                      {exportingId === `${item.draft_report_id}:pdf` ? "Exporting…" : "Export PDF"}
                    </button>
                    <button
                      type="button"
                      disabled={exportingId !== null}
                      onClick={() => handleExport(item.draft_report_id, "json")}
                      className="rounded border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-800 hover:bg-slate-50 disabled:opacity-40"
                    >
                      {exportingId === `${item.draft_report_id}:json` ? "Exporting…" : "Export JSON"}
                    </button>
                  </div>
                </div>
              </li>
            ))}
          </ul>
          {(reportsQuery.data?.total ?? 0) > PAGE_SIZE && (
            <div className="flex items-center justify-between text-sm">
              <button
                type="button"
                disabled={reportsOffset === 0}
                onClick={() => setReportsOffset(Math.max(0, reportsOffset - PAGE_SIZE))}
                className="rounded border border-slate-300 px-3 py-1 disabled:opacity-40"
              >
                Previous
              </button>
              <span>
                {reportsOffset + 1}–{Math.min(reportsOffset + PAGE_SIZE, reportsQuery.data?.total ?? 0)} of{" "}
                {reportsQuery.data?.total ?? 0}
              </span>
              <button
                type="button"
                disabled={reportsOffset + PAGE_SIZE >= (reportsQuery.data?.total ?? 0)}
                onClick={() => setReportsOffset(reportsOffset + PAGE_SIZE)}
                className="rounded border border-slate-300 px-3 py-1 disabled:opacity-40"
              >
                Next
              </button>
            </div>
          )}
        </section>
      )}

      {tab === "uploads" && (
        <section className="space-y-3" aria-label="Upload history">
          {uploadsQuery.isLoading && <p className="text-sm text-slate-600">Loading upload history…</p>}
          {uploadsQuery.isError && (
            <p role="alert" className="text-sm text-red-700">Could not load upload history.</p>
          )}
          {uploadsQuery.data && uploadsQuery.data.items.length === 0 && (
            <p className="text-sm text-slate-600">No uploads recorded yet.</p>
          )}
          <ul className="space-y-3">
            {uploadsQuery.data?.items.map((u) => (
              <li key={u.upload_id} className="rounded-lg border border-slate-200 bg-white p-4">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div className="space-y-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-medium">{u.hospital_reference_key}</span>
                      <span className="rounded bg-slate-100 px-2 py-0.5 text-xs text-slate-700">
                        {u.source_format}
                      </span>
                      {u.draft_status && (
                        <span className="rounded bg-indigo-50 px-2 py-0.5 text-xs font-medium text-indigo-800">
                          {u.draft_status.replace(/_/g, " ")}
                        </span>
                      )}
                    </div>
                    <p className="text-xs text-slate-600">
                      Uploaded {new Date(u.uploaded_at).toLocaleString()} · ID {u.upload_id.slice(0, 8)}
                    </p>
                  </div>
                  <div className="flex flex-wrap items-center gap-2">
                    <Link
                      to={`/uploads/${u.upload_id}`}
                      className="rounded border border-slate-300 px-3 py-1.5 text-xs font-medium text-slate-800 hover:bg-slate-50"
                    >
                      Open upload
                    </Link>
                    {role === "clinician" && u.draft_report_id && (
                      <Link
                        to={`/review/${u.draft_report_id}`}
                        className="rounded bg-slate-900 px-3 py-1.5 text-xs font-medium text-white"
                      >
                        {u.draft_status === "pending_review" ? "Review draft" : "View report"}
                      </Link>
                    )}
                  </div>
                </div>
              </li>
            ))}
          </ul>
          {(uploadsQuery.data?.total ?? 0) > PAGE_SIZE && (
            <div className="flex items-center justify-between text-sm">
              <button
                type="button"
                disabled={uploadsOffset === 0}
                onClick={() => setUploadsOffset(Math.max(0, uploadsOffset - PAGE_SIZE))}
                className="rounded border border-slate-300 px-3 py-1 disabled:opacity-40"
              >
                Previous
              </button>
              <span>
                {uploadsOffset + 1}–{Math.min(uploadsOffset + PAGE_SIZE, uploadsQuery.data?.total ?? 0)} of{" "}
                {uploadsQuery.data?.total ?? 0}
              </span>
              <button
                type="button"
                disabled={uploadsOffset + PAGE_SIZE >= (uploadsQuery.data?.total ?? 0)}
                onClick={() => setUploadsOffset(uploadsOffset + PAGE_SIZE)}
                className="rounded border border-slate-300 px-3 py-1 disabled:opacity-40"
              >
                Next
              </button>
            </div>
          )}
        </section>
      )}
    </div>
  );
}

export default function ReportsHistoryPage() {
  return (
    <RoleGate allow={["clinician", "admin"]}>
      <ReportsHistory />
    </RoleGate>
  );
}
