import React, { createContext, useContext, useState, useEffect, useCallback, useRef } from 'react';
import { supabase } from '../integrations/supabase/client';
import { apiFetch } from '../lib/api';

export const ROLES = {
  feature_user: {
    id: 'feature_user',
    name: 'Feature Explorer',
    shortName: 'Feature Access',
    badge: 'FEATURE EXPLORER',
    color: '#6E6558',
    badgeClass: 'bg-[#6E6558]/15 text-[#6E6558] border-[#6E6558]/30',
    accentBg: 'bg-[#6E6558]/10',
    description: 'Explore platform capabilities, architecture specifications, and non-sensitive educational documentation.',
    responsibilities: [
      'Review platform capabilities and architectural overview',
      'Explore democratized $180 COTS sensor bill of materials',
      'Inspect non-sensitive educational workflow documentation'
    ]
  },
  technician: {
    id: 'technician',
    name: 'Field Technician',
    shortName: 'Technician',
    badge: 'TECHNICIAN',
    color: '#2E7D5B',
    badgeClass: 'bg-[#2E7D5B]/15 text-[#2E7D5B] border-[#2E7D5B]/30',
    accentBg: 'bg-[#2E7D5B]/10',
    description: 'Field inspection checklists, LOTO safety protocols, physical sensor checks, and work order execution.',
    responsibilities: [
      'Lockout/Tagout (LOTO) safety protocol sign-off',
      'Step-by-step motor bearing greasing & belt tensioning',
      'QR code scanning and physical asset inspection',
      'Execution of dispatched maintenance work orders'
    ]
  },
  manager: {
    id: 'manager',
    name: 'Operations Manager',
    shortName: 'Operations Lead',
    badge: 'OPERATIONS LEAD',
    color: '#2C6E9B',
    badgeClass: 'bg-[#2C6E9B]/15 text-[#2C6E9B] border-[#2C6E9B]/30',
    accentBg: 'bg-[#2C6E9B]/10',
    description: 'Fleet-wide health telemetry, triage queue dispatch, automated PM calendar scheduling, and technician shift coordination.',
    responsibilities: [
      'Real-time SCADA telemetry & subsystem health monitoring',
      'Automated PM calendar scheduling with RFC 5545 sync',
      'Work order triage dispatch & technician assignment',
      'Alarm threshold configuration and facility calibration'
    ]
  },
  auditor: {
    id: 'auditor',
    name: 'Reliability Engineer & Auditor',
    shortName: 'Auditor',
    badge: 'RELIABILITY AUDITOR',
    color: '#B07B1C',
    badgeClass: 'bg-[#B07B1C]/15 text-[#B07B1C] border-[#B07B1C]/30',
    accentBg: 'bg-[#B07B1C]/10',
    description: 'ISO 10816 vibration severity compliance, RUL forecast validation, FFT spectral analysis, and raw telemetry export.',
    responsibilities: [
      'ISO 10816-3 vibration severity compliance audit',
      'Multivariate Isolation Forest & ARIMA model validation',
      '7–14 days RUL (Remaining Useful Life) verification',
      'Compliance reporting & raw CSV/JSON audit trails'
    ]
  },
  admin: {
    id: 'admin',
    name: 'Facility Admin',
    shortName: 'Admin',
    badge: 'FACILITY ADMIN',
    color: '#7B3FE4',
    badgeClass: 'bg-[#7B3FE4]/15 text-[#7B3FE4] border-[#7B3FE4]/30',
    accentBg: 'bg-[#7B3FE4]/10',
    description: 'Gatekeeper overseeing facility operational roles, per-user cross-role permissions, time-limited grants, and audit trails.',
    responsibilities: [
      'Monitor active facility roles and operational workload',
      'Enable or restrict per-user cross-role request permissions',
      'Approve or deny role requests with permanent or time-limited expiry',
      'Audit all role governance changes across facility staff'
    ]
  },
  developer: {
    id: 'developer',
    name: 'Platform Developer',
    shortName: 'Developer',
    badge: 'SERVER MAINTENANCE',
    color: '#475569',
    badgeClass: 'bg-slate-500/15 text-slate-700 dark:text-slate-300 border-slate-500/30',
    accentBg: 'bg-slate-500/10',
    description: 'Isolated infrastructure maintenance scope limited to server runtime health, database diagnostics, and service updates.',
    responsibilities: [
      'Server runtime, dependency, and environment verification',
      'SQLite/WAL integrity diagnostics and service logs',
      'Platform updates without routine access to facility telemetry'
    ]
  }
};

export const ROLE_PERMISSIONS = {
  feature_user: {
    canDispatchWorkOrders: false,
    canSignLOTO: false,
    canPrintFieldSheet: false,
    canScanQR: false,
    canManageSchedules: false,
    canEditThresholds: false,
    canClearWorkOrders: false,
    showMacroFinancialMetrics: false,
    showIso10816Compliance: false,
    showModelExplainability: false,
    isReadOnly: true,
    badgeTitle: 'FEATURE EXPLORER • PLATFORM DOCUMENTATION ONLY',
    bannerText: 'Feature Explorer Mode Active • No facility assigned. Live operational telemetry, alerts, and mutations are restricted.',
    focusArea: 'Architecture & Specifications'
  },
  technician: {
    canDispatchWorkOrders: true,
    canSignLOTO: true,
    canPrintFieldSheet: true,
    canScanQR: true,
    canManageSchedules: false,
    canEditThresholds: false,
    canClearWorkOrders: false,
    showMacroFinancialMetrics: false,
    showIso10816Compliance: false,
    showModelExplainability: false,
    isReadOnly: false,
    badgeTitle: 'FIELD TECHNICIAN • SAFETY & LOTO ENFORCEMENT',
    bannerText: 'Field Technician Mode Active • Emphasizing physical checklists, LOTO zero-energy verification, and work order execution. Macro financial and energy metrics are hidden.',
    focusArea: 'Checklists & LOTO'
  },
  manager: {
    canDispatchWorkOrders: true,
    canSignLOTO: true,
    canPrintFieldSheet: true,
    canScanQR: true,
    canManageSchedules: true,
    canEditThresholds: true,
    canClearWorkOrders: true,
    showMacroFinancialMetrics: true,
    showIso10816Compliance: false,
    showModelExplainability: true,
    isReadOnly: false,
    badgeTitle: 'OPERATIONS MANAGER • FLEET DISPATCH AUTHORITY',
    bannerText: 'Operations Lead Mode Active • Full access to alert thresholds, automated PM scheduling, fleet-wide equipment status, and maintenance dispatch.',
    focusArea: 'Fleet Telemetry & Dispatch'
  },
  auditor: {
    canDispatchWorkOrders: false,
    canSignLOTO: false,
    canPrintFieldSheet: true,
    canScanQR: true,
    canManageSchedules: false,
    canEditThresholds: false,
    canClearWorkOrders: false,
    showMacroFinancialMetrics: true,
    showIso10816Compliance: true,
    showModelExplainability: true,
    isReadOnly: true,
    badgeTitle: 'RELIABILITY AUDITOR • READ-ONLY COMPLIANCE & ISO 10816',
    bannerText: 'Auditor Compliance Mode Active (Read-Only) • Mutation actions locked. Highlighting ISO 10816 Class II vibration severity zones, model explainability, and raw audit exports.',
    focusArea: 'ISO 10816 Compliance & Audit'
  },
  admin: {
    canDispatchWorkOrders: false,
    canSignLOTO: false,
    canPrintFieldSheet: false,
    canScanQR: false,
    canManageSchedules: false,
    canEditThresholds: false,
    canClearWorkOrders: false,
    showMacroFinancialMetrics: false,
    showIso10816Compliance: false,
    showModelExplainability: false,
    canManageFacilityRoles: true,
    isReadOnly: false,
    badgeTitle: 'FACILITY ADMIN • ACCESS GATEKEEPER & USAGE MONITOR',
    bannerText: 'Admin Governance Mode Active • Overseeing facility roles, cross-role request permissions, grants, and audit logs.',
    focusArea: 'Role Governance & Usage Monitoring'
  },
  developer: {
    canDispatchWorkOrders: false,
    canSignLOTO: false,
    canPrintFieldSheet: false,
    canScanQR: false,
    canManageSchedules: false,
    canEditThresholds: false,
    canClearWorkOrders: false,
    showMacroFinancialMetrics: false,
    showIso10816Compliance: false,
    showModelExplainability: false,
    canAccessServerMaintenance: true,
    isReadOnly: true,
    badgeTitle: 'PLATFORM DEVELOPER • INFRASTRUCTURE MAINTENANCE ONLY',
    bannerText: 'Isolated Maintenance Mode • Access restricted to server health, updates, and diagnostics.',
    focusArea: 'Infrastructure & Updates'
  }
};

const ALLOWED_FACILITY_ROLES = ['technician', 'manager', 'auditor'];
const ALLOWED_ROLES = ['technician', 'manager', 'auditor', 'admin', 'developer', 'feature_user'];

function filterActiveGrants(rawGrants) {
  if (!Array.isArray(rawGrants)) return [];
  const now = Date.now();
  const seen = new Set();
  const validGrantRoles = new Set(['technician', 'manager', 'auditor', 'admin']);
  const result = [];
  for (const g of rawGrants) {
    if (!g || typeof g !== 'object') continue;
    const r = String(g.role || '').trim();
    if (!validGrantRoles.has(r) || seen.has(r)) continue;
    if (g.expires_at) {
      const expMs = new Date(g.expires_at).getTime();
      if (!Number.isNaN(expMs) && expMs <= now) continue;
    }
    seen.add(r);
    result.push({
      role: r,
      granted_at: g.granted_at || null,
      expires_at: g.expires_at || null,
      duration_type: g.duration_type || (g.expires_at ? 'custom' : 'permanent'),
      granted_by: g.granted_by || null,
    });
  }
  return result;
}

function resolveEffectiveRole(primaryRole, activeGrants, requestedActiveRole) {
  const grantSet = new Set((activeGrants || []).map((g) => g.role));
  if (primaryRole === 'admin') return 'admin';
  if (primaryRole === 'developer') {
    if (requestedActiveRole === 'developer') return 'developer';
    if (requestedActiveRole && grantSet.has(requestedActiveRole)) return requestedActiveRole;
    return 'developer';
  }
  if (requestedActiveRole) {
    if (requestedActiveRole === primaryRole && ALLOWED_FACILITY_ROLES.includes(primaryRole)) {
      return primaryRole;
    }
    if (grantSet.has(requestedActiveRole) && ALLOWED_FACILITY_ROLES.includes(requestedActiveRole)) {
      return requestedActiveRole;
    }
  }
  if (ALLOWED_FACILITY_ROLES.includes(primaryRole)) return primaryRole;
  if (primaryRole === 'feature_user' && activeGrants?.length > 0) {
    const firstFacility = activeGrants.find((g) => ALLOWED_FACILITY_ROLES.includes(g.role));
    if (firstFacility) return firstFacility.role;
  }
  return 'feature_user';
}

const AuthContext = createContext(null);

export function AuthProvider({ children }) {
  const [user, setUser] = useState(null);
  const [authLoading, setAuthLoading] = useState(true);
  const [authError, setAuthError] = useState(null);
  const [intendedRoute, setIntendedRoute] = useState('console');
  const [signInModalOpen, setSignInModalOpen] = useState(false);
  const [roleModalOpen, setRoleModalOpen] = useState(false);
  const [pendingRequest, setPendingRequest] = useState(null);

  // Initializing ref to prevent race conditions during session resolution
  const resolvingSessionRef = useRef(false);

  const isSupabaseConfigured = Boolean(
    typeof import.meta !== 'undefined' &&
    import.meta.env?.VITE_SUPABASE_URL &&
    import.meta.env?.VITE_SUPABASE_PUBLISHABLE_KEY
  );

  /**
   * Resolves the profile from Supabase database for an authenticated session.
   * Fails closed to least-privileged role (feature_user) on lookup errors,
   * unknown roles, or missing records. Never trusts client input or Google metadata.
   */
  const resolveUserProfile = useCallback(async (session) => {
    if (!session?.user) return null;

    let dbProfile = null;
    try {
      const { data, error } = await supabase
        .from('profiles')
        .select('id, email, full_name, avatar_url, role, facility_id, requestable_roles, granted_roles, active_role')
        .eq('id', session.user.id)
        .maybeSingle();

      if (error) {
        const fallback = await supabase
          .from('profiles')
          .select('id, email, full_name, avatar_url, role, facility_id')
          .eq('id', session.user.id)
          .maybeSingle();
        if (fallback.error) {
          console.warn('[AEGIS Auth] Database profile lookup error, failing closed to feature_user:', fallback.error);
        } else {
          dbProfile = fallback.data;
        }
      } else {
        dbProfile = data;
      }
    } catch (err) {
      console.warn('[AEGIS Auth] Database query exception, failing closed to feature_user:', err);
    }

    // Role resolution: strictly from public.profiles table against explicit allowlist
    let primaryRole = 'feature_user';
    if (dbProfile?.role && ALLOWED_ROLES.includes(dbProfile.role)) {
      primaryRole = dbProfile.role;
    }

    let requestableRoles = Array.isArray(dbProfile?.requestable_roles)
      ? dbProfile.requestable_roles.filter((r) => ALLOWED_FACILITY_ROLES.includes(r))
      : [];
    let grantedRoles = filterActiveGrants(dbProfile?.granted_roles);
    let role = resolveEffectiveRole(primaryRole, grantedRoles, dbProfile?.active_role);

    // Facility resolution: active role MUST be an operational role bound to valid non-empty facility_id
    const rawFacilityId = dbProfile?.facility_id ? String(dbProfile.facility_id).trim() : null;
    let facilityId = rawFacilityId || null;
    let hasFacilityAccess = Boolean(facilityId && ALLOWED_FACILITY_ROLES.includes(role));

    // Display metadata from verified session and profile
    const fullName =
      dbProfile?.full_name ||
      session.user.user_metadata?.full_name ||
      session.user.user_metadata?.name ||
      session.user.email?.split('@')[0] ||
      'Google User';

    const avatarUrl =
      dbProfile?.avatar_url ||
      session.user.user_metadata?.avatar_url ||
      session.user.user_metadata?.picture ||
      `https://api.dicebear.com/7.x/initials/svg?seed=${encodeURIComponent(fullName)}`;

    const normalizedEmail = (session.user.email || '').toLowerCase();

    // Sync account with backend SQLite database using verified Bearer JWT token
    // (fail-closed: never reads client localStorage or static JSON files for roles)
    try {
      const syncRes = await apiFetch('/api/users/sync', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          id: session.user.id,
          email: session.user.email,
          name: fullName,
          avatar: avatarUrl,
          provider: 'google'
        })
      });
      if (syncRes?.ok) {
        const syncData = await syncRes.json();
        const srvUser = syncData?.user;
        if (srvUser) {
          const srvPrimary = srvUser.primary_role || srvUser.role;
          if (Array.isArray(srvUser.requestable_roles) && !requestableRoles.length) {
            requestableRoles = srvUser.requestable_roles.filter((r) => ALLOWED_FACILITY_ROLES.includes(r));
          }
          if (Array.isArray(srvUser.granted_roles) && !grantedRoles.length) {
            grantedRoles = filterActiveGrants(srvUser.granted_roles);
          }
          if (srvPrimary && ALLOWED_ROLES.includes(srvPrimary) && primaryRole === 'feature_user' && srvPrimary !== 'feature_user') {
            primaryRole = srvPrimary;
            facilityId = srvUser.facility_id ? String(srvUser.facility_id).trim() : (srvPrimary === 'developer' && !grantedRoles.length ? null : 'FACILITY-01');
            role = resolveEffectiveRole(primaryRole, grantedRoles, srvUser.active_role || srvUser.role);
          } else if (srvUser.role && ALLOWED_FACILITY_ROLES.includes(srvUser.role) && role === 'feature_user') {
            role = resolveEffectiveRole(primaryRole, grantedRoles, srvUser.active_role || srvUser.role);
            if (!facilityId && srvUser.facility_id) facilityId = String(srvUser.facility_id).trim();
          }
          hasFacilityAccess = Boolean(facilityId && ALLOWED_FACILITY_ROLES.includes(role));
        }
      }
    } catch {
      // Backend sync is fail-safe
    }

    // Resolve pending access request status from backend API or Supabase table
    let activePending = null;
    try {
      const statusRes = await apiFetch(`/api/roles/request-status?email=${encodeURIComponent(normalizedEmail)}`, {
        timeoutMs: 1500
      });
      if (statusRes?.ok) {
        const statusData = await statusRes.json();
        if (statusData?.has_request && statusData.request) {
          const req = statusData.request;
          if (req.status === 'pending' && req.requested_role !== role) {
            activePending = {
              role: req.requested_role,
              facilityId: req.facility_id || 'FACILITY-01',
              duration: req.requested_duration || 'permanent',
              status: 'pending',
              requestedAt: req.created_at
            };
          } else if (req.status !== 'pending' || req.requested_role === role) {
            activePending = null;
          }
        }
      } else {
        const { data: sbReq } = await supabase
          .from('role_requests')
          .select('id, requested_role, facility_id, requested_duration, status, created_at')
          .eq('user_id', session.user.id)
          .order('id', { ascending: false })
          .limit(1)
          .maybeSingle();
        if (sbReq?.status === 'pending' && sbReq.requested_role !== role) {
          activePending = {
            role: sbReq.requested_role,
            facilityId: sbReq.facility_id || 'FACILITY-01',
            duration: sbReq.requested_duration || 'permanent',
            status: 'pending',
            requestedAt: sbReq.created_at
          };
        }
      }
    } catch {
      // Status check is fail-safe
    }

    setPendingRequest(activePending);

    return {
      id: session.user.id,
      name: fullName,
      email: session.user.email,
      avatar: avatarUrl,
      role,
      primaryRole,
      activeRole: role,
      requestableRoles,
      grantedRoles,
      facility_id: facilityId,
      hasFacilityAccess,
      isAdmin: role === 'admin',
      isDeveloper: role === 'developer',
      provider: 'google',
      signedInAt: session.user.last_sign_in_at || new Date().toISOString()
    };
  }, []);

  // Initial session restoration and auth state listener
  useEffect(() => {
    let subscription = null;

    if (!isSupabaseConfigured) {
      setUser(null);
      setAuthLoading(false);
      setAuthError('Supabase credentials not configured in environment variables.');
      return;
    }

    const initAuth = async () => {
      resolvingSessionRef.current = true;
      try {
        const { data: { session }, error } = await supabase.auth.getSession();
        if (error) {
          console.warn('[AEGIS Auth] Error getting session:', error);
          setUser(null);
        } else if (session?.user) {
          const activeUser = await resolveUserProfile(session);
          setUser(activeUser);
        } else {
          setUser(null);
        }
      } catch (err) {
        console.warn('[AEGIS Auth] Initial session resolution error:', err);
        setUser(null);
      } finally {
        resolvingSessionRef.current = false;
        setAuthLoading(false);
      }
    };

    initAuth();

    // Listen to Supabase auth events (e.g. OAuth redirect callback)
    try {
      if (supabase?.auth?.onAuthStateChange) {
        const { data } = supabase.auth.onAuthStateChange(async (event, session) => {
          if (event === 'SIGNED_OUT' || !session?.user) {
            setUser(null);
            setAuthLoading(false);
            return;
          }

          if (event === 'SIGNED_IN' || event === 'TOKEN_REFRESHED' || event === 'USER_UPDATED') {
            setAuthLoading(true);
            try {
              const activeUser = await resolveUserProfile(session);
              setUser(activeUser);
            } catch (err) {
              console.warn('[AEGIS Auth] Error resolving session on auth change:', err);
              setUser(null);
            } finally {
              setAuthLoading(false);
            }
          }
        });
        subscription = data?.subscription;
      }
    } catch (e) {
      console.warn('[AEGIS Auth] Subscription setup error:', e);
      setAuthLoading(false);
    }

    return () => {
      if (subscription?.unsubscribe) subscription.unsubscribe();
    };
  }, [isSupabaseConfigured, resolveUserProfile]);

  // Real-time listener for public.profiles changes to immediately reflect administrative provisioning
  useEffect(() => {
    if (!user?.id || !isSupabaseConfigured || !supabase?.channel) return;

    const channel = supabase
      .channel(`profile-sync-${user.id}`)
      .on(
        'postgres_changes',
        { event: 'UPDATE', schema: 'public', table: 'profiles', filter: `id=eq.${user.id}` },
        (payload) => {
          if (payload.new) {
            const updatedPrimaryRole = ALLOWED_ROLES.includes(payload.new.role) ? payload.new.role : 'feature_user';
            const updatedRequestable = Array.isArray(payload.new.requestable_roles)
              ? payload.new.requestable_roles.filter((r) => ALLOWED_FACILITY_ROLES.includes(r))
              : [];
            const updatedGrants = filterActiveGrants(payload.new.granted_roles);
            const updatedRole = resolveEffectiveRole(updatedPrimaryRole, updatedGrants, payload.new.active_role);
            const rawUpdatedFacilityId = payload.new.facility_id ? String(payload.new.facility_id).trim() : null;
            const updatedFacilityId = rawUpdatedFacilityId || null;
            const updatedHasFacilityAccess = Boolean(
              updatedFacilityId &&
              ALLOWED_FACILITY_ROLES.includes(updatedRole)
            );

            setUser(prev => {
              if (!prev || prev.id !== user.id) return prev;
              return {
                ...prev,
                role: updatedRole,
                primaryRole: updatedPrimaryRole,
                activeRole: updatedRole,
                requestableRoles: updatedRequestable,
                grantedRoles: updatedGrants,
                facility_id: updatedFacilityId,
                hasFacilityAccess: updatedHasFacilityAccess,
                isAdmin: updatedRole === 'admin',
                isDeveloper: updatedRole === 'developer',
                name: payload.new.full_name || prev.name,
                avatar: payload.new.avatar_url || prev.avatar
              };
            });
          }
        }
      )
      .subscribe();

    return () => {
      supabase.removeChannel(channel);
    };
  }, [user?.id, isSupabaseConfigured]);

  const openSignInModal = useCallback((destinationTab = 'console') => {
    setIntendedRoute(destinationTab);
    setSignInModalOpen(true);
  }, []);

  const closeSignInModal = useCallback(() => {
    setSignInModalOpen(false);
  }, []);

  const openRoleModal = useCallback(() => {
    setRoleModalOpen(true);
  }, []);

  const closeRoleModal = useCallback(() => {
    setRoleModalOpen(false);
  }, []);

  /**
   * Switches active working role strictly among user's own primary facility role
   * and Admin-granted, non-expired cross-role grants.
   */
  const switchActiveRole = useCallback(async (targetRole) => {
    if (!user) throw new Error('Authentication required.');
    const activeGrants = filterActiveGrants(user.grantedRoles);
    const allowedSet = new Set(activeGrants.map((g) => g.role));
    if (ALLOWED_FACILITY_ROLES.includes(user.primaryRole) || user.primaryRole === 'developer') {
      allowedSet.add(user.primaryRole);
    }

    if (!allowedSet.has(targetRole)) {
      throw new Error('You do not hold an active grant for that role.');
    }

    if (isSupabaseConfigured && supabase?.rpc) {
      const { error } = await supabase.rpc('switch_active_role', { p_target_role: targetRole });
      if (error && !/Could not find the function/i.test(error.message || '')) {
        throw new Error(error.message);
      }
    }

    const res = await apiFetch('/api/users/switch-active-role', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ role: targetRole })
    });
    if (res && !res.ok) {
      const errBody = await res.json().catch(() => ({}));
      throw new Error(errBody.error || `Failed to switch active role (HTTP ${res.status})`);
    }

    setUser(prev => {
      if (!prev) return prev;
      const grantsNow = filterActiveGrants(prev.grantedRoles);
      const nextHasFacilityAccess = Boolean(
        prev.facility_id &&
        ALLOWED_FACILITY_ROLES.includes(targetRole)
      );
      return {
        ...prev,
        role: targetRole,
        activeRole: targetRole,
        grantedRoles: grantsNow,
        hasFacilityAccess: nextHasFacilityAccess,
        isAdmin: targetRole === 'admin',
        isDeveloper: targetRole === 'developer'
      };
    });

    if (typeof window !== 'undefined' && ALLOWED_FACILITY_ROLES.includes(targetRole)) {
      if (!window.location.hash || window.location.hash === '#home' || window.location.hash === '#platform') {
        window.location.hash = '#console';
      }
    }
  }, [user, isSupabaseConfigured]);

  /**
   * Privileged role assignment request to the backend (Admin only).
   * Requires server authorization; never persists or trusts client-side role elevation.
   */
  const assignUserRole = useCallback(async ({ email, id, role, facilityId }) => {
    const targetEmail = email || user?.email;
    const targetId = id || user?.id;
    if (!targetEmail) {
      throw new Error('No user email available for role assignment.');
    }

    const res = await apiFetch('/api/users/assign-role', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        email: targetEmail,
        id: targetId,
        role,
        facility_id: facilityId
      })
    });
    if (!res) {
      throw new Error('Backend API unavailable. Role provisioning requires an authorized Admin server or Supabase Administrator.');
    }
    if (!res.ok) {
      const errBody = await res.json().catch(() => ({}));
      throw new Error(errBody.error || `Backend responded with HTTP ${res.status}`);
    }
    const backendData = await res.json();

    const updatedRole = ALLOWED_ROLES.includes(backendData?.user?.role) ? backendData.user.role : 'feature_user';
    const updatedFacilityId = backendData?.user?.facility_id || null;
    const updatedHasFacilityAccess = Boolean(updatedFacilityId && ALLOWED_FACILITY_ROLES.includes(updatedRole));

    if (targetEmail.toLowerCase() === (user?.email || '').toLowerCase()) {
      setUser(prev => {
        if (!prev) return prev;
        return {
          ...prev,
          role: updatedRole,
          primaryRole: updatedRole,
          activeRole: updatedRole,
          facility_id: updatedFacilityId,
          hasFacilityAccess: updatedHasFacilityAccess
        };
      });
    }

    return backendData;
  }, [user?.email, user?.id]);

  /**
   * Submits an access request for an Admin-permitted operational role.
   * Disabled by default unless the role exists in user.requestableRoles.
   */
  const requestRoleAccess = useCallback(async ({ email, id, name, role, facilityId, duration = 'permanent' }) => {
    const targetEmail = email || user?.email;
    const targetId = id || user?.id;
    const targetName = name || user?.name;
    if (!targetEmail) {
      throw new Error('No user email available for access request.');
    }

    const targetRole = role || user?.requestableRoles?.[0];
    if (!targetRole || !(user?.requestableRoles || []).includes(targetRole)) {
      throw new Error('Cross-role access requests are disabled for your account unless enabled by an Admin.');
    }

    const reqPayload = {
      email: targetEmail,
      id: targetId,
      name: targetName,
      role: targetRole,
      facility_id: facilityId || user?.facility_id || 'FACILITY-01',
      requested_duration: duration
    };

    if (isSupabaseConfigured && supabase?.rpc) {
      const { error } = await supabase.rpc('submit_role_request', {
        p_requested_role: targetRole,
        p_facility_id: reqPayload.facility_id,
        p_requested_duration: duration
      });
      if (error && !/Could not find the function/i.test(error.message || '')) {
        throw new Error(error.message);
      }
    }

    const res = await apiFetch('/api/roles/request-access', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(reqPayload)
    });

    if (!res) {
      const reqState = {
        role: reqPayload.role,
        facilityId: reqPayload.facility_id,
        duration,
        status: 'pending',
        requestedAt: new Date().toISOString()
      };
      setPendingRequest(reqState);
      return { status: 'pending', request: reqState, message: 'Access request queued for Admin review.' };
    }

    const backendData = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(backendData?.error || `Access request failed (HTTP ${res.status})`);
    }

    const reqState = {
      role: reqPayload.role,
      facilityId: reqPayload.facility_id,
      duration,
      status: 'pending',
      requestedAt: new Date().toISOString()
    };

    setPendingRequest(reqState);
    return backendData;
  }, [user?.email, user?.id, user?.name, user?.facility_id, user?.requestableRoles, isSupabaseConfigured]);

  const cancelRoleRequest = useCallback(async () => {
    setPendingRequest(null);
    if (isSupabaseConfigured && supabase?.rpc) {
      try {
        await supabase.rpc('withdraw_role_request');
      } catch {
        // ignore if function not yet migrated
      }
    }
    try {
      await apiFetch('/api/roles/withdraw-request', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' }
      });
    } catch {
      // ignore offline
    }
  }, [isSupabaseConfigured]);

  /**
   * Starts the real Google OAuth flow through Supabase Auth.
   * Requests account selection and redirects through Supabase OAuth callback.
   */
  const signInWithGoogle = useCallback(async () => {
    setAuthError(null);
    if (!isSupabaseConfigured) {
      const err = new Error('Supabase authentication is not configured. Please set VITE_SUPABASE_URL and VITE_SUPABASE_PUBLISHABLE_KEY in .env.');
      setAuthError(err.message);
      throw err;
    }

    try {
      const { data, error } = await supabase.auth.signInWithOAuth({
        provider: 'google',
        options: {
          queryParams: {
            prompt: 'select_account',
            access_type: 'offline'
          },
          redirectTo: window.location.origin + window.location.pathname
        }
      });
      if (error) {
        setAuthError(error.message);
        throw error;
      }
      return data;
    } catch (err) {
      setAuthError(err?.message || 'Failed to start Google OAuth.');
      throw err;
    }
  }, [isSupabaseConfigured]);

  /**
   * Clears the Supabase session, resets user state, and navigates to #home.
   */
  const signOut = useCallback(async () => {
    try {
      if (isSupabaseConfigured && supabase?.auth?.signOut) {
        await supabase.auth.signOut();
      }
    } catch (err) {
      console.warn('[AEGIS Auth] Supabase signOut warning:', err);
    }
    setUser(null);
    setSignInModalOpen(false);
    if (typeof window !== 'undefined') {
      window.location.hash = '#home';
    }
  }, [isSupabaseConfigured]);

  const activeRoleConfig = ROLES[user?.role] || ROLES.feature_user;
  const activePermissions = ROLE_PERMISSIONS[user?.role] || ROLE_PERMISSIONS.feature_user;

  const hasPermission = useCallback((permKey) => {
    return Boolean(activePermissions[permKey]);
  }, [activePermissions]);

  const value = {
    user,
    role: user?.role || null,
    primaryRole: user?.primaryRole || user?.role || null,
    activeRole: user?.activeRole || user?.role || null,
    requestableRoles: user?.requestableRoles || [],
    grantedRoles: user?.grantedRoles || [],
    facilityId: user?.facility_id || null,
    hasFacilityAccess: Boolean(user?.hasFacilityAccess),
    isAdmin: Boolean(user?.isAdmin),
    isDeveloper: Boolean(user?.isDeveloper),
    roleConfig: activeRoleConfig,
    permissions: activePermissions,
    hasPermission,
    isAuthenticated: Boolean(user),
    authLoading,
    authError,
    signInWithGoogle,
    signOut,
    switchActiveRole,
    signInModalOpen,
    openSignInModal,
    closeSignInModal,
    roleModalOpen,
    openRoleModal,
    closeRoleModal,
    assignUserRole,
    pendingRequest,
    requestRoleAccess,
    cancelRoleRequest,
    intendedRoute,
    isSupabaseConfigured,
    ROLES,
    ROLE_PERMISSIONS
  };

  return (
    <AuthContext.Provider value={value}>
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  const context = useContext(AuthContext);
  if (!context) {
    throw new Error('useAuth must be used within an AuthProvider');
  }
  return context;
}
