-- Migration: 0004_shared_cmms_tables.sql
-- Description: Shared multi-device CMMS persistence for work_orders,
--              alert_acknowledgements, and maintenance_events with strict
--              facility-scoped RBAC RLS and Realtime publication.

-- 1. Shared Work Orders Ledger
CREATE TABLE IF NOT EXISTS public.work_orders (
  id text PRIMARY KEY,
  asset text NOT NULL,
  diagnosis text,
  priority text NOT NULL DEFAULT 'advisory',
  status text NOT NULL DEFAULT 'dispatched',
  assigned_to text DEFAULT 'J. Rivera',
  facility_id text NOT NULL DEFAULT 'FACILITY-01',
  created_by uuid REFERENCES auth.users(id) ON DELETE SET NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS work_orders_facility_idx
  ON public.work_orders (facility_id, created_at DESC);

ALTER TABLE public.work_orders ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS "Facility staff can view work orders" ON public.work_orders;
CREATE POLICY "Facility staff can view work orders"
  ON public.work_orders FOR SELECT
  TO authenticated
  USING (
    EXISTS (
      SELECT 1 FROM public.profiles p
      WHERE p.id = auth.uid()
        AND p.role IN ('technician', 'manager', 'auditor')
        AND p.facility_id = work_orders.facility_id
    )
  );

DROP POLICY IF EXISTS "Technicians and managers can create work orders" ON public.work_orders;
CREATE POLICY "Technicians and managers can create work orders"
  ON public.work_orders FOR INSERT
  TO authenticated
  WITH CHECK (
    EXISTS (
      SELECT 1 FROM public.profiles p
      WHERE p.id = auth.uid()
        AND p.role IN ('technician', 'manager')
        AND p.facility_id = work_orders.facility_id
    )
  );

DROP POLICY IF EXISTS "Technicians and managers can update work orders" ON public.work_orders;
CREATE POLICY "Technicians and managers can update work orders"
  ON public.work_orders FOR UPDATE
  TO authenticated
  USING (
    EXISTS (
      SELECT 1 FROM public.profiles p
      WHERE p.id = auth.uid()
        AND p.role IN ('technician', 'manager')
        AND p.facility_id = work_orders.facility_id
    )
  )
  WITH CHECK (
    EXISTS (
      SELECT 1 FROM public.profiles p
      WHERE p.id = auth.uid()
        AND p.role IN ('technician', 'manager')
        AND p.facility_id = work_orders.facility_id
    )
  );

DROP POLICY IF EXISTS "Only managers can delete work orders" ON public.work_orders;
CREATE POLICY "Only managers can delete work orders"
  ON public.work_orders FOR DELETE
  TO authenticated
  USING (
    EXISTS (
      SELECT 1 FROM public.profiles p
      WHERE p.id = auth.uid()
        AND p.role = 'manager'
        AND p.facility_id = work_orders.facility_id
    )
  );

GRANT SELECT, INSERT, UPDATE, DELETE ON public.work_orders TO authenticated;
GRANT ALL ON public.work_orders TO service_role;

-- 2. Shared Alert Acknowledgements
CREATE TABLE IF NOT EXISTS public.alert_acknowledgements (
  alert_key text NOT NULL,
  facility_id text NOT NULL DEFAULT 'FACILITY-01',
  acknowledged_by uuid REFERENCES auth.users(id) ON DELETE SET NULL,
  acknowledged_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (alert_key, facility_id)
);

ALTER TABLE public.alert_acknowledgements ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS "Facility staff can view acknowledgements" ON public.alert_acknowledgements;
CREATE POLICY "Facility staff can view acknowledgements"
  ON public.alert_acknowledgements FOR SELECT
  TO authenticated
  USING (
    EXISTS (
      SELECT 1 FROM public.profiles p
      WHERE p.id = auth.uid()
        AND p.role IN ('technician', 'manager', 'auditor')
        AND p.facility_id = alert_acknowledgements.facility_id
    )
  );

DROP POLICY IF EXISTS "Technicians and managers can acknowledge alerts" ON public.alert_acknowledgements;
CREATE POLICY "Technicians and managers can acknowledge alerts"
  ON public.alert_acknowledgements FOR INSERT
  TO authenticated
  WITH CHECK (
    EXISTS (
      SELECT 1 FROM public.profiles p
      WHERE p.id = auth.uid()
        AND p.role IN ('technician', 'manager')
        AND p.facility_id = alert_acknowledgements.facility_id
    )
  );

DROP POLICY IF EXISTS "Technicians and managers can unacknowledge alerts" ON public.alert_acknowledgements;
CREATE POLICY "Technicians and managers can unacknowledge alerts"
  ON public.alert_acknowledgements FOR DELETE
  TO authenticated
  USING (
    EXISTS (
      SELECT 1 FROM public.profiles p
      WHERE p.id = auth.uid()
        AND p.role IN ('technician', 'manager')
        AND p.facility_id = alert_acknowledgements.facility_id
    )
  );

GRANT SELECT, INSERT, DELETE ON public.alert_acknowledgements TO authenticated;
GRANT ALL ON public.alert_acknowledgements TO service_role;

-- 3. Shared Preventive & Predictive Maintenance Calendar Events
CREATE TABLE IF NOT EXISTS public.maintenance_events (
  id text PRIMARY KEY,
  asset_id text NOT NULL,
  asset_code text NOT NULL,
  title text NOT NULL,
  subsystem text,
  task_type text NOT NULL DEFAULT 'preventive',
  date text NOT NULL,
  start_time text NOT NULL,
  end_time text NOT NULL,
  technician text,
  priority text NOT NULL DEFAULT 'nominal',
  location text,
  status text NOT NULL DEFAULT 'scheduled',
  window_reason text,
  parts text,
  sop text,
  facility_id text NOT NULL DEFAULT 'FACILITY-01',
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS maintenance_events_facility_idx
  ON public.maintenance_events (facility_id, date ASC);

ALTER TABLE public.maintenance_events ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS "Facility staff can view maintenance events" ON public.maintenance_events;
CREATE POLICY "Facility staff can view maintenance events"
  ON public.maintenance_events FOR SELECT
  TO authenticated
  USING (
    EXISTS (
      SELECT 1 FROM public.profiles p
      WHERE p.id = auth.uid()
        AND p.role IN ('technician', 'manager', 'auditor')
        AND p.facility_id = maintenance_events.facility_id
    )
  );

DROP POLICY IF EXISTS "Managers can schedule maintenance events" ON public.maintenance_events;
CREATE POLICY "Managers can schedule maintenance events"
  ON public.maintenance_events FOR INSERT
  TO authenticated
  WITH CHECK (
    EXISTS (
      SELECT 1 FROM public.profiles p
      WHERE p.id = auth.uid()
        AND p.role = 'manager'
        AND p.facility_id = maintenance_events.facility_id
    )
  );

DROP POLICY IF EXISTS "Technicians and managers can update maintenance events" ON public.maintenance_events;
CREATE POLICY "Technicians and managers can update maintenance events"
  ON public.maintenance_events FOR UPDATE
  TO authenticated
  USING (
    EXISTS (
      SELECT 1 FROM public.profiles p
      WHERE p.id = auth.uid()
        AND p.role IN ('technician', 'manager')
        AND p.facility_id = maintenance_events.facility_id
    )
  )
  WITH CHECK (
    EXISTS (
      SELECT 1 FROM public.profiles p
      WHERE p.id = auth.uid()
        AND p.role IN ('technician', 'manager')
        AND p.facility_id = maintenance_events.facility_id
    )
  );

DROP POLICY IF EXISTS "Managers can delete maintenance events" ON public.maintenance_events;
CREATE POLICY "Managers can delete maintenance events"
  ON public.maintenance_events FOR DELETE
  TO authenticated
  USING (
    EXISTS (
      SELECT 1 FROM public.profiles p
      WHERE p.id = auth.uid()
        AND p.role = 'manager'
        AND p.facility_id = maintenance_events.facility_id
    )
  );

GRANT SELECT, INSERT, UPDATE, DELETE ON public.maintenance_events TO authenticated;
GRANT ALL ON public.maintenance_events TO service_role;

-- 4. Enable Supabase Realtime for Shared CMMS Tables
DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_publication_tables
    WHERE pubname = 'supabase_realtime' AND schemaname = 'public' AND tablename = 'work_orders'
  ) THEN
    ALTER PUBLICATION supabase_realtime ADD TABLE public.work_orders;
  END IF;
  IF NOT EXISTS (
    SELECT 1 FROM pg_publication_tables
    WHERE pubname = 'supabase_realtime' AND schemaname = 'public' AND tablename = 'alert_acknowledgements'
  ) THEN
    ALTER PUBLICATION supabase_realtime ADD TABLE public.alert_acknowledgements;
  END IF;
  IF NOT EXISTS (
    SELECT 1 FROM pg_publication_tables
    WHERE pubname = 'supabase_realtime' AND schemaname = 'public' AND tablename = 'maintenance_events'
  ) THEN
    ALTER PUBLICATION supabase_realtime ADD TABLE public.maintenance_events;
  END IF;
EXCEPTION WHEN OTHERS THEN
  NULL;
END $$;

-- 5. Seed Initial Shared Work Orders & Maintenance Calendar Tasks
INSERT INTO public.work_orders (id, asset, diagnosis, priority, status, assigned_to, facility_id, created_at)
VALUES
  ('8818', 'AHU-02', 'Belt tension adjustment', 'nominal', 'completed', 'M. Singh', 'FACILITY-01', '2026-09-08T09:00:00Z'),
  ('8819', 'ELEC-E3', 'Phase imbalance correction L2', 'attention', 'completed', 'J. Rivera', 'FACILITY-01', '2026-09-09T11:30:00Z'),
  ('8820', 'CW-P01', 'Seal replacement', 'attention', 'in_progress', 'A. Kumar', 'FACILITY-01', '2026-09-11T08:15:00Z')
ON CONFLICT (id) DO NOTHING;

INSERT INTO public.maintenance_events (
  id, asset_id, asset_code, title, subsystem, task_type, date, start_time, end_time,
  technician, priority, location, status, window_reason, parts, sop, facility_id
)
VALUES
  ('pm-ahu03-urgent', 'ahu-03', 'AHU-03', 'Bearing Overhaul & Dynamic Alignment', 'HVAC Air Handlers', 'predictive', '2026-10-06', '06:00', '09:30', 'J. Rivera', 'critical', 'East Wing • Roof Level 3', 'scheduled', 'Slotted in off-peak morning window before tenant occupancy (7-day RUL target)', 'SKF 6205-2RS Bearings (x2), NLGI #2 Synthetic Grease, B-62 Belts', 'SOP-EL-03 (LOTO) & SOP-MECH-01 (Bearing Replacement)', 'FACILITY-01'),
  ('pm-pump02-routine', 'cw-pump-02', 'CW-PUMP-02', 'Duplex Strainer Cleanout & Seal Leak Audit', 'Hydraulic / Water Loops', 'preventive', '2026-10-08', '13:00', '15:00', 'A. Kumar', 'attention', 'Basement Mechanical Penthouse B2', 'scheduled', 'Bi-weekly hydraulic differential pressure inspection', 'Strainer O-Ring Gaskets, Polyurea #2 Grease', 'SOP-HY-02 (Hydraulic Circuit Isolation)', 'FACILITY-01'),
  ('pm-elec01-quarterly', 'elec-01', 'SW-PANEL-01', 'Main Busbar Thermal IR Scan & Feeder Torquing', 'Electrical Infrastructure', 'preventive', '2026-10-14', '05:00', '07:30', 'M. Singh', 'nominal', 'Electrical Vault West', 'scheduled', 'Quarterly thermographic audit & phase torque validation', 'FLIR Thermal Imager, Calibrated Torque Wrench (50 Nm)', 'SOP-NFPA-70E (Arc Flash Category 2)', 'FACILITY-01'),
  ('pm-vav4b-hunting', 'vav-4b', 'VAV-BOX-4B', 'Damper Actuator Stroke & Pitot Zeroing', 'HVAC Network', 'optimization', '2026-10-19', '16:00', '17:30', 'J. Rivera', 'info', 'Building B • 4th Floor Ceiling Plen.', 'scheduled', 'Correction of 20-80% actuator hunting oscillation', 'Belimo 24VAC Actuator Calibration Tool', 'SOP-VAV-CAL-04', 'FACILITY-01'),
  ('pm-chiller01-routine', 'chiller-01', 'CHILLER-01', 'Refrigerant Pressure Delta & Condenser Approach Audit', 'Chilled Water Plant', 'preventive', '2026-10-24', '07:00', '11:00', 'A. Kumar', 'nominal', 'Central Plant Room A', 'scheduled', 'Scheduled biannual centrifugal chiller efficiency check', 'R-134a Diagnostic Manifold, Synthetic Ester Oil Sample Kit', 'SOP-CH-01 (Chiller Plant SOP)', 'FACILITY-01'),
  ('pm-ahu02-done', 'ahu-03', 'AHU-02', 'Belt Replacement & Tension Verification', 'HVAC Air Handlers', 'preventive', '2026-09-28', '09:00', '11:00', 'M. Singh', 'nominal', 'East Wing Roof Level 2', 'completed', 'Routine PM successfully completed and audited', 'B-60 Match Belts', 'SOP-MECH-02', 'FACILITY-01')
ON CONFLICT (id) DO NOTHING;
