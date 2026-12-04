import { pgTable, uuid, text, timestamp, primaryKey } from "drizzle-orm/pg-core";

export const profiles = pgTable("profiles", {
  id: uuid("id").primaryKey(),
  email: text("email").notNull(),
  fullName: text("full_name"),
  avatarUrl: text("avatar_url"),
  role: text("role").notNull().default("feature_user"),
  facilityId: text("facility_id"),
  lastSignInAt: timestamp("last_sign_in_at", { withTimezone: true }).defaultNow(),
  createdAt: timestamp("created_at", { withTimezone: true }).notNull().defaultNow(),
  updatedAt: timestamp("updated_at", { withTimezone: true }).notNull().defaultNow(),
});

export const workOrders = pgTable("work_orders", {
  id: text("id").primaryKey(),
  asset: text("asset").notNull(),
  diagnosis: text("diagnosis"),
  priority: text("priority").notNull().default("advisory"),
  status: text("status").notNull().default("dispatched"),
  assignedTo: text("assigned_to").default("J. Rivera"),
  facilityId: text("facility_id").notNull().default("FACILITY-01"),
  createdBy: uuid("created_by"),
  createdAt: timestamp("created_at", { withTimezone: true }).notNull().defaultNow(),
  updatedAt: timestamp("updated_at", { withTimezone: true }).notNull().defaultNow(),
});

export const alertAcknowledgements = pgTable(
  "alert_acknowledgements",
  {
    alertKey: text("alert_key").notNull(),
    facilityId: text("facility_id").notNull().default("FACILITY-01"),
    acknowledgedBy: uuid("acknowledged_by"),
    acknowledgedAt: timestamp("acknowledged_at", { withTimezone: true }).notNull().defaultNow(),
  },
  (table) => [primaryKey({ columns: [table.alertKey, table.facilityId] })],
);

export const maintenanceEvents = pgTable("maintenance_events", {
  id: text("id").primaryKey(),
  assetId: text("asset_id").notNull(),
  assetCode: text("asset_code").notNull(),
  title: text("title").notNull(),
  subsystem: text("subsystem"),
  taskType: text("task_type").notNull().default("preventive"),
  date: text("date").notNull(),
  startTime: text("start_time").notNull(),
  endTime: text("end_time").notNull(),
  technician: text("technician"),
  priority: text("priority").notNull().default("nominal"),
  location: text("location"),
  status: text("status").notNull().default("scheduled"),
  windowReason: text("window_reason"),
  parts: text("parts"),
  sop: text("sop"),
  facilityId: text("facility_id").notNull().default("FACILITY-01"),
  createdAt: timestamp("created_at", { withTimezone: true }).notNull().defaultNow(),
  updatedAt: timestamp("updated_at", { withTimezone: true }).notNull().defaultNow(),
});
