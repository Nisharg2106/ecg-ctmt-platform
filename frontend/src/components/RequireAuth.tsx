import { Navigate, Outlet, useLocation } from "react-router-dom";
import { useAuth } from "../state/auth";

export default function RequireAuth() {
  const token = useAuth((s) => s.token);
  const location = useLocation();
  if (!token) return <Navigate to="/login" replace state={{ from: location.pathname }} />;
  return <Outlet />;
}
