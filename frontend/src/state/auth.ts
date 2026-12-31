import { create } from "zustand";

const STORAGE_KEY = "ecgctmt.access_token";

function readStored(): string | null {
  try {
    return window.sessionStorage.getItem(STORAGE_KEY); // cleared when the tab closes
  } catch {
    return null;
  }
}

/** Role claim for DISPLAY only. The server enforces authorization on every request. */
export function roleFromToken(token: string | null): string | null {
  if (!token) return null;
  try {
    const part = token.split(".")[1];
    const json = atob(part.replace(/-/g, "+").replace(/_/g, "/"));
    const payload = JSON.parse(json) as { role?: string };
    return payload.role ?? null;
  } catch {
    return null;
  }
}

interface AuthState {
  token: string | null;
  role: string | null;
  setSession: (token: string) => void;
  logout: () => void;
}

export const useAuth = create<AuthState>((set) => {
  const stored = readStored();
  return {
    token: stored,
    role: roleFromToken(stored),
    setSession: (token: string) => {
      try {
        window.sessionStorage.setItem(STORAGE_KEY, token);
      } catch {
        /* storage unavailable: keep the session in memory only */
      }
      set({ token, role: roleFromToken(token) });
    },
    logout: () => {
      try {
        window.sessionStorage.removeItem(STORAGE_KEY);
      } catch {
        /* ignore */
      }
      set({ token: null, role: null });
    },
  };
});
