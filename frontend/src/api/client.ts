import { useAuth } from "../state/auth";

export const API_BASE: string = import.meta.env.VITE_API_BASE_URL ?? "http://localhost:8001/api/v1";

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

async function errorFrom(res: Response): Promise<ApiError> {
  let detail = res.statusText || "Request failed";
  try {
    const body = (await res.json()) as { detail?: unknown };
    if (typeof body.detail === "string") detail = body.detail;
  } catch {
    /* non-JSON error body */
  }
  return new ApiError(res.status, detail);
}

async function authedFetch(path: string, init: RequestInit = {}): Promise<Response> {
  const { token, logout } = useAuth.getState();
  const headers = new Headers(init.headers);
  if (token) headers.set("Authorization", `Bearer ${token}`);
  const res = await fetch(`${API_BASE}${path}`, { ...init, headers });
  if (res.status === 401) logout(); // expired/invalid token: RequireAuth redirects to /login
  if (!res.ok) throw await errorFrom(res);
  return res;
}

export async function apiJson<T>(path: string, init: RequestInit = {}): Promise<T> {
  const res = await authedFetch(path, init);
  return (await res.json()) as T;
}

export async function apiBlob(path: string, signal?: AbortSignal): Promise<Blob> {
  const res = await authedFetch(path, { signal });
  return await res.blob();
}

export async function login(username: string, password: string): Promise<string> {
  const res = await fetch(`${API_BASE}/auth/login`, {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
    body: new URLSearchParams({ username, password }),
  });
  if (!res.ok) throw await errorFrom(res);
  const body = (await res.json()) as { access_token: string };
  return body.access_token;
}

export interface UploadCreateResponse {
  upload_id: string;
  status: string;
  documents_enqueued: number;
  pdf_jobs_enqueued: number;
}

export async function createUpload(referenceKey: string, files: File[]): Promise<UploadCreateResponse> {
  const form = new FormData();
  // Sent in the multipart body, never in the URL: the patient-linking key must not reach access logs.
  form.append("hospital_reference_key", referenceKey);
  files.forEach((f) => form.append("files", f));
  return apiJson<UploadCreateResponse>("/uploads", {
    method: "POST",
    body: form, // browser sets the multipart boundary
  });
}
