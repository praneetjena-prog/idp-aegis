import { useCallback, useEffect, useState } from "react";
import { supabase } from "@/integrations/supabase/client";
import { apiFetch } from "@/lib/api";

const STORAGE_WORK_ORDERS = "aegis-work-orders-cache";
const STORAGE_ACKNOWLEDGED = "aegis-acknowledged-cache";
const STORAGE_PM_KEY = "aegis-pm-schedule-cache";

export const BASELINE_WORK_ORDERS = [
  {
    id: "8818",
    asset: "AHU-02",
    diagnosis: "Belt tension adjustment",
    priority: "nominal",
    status: "completed",
    assigned_to: "M. Singh",
    facility_id: "FACILITY-01",
    created_at: "2026-09-08T09:00:00Z",
  },
  {
    id: "8819",
    asset: "ELEC-E3",
    diagnosis: "Phase imbalance correction L2",
    priority: "attention",
    status: "completed",
    assigned_to: "J. Rivera",
    facility_id: "FACILITY-01",
    created_at: "2026-09-09T11:30:00Z",
  },
  {
    id: "8820",
    asset: "CW-P01",
    diagnosis: "Seal replacement",
    priority: "attention",
    status: "in_progress",
    assigned_to: "A. Kumar",
    facility_id: "FACILITY-01",
    created_at: "2026-09-11T08:15:00Z",
  },
];

export const INITIAL_PM_TASKS = [
  {
    id: "pm-ahu03-urgent",
    assetId: "ahu-03",
    assetCode: "AHU-03",
    title: "Bearing Overhaul & Dynamic Alignment",
    subsystem: "HVAC Air Handlers",
    type: "predictive",
    date: "2026-10-06",
    startTime: "06:00",
    endTime: "09:30",
    tech: "J. Rivera",
    priority: "critical",
    location: "East Wing • Roof Level 3",
    status: "scheduled",
    windowReason: "Slotted in off-peak morning window before tenant occupancy (7-day RUL target)",
    parts: "SKF 6205-2RS Bearings (x2), NLGI #2 Synthetic Grease, B-62 Belts",
    sop: "SOP-EL-03 (LOTO) & SOP-MECH-01 (Bearing Replacement)",
    facilityId: "FACILITY-01",
  },
  {
    id: "pm-pump02-routine",
    assetId: "cw-pump-02",
    assetCode: "CW-PUMP-02",
    title: "Duplex Strainer Cleanout & Seal Leak Audit",
    subsystem: "Hydraulic / Water Loops",
    type: "preventive",
    date: "2026-10-08",
    startTime: "13:00",
    endTime: "15:00",
    tech: "A. Kumar",
    priority: "attention",
    location: "Basement Mechanical Penthouse B2",
    status: "scheduled",
    windowReason: "Bi-weekly hydraulic differential pressure inspection",
    parts: "Strainer O-Ring Gaskets, Polyurea #2 Grease",
    sop: "SOP-HY-02 (Hydraulic Circuit Isolation)",
    facilityId: "FACILITY-01",
  },
  {
    id: "pm-elec01-quarterly",
    assetId: "elec-01",
    assetCode: "SW-PANEL-01",
    title: "Main Busbar Thermal IR Scan & Feeder Torquing",
    subsystem: "Electrical Infrastructure",
    type: "preventive",
    date: "2026-10-14",
    startTime: "05:00",
    endTime: "07:30",
    tech: "M. Singh",
    priority: "nominal",
    location: "Electrical Vault West",
    status: "scheduled",
    windowReason: "Quarterly thermographic audit & phase torque validation",
    parts: "FLIR Thermal Imager, Calibrated Torque Wrench (50 Nm)",
    sop: "SOP-NFPA-70E (Arc Flash Category 2)",
    facilityId: "FACILITY-01",
  },
  {
    id: "pm-vav4b-hunting",
    assetId: "vav-4b",
    assetCode: "VAV-BOX-4B",
    title: "Damper Actuator Stroke & Pitot Zeroing",
    subsystem: "HVAC Network",
    type: "optimization",
    date: "2026-10-19",
    startTime: "16:00",
    endTime: "17:30",
    tech: "J. Rivera",
    priority: "info",
    location: "Building B • 4th Floor Ceiling Plen.",
    status: "scheduled",
    windowReason: "Correction of 20-80% actuator hunting oscillation",
    parts: "Belimo 24VAC Actuator Calibration Tool",
    sop: "SOP-VAV-CAL-04",
    facilityId: "FACILITY-01",
  },
  {
    id: "pm-chiller01-routine",
    assetId: "chiller-01",
    assetCode: "CHILLER-01",
    title: "Refrigerant Pressure Delta & Condenser Approach Audit",
    subsystem: "Chilled Water Plant",
    type: "preventive",
    date: "2026-10-24",
    startTime: "07:00",
    endTime: "11:00",
    tech: "A. Kumar",
    priority: "nominal",
    location: "Central Plant Room A",
    status: "scheduled",
    windowReason: "Scheduled biannual centrifugal chiller efficiency check",
    parts: "R-134a Diagnostic Manifold, Synthetic Ester Oil Sample Kit",
    sop: "SOP-CH-01 (Chiller Plant SOP)",
    facilityId: "FACILITY-01",
  },
  {
    id: "pm-ahu02-done",
    assetId: "ahu-03",
    assetCode: "AHU-02",
    title: "Belt Replacement & Tension Verification",
    subsystem: "HVAC Air Handlers",
    type: "preventive",
    date: "2026-09-28",
    startTime: "09:00",
    endTime: "11:00",
    tech: "M. Singh",
    priority: "nominal",
    location: "East Wing Roof Level 2",
    status: "completed",
    windowReason: "Routine PM successfully completed and audited",
    parts: "B-60 Match Belts",
    sop: "SOP-MECH-02",
    facilityId: "FACILITY-01",
  },
];

function readCache(key, fallback) {
  if (typeof window === "undefined") return fallback;
  try {
    const raw = window.localStorage.getItem(key);
    return raw ? JSON.parse(raw) : fallback;
  } catch {
    return fallback;
  }
}

function writeCache(key, value) {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.setItem(key, JSON.stringify(value));
  } catch {
    // quota fallback
  }
}

export function dbRowToWorkOrder(row) {
  return {
    id: String(row.id),
    asset: row.asset,
    diagnosis: row.diagnosis || "",
    title: row.diagnosis || row.title || "",
    priority: row.priority || "advisory",
    status: row.status || "dispatched",
    assigned_to: row.assigned_to || "J. Rivera",
    tech: row.assigned_to || row.tech || "J. Rivera",
    facility_id: row.facility_id || "FACILITY-01",
    created: row.created_at || row.created || new Date().toISOString(),
    created_at: row.created_at || row.created || new Date().toISOString(),
  };
}

export function dbRowToCalendarTask(row) {
  return {
    id: String(row.id),
    assetId: row.asset_id || row.assetId || "ahu-03",
    assetCode: row.asset_code || row.assetCode || "AHU-03",
    title: row.title || "Scheduled Maintenance",
    subsystem: row.subsystem || "General Mechanical",
    type: row.task_type || row.type || "preventive",
    date: row.date,
    startTime: row.start_time || row.startTime || "08:00",
    endTime: row.end_time || row.endTime || "10:00",
    tech: row.technician || row.tech || "Field Technician",
    priority: row.priority || "nominal",
    location: row.location || "Central Campus Unit 01",
    status: row.status || "scheduled",
    windowReason: row.window_reason || row.windowReason || "",
    parts: row.parts || "Standard Inspection Kit",
    sop: row.sop || "SOP-GEN-01",
    facilityId: row.facility_id || row.facilityId || "FACILITY-01",
  };
}

export function calendarTaskToDbRow(task, facilityId = "FACILITY-01") {
  return {
    id: task.id,
    asset_id: task.assetId,
    asset_code: task.assetCode,
    title: task.title,
    subsystem: task.subsystem,
    task_type: task.type || "preventive",
    date: task.date,
    start_time: task.startTime || "08:00",
    end_time: task.endTime || "10:00",
    technician: task.tech || "Field Technician",
    priority: task.priority || "nominal",
    location: task.location || "Central Campus Unit 01",
    status: task.status || "scheduled",
    window_reason: task.windowReason || "",
    parts: task.parts || "Standard Inspection Kit",
    sop: task.sop || "SOP-GEN-01",
    facility_id: task.facilityId || facilityId,
  };
}

/**
 * Shared Work Orders Ledger across Supabase Realtime, Flask API, and offline cache.
 */
export function useSharedWorkOrders({ user, isSupabaseConfigured }) {
  const facilityId = user?.facility_id || "FACILITY-01";
  const [workOrders, setWorkOrders] = useState(() => readCache(STORAGE_WORK_ORDERS, BASELINE_WORK_ORDERS));
  const [syncSource, setSyncSource] = useState("local");

  const refresh = useCallback(async () => {
    // 1. Try Supabase authoritative DB first
    if (isSupabaseConfigured && user?.id) {
      try {
        const { data, error } = await supabase
          .from("work_orders")
          .select("*")
          .eq("facility_id", facilityId)
          .order("created_at", { ascending: false });
        if (!error && Array.isArray(data)) {
          const normalized = data.map(dbRowToWorkOrder);
          setWorkOrders(normalized);
          writeCache(STORAGE_WORK_ORDERS, normalized);
          setSyncSource("supabase");
          return;
        }
      } catch {
        // fall through to backend
      }
    }

    // 2. Fallback to Flask API if reachable locally / configured
    try {
      const res = await apiFetch("/api/work-orders");
      if (res?.ok) {
        const rows = await res.json();
        if (Array.isArray(rows)) {
          const normalized = rows.map(dbRowToWorkOrder);
          setWorkOrders(normalized);
          writeCache(STORAGE_WORK_ORDERS, normalized);
          setSyncSource("backend");
        }
      }
    } catch {
      // stay on cache
    }
  }, [isSupabaseConfigured, user?.id, facilityId]);

  useEffect(() => {
    refresh();
  }, [refresh]);

  // Supabase Realtime cross-device updates
  useEffect(() => {
    if (!isSupabaseConfigured || !user?.id || !supabase?.channel) return;
    const channel = supabase
      .channel(`cmms-work-orders-${facilityId}`)
      .on(
        "postgres_changes",
        { event: "*", schema: "public", table: "work_orders", filter: `facility_id=eq.${facilityId}` },
        () => {
          refresh();
        },
      )
      .subscribe();

    return () => {
      supabase.removeChannel(channel);
    };
  }, [isSupabaseConfigured, user?.id, facilityId, refresh]);

  const createWorkOrder = useCallback(
    async (asset, id) => {
      const wo = dbRowToWorkOrder({
        id,
        asset,
        diagnosis: asset === "AHU-03" ? "Bearing Degradation (Outer Race) 91%" : "Strainer clogging 84%",
        priority: id === "8821" ? "critical" : "advisory",
        status: "dispatched",
        assigned_to: "J. Rivera",
        facility_id: facilityId,
        created_at: new Date().toISOString(),
      });

      setWorkOrders((prev) => {
        if (prev.some((w) => w.id === wo.id)) return prev;
        const next = [wo, ...prev];
        writeCache(STORAGE_WORK_ORDERS, next);
        return next;
      });

      if (isSupabaseConfigured && user?.id) {
        await supabase.from("work_orders").upsert({
          id: wo.id,
          asset: wo.asset,
          diagnosis: wo.diagnosis,
          priority: wo.priority,
          status: wo.status,
          assigned_to: wo.assigned_to,
          facility_id: facilityId,
          created_by: user.id,
          updated_at: new Date().toISOString(),
        });
      }

      try {
        await apiFetch("/api/work-orders", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(wo),
        });
      } catch {
        // backend optional
      }

      return wo;
    },
    [facilityId, isSupabaseConfigured, user?.id],
  );

  const updateWorkOrderStatus = useCallback(
    async (woId, nextStatus) => {
      setWorkOrders((prev) => {
        const next = prev.map((w) => (w.id === woId ? { ...w, status: nextStatus } : w));
        writeCache(STORAGE_WORK_ORDERS, next);
        return next;
      });

      if (isSupabaseConfigured && user?.id) {
        await supabase
          .from("work_orders")
          .update({ status: nextStatus, updated_at: new Date().toISOString() })
          .eq("id", woId)
          .eq("facility_id", facilityId);
      }

      try {
        await apiFetch(`/api/work-orders/${encodeURIComponent(woId)}`, {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ status: nextStatus }),
        });
      } catch {
        // backend optional
      }
    },
    [facilityId, isSupabaseConfigured, user?.id],
  );

  const clearDispatchedWorkOrders = useCallback(async () => {
    setWorkOrders((prev) => {
      const kept = prev.filter((w) => w.status !== "dispatched");
      writeCache(STORAGE_WORK_ORDERS, kept);
      return kept;
    });

    if (isSupabaseConfigured && user?.id) {
      await supabase
        .from("work_orders")
        .delete()
        .eq("facility_id", facilityId)
        .eq("status", "dispatched");
    }

    try {
      await apiFetch("/api/work-orders", { method: "DELETE" });
    } catch {
      // backend optional
    }
  }, [facilityId, isSupabaseConfigured, user?.id]);

  const submitWorkOrderFeedback = useCallback(
    async ({ workOrderId, actualFinding, notes = "", predictedFault = "", markCompleted = true }) => {
      if (markCompleted) {
        await updateWorkOrderStatus(workOrderId, "completed");
      }
      try {
        const res = await apiFetch(
          `/api/work-orders/${encodeURIComponent(workOrderId)}/feedback`,
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              actual_finding: actualFinding,
              notes,
              predicted_fault: predictedFault,
              mark_completed: markCompleted,
            }),
          },
        );
        if (res && res.ok) {
          return await res.json();
        }
      } catch {
        // backend optional in offline demo mode
      }
      return { success: true, workOrderId, actualFinding, offline: true };
    },
    [updateWorkOrderStatus],
  );

  return {
    workOrders,
    syncSource,
    refreshWorkOrders: refresh,
    createWorkOrder,
    updateWorkOrderStatus,
    clearDispatchedWorkOrders,
    submitWorkOrderFeedback,
  };
}

/**
 * Shared Alert Acknowledgements across devices.
 */
export function useSharedAcknowledgements({ user, isSupabaseConfigured }) {
  const facilityId = user?.facility_id || "FACILITY-01";
  const [acknowledged, setAcknowledged] = useState(
    () => new Set(readCache(STORAGE_ACKNOWLEDGED, [])),
  );

  const refresh = useCallback(async () => {
    if (isSupabaseConfigured && user?.id) {
      try {
        const { data, error } = await supabase
          .from("alert_acknowledgements")
          .select("alert_key")
          .eq("facility_id", facilityId);
        if (!error && Array.isArray(data)) {
          const next = new Set(data.map((r) => r.alert_key));
          setAcknowledged(next);
          writeCache(STORAGE_ACKNOWLEDGED, Array.from(next));
          return;
        }
      } catch {
        // fall through
      }
    }

    try {
      const res = await apiFetch("/api/acknowledgements");
      if (res?.ok) {
        const rows = await res.json();
        if (Array.isArray(rows)) {
          const next = new Set(rows.map((r) => r.alert_key));
          setAcknowledged(next);
          writeCache(STORAGE_ACKNOWLEDGED, Array.from(next));
        }
      }
    } catch {
      // cache fallback
    }
  }, [isSupabaseConfigured, user?.id, facilityId]);

  useEffect(() => {
    refresh();
  }, [refresh]);

  useEffect(() => {
    if (!isSupabaseConfigured || !user?.id || !supabase?.channel) return;
    const channel = supabase
      .channel(`cmms-acks-${facilityId}`)
      .on(
        "postgres_changes",
        {
          event: "*",
          schema: "public",
          table: "alert_acknowledgements",
          filter: `facility_id=eq.${facilityId}`,
        },
        () => {
          refresh();
        },
      )
      .subscribe();
    return () => {
      supabase.removeChannel(channel);
    };
  }, [isSupabaseConfigured, user?.id, facilityId, refresh]);

  const toggleAcknowledge = useCallback(
    async (key) => {
      const exists = acknowledged.has(key);
      setAcknowledged((prev) => {
        const next = new Set(prev);
        if (exists) next.delete(key);
        else next.add(key);
        writeCache(STORAGE_ACKNOWLEDGED, Array.from(next));
        return next;
      });

      if (isSupabaseConfigured && user?.id) {
        if (exists) {
          await supabase
            .from("alert_acknowledgements")
            .delete()
            .eq("alert_key", key)
            .eq("facility_id", facilityId);
        } else {
          await supabase.from("alert_acknowledgements").upsert({
            alert_key: key,
            facility_id: facilityId,
            acknowledged_by: user.id,
            acknowledged_at: new Date().toISOString(),
          });
        }
      }

      try {
        if (exists) {
          await apiFetch(`/api/acknowledgements/${encodeURIComponent(key)}`, { method: "DELETE" });
        } else {
          await apiFetch("/api/acknowledgements", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ alert_key: key }),
          });
        }
      } catch {
        // optional
      }
      return !exists;
    },
    [acknowledged, facilityId, isSupabaseConfigured, user?.id],
  );

  return { acknowledged, toggleAcknowledge };
}

/**
 * Shared Maintenance Calendar Events synced via Supabase Realtime + Flask API.
 */
export function useSharedCalendarEvents({ user, isSupabaseConfigured }) {
  const facilityId = user?.facility_id || "FACILITY-01";
  const [tasks, setTasks] = useState(() => readCache(STORAGE_PM_KEY, INITIAL_PM_TASKS));
  const [syncSource, setSyncSource] = useState("local");

  const refresh = useCallback(async () => {
    if (isSupabaseConfigured && user?.id) {
      try {
        const { data, error } = await supabase
          .from("maintenance_events")
          .select("*")
          .eq("facility_id", facilityId)
          .order("date", { ascending: true });
        if (!error && Array.isArray(data)) {
          const normalized = data.map(dbRowToCalendarTask);
          setTasks(normalized);
          writeCache(STORAGE_PM_KEY, normalized);
          setSyncSource("supabase");
          return;
        }
      } catch {
        // fall through
      }
    }

    try {
      const res = await apiFetch("/api/calendar/events");
      if (res?.ok) {
        const rows = await res.json();
        if (Array.isArray(rows)) {
          const normalized = rows.map(dbRowToCalendarTask);
          setTasks(normalized);
          writeCache(STORAGE_PM_KEY, normalized);
          setSyncSource("backend");
        }
      }
    } catch {
      // stay on cache
    }
  }, [isSupabaseConfigured, user?.id, facilityId]);

  useEffect(() => {
    refresh();
  }, [refresh]);

  useEffect(() => {
    if (!isSupabaseConfigured || !user?.id || !supabase?.channel) return;
    const channel = supabase
      .channel(`cmms-calendar-${facilityId}`)
      .on(
        "postgres_changes",
        {
          event: "*",
          schema: "public",
          table: "maintenance_events",
          filter: `facility_id=eq.${facilityId}`,
        },
        () => {
          refresh();
        },
      )
      .subscribe();
    return () => {
      supabase.removeChannel(channel);
    };
  }, [isSupabaseConfigured, user?.id, facilityId, refresh]);

  const createTask = useCallback(
    async (task) => {
      setTasks((prev) => {
        const next = [task, ...prev];
        writeCache(STORAGE_PM_KEY, next);
        return next;
      });

      const dbRow = calendarTaskToDbRow(task, facilityId);
      if (isSupabaseConfigured && user?.id) {
        await supabase.from("maintenance_events").upsert({
          ...dbRow,
          updated_at: new Date().toISOString(),
        });
      }

      try {
        await apiFetch("/api/calendar/events", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(dbRow),
        });
      } catch {
        // optional
      }
    },
    [facilityId, isSupabaseConfigured, user?.id],
  );

  const updateTask = useCallback(
    async (taskId, patch) => {
      setTasks((prev) => {
        const next = prev.map((t) => (t.id === taskId ? { ...t, ...patch } : t));
        writeCache(STORAGE_PM_KEY, next);
        return next;
      });

      const dbPatch = {};
      if (patch.status !== undefined) dbPatch.status = patch.status;
      if (patch.date !== undefined) dbPatch.date = patch.date;
      if (patch.startTime !== undefined) dbPatch.start_time = patch.startTime;
      if (patch.endTime !== undefined) dbPatch.end_time = patch.endTime;
      if (patch.priority !== undefined) dbPatch.priority = patch.priority;
      if (patch.tech !== undefined) dbPatch.technician = patch.tech;
      if (patch.title !== undefined) dbPatch.title = patch.title;
      if (patch.windowReason !== undefined) dbPatch.window_reason = patch.windowReason;

      if (isSupabaseConfigured && user?.id && Object.keys(dbPatch).length > 0) {
        await supabase
          .from("maintenance_events")
          .update({ ...dbPatch, updated_at: new Date().toISOString() })
          .eq("id", taskId)
          .eq("facility_id", facilityId);
      }

      try {
        await apiFetch(`/api/calendar/events/${encodeURIComponent(taskId)}`, {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(dbPatch),
        });
      } catch {
        // optional
      }
    },
    [facilityId, isSupabaseConfigured, user?.id],
  );

  return {
    tasks,
    setTasks,
    syncSource,
    refreshEvents: refresh,
    createTask,
    updateTask,
  };
}
