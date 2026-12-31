import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import RoleGate from "../components/RoleGate";
import { fetchAuditLog } from "../api/workflow";

const PAGE_SIZE = 50;

function AuditLog() {
  const [action, setAction] = useState("");
  const [resourceType, setResourceType] = useState("");
  const [resourceId, setResourceId] = useState("");
  const [offset, setOffset] = useState(0);
  const q = useQuery({
    queryKey: ["audit-log", action, resourceType, resourceId, offset],
    queryFn: () => fetchAuditLog({ action, resourceType, resourceId, limit: PAGE_SIZE, offset }),
  });
  const reset = () => setOffset(0);
  const rows = q.data ?? [];

  return (
    <div className="space-y-4">
      <h1 className="text-xl font-semibold">Audit log</h1>
      <p className="text-sm text-slate-600">Append-only record of access and decisions, newest first. Entries are never edited or deleted here.</p>
      <div className="grid gap-3 sm:grid-cols-3 text-sm">
        <label>Action<input className="mt-1 w-full rounded border border-slate-300 px-2 py-1" value={action}
                            onChange={(e) => { setAction(e.target.value); reset(); }} placeholder="e.g. draft_report.generated" /></label>
        <label>Resource type<input className="mt-1 w-full rounded border border-slate-300 px-2 py-1" value={resourceType}
                                   onChange={(e) => { setResourceType(e.target.value); reset(); }} placeholder="e.g. draft_report" /></label>
        <label>Resource id<input className="mt-1 w-full rounded border border-slate-300 px-2 py-1" value={resourceId}
                                 onChange={(e) => { setResourceId(e.target.value); reset(); }} /></label>
      </div>
      {q.isLoading && <p className="text-sm text-slate-600">Loading…</p>}
      {q.isError && <p role="alert" className="text-sm text-red-700">Could not load the audit log.</p>}
      <div className="overflow-x-auto rounded-lg border border-slate-200 bg-white">
        <table className="min-w-full text-left text-xs">
          <thead className="bg-slate-50 text-slate-600">
            <tr><th className="p-2">Time</th><th className="p-2">Actor</th><th className="p-2">Action</th><th className="p-2">Resource</th><th className="p-2">IP</th><th className="p-2">Details</th></tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.id} className="border-t border-slate-100 align-top">
                <td className="whitespace-nowrap p-2">{new Date(r.timestamp).toLocaleString()}</td>
                <td className="p-2">{r.actor_id ? r.actor_id.slice(0, 8) : "system"}</td>
                <td className="p-2 font-medium">{r.action}</td>
                <td className="p-2">{r.resource_type} {r.resource_id.slice(0, 12)}</td>
                <td className="p-2">{r.ip_address ?? ""}</td>
                <td className="p-2"><code className="break-all">{r.details ? JSON.stringify(r.details) : ""}</code></td>
              </tr>
            ))}
            {q.data && rows.length === 0 && <tr><td className="p-3 text-slate-500" colSpan={6}>No matching entries.</td></tr>}
          </tbody>
        </table>
      </div>
      <div className="flex items-center justify-between text-sm">
        <button type="button" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}
                className="rounded border border-slate-300 px-3 py-1 disabled:opacity-40">Newer</button>
        <span>Showing {rows.length === 0 ? 0 : offset + 1}–{offset + rows.length}</span>
        <button type="button" disabled={rows.length < PAGE_SIZE} onClick={() => setOffset(offset + PAGE_SIZE)}
                className="rounded border border-slate-300 px-3 py-1 disabled:opacity-40">Older</button>
      </div>
    </div>
  );
}

export default function AuditLogPage() {
  return (
    <RoleGate allow={["admin"]}>
      <AuditLog />
    </RoleGate>
  );
}
