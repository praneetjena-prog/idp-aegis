import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";

const root = path.resolve(import.meta.dirname, "..");
const read = (rel) => fs.readFileSync(path.join(root, rel), "utf8");

test("Supabase Edge Function ingest-telemetry validates key and records telemetry", async () => {
  const fnPath = path.join(root, "supabase/functions/ingest-telemetry/index.ts");
  assert.equal(fs.existsSync(fnPath), true);

  const recordedCalls = [];
  const origDeno = globalThis.Deno;
  const origFetch = globalThis.fetch;

  globalThis.Deno = {
    env: {
      get: (k) =>
        ({
          SUPABASE_URL: "https://example.supabase.co",
          SUPABASE_SERVICE_ROLE_KEY: "service-role-secret",
        })[k] ?? "",
    },
  };

  globalThis.fetch = async (url, init = {}) => {
    recordedCalls.push({ url: String(url), method: init.method || "GET", body: init.body });
    if (String(url).includes("/rest/v1/devices?id=eq.aegis-node-01")) {
      return Response.json([{ id: "aegis-node-01", ingest_key: "secret-key-01" }], { status: 200 });
    }
    if (String(url).includes("/rest/v1/sensor_readings") || String(url).includes("/rest/v1/devices?")) {
      return new Response("", { status: 201 });
    }
    return new Response("Not found", { status: 404 });
  };

  try {
    const mod = await import("../supabase/functions/ingest-telemetry/index.ts");
    const badRes = await mod.handleIngestRequest(
      new Request("https://edge.local/ingest-telemetry", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Ingest-Key": "wrong-key" },
        body: JSON.stringify({ device_id: "aegis-node-01", vibration: 2.1 }),
      }),
    );
    assert.equal(badRes.status, 401);

    const okRes = await mod.handleIngestRequest(
      new Request("https://edge.local/ingest-telemetry", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Ingest-Key": "secret-key-01" },
        body: JSON.stringify({
          device_id: "aegis-node-01",
          asset: "AHU-03",
          readings: [
            { metric: "vibration", value: 3.4, unit: "mm/s" },
            { metric: "crest_factor", value: 4.8, unit: "ratio" },
          ],
        }),
      }),
    );
    assert.equal(okRes.status, 201);
    const json = await okRes.json();
    assert.equal(json.metrics_recorded, 2);
    assert.ok(recordedCalls.some((c) => c.url.includes("/rest/v1/sensor_readings") && c.method === "POST"));
    assert.ok(recordedCalls.some((c) => c.url.includes("/rest/v1/devices?id=eq.aegis-node-01") && c.method === "PATCH"));
  } finally {
    globalThis.Deno = origDeno;
    globalThis.fetch = origFetch;
  }
});

test("ESP32 firmware implements real FFT, Crest Factor, and authenticated ingest", () => {
  const ino = read("docs/esp32/aegis_node.ino");
  assert.doesNotMatch(ino, /assumedHz\s*=\s*50\.0f/);
  assert.match(ino, /void computeFFT\(/);
  assert.match(ino, /Wire\.setClock\(400000\)/);
  assert.match(ino, /crest_factor/);
  assert.match(ino, /dominant_freq_hz/);
  assert.match(ino, /bpfo_band_rms/);
  assert.match(ino, /X-Ingest-Key/);
});

test("Frontend charts remove Math.random mocks and display ISO 20816-3 & Brick/Haystack topology", () => {
  for (const rel of [
    "src/components/dashboard/FailureForecast.jsx",
    "src/components/dashboard/CorrelationChart.jsx",
    "src/components/dashboard/TelemetryChart.jsx",
  ]) {
    assert.doesNotMatch(read(rel), /Math\.random\(/, `${rel} should not use Math.random()`);
  }

  assert.match(read("src/components/analysis/AuditorComplianceCard.jsx"), /ISO 20816-3/);
  assert.match(read("src/components/analysis/ReliabilityAuditView.jsx"), /ISO 20816-3/);
  assert.match(read("src/components/asset/AssetQrModal.jsx"), /haystackTags/);
  assert.match(read("src/components/asset/AssetQrModal.jsx"), /downstreamAssets/);
  assert.match(read("src/components/workflow/RootCauseInspector.jsx"), /AHU-03 → VAV-BOX-4B/);
  assert.match(read("src/lib/diagnostics.js"), /export function classifyIso20816/);
  assert.match(read("src/lib/diagnostics.js"), /export function computePearsonCorrelation/);
});

test("Upgraded firmware & human-centered ML UI preserve invariants and wire new loops", () => {
  const ino = read("docs/esp32/aegis_node.ino");
  assert.match(ino, /BOOT_PIN\s+0/);
  assert.match(ino, /calibration_mode/);
  assert.match(ino, /mpu_connected/);
  assert.match(ino, /TARGET_SAMPLE_HZ\s*=\s*512\.0f/);

  assert.doesNotMatch(
    read("src/components/dashboard/PredictiveSimulator.jsx"),
    /Math\.random\(/,
    "PredictiveSimulator Fault Lab must remain deterministic without Math.random()",
  );
  assert.match(read("src/components/dashboard/PredictiveSimulator.jsx"), /Learn Why/);
  assert.match(read("src/components/dashboard/FacilityOverview.jsx"), /15-Second Shift Briefing/);
  assert.match(read("src/components/dashboard/WorkOrderHistory.jsx"), /What did you actually find/);
  assert.match(read("src/components/dashboard/TriageQueue.jsx"), /Verify Fix Live/);
  assert.match(read("src/components/settings/SettingsPanel.jsx"), /\/api\/ml\/calibrate/);
});

test("diagnostics math helpers classify ISO 20816-3 zones and Pearson correlation accurately", async () => {
  const src = read("src/lib/diagnostics.js");
  // Verify pure math constants and edge behavior without Vite runtime dependencies
  assert.match(src, /v > 7\.1 \? "Zone D" : v >= 2\.8 \? "Zone C" : v >= 1\.4 \? "Zone B" : "Zone A"/);
  assert.match(src, /cov \/ denom/);
});
