import { Link, Outlet, useNavigate } from "react-router-dom";
import { useAuth } from "../state/auth";

// Role-filtered navigation (UI convenience only; the server enforces authorization on every request).
// The ECG Viewer entry is preserved from Phase 5 and available to every authenticated role.
const NAV: { to: string; label: string; roles: string[]; accent?: boolean }[] = [
  { to: "/", label: "Upload", roles: ["clinician", "admin"] },
  { to: "/review-queue", label: "Review queue", roles: ["clinician"] },
  { to: "/reports", label: "Reports & History", roles: ["clinician", "admin"] },
  { to: "/ecg-viewer", label: "ECG Viewer", roles: ["clinician", "admin", "viewer"], accent: true },
  { to: "/dashboard", label: "Dashboard", roles: ["clinician", "admin"] },
  { to: "/audit-log", label: "Audit log", roles: ["admin"] },
  { to: "/admin", label: "Admin", roles: ["admin"] },
];

export default function AppShell() {
  const role = useAuth((s) => s.role);
  const logout = useAuth((s) => s.logout);
  const navigate = useNavigate();

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <header className="flex items-center justify-between border-b border-slate-200 bg-white px-6 py-3 print:hidden">
        <nav className="flex items-center gap-5 text-sm">
          <span className="font-semibold">ECG &amp; CTMT Platform</span>
          {NAV.filter((n) => role !== null && n.roles.includes(role)).map((n) => (
            <Link key={n.to} to={n.to} className={n.accent ? "font-medium text-indigo-600 hover:text-indigo-800" : "text-slate-600 hover:text-slate-900"}>{n.label}</Link>
          ))}
        </nav>
        <div className="flex items-center gap-3 text-sm text-slate-600">
          {role && <span className="rounded bg-slate-100 px-2 py-0.5">{role}</span>}
          <button
            type="button"
            className="rounded border border-slate-300 px-3 py-1 hover:bg-slate-100"
            onClick={() => {
              logout();
              navigate("/login", { replace: true });
            }}
          >
            Sign out
          </button>
        </div>
      </header>
      <main className="mx-auto max-w-6xl p-6">
        <Outlet />
      </main>
    </div>
  );
}
