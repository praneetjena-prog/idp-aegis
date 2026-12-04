// Supabase Edge Function: ingest-telemetry
// Validates ESP32 X-Ingest-Key / payload key against public.devices,
// records sensor metrics into public.sensor_readings, and updates devices.last_seen_at.

const CORS_HEADERS = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Headers": "authorization, x-client-info, apikey, content-type, x-ingest-key",
  "Access-Control-Allow-Methods": "POST, OPTIONS",
};

function timingSafeEqual(a: string, b: string): boolean {
  if (a.length !== b.length) return false;
  let diff = 0;
  for (let i = 0; i < a.length; i++) {
    diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  }
  return diff === 0;
}

const DEFAULT_UNITS: Record<string, string> = {
  vibration: "mm/s",
  current: "A",
  temperature: "C",
  humidity: "%",
  flow: "L/min",
  light: "lux",
  gas: "ppm",
  crest_factor: "ratio",
  dominant_freq_hz: "Hz",
  bpfo_band_rms: "mm/s",
};

export async function handleIngestRequest(req: Request): Promise<Response> {
  if (req.method === "OPTIONS") {
    return new Response("ok", { headers: CORS_HEADERS });
  }

  if (req.method !== "POST") {
    return Response.json({ error: "Method not allowed" }, { status: 405, headers: CORS_HEADERS });
  }

  const supabaseUrl = Deno.env.get("SUPABASE_URL")?.replace(/\/+$/, "");
  const serviceKey = Deno.env.get("SUPABASE_SERVICE_ROLE_KEY");
  const globalIngestOverride = Deno.env.get("AEGIS_INGEST_KEY")?.trim() || "";

  if (!supabaseUrl || !serviceKey) {
    return Response.json(
      { error: "Supabase service environment variables not configured" },
      { status: 500, headers: CORS_HEADERS },
    );
  }

  let body: Record<string, unknown>;
  try {
    body = await req.json();
  } catch {
    return Response.json({ error: "Invalid JSON payload" }, { status: 400, headers: CORS_HEADERS });
  }

  const authHeader = req.headers.get("authorization") || "";
  const bearerKey = authHeader.toLowerCase().startsWith("bearer ") ? authHeader.slice(7).trim() : "";
  const providedKey = String(
    req.headers.get("x-ingest-key") ||
      bearerKey ||
      body.key ||
      body.ingest_key ||
      "",
  ).trim();

  if (!providedKey) {
    return Response.json(
      { error: "Missing device ingest key", code: "INVALID_INGEST_KEY" },
      { status: 401, headers: CORS_HEADERS },
    );
  }

  const deviceId = String(body.device_id || "aegis-node-01").trim();
  const asset = String(body.asset || body.asset_id || "AHU-03").trim();

  const dbHeaders = {
    apikey: serviceKey,
    Authorization: `Bearer ${serviceKey}`,
    "Content-Type": "application/json",
  };

  // Validate against devices table unless matching AEGIS_INGEST_KEY override
  let authorized = Boolean(globalIngestOverride && timingSafeEqual(globalIngestOverride, providedKey));

  const devRes = await fetch(
    `${supabaseUrl}/rest/v1/devices?id=eq.${encodeURIComponent(deviceId)}&select=id,ingest_key`,
    { headers: dbHeaders },
  );

  if (!devRes.ok) {
    return Response.json(
      { error: "Failed to verify device credentials" },
      { status: 502, headers: CORS_HEADERS },
    );
  }

  const devices = (await devRes.json()) as Array<{ id: string; ingest_key: string }>;
  if (devices.length > 0 && devices[0].ingest_key) {
    if (timingSafeEqual(devices[0].ingest_key, providedKey)) {
      authorized = true;
    }
  }

  if (!authorized) {
    return Response.json(
      { error: "Invalid device ingest key", code: "INVALID_INGEST_KEY" },
      { status: 401, headers: CORS_HEADERS },
    );
  }

  const recordedAt = new Date().toISOString();
  const rowsToInsert: Array<{
    device_id: string;
    asset: string;
    metric: string;
    value: number;
    unit: string | null;
    recorded_at: string;
  }> = [];

  if (Array.isArray(body.readings)) {
    for (const item of body.readings) {
      if (!item || typeof item !== "object") continue;
      const r = item as Record<string, unknown>;
      const metric = String(r.metric || "").trim();
      const val = Number(r.value);
      if (!metric || !Number.isFinite(val)) continue;
      rowsToInsert.push({
        device_id: deviceId,
        asset,
        metric,
        value: val,
        unit: typeof r.unit === "string" ? r.unit : DEFAULT_UNITS[metric] || null,
        recorded_at: recordedAt,
      });
    }
  }

  for (const metric of Object.keys(DEFAULT_UNITS)) {
    if (body[metric] !== undefined && body[metric] !== null) {
      const val = Number(body[metric]);
      if (Number.isFinite(val) && !rowsToInsert.some((x) => x.metric === metric)) {
        rowsToInsert.push({
          device_id: deviceId,
          asset,
          metric,
          value: val,
          unit: DEFAULT_UNITS[metric],
          recorded_at: recordedAt,
        });
      }
    }
  }

  if (rowsToInsert.length === 0) {
    return Response.json(
      { error: "No valid numeric sensor readings provided" },
      { status: 400, headers: CORS_HEADERS },
    );
  }

  const insertRes = await fetch(`${supabaseUrl}/rest/v1/sensor_readings`, {
    method: "POST",
    headers: { ...dbHeaders, Prefer: "return=minimal" },
    body: JSON.stringify(rowsToInsert),
  });

  if (!insertRes.ok) {
    const errText = await insertRes.text();
    return Response.json(
      { error: "Failed to persist sensor readings", detail: errText },
      { status: 500, headers: CORS_HEADERS },
    );
  }

  // Update node heartbeat timestamp for device offline detection
  await fetch(
    `${supabaseUrl}/rest/v1/devices?id=eq.${encodeURIComponent(deviceId)}`,
    {
      method: "PATCH",
      headers: dbHeaders,
      body: JSON.stringify({ last_seen_at: recordedAt }),
    },
  );

  return Response.json(
    {
      status: "ok",
      device_id: deviceId,
      asset,
      metrics_recorded: rowsToInsert.length,
      recorded_at: recordedAt,
    },
    { status: 201, headers: CORS_HEADERS },
  );
}

if (typeof Deno !== "undefined" && typeof Deno.serve === "function") {
  Deno.serve(handleIngestRequest);
}
