import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";

const root = path.resolve(import.meta.dirname, "..");
const read = (rel) => fs.readFileSync(path.join(root, rel), "utf8");

test("Wokwi simulation files and startup simulation loop are removed", () => {
  assert.equal(fs.existsSync(path.join(root, "backend/simulate_node.py")), false);
  assert.equal(fs.existsSync(path.join(root, "wokwi/diagram.json")), false);
  assert.equal(fs.existsSync(path.join(root, "wokwi/sketch.ino")), false);
  assert.equal(fs.existsSync(path.join(root, "docs/esp32/aegis_node.ino")), true);

  const appPy = read("backend/app.py");
  assert.doesNotMatch(appPy, /--simulate/);
});

test("Frontend eliminates hardcoded 127.0.0.1:5000 fetches and dev role elevation backdoors", () => {
  const checkedFiles = [
    "src/lib/liveFeed.js",
    "src/components/dashboard/TelemetryChart.jsx",
    "src/context/AuthContext.jsx",
    "src/lib/devices.functions.ts",
    "src/components/dashboard/MaintenanceCalendarPage.jsx",
  ];

  for (const rel of checkedFiles) {
    const src = read(rel);
    assert.doesNotMatch(src, /http:\/\/127\.0\.0\.1:5000/, `${rel} should not hardcode 127.0.0.1:5000`);
  }

  const viteConfig = read("vite.config.ts");
  assert.doesNotMatch(viteConfig, /roleGovernancePlugin/);
  assert.doesNotMatch(viteConfig, /role_requests\.json/);

  const authCtx = read("src/context/AuthContext.jsx");
  assert.doesNotMatch(authCtx, /assigned_roles\.json/);
  assert.doesNotMatch(authCtx, /role_requests\.json/);
  assert.doesNotMatch(authCtx, /aegis-assigned-roles/);
  assert.match(authCtx, /\/api\/roles\/request-status/);
  assert.match(authCtx, /\/api\/roles\/withdraw-request/);
  assert.doesNotMatch(authCtx, /\/api\/roles\/status(?=['"`?])/);
});

test("api.js prevents loopback backend calls on hosted origins", () => {
  const apiSrc = read("src/lib/api.js");
  assert.match(apiSrc, /export function resolveBackendBaseUrl/);
  assert.match(apiSrc, /export async function apiFetch/);
  assert.match(apiSrc, /if \(!isLocalHost\) return null;/);
  assert.match(apiSrc, /headers\.Authorization = `Bearer \$\{token\}`/);
});

test("Shared CMMS migration, hooks, App.jsx, WorkOrderHistory, and schedulers are wired across devices", () => {
  const mig0004 = read("drizzle/migrations/0004_shared_cmms_tables.sql");
  for (const table of ["work_orders", "alert_acknowledgements", "maintenance_events"]) {
    assert.match(mig0004, new RegExp(`CREATE TABLE IF NOT EXISTS public\\.${table}`));
    assert.match(mig0004, new RegExp(`ALTER TABLE public\\.${table} ENABLE ROW LEVEL SECURITY`));
    assert.match(mig0004, new RegExp(`ALTER PUBLICATION supabase_realtime ADD TABLE public\\.${table}`));
  }

  const cmmsSrc = read("src/lib/cmms.js");
  assert.match(cmmsSrc, /export function useSharedWorkOrders/);
  assert.match(cmmsSrc, /export function useSharedAcknowledgements/);
  assert.match(cmmsSrc, /export function useSharedCalendarEvents/);

  const appSrc = read("src/App.jsx");
  assert.match(appSrc, /useSharedWorkOrders/);
  assert.match(appSrc, /useSharedAcknowledgements/);
  assert.match(appSrc, /handleUpdateWorkOrderStatus/);
  assert.doesNotMatch(appSrc, /STORAGE_WORK_ORDERS/);
  assert.doesNotMatch(appSrc, /STORAGE_ACKNOWLEDGED/);

  const schedulerSrc = read("src/components/dashboard/MaintenanceScheduler.jsx");
  assert.match(schedulerSrc, /useSharedCalendarEvents/);
  assert.doesNotMatch(schedulerSrc, /STORAGE_PM_KEY/);

  const woHistorySrc = read("src/components/dashboard/WorkOrderHistory.jsx");
  assert.match(woHistorySrc, /onUpdateStatus/);
  assert.match(woHistorySrc, /syncSource/);
});
