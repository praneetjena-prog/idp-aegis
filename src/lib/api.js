import { supabase } from "@/integrations/supabase/client";

/**
 * Resolves the optional Flask backend base URL.
 * - Uses VITE_BACKEND_URL when explicitly set (production cloud backend).
 * - Uses Vite proxy ("") on port 8080 or local loopback when running locally.
 * - Returns null on hosted static sites (like GitHub Pages) when no cloud backend URL is configured,
 *   preventing mixed-content or 127.0.0.1 fetch failures in visitor browsers.
 */
export function resolveBackendBaseUrl() {
  const configured =
    typeof import.meta !== "undefined" && import.meta.env?.VITE_BACKEND_URL
      ? String(import.meta.env.VITE_BACKEND_URL).trim().replace(/\/+$/, "")
      : "";
  if (configured === "same-origin" || configured === "/api") return "";
  if (configured) return configured;

  if (typeof window === "undefined") return null;
  const host = window.location.hostname;
  const isLocalHost = host === "localhost" || host === "127.0.0.1";
  if (!isLocalHost) return null;

  return window.location.port === "8080" ? "" : "http://127.0.0.1:5000";
}

export function buildApiUrl(path) {
  const base = resolveBackendBaseUrl();
  if (base === null) return null;
  const normalizedPath = path.startsWith("/") ? path : `/${path}`;
  return `${base}${normalizedPath}`;
}

export async function getAuthHeaders(extra = {}) {
  const headers = { ...extra };
  try {
    const { data } = await supabase.auth.getSession();
    const token = data?.session?.access_token;
    if (token) {
      headers.Authorization = `Bearer ${token}`;
    }
  } catch {
    // No active Supabase session
  }
  return headers;
}

export async function apiFetch(path, options = {}) {
  const url = buildApiUrl(path);
  if (!url) return null;

  const authHeaders = await getAuthHeaders(options.headers || {});
  const timeoutMs = options.timeoutMs ?? 2500;
  const signal =
    options.signal ||
    (typeof AbortSignal !== "undefined" && AbortSignal.timeout
      ? AbortSignal.timeout(timeoutMs)
      : undefined);

  return fetch(url, {
    ...options,
    headers: authHeaders,
    signal,
  });
}
