import { apiFetch } from "@/lib/api";

export type DeviceCredentials = {
  deviceId: string;
  label: string;
  ingestKey: string;
  lastSeenAt: string | null;
};

/**
 * Fetches provisioned ESP32 node credentials from the authenticated Flask manager endpoint.
 * Note: Supabase intentionally restricts `public.devices.ingest_key` via RLS to service_role only.
 */
export async function getDeviceCredentials(): Promise<DeviceCredentials | null> {
  try {
    const res = await apiFetch("/api/devices", { timeoutMs: 1800 });
    if (!res || !res.ok) return null;
    const rows = await res.json();
    if (!Array.isArray(rows) || rows.length === 0) return null;
    const first = rows[0];
    return {
      deviceId: first.id,
      label: first.label,
      ingestKey: first.ingest_key,
      lastSeenAt: first.last_seen_at || null,
    };
  } catch {
    return null;
  }
}
