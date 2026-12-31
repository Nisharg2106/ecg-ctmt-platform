import RoleGate from "../components/RoleGate";

export default function AdminPage() {
  return (
    <RoleGate allow={["admin"]}>
      <div className="space-y-3">
        <h1 className="text-xl font-semibold">Administration</h1>
        <p className="rounded border border-slate-300 bg-white p-4 text-sm text-slate-700">
          Not implemented. User management and a model-registry view have no backend API yet (there is no <code>/users</code> endpoint; users
          are created with <code>backend/scripts/create_user.py</code>, and the model registry ships empty). Nothing on this page is functional.
        </p>
      </div>
    </RoleGate>
  );
}
