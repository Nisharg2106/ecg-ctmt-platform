import { useEffect, useState } from "react";
import { ApiError, apiBlob } from "../api/client";

interface Props {
  /** API path of the preview image, or null when the page has none. */
  path: string | null;
  alt: string;
  className?: string;
}

/** Page previews are PHI and need the Bearer token, so they are fetched and shown via a blob URL. */
export default function PagePreview({ path, alt, className }: Props) {
  const [url, setUrl] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!path) return;
    const controller = new AbortController();
    let objectUrl: string | null = null;
    setError(null);
    apiBlob(path, controller.signal)
      .then((blob) => {
        objectUrl = URL.createObjectURL(blob);
        setUrl(objectUrl);
      })
      .catch((e: unknown) => {
        if (controller.signal.aborted) return;
        setError(e instanceof ApiError && e.status === 403 ? "Preview restricted to clinicians/admins" : "Preview unavailable");
      });
    return () => {
      controller.abort();
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [path]);

  if (!path || error) {
    return (
      <div className={`flex items-center justify-center bg-slate-100 p-2 text-center text-xs text-slate-500 ${className ?? ""}`}>
        {error ?? "No preview"}
      </div>
    );
  }
  if (!url) {
    return <div className={`animate-pulse bg-slate-100 ${className ?? ""}`} aria-label="Loading preview" />;
  }
  return <img src={url} alt={alt} className={`object-contain ${className ?? ""}`} />;
}
