import type { ReactNode } from "react";
import { useAuth } from "../state/auth";

interface Props {
  allow: string[];
  children: ReactNode;
}

/**
 * UI convenience only: hides views a role cannot use. The server enforces authorization on every request,
 * so this is never the security boundary.
 */
export default function RoleGate({ allow, children }: Props) {
  const role = useAuth((s) => s.role);
  if (!role || !allow.includes(role)) {
    return (
      <p role="alert" className="rounded border border-slate-300 bg-white p-4 text-sm text-slate-700">
        This page requires one of these roles: {allow.join(", ")}.
      </p>
    );
  }
  return <>{children}</>;
}
