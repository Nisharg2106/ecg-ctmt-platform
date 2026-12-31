import { FormEvent, useState } from "react";
import { useNavigate } from "react-router-dom";
import RoleGate from "../components/RoleGate";
import { ApiError, createUpload } from "../api/client";

const MAX_BYTES = 100 * 1024 * 1024; // mirrors the server default; the server is authoritative

function UploadForm() {
  const [referenceKey, setReferenceKey] = useState("");
  const [files, setFiles] = useState<File[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const navigate = useNavigate();

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    if (files.length === 0) return setError("Choose at least one file.");
    if (files.some((f) => f.size > MAX_BYTES)) return setError("A file exceeds the 100 MB limit.");
    setBusy(true);
    try {
      const res = await createUpload(referenceKey.trim(), files);
      navigate(`/uploads/${res.upload_id}`);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Upload failed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="max-w-xl">
      <h1 className="mb-1 text-xl font-semibold">Upload report</h1>
      <p className="mb-4 text-sm text-slate-600">
        Upload one or more PDF files (any number of pages: ECG and CTMT pages are found automatically).
      </p>
      <form onSubmit={onSubmit} className="space-y-4 rounded-lg border border-slate-200 bg-white p-5">
        <label className="block text-sm">
          Hospital reference key
          <input
            className="mt-1 w-full rounded border border-slate-300 px-3 py-2"
            value={referenceKey}
            onChange={(e) => setReferenceKey(e.target.value)}
            required
          />
          <span className="text-xs text-slate-500">An opaque identifier. Never enter a patient name or date of birth.</span>
        </label>
        <label className="block text-sm">
          PDF files
          <input
            type="file"
            multiple
            accept="application/pdf,.pdf"
            className="mt-1 block w-full text-sm"
            onChange={(e) => setFiles(Array.from(e.target.files ?? []))}
          />
        </label>
        {error && <p role="alert" className="text-sm text-red-700">{error}</p>}
        <button
          type="submit"
          disabled={busy}
          className="rounded bg-slate-900 px-4 py-2 text-sm font-medium text-white disabled:opacity-50"
        >
          {busy ? "Uploading…" : "Upload and analyse pages"}
        </button>
      </form>
    </div>
  );
}

export default function UploadPage() {
  return (
    <RoleGate allow={["clinician", "admin"]}>
      <UploadForm />
    </RoleGate>
  );
}
