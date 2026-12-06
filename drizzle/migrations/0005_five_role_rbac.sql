-- Migration: 0005_five_role_rbac.sql
-- Description: Implements strict 5-role RBAC + feature_user onboarding tier:
--   Roles 1-3 (Facility): 'manager' (Operations Manager), 'technician' (Field Technician), 'auditor' (Reliability Auditor)
--   Role 4 (Gatekeeper): 'admin' (sees Roles 1-3 & feature_user; CANNOT see 'developer' or peer admins)
--   Role 5 (Infrastructure): 'developer' (hidden from Admin & all roles; zero routine facility access)
--   Tier 0 (Landing): 'feature_user' (fail-closed default on signup)
--
-- Features:
--   - Per-user Admin-unlocked cross-role request permissions (requestable_roles, disabled by default)
--   - Multi-role grants (granted_roles JSONB array) supporting permanent or time-limited (expires_at) grants
--   - Verified active_role switching via SECURITY DEFINER RPCs
--   - Immutable role_audit_logs tracking Admin approvals, denials, unlocks, and revocations (excluding developer)
--   - Hardened Postgres RLS blocking developer from all facility tables and Admin queries

-- 1. Extend public.profiles with RBAC grant & request-permission columns
ALTER TABLE public.profiles
  ADD COLUMN IF NOT EXISTS requestable_roles jsonb NOT NULL DEFAULT '[]'::jsonb;

ALTER TABLE public.profiles
  ADD COLUMN IF NOT EXISTS granted_roles jsonb NOT NULL DEFAULT '[]'::jsonb;

ALTER TABLE public.profiles
  ADD COLUMN IF NOT EXISTS active_role text;

DO $$
BEGIN
  IF EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conrelid = 'public.profiles'::regclass
      AND conname = 'profiles_role_check'
  ) THEN
    ALTER TABLE public.profiles DROP CONSTRAINT profiles_role_check;
  END IF;

  ALTER TABLE public.profiles
    ADD CONSTRAINT profiles_role_check
    CHECK (role IN ('feature_user', 'technician', 'manager', 'auditor', 'admin', 'developer'));
END $$;

-- Preserve fail-closed default profile creation on Google/OAuth signup
CREATE OR REPLACE FUNCTION public.handle_new_user()
RETURNS trigger AS $$
BEGIN
  INSERT INTO public.profiles (
    id, email, full_name, avatar_url, role, facility_id,
    requestable_roles, granted_roles, active_role, last_sign_in_at
  )
  VALUES (
    new.id,
    new.email,
    COALESCE(new.raw_user_meta_data->>'full_name', new.raw_user_meta_data->>'name', split_part(new.email, '@', 1)),
    COALESCE(new.raw_user_meta_data->>'avatar_url', new.raw_user_meta_data->>'picture'),
    'feature_user',
    NULL,
    '[]'::jsonb,
    '[]'::jsonb,
    NULL,
    now()
  )
  ON CONFLICT (id) DO UPDATE SET
    last_sign_in_at = now(),
    full_name = COALESCE(excluded.full_name, profiles.full_name),
    avatar_url = COALESCE(excluded.avatar_url, profiles.avatar_url);
  RETURN new;
END;
$$ LANGUAGE plpgsql SECURITY DEFINER SET search_path = public;

-- 2. Role Access Requests Table (cross-role & onboarding workflow)
CREATE TABLE IF NOT EXISTS public.role_requests (
  id bigserial PRIMARY KEY,
  user_id uuid NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
  email text NOT NULL,
  name text,
  requested_role text NOT NULL CHECK (requested_role IN ('technician', 'manager', 'auditor')),
  facility_id text NOT NULL DEFAULT 'FACILITY-01',
  requested_duration text NOT NULL DEFAULT 'permanent' CHECK (requested_duration IN ('permanent', '24h', '7d', 'custom')),
  expires_at timestamptz,
  status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'rejected', 'withdrawn')),
  created_at timestamptz NOT NULL DEFAULT now(),
  reviewed_at timestamptz,
  reviewed_by text
);

CREATE INDEX IF NOT EXISTS role_requests_status_idx
  ON public.role_requests (status, created_at DESC);
CREATE INDEX IF NOT EXISTS role_requests_user_idx
  ON public.role_requests (user_id, created_at DESC);

ALTER TABLE public.role_requests ENABLE ROW LEVEL SECURITY;

-- 3. Immutable Governance Audit Log Table (Admin approvals, denials, grant changes; NEVER includes developer)
CREATE TABLE IF NOT EXISTS public.role_audit_logs (
  id bigserial PRIMARY KEY,
  actor_id uuid,
  actor_email text NOT NULL,
  target_user_id uuid,
  target_email text NOT NULL,
  target_role text NOT NULL CHECK (target_role IN ('feature_user', 'technician', 'manager', 'auditor')),
  facility_id text,
  action text NOT NULL CHECK (action IN ('approved', 'rejected', 'withdrawn', 'grant_added', 'grant_revoked', 'requestable_updated', 'role_assigned')),
  duration_type text,
  expires_at timestamptz,
  details jsonb NOT NULL DEFAULT '{}'::jsonb,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS role_audit_logs_created_idx
  ON public.role_audit_logs (created_at DESC);

ALTER TABLE public.role_audit_logs ENABLE ROW LEVEL SECURITY;

-- 4. SECURITY DEFINER Authorization Helpers (prevent RLS recursion and enforce expiration)
CREATE OR REPLACE FUNCTION public.is_facility_admin(check_facility text DEFAULT NULL)
RETURNS boolean AS $$
DECLARE
  v_role text;
  v_active text;
  v_grants jsonb;
  v_fac text;
BEGIN
  SELECT role, active_role, granted_roles, facility_id
  INTO v_role, v_active, v_grants, v_fac
  FROM public.profiles
  WHERE id = auth.uid();

  IF v_role IS NULL THEN
    RETURN false;
  END IF;

  IF v_role <> 'admin' THEN
    IF NOT (
      v_role = 'developer'
      AND v_active = 'admin'
      AND EXISTS (
        SELECT 1
        FROM jsonb_array_elements(COALESCE(v_grants, '[]'::jsonb)) AS elem
        WHERE elem->>'role' = 'admin'
          AND (
            NULLIF(elem->>'expires_at', '') IS NULL
            OR (elem->>'expires_at')::timestamptz > now()
          )
      )
    ) THEN
      RETURN false;
    END IF;
  END IF;

  IF check_facility IS NOT NULL AND v_fac IS NOT NULL AND btrim(v_fac) <> '' AND v_fac <> check_facility THEN
    RETURN false;
  END IF;

  RETURN true;
END;
$$ LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = public;

CREATE OR REPLACE FUNCTION public.get_effective_facility_role(target_uid uuid)
RETURNS text AS $$
DECLARE
  v_role text;
  v_active text;
  v_grants jsonb;
  v_fac text;
BEGIN
  SELECT role, active_role, granted_roles, facility_id
  INTO v_role, v_active, v_grants, v_fac
  FROM public.profiles
  WHERE id = target_uid;

  -- Admin or users without an assigned facility never resolve to routine facility roles
  IF v_role IS NULL OR v_role = 'admin' OR v_fac IS NULL OR btrim(v_fac) = '' THEN
    RETURN NULL;
  END IF;

  -- Isolated Developer only assumes a facility role if explicitly granted in DB AND switched to it
  IF v_role = 'developer' THEN
    IF v_active IN ('technician', 'manager', 'auditor') AND EXISTS (
      SELECT 1
      FROM jsonb_array_elements(COALESCE(v_grants, '[]'::jsonb)) AS elem
      WHERE elem->>'role' = v_active
        AND (
          NULLIF(elem->>'expires_at', '') IS NULL
          OR (elem->>'expires_at')::timestamptz > now()
        )
    ) THEN
      RETURN v_active;
    END IF;
    RETURN NULL;
  END IF;

  IF v_active IS NOT NULL AND btrim(v_active) <> '' THEN
    IF v_active = v_role AND v_role IN ('technician', 'manager', 'auditor') THEN
      RETURN v_role;
    END IF;
    IF v_active IN ('technician', 'manager', 'auditor') AND EXISTS (
      SELECT 1
      FROM jsonb_array_elements(COALESCE(v_grants, '[]'::jsonb)) AS elem
      WHERE elem->>'role' = v_active
        AND (
          NULLIF(elem->>'expires_at', '') IS NULL
          OR (elem->>'expires_at')::timestamptz > now()
        )
    ) THEN
      RETURN v_active;
    END IF;
  END IF;

  IF v_role IN ('technician', 'manager', 'auditor') THEN
    RETURN v_role;
  END IF;

  RETURN (
    SELECT elem->>'role'
    FROM jsonb_array_elements(COALESCE(v_grants, '[]'::jsonb)) AS elem
    WHERE elem->>'role' IN ('technician', 'manager', 'auditor')
      AND (
        NULLIF(elem->>'expires_at', '') IS NULL
        OR (elem->>'expires_at')::timestamptz > now()
      )
    LIMIT 1
  );
END;
$$ LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = public;

CREATE OR REPLACE FUNCTION public.has_effective_facility_role(allowed_roles text[], target_facility text DEFAULT NULL)
RETURNS boolean AS $$
DECLARE
  v_fac text;
  v_eff text;
BEGIN
  SELECT facility_id INTO v_fac
  FROM public.profiles
  WHERE id = auth.uid();

  IF v_fac IS NULL OR btrim(v_fac) = '' THEN
    RETURN false;
  END IF;

  IF target_facility IS NOT NULL AND v_fac <> target_facility THEN
    RETURN false;
  END IF;

  v_eff := public.get_effective_facility_role(auth.uid());
  RETURN v_eff IS NOT NULL AND v_eff = ANY(allowed_roles);
END;
$$ LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = public;

-- 5. Hardened Row-Level Security Policies (Profiles, Requests, Audit Logs)

-- Profiles: Users read own profile ONLY; Admin reads Roles 1-3 & feature_user ONLY (NEVER developer or other admins)
DROP POLICY IF EXISTS "Users can view own profile" ON public.profiles;
DROP POLICY IF EXISTS "Admin can view non-developer profiles" ON public.profiles;
CREATE POLICY "Isolated profile visibility"
  ON public.profiles FOR SELECT
  TO authenticated
  USING (
    auth.uid() = id
    OR (
      public.is_facility_admin(NULL)
      AND role IN ('feature_user', 'technician', 'manager', 'auditor')
    )
  );

-- Role Requests: Applicants view own; Admin views requests from non-developer/non-admin accounts ONLY
DROP POLICY IF EXISTS "View own or admin non-developer requests" ON public.role_requests;
CREATE POLICY "View own or admin non-developer requests"
  ON public.role_requests FOR SELECT
  TO authenticated
  USING (
    user_id = auth.uid()
    OR (
      public.is_facility_admin(NULL)
      AND requested_role IN ('technician', 'manager', 'auditor')
      AND NOT EXISTS (
        SELECT 1 FROM public.profiles tp
        WHERE tp.id = role_requests.user_id
          AND tp.role IN ('developer', 'admin')
      )
    )
  );

REVOKE INSERT, UPDATE, DELETE ON public.role_requests FROM anon, authenticated;
GRANT SELECT ON public.role_requests TO authenticated;
GRANT ALL ON public.role_requests TO service_role;

-- Audit Logs: Strictly readable by Admin ONLY, excluding developer completely
DROP POLICY IF EXISTS "Admin can view governance audit logs" ON public.role_audit_logs;
CREATE POLICY "Admin can view governance audit logs"
  ON public.role_audit_logs FOR SELECT
  TO authenticated
  USING (
    public.is_facility_admin(NULL)
    AND target_role IN ('feature_user', 'technician', 'manager', 'auditor')
  );

REVOKE INSERT, UPDATE, DELETE ON public.role_audit_logs FROM anon, authenticated;
GRANT SELECT ON public.role_audit_logs TO authenticated;
GRANT ALL ON public.role_audit_logs TO service_role;

-- 6. RPC Functions for Governed Requests, Multi-Role Switching, & Admin Decisions

CREATE OR REPLACE FUNCTION public.submit_role_request(
  p_requested_role text,
  p_facility_id text DEFAULT 'FACILITY-01',
  p_requested_duration text DEFAULT 'permanent'
)
RETURNS jsonb AS $$
DECLARE
  v_profile public.profiles%ROWTYPE;
  v_req_id bigint;
  v_fac text;
  v_dur text;
BEGIN
  IF auth.uid() IS NULL THEN
    RAISE EXCEPTION 'Authentication required.' USING ERRCODE = '28000';
  END IF;

  SELECT * INTO v_profile FROM public.profiles WHERE id = auth.uid();
  IF NOT FOUND THEN
    RAISE EXCEPTION 'User profile not found.' USING ERRCODE = '42501';
  END IF;

  IF v_profile.role IN ('developer', 'admin') THEN
    RAISE EXCEPTION 'Cross-role requests are unavailable for your account.' USING ERRCODE = '42501';
  END IF;

  IF p_requested_role NOT IN ('technician', 'manager', 'auditor') THEN
    RAISE EXCEPTION 'Invalid target role.' USING ERRCODE = '22023';
  END IF;

  -- Default-disabled cross-role request gate: role MUST be unlocked in profiles.requestable_roles by Admin
  IF NOT EXISTS (
    SELECT 1
    FROM jsonb_array_elements_text(COALESCE(v_profile.requestable_roles, '[]'::jsonb)) AS allowed_role
    WHERE allowed_role = p_requested_role
  ) THEN
    RAISE EXCEPTION 'Cross-role access requests are disabled for your account unless explicitly permitted by an Admin.' USING ERRCODE = '42501';
  END IF;

  v_fac := COALESCE(NULLIF(btrim(p_facility_id), ''), v_profile.facility_id, 'FACILITY-01');
  v_dur := CASE WHEN p_requested_duration IN ('permanent', '24h', '7d', 'custom') THEN p_requested_duration ELSE 'permanent' END;

  SELECT id INTO v_req_id
  FROM public.role_requests
  WHERE user_id = auth.uid() AND status = 'pending'
  ORDER BY id DESC
  LIMIT 1;

  IF v_req_id IS NOT NULL THEN
    UPDATE public.role_requests
    SET requested_role = p_requested_role,
        facility_id = v_fac,
        requested_duration = v_dur,
        created_at = now()
    WHERE id = v_req_id;
  ELSE
    INSERT INTO public.role_requests (user_id, email, name, requested_role, facility_id, requested_duration, status)
    VALUES (auth.uid(), v_profile.email, COALESCE(v_profile.full_name, split_part(v_profile.email, '@', 1)), p_requested_role, v_fac, v_dur, 'pending')
    RETURNING id INTO v_req_id;
  END IF;

  RETURN jsonb_build_object(
    'id', v_req_id,
    'status', 'pending',
    'requested_role', p_requested_role,
    'facility_id', v_fac,
    'requested_duration', v_dur
  );
END;
$$ LANGUAGE plpgsql SECURITY DEFINER SET search_path = public;

CREATE OR REPLACE FUNCTION public.withdraw_role_request()
RETURNS jsonb AS $$
DECLARE
  v_req_id bigint;
  v_email text;
BEGIN
  IF auth.uid() IS NULL THEN
    RAISE EXCEPTION 'Authentication required.' USING ERRCODE = '28000';
  END IF;

  SELECT id, email INTO v_req_id, v_email
  FROM public.role_requests
  WHERE user_id = auth.uid() AND status = 'pending'
  ORDER BY id DESC
  LIMIT 1;

  IF v_req_id IS NULL THEN
    RETURN jsonb_build_object('success', true, 'request_status', 'none');
  END IF;

  UPDATE public.role_requests
  SET status = 'withdrawn',
      reviewed_at = now(),
      reviewed_by = COALESCE(v_email, 'Applicant (Withdrawn)')
  WHERE id = v_req_id;

  RETURN jsonb_build_object('success', true, 'request_status', 'withdrawn', 'id', v_req_id);
END;
$$ LANGUAGE plpgsql SECURITY DEFINER SET search_path = public;

CREATE OR REPLACE FUNCTION public.switch_active_role(p_target_role text)
RETURNS jsonb AS $$
DECLARE
  v_profile public.profiles%ROWTYPE;
BEGIN
  IF auth.uid() IS NULL THEN
    RAISE EXCEPTION 'Authentication required.' USING ERRCODE = '28000';
  END IF;

  SELECT * INTO v_profile FROM public.profiles WHERE id = auth.uid();
  IF NOT FOUND THEN
    RAISE EXCEPTION 'Profile not found.' USING ERRCODE = '42501';
  END IF;

  IF v_profile.role = 'developer' THEN
    IF p_target_role <> 'developer' AND NOT (
      p_target_role IN ('technician', 'manager', 'auditor', 'admin') AND EXISTS (
        SELECT 1
        FROM jsonb_array_elements(COALESCE(v_profile.granted_roles, '[]'::jsonb)) AS elem
        WHERE elem->>'role' = p_target_role
          AND (
            NULLIF(elem->>'expires_at', '') IS NULL
            OR (elem->>'expires_at')::timestamptz > now()
          )
      )
    ) THEN
      RAISE EXCEPTION 'Role switching is not permitted for your account.' USING ERRCODE = '42501';
    END IF;

    UPDATE public.profiles
    SET active_role = p_target_role,
        updated_at = now()
    WHERE id = auth.uid();

    RETURN jsonb_build_object(
      'active_role', p_target_role,
      'primary_role', v_profile.role,
      'facility_id', v_profile.facility_id
    );
  END IF;

  IF v_profile.role IN ('admin', 'feature_user') THEN
    IF p_target_role = v_profile.role THEN
      RETURN jsonb_build_object('active_role', v_profile.role, 'primary_role', v_profile.role);
    END IF;
    RAISE EXCEPTION 'Role switching is not permitted for your account.' USING ERRCODE = '42501';
  END IF;

  IF p_target_role <> v_profile.role AND NOT EXISTS (
    SELECT 1
    FROM jsonb_array_elements(COALESCE(v_profile.granted_roles, '[]'::jsonb)) AS elem
    WHERE elem->>'role' = p_target_role
      AND (
        NULLIF(elem->>'expires_at', '') IS NULL
        OR (elem->>'expires_at')::timestamptz > now()
      )
  ) THEN
    RAISE EXCEPTION 'You do not hold an active grant for that role.' USING ERRCODE = '42501';
  END IF;

  UPDATE public.profiles
  SET active_role = p_target_role,
      updated_at = now()
  WHERE id = auth.uid();

  RETURN jsonb_build_object(
    'active_role', p_target_role,
    'primary_role', v_profile.role,
    'facility_id', v_profile.facility_id
  );
END;
$$ LANGUAGE plpgsql SECURITY DEFINER SET search_path = public;

CREATE OR REPLACE FUNCTION public.admin_set_requestable_roles(
  p_target_user_id uuid,
  p_requestable_roles text[]
)
RETURNS jsonb AS $$
DECLARE
  v_actor public.profiles%ROWTYPE;
  v_target public.profiles%ROWTYPE;
  v_filtered jsonb;
BEGIN
  IF auth.uid() IS NULL THEN
    RAISE EXCEPTION 'Authentication required.' USING ERRCODE = '28000';
  END IF;

  SELECT * INTO v_actor FROM public.profiles WHERE id = auth.uid();
  IF NOT public.is_facility_admin(NULL) THEN
    RAISE EXCEPTION 'Only an Admin can configure cross-role request permissions.' USING ERRCODE = '42501';
  END IF;

  SELECT * INTO v_target FROM public.profiles WHERE id = p_target_user_id;
  -- Uniformly reject nonexistent, developer, or admin accounts so developer identity is never inferable
  IF NOT FOUND OR v_target.role IN ('developer', 'admin') THEN
    RAISE EXCEPTION 'Account unavailable for facility governance.' USING ERRCODE = '42501';
  END IF;

  SELECT COALESCE(jsonb_agg(DISTINCT r), '[]'::jsonb)
  INTO v_filtered
  FROM unnest(COALESCE(p_requestable_roles, ARRAY[]::text[])) AS r
  WHERE r IN ('technician', 'manager', 'auditor');

  UPDATE public.profiles
  SET requestable_roles = v_filtered,
      updated_at = now()
  WHERE id = p_target_user_id;

  INSERT INTO public.role_audit_logs (
    actor_id, actor_email, target_user_id, target_email, target_role, facility_id, action, details
  )
  VALUES (
    v_actor.id,
    v_actor.email,
    v_target.id,
    v_target.email,
    v_target.role,
    v_target.facility_id,
    'requestable_updated',
    jsonb_build_object('requestable_roles', v_filtered)
  );

  RETURN jsonb_build_object(
    'user_id', v_target.id,
    'email', v_target.email,
    'requestable_roles', v_filtered
  );
END;
$$ LANGUAGE plpgsql SECURITY DEFINER SET search_path = public;

CREATE OR REPLACE FUNCTION public.admin_review_role_request(
  p_request_id bigint,
  p_action text,
  p_facility_id text DEFAULT NULL,
  p_duration_type text DEFAULT 'permanent',
  p_expires_at timestamptz DEFAULT NULL,
  p_as_additional_grant boolean DEFAULT true
)
RETURNS jsonb AS $$
DECLARE
  v_actor public.profiles%ROWTYPE;
  v_req public.role_requests%ROWTYPE;
  v_target public.profiles%ROWTYPE;
  v_fac text;
  v_dur text;
  v_exp timestamptz;
  v_new_grants jsonb;
  v_final_status text;
BEGIN
  IF auth.uid() IS NULL THEN
    RAISE EXCEPTION 'Authentication required.' USING ERRCODE = '28000';
  END IF;

  SELECT * INTO v_actor FROM public.profiles WHERE id = auth.uid();
  IF NOT public.is_facility_admin(NULL) THEN
    RAISE EXCEPTION 'Only an Admin can approve or reject access requests.' USING ERRCODE = '42501';
  END IF;

  SELECT * INTO v_req FROM public.role_requests WHERE id = p_request_id;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'Role request not found.' USING ERRCODE = 'P0002';
  END IF;

  SELECT * INTO v_target FROM public.profiles WHERE id = v_req.user_id;
  IF NOT FOUND OR v_target.role IN ('developer', 'admin') THEN
    RAISE EXCEPTION 'Account unavailable for facility governance.' USING ERRCODE = '42501';
  END IF;

  v_fac := COALESCE(NULLIF(btrim(p_facility_id), ''), v_req.facility_id, v_target.facility_id, 'FACILITY-01');
  v_dur := CASE WHEN p_duration_type IN ('permanent', '24h', '7d', 'custom') THEN p_duration_type ELSE COALESCE(v_req.requested_duration, 'permanent') END;
  v_exp := CASE
    WHEN v_dur = '24h' THEN now() + interval '24 hours'
    WHEN v_dur = '7d' THEN now() + interval '7 days'
    WHEN v_dur = 'custom' AND p_expires_at IS NOT NULL THEN p_expires_at
    ELSE NULL
  END;

  IF lower(COALESCE(p_action, '')) = 'approve' THEN
    v_final_status := 'approved';
    SELECT COALESCE(
      jsonb_agg(elem) FILTER (
        WHERE elem->>'role' <> v_req.requested_role
          AND (NULLIF(elem->>'expires_at', '') IS NULL OR (elem->>'expires_at')::timestamptz > now())
      ),
      '[]'::jsonb
    )
    INTO v_new_grants
    FROM jsonb_array_elements(COALESCE(v_target.granted_roles, '[]'::jsonb)) AS elem;

    v_new_grants := v_new_grants || jsonb_build_array(
      jsonb_build_object(
        'role', v_req.requested_role,
        'granted_at', now(),
        'expires_at', v_exp,
        'duration_type', v_dur,
        'granted_by', v_actor.email
      )
    );

    IF v_target.role = 'feature_user' AND v_dur = 'permanent' AND NOT p_as_additional_grant THEN
      UPDATE public.profiles
      SET role = v_req.requested_role,
          active_role = v_req.requested_role,
          facility_id = v_fac,
          granted_roles = v_new_grants,
          updated_at = now()
      WHERE id = v_target.id;
    ELSIF v_target.role = 'feature_user' THEN
      -- When onboarding a feature_user via approval, ensure they also gain facility assignment
      UPDATE public.profiles
      SET role = CASE WHEN v_dur = 'permanent' THEN v_req.requested_role ELSE 'feature_user' END,
          active_role = v_req.requested_role,
          facility_id = v_fac,
          granted_roles = v_new_grants,
          updated_at = now()
      WHERE id = v_target.id;
    ELSE
      UPDATE public.profiles
      SET facility_id = COALESCE(facility_id, v_fac),
          granted_roles = v_new_grants,
          updated_at = now()
      WHERE id = v_target.id;
    END IF;
  ELSE
    v_final_status := 'rejected';
  END IF;

  UPDATE public.role_requests
  SET status = v_final_status,
      expires_at = v_exp,
      reviewed_at = now(),
      reviewed_by = v_actor.email
  WHERE id = v_req.id;

  INSERT INTO public.role_audit_logs (
    actor_id, actor_email, target_user_id, target_email, target_role,
    facility_id, action, duration_type, expires_at, details
  )
  VALUES (
    v_actor.id,
    v_actor.email,
    v_target.id,
    v_target.email,
    v_req.requested_role,
    v_fac,
    v_final_status,
    v_dur,
    v_exp,
    jsonb_build_object('request_id', v_req.id, 'as_additional_grant', p_as_additional_grant)
  );

  RETURN jsonb_build_object(
    'request_id', v_req.id,
    'status', v_final_status,
    'target_email', v_target.email,
    'requested_role', v_req.requested_role,
    'facility_id', v_fac,
    'duration_type', v_dur,
    'expires_at', v_exp
  );
END;
$$ LANGUAGE plpgsql SECURITY DEFINER SET search_path = public;

CREATE OR REPLACE FUNCTION public.admin_manage_role_grant(
  p_target_user_id uuid,
  p_role text,
  p_action text,
  p_facility_id text DEFAULT 'FACILITY-01',
  p_duration_type text DEFAULT 'permanent',
  p_expires_at timestamptz DEFAULT NULL
)
RETURNS jsonb AS $$
DECLARE
  v_actor public.profiles%ROWTYPE;
  v_target public.profiles%ROWTYPE;
  v_fac text;
  v_dur text;
  v_exp timestamptz;
  v_new_grants jsonb;
  v_audit_action text;
BEGIN
  IF auth.uid() IS NULL THEN
    RAISE EXCEPTION 'Authentication required.' USING ERRCODE = '28000';
  END IF;

  SELECT * INTO v_actor FROM public.profiles WHERE id = auth.uid();
  IF NOT public.is_facility_admin(NULL) THEN
    RAISE EXCEPTION 'Only an Admin can manage facility roles.' USING ERRCODE = '42501';
  END IF;

  SELECT * INTO v_target FROM public.profiles WHERE id = p_target_user_id;
  IF NOT FOUND OR v_target.role IN ('developer', 'admin') THEN
    RAISE EXCEPTION 'Account unavailable for facility governance.' USING ERRCODE = '42501';
  END IF;

  IF p_role NOT IN ('feature_user', 'technician', 'manager', 'auditor') THEN
    RAISE EXCEPTION 'Invalid facility role.' USING ERRCODE = '22023';
  END IF;

  v_fac := CASE WHEN p_role = 'feature_user' THEN NULL ELSE COALESCE(NULLIF(btrim(p_facility_id), ''), v_target.facility_id, 'FACILITY-01') END;
  v_dur := CASE WHEN p_duration_type IN ('permanent', '24h', '7d', 'custom') THEN p_duration_type ELSE 'permanent' END;
  v_exp := CASE
    WHEN v_dur = '24h' THEN now() + interval '24 hours'
    WHEN v_dur = '7d' THEN now() + interval '7 days'
    WHEN v_dur = 'custom' AND p_expires_at IS NOT NULL THEN p_expires_at
    ELSE NULL
  END;

  SELECT COALESCE(
    jsonb_agg(elem) FILTER (
      WHERE elem->>'role' <> p_role
        AND (NULLIF(elem->>'expires_at', '') IS NULL OR (elem->>'expires_at')::timestamptz > now())
    ),
    '[]'::jsonb
  )
  INTO v_new_grants
  FROM jsonb_array_elements(COALESCE(v_target.granted_roles, '[]'::jsonb)) AS elem;

  IF lower(COALESCE(p_action, '')) = 'set_primary' THEN
    UPDATE public.profiles
    SET role = p_role,
        active_role = CASE WHEN p_role = 'feature_user' THEN NULL ELSE p_role END,
        facility_id = v_fac,
        granted_roles = CASE WHEN p_role = 'feature_user' THEN '[]'::jsonb ELSE v_new_grants END,
        updated_at = now()
    WHERE id = v_target.id;
    v_audit_action := 'role_assigned';
  ELSIF lower(COALESCE(p_action, '')) = 'add_grant' THEN
    IF p_role = 'feature_user' THEN
      RAISE EXCEPTION 'Cannot grant feature_user as a cross-role permission.' USING ERRCODE = '22023';
    END IF;
    v_new_grants := v_new_grants || jsonb_build_array(
      jsonb_build_object(
        'role', p_role,
        'granted_at', now(),
        'expires_at', v_exp,
        'duration_type', v_dur,
        'granted_by', v_actor.email
      )
    );
    UPDATE public.profiles
    SET granted_roles = v_new_grants,
        facility_id = COALESCE(facility_id, v_fac),
        updated_at = now()
    WHERE id = v_target.id;
    v_audit_action := 'grant_added';
  ELSIF lower(COALESCE(p_action, '')) = 'revoke_grant' THEN
    UPDATE public.profiles
    SET granted_roles = v_new_grants,
        active_role = CASE WHEN active_role = p_role THEN v_target.role ELSE active_role END,
        updated_at = now()
    WHERE id = v_target.id;
    v_audit_action := 'grant_revoked';
  ELSE
    RAISE EXCEPTION 'Invalid grant action.' USING ERRCODE = '22023';
  END IF;

  INSERT INTO public.role_audit_logs (
    actor_id, actor_email, target_user_id, target_email, target_role,
    facility_id, action, duration_type, expires_at, details
  )
  VALUES (
    v_actor.id, v_actor.email, v_target.id, v_target.email, p_role,
    v_fac, v_audit_action, v_dur, v_exp, '{}'::jsonb
  );

  RETURN jsonb_build_object(
    'user_id', v_target.id,
    'email', v_target.email,
    'action', v_audit_action,
    'role', p_role,
    'facility_id', v_fac
  );
END;
$$ LANGUAGE plpgsql SECURITY DEFINER SET search_path = public;

REVOKE ALL ON FUNCTION public.submit_role_request(text, text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.submit_role_request(text, text, text) TO authenticated;

REVOKE ALL ON FUNCTION public.withdraw_role_request() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.withdraw_role_request() TO authenticated;

REVOKE ALL ON FUNCTION public.switch_active_role(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.switch_active_role(text) TO authenticated;

REVOKE ALL ON FUNCTION public.admin_set_requestable_roles(uuid, text[]) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.admin_set_requestable_roles(uuid, text[]) TO authenticated;

REVOKE ALL ON FUNCTION public.admin_review_role_request(bigint, text, text, text, timestamptz, boolean) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.admin_review_role_request(bigint, text, text, text, timestamptz, boolean) TO authenticated;

REVOKE ALL ON FUNCTION public.admin_manage_role_grant(uuid, text, text, text, text, timestamptz) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.admin_manage_role_grant(uuid, text, text, text, text, timestamptz) TO authenticated;

-- 7. Update Facility Telemetry & CMMS Policies (Zero Routine Facility Access for Developer)

-- Sensor readings: facility roles only (anon and developer denied)
DROP POLICY IF EXISTS "readings are publicly readable" ON public.sensor_readings;
DROP POLICY IF EXISTS "Facility staff can read sensor readings" ON public.sensor_readings;
CREATE POLICY "Facility staff can read sensor readings"
  ON public.sensor_readings FOR SELECT
  TO authenticated
  USING (
    public.has_effective_facility_role(ARRAY['technician', 'manager', 'auditor'], NULL)
  );
REVOKE SELECT ON public.sensor_readings FROM anon;

-- Facility settings: readable by active facility staff & admin; writable strictly by effective Operations Manager
DROP POLICY IF EXISTS "settings readable" ON public.facility_settings;
DROP POLICY IF EXISTS "settings insertable by authenticated" ON public.facility_settings;
DROP POLICY IF EXISTS "settings updatable by authenticated" ON public.facility_settings;
CREATE POLICY "Facility staff can read settings"
  ON public.facility_settings FOR SELECT
  TO authenticated
  USING (
    public.has_effective_facility_role(ARRAY['technician', 'manager', 'auditor'], NULL)
    OR public.is_facility_admin(NULL)
  );
CREATE POLICY "Managers can insert settings"
  ON public.facility_settings FOR INSERT
  TO authenticated
  WITH CHECK (
    id = 'default'
    AND public.has_effective_facility_role(ARRAY['manager'], NULL)
  );
CREATE POLICY "Managers can update settings"
  ON public.facility_settings FOR UPDATE
  TO authenticated
  USING (
    id = 'default'
    AND public.has_effective_facility_role(ARRAY['manager'], NULL)
  )
  WITH CHECK (
    id = 'default'
    AND public.has_effective_facility_role(ARRAY['manager'], NULL)
  );
REVOKE SELECT ON public.facility_settings FROM anon;

-- Work Orders: honor effective granted/switched role; read-only visibility for Admin monitoring; block developer
DROP POLICY IF EXISTS "Facility staff can view work orders" ON public.work_orders;
CREATE POLICY "Facility staff can view work orders"
  ON public.work_orders FOR SELECT
  TO authenticated
  USING (
    public.has_effective_facility_role(ARRAY['technician', 'manager', 'auditor'], work_orders.facility_id)
    OR public.is_facility_admin(work_orders.facility_id)
  );

DROP POLICY IF EXISTS "Technicians and managers can create work orders" ON public.work_orders;
CREATE POLICY "Technicians and managers can create work orders"
  ON public.work_orders FOR INSERT
  TO authenticated
  WITH CHECK (
    public.has_effective_facility_role(ARRAY['technician', 'manager'], work_orders.facility_id)
  );

DROP POLICY IF EXISTS "Technicians and managers can update work orders" ON public.work_orders;
CREATE POLICY "Technicians and managers can update work orders"
  ON public.work_orders FOR UPDATE
  TO authenticated
  USING (
    public.has_effective_facility_role(ARRAY['technician', 'manager'], work_orders.facility_id)
  )
  WITH CHECK (
    public.has_effective_facility_role(ARRAY['technician', 'manager'], work_orders.facility_id)
  );

DROP POLICY IF EXISTS "Only managers can delete work orders" ON public.work_orders;
CREATE POLICY "Only managers can delete work orders"
  ON public.work_orders FOR DELETE
  TO authenticated
  USING (
    public.has_effective_facility_role(ARRAY['manager'], work_orders.facility_id)
  );

-- Alert Acknowledgements
DROP POLICY IF EXISTS "Facility staff can view acknowledgements" ON public.alert_acknowledgements;
CREATE POLICY "Facility staff can view acknowledgements"
  ON public.alert_acknowledgements FOR SELECT
  TO authenticated
  USING (
    public.has_effective_facility_role(ARRAY['technician', 'manager', 'auditor'], alert_acknowledgements.facility_id)
  );

DROP POLICY IF EXISTS "Technicians and managers can acknowledge alerts" ON public.alert_acknowledgements;
CREATE POLICY "Technicians and managers can acknowledge alerts"
  ON public.alert_acknowledgements FOR INSERT
  TO authenticated
  WITH CHECK (
    public.has_effective_facility_role(ARRAY['technician', 'manager'], alert_acknowledgements.facility_id)
  );

DROP POLICY IF EXISTS "Technicians and managers can unacknowledge alerts" ON public.alert_acknowledgements;
CREATE POLICY "Technicians and managers can unacknowledge alerts"
  ON public.alert_acknowledgements FOR DELETE
  TO authenticated
  USING (
    public.has_effective_facility_role(ARRAY['technician', 'manager'], alert_acknowledgements.facility_id)
  );

-- Maintenance Events
DROP POLICY IF EXISTS "Facility staff can view maintenance events" ON public.maintenance_events;
CREATE POLICY "Facility staff can view maintenance events"
  ON public.maintenance_events FOR SELECT
  TO authenticated
  USING (
    public.has_effective_facility_role(ARRAY['technician', 'manager', 'auditor'], maintenance_events.facility_id)
    OR public.is_facility_admin(maintenance_events.facility_id)
  );

DROP POLICY IF EXISTS "Managers can schedule maintenance events" ON public.maintenance_events;
CREATE POLICY "Managers can schedule maintenance events"
  ON public.maintenance_events FOR INSERT
  TO authenticated
  WITH CHECK (
    public.has_effective_facility_role(ARRAY['manager'], maintenance_events.facility_id)
  );

DROP POLICY IF EXISTS "Technicians and managers can update maintenance events" ON public.maintenance_events;
CREATE POLICY "Technicians and managers can update maintenance events"
  ON public.maintenance_events FOR UPDATE
  TO authenticated
  USING (
    public.has_effective_facility_role(ARRAY['technician', 'manager'], maintenance_events.facility_id)
  )
  WITH CHECK (
    public.has_effective_facility_role(ARRAY['technician', 'manager'], maintenance_events.facility_id)
  );

DROP POLICY IF EXISTS "Managers can delete maintenance events" ON public.maintenance_events;
CREATE POLICY "Managers can delete maintenance events"
  ON public.maintenance_events FOR DELETE
  TO authenticated
  USING (
    public.has_effective_facility_role(ARRAY['manager'], maintenance_events.facility_id)
  );

-- 8. Realtime Publication Updates
DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_publication_tables
    WHERE pubname = 'supabase_realtime' AND schemaname = 'public' AND tablename = 'role_requests'
  ) THEN
    ALTER PUBLICATION supabase_realtime ADD TABLE public.role_requests;
  END IF;
  IF NOT EXISTS (
    SELECT 1 FROM pg_publication_tables
    WHERE pubname = 'supabase_realtime' AND schemaname = 'public' AND tablename = 'role_audit_logs'
  ) THEN
    ALTER PUBLICATION supabase_realtime ADD TABLE public.role_audit_logs;
  END IF;
EXCEPTION WHEN OTHERS THEN
  NULL;
END $$;
