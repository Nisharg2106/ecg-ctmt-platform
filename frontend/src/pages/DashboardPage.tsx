import { useQuery } from "@tanstack/react-query";
import EcgResearchPanel from "../components/EcgResearchPanel";
import RoleGate from "../components/RoleGate";
import { fetchDashboard, formatDuration, reasonText } from "../api/workflow";

function Stat({ label, value }: { label: string; value: string | number }) {
  return (
    <div className="rounded border border-slate-200 bg-white p-3 text-center">
      <div className="text-2xl font-semibold">{value}</div>
      <div className="text-xs text-slate-500">{label}</div>
    </div>
  );
}

function Breakdown({ title, data }: { title: string; data: Record<string, number> }) {
  const rows = Object.entries(data);
  return (
    <div className="rounded border border-slate-200 bg-white p-3">
      <h3 className="mb-1 text-sm font-semibold">{title}</h3>
      {rows.length === 0 ? <p className="text-xs text-slate-500">No data yet.</p> : (
        <ul className="text-sm">
          {rows.map(([k, n]) => (
            <li key={k} className="flex justify-between"><span>{k.replace(/_/g, " ")}</span><span className="font-medium">{n}</span></li>
          ))}
        </ul>
      )}
    </div>
  );
}

function Dashboard() {
  const q = useQuery({ queryKey: ["dashboard"], queryFn: fetchDashboard, refetchInterval: 30000 });
  if (q.isLoading) return <p className="text-sm text-slate-600">Loading…</p>;
  if (q.isError || !q.data) return <p role="alert" className="text-sm text-red-700">Could not load metrics.</p>;
  const m = q.data;
  const reasons = Object.fromEntries(Object.entries(m.pending_review_reasons).map(([k, n]) => [reasonText(k), n]));
  return (
    <div className="space-y-5">
      <h1 className="text-xl font-semibold">Dashboard</h1>
      <div className="rounded border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900" role="note">
        Operational counts from the database. {m.confidence_note} No accuracy, sensitivity or confidence figures are shown because none have
        been validated.
      </div>
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        <Stat label="Uploads" value={m.total_uploads} />
        <Stat label="Awaiting review" value={m.pending_review_count} />
        <Stat label="Awaiting review, needs attention" value={m.pending_manual_review_count} />
        <Stat label="Pages needing human review" value={m.pages_needing_review} />
      </div>
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        <Breakdown title="Draft reports by status" data={m.drafts_by_status} />
        <Breakdown title="PDF jobs by status" data={m.pdf_jobs_by_status} />
        <Breakdown title="Pages by detected type" data={m.pages_by_type} />
        <Breakdown title="Pages by routing" data={m.pages_by_routing} />
        <Breakdown title="Why pending drafts need attention" data={reasons} />
        <div className="rounded border border-slate-200 bg-white p-3">
          <h3 className="mb-1 text-sm font-semibold">Turnaround (upload to decision)</h3>
          <p className="text-sm">Reviewed reports: {m.turnaround.reviewed_reports}</p>
          <p className="text-sm">Median: {formatDuration(m.turnaround.median_seconds)}</p>
          <p className="text-sm">90th percentile: {formatDuration(m.turnaround.p90_seconds)}</p>
          <p className="mt-1 text-xs text-slate-500">{m.turnaround.note}</p>
        </div>
      </div>
      <EcgResearchPanel />
    </div>
  );
}

export default function DashboardPage() {
  return (
    <RoleGate allow={["clinician", "admin"]}>
      <Dashboard />
    </RoleGate>
  );
}
