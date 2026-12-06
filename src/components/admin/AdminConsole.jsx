import React, { useState, useEffect, useCallback } from 'react';
import {
  Shield,
  Users,
  ClipboardCheck,
  History,
  Activity,
  Sun,
  Moon,
  RefreshCw,
  CheckCircle2,
  XCircle,
  Clock,
  Lock,
  Unlock,
  Plus,
  Trash2,
  Building2,
  AlertCircle,
  Loader2,
  LogOut
} from 'lucide-react';
import { useAuth, ROLES } from '../../context/AuthContext';
import { apiFetch } from '../../lib/api';
import { supabase } from '../../integrations/supabase/client';
import { UserRoleDropdown } from '../layout/UserRoleDropdown';

const FACILITY_ROLE_IDS = ['manager', 'technician', 'auditor'];
const GOVERNED_ROLE_OPTIONS = ['feature_user', 'technician', 'manager', 'auditor'];
const FACILITY_OPTIONS = ['FACILITY-01', 'FACILITY-02', 'FACILITY-03', 'FACILITY-DEMO'];

function formatDurationBadge(expiresAt, durationType) {
  if (!expiresAt && (!durationType || durationType === 'permanent')) return 'Permanent';
  if (expiresAt) {
    const dt = new Date(expiresAt);
    if (!Number.isNaN(dt.getTime())) {
      const diffHrs = Math.max(0, Math.round((dt.getTime() - Date.now()) / 3600000));
      return `Expires in ${diffHrs}h`;
    }
  }
  return String(durationType || 'Timed').toUpperCase();
}

export function AdminConsole({ darkMode, toggleTheme }) {
  const { user, signOut, isSupabaseConfigured } = useAuth();

  const [activeTab, setActiveTab] = useState('overview');
  const [loading, setLoading] = useState(true);
  const [busyKey, setBusyKey] = useState(null);
  const [notice, setNotice] = useState(null);
  const [error, setError] = useState(null);

  const [staffUsers, setStaffUsers] = useState([]);
  const [pendingRequests, setPendingRequests] = useState([]);
  const [auditLogs, setAuditLogs] = useState([]);
  const [workOrderStats, setWorkOrderStats] = useState([]);
  const [maintenanceStats, setMaintenanceStats] = useState([]);

  // Per-request review controls
  const [decisionDuration, setDecisionDuration] = useState({});
  const [decisionCustomExpiry, setDecisionCustomExpiry] = useState({});
  const [decisionFacility, setDecisionFacility] = useState({});

  // Direct grant add controls per user
  const [addGrantRole, setAddGrantRole] = useState({});
  const [addGrantDuration, setAddGrantDuration] = useState({});
  const [primaryRoleEdit, setPrimaryRoleEdit] = useState({});
  const [primaryFacilityEdit, setPrimaryFacilityEdit] = useState({});

  const flashNotice = (msg) => {
    setNotice(msg);
    setTimeout(() => setNotice(null), 4000);
  };

  const loadGovernanceData = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      // 1. Attempt local/cloud Flask backend first
      const overviewRes = await apiFetch('/api/admin/overview', { timeoutMs: 2500 });
      if (overviewRes?.ok) {
        const [ovData, usersRes, reqRes, auditRes] = await Promise.all([
          overviewRes.json(),
          apiFetch('/api/admin/users', { timeoutMs: 2500 }),
          apiFetch('/api/roles/requests?status=pending', { timeoutMs: 2500 }),
          apiFetch('/api/admin/audit-logs', { timeoutMs: 2500 })
        ]);

        if (usersRes?.ok) {
          const usersJson = await usersRes.json();
          const safeUsers = (Array.isArray(usersJson) ? usersJson : []).filter(
            (u) => u && GOVERNED_ROLE_OPTIONS.includes(u.role || 'feature_user')
          );
          setStaffUsers(safeUsers);
        }
        if (reqRes?.ok) {
          const reqJson = await reqRes.json();
          setPendingRequests(Array.isArray(reqJson) ? reqJson : []);
        }
        if (auditRes?.ok) {
          const logJson = await auditRes.json();
          const safeLogs = (Array.isArray(logJson) ? logJson : []).filter(
            (l) => GOVERNED_ROLE_OPTIONS.includes(l.target_role)
          );
          setAuditLogs(safeLogs);
        }
        setWorkOrderStats(ovData.work_order_activity || []);
        setMaintenanceStats(ovData.maintenance_activity || []);
        setLoading(false);
        return;
      }

      // 2. Fallback to direct Supabase RLS queries (strictly filtered & RLS-enforced)
      if (!isSupabaseConfigured) {
        throw new Error('Neither Flask governance backend nor Supabase is available.');
      }

      const [profRes, reqSbRes, auditSbRes, woSbRes, meSbRes] = await Promise.all([
        supabase
          .from('profiles')
          .select('id, email, full_name, avatar_url, role, facility_id, requestable_roles, granted_roles, active_role, last_sign_in_at, created_at')
          .in('role', GOVERNED_ROLE_OPTIONS)
          .order('last_sign_in_at', { ascending: false }),
        supabase
          .from('role_requests')
          .select('*')
          .eq('status', 'pending')
          .in('requested_role', FACILITY_ROLE_IDS)
          .order('id', { ascending: false }),
        supabase
          .from('role_audit_logs')
          .select('*')
          .in('target_role', GOVERNED_ROLE_OPTIONS)
          .order('id', { ascending: false })
          .limit(200),
        supabase.from('work_orders').select('status, assigned_to'),
        supabase.from('maintenance_events').select('status')
      ]);

      if (profRes.error) throw new Error(profRes.error.message);

      const safeUsers = (profRes.data || [])
        .filter((p) => GOVERNED_ROLE_OPTIONS.includes(p.role))
        .map((p) => ({
          id: p.id,
          email: p.email,
          name: p.full_name || p.email?.split('@')[0],
          role: p.role,
          facility_id: p.facility_id,
          requestable_roles: Array.isArray(p.requestable_roles) ? p.requestable_roles : [],
          granted_roles: Array.isArray(p.granted_roles) ? p.granted_roles : [],
          active_role: p.active_role,
          last_login: p.last_sign_in_at
        }));
      setStaffUsers(safeUsers);
      setPendingRequests(reqSbRes.data || []);
      setAuditLogs((auditSbRes.data || []).filter((l) => GOVERNED_ROLE_OPTIONS.includes(l.target_role)));

      const woAgg = {};
      for (const row of woSbRes.data || []) {
        const key = `${row.status || 'dispatched'}|${row.assigned_to || 'Unassigned'}`;
        if (!woAgg[key]) woAgg[key] = { status: row.status || 'dispatched', assigned_to: row.assigned_to || 'Unassigned', cnt: 0 };
        woAgg[key].cnt += 1;
      }
      setWorkOrderStats(Object.values(woAgg));

      const meAgg = {};
      for (const row of meSbRes.data || []) {
        const s = row.status || 'scheduled';
        if (!meAgg[s]) meAgg[s] = { status: s, cnt: 0 };
        meAgg[s].cnt += 1;
      }
      setMaintenanceStats(Object.values(meAgg));
    } catch (err) {
      setError(err?.message || 'Unable to load facility role governance data.');
    } finally {
      setLoading(false);
    }
  }, [isSupabaseConfigured]);

  useEffect(() => {
    loadGovernanceData();
  }, [loadGovernanceData]);

  const handleToggleRequestableRole = async (targetUser, roleId) => {
    const current = Array.isArray(targetUser.requestable_roles) ? targetUser.requestable_roles : [];
    const nextList = current.includes(roleId)
      ? current.filter((r) => r !== roleId)
      : [...current, roleId];

    setBusyKey(`req-perm-${targetUser.id}-${roleId}`);
    setError(null);
    try {
      const res = await apiFetch(`/api/admin/users/${encodeURIComponent(targetUser.id)}/requestable-roles`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ requestable_roles: nextList })
      });
      if (res) {
        const data = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
      } else if (isSupabaseConfigured) {
        const { error: rpcErr } = await supabase.rpc('admin_set_requestable_roles', {
          p_target_user_id: targetUser.id,
          p_requestable_roles: nextList
        });
        if (rpcErr) throw new Error(rpcErr.message);
      }
      flashNotice(`Updated requestable permissions for ${targetUser.email}.`);
      await loadGovernanceData();
    } catch (err) {
      setError(err?.message || 'Failed to update request permission.');
    } finally {
      setBusyKey(null);
    }
  };

  const handleManageGrant = async (targetUser, action, role, durationType = 'permanent', facilityId = 'FACILITY-01') => {
    setBusyKey(`grant-${targetUser.id}-${action}-${role}`);
    setError(null);
    try {
      const res = await apiFetch(`/api/admin/users/${encodeURIComponent(targetUser.id)}/grants`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          action,
          role,
          duration_type: durationType,
          facility_id: facilityId
        })
      });
      if (res) {
        const data = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
      } else if (isSupabaseConfigured) {
        const { error: rpcErr } = await supabase.rpc('admin_manage_role_grant', {
          p_target_user_id: targetUser.id,
          p_role: role,
          p_action: action,
          p_facility_id: facilityId,
          p_duration_type: durationType
        });
        if (rpcErr) throw new Error(rpcErr.message);
      }
      flashNotice(`Applied ${action.replace('_', ' ')} (${role}) for ${targetUser.email}.`);
      await loadGovernanceData();
    } catch (err) {
      setError(err?.message || 'Failed to update role grant.');
    } finally {
      setBusyKey(null);
    }
  };

  const handleReviewRequest = async (req, action) => {
    const durType = decisionDuration[req.id] || req.requested_duration || 'permanent';
    const customExp = decisionCustomExpiry[req.id] || null;
    const fac = decisionFacility[req.id] || req.facility_id || 'FACILITY-01';

    setBusyKey(`review-${req.id}-${action}`);
    setError(null);
    try {
      const res = await apiFetch('/api/roles/approve-request', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          request_id: req.id,
          email: req.email,
          action,
          facility_id: fac,
          duration_type: durType,
          expires_at: durType === 'custom' && customExp ? new Date(customExp).toISOString() : null,
          as_additional_grant: true
        })
      });
      if (res) {
        const data = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
      } else if (isSupabaseConfigured) {
        const { error: rpcErr } = await supabase.rpc('admin_review_role_request', {
          p_request_id: req.id,
          p_action: action,
          p_facility_id: fac,
          p_duration_type: durType,
          p_expires_at: durType === 'custom' && customExp ? new Date(customExp).toISOString() : null,
          p_as_additional_grant: true
        });
        if (rpcErr) throw new Error(rpcErr.message);
      }
      flashNotice(`Request #${req.id} for ${req.email} ${action === 'approve' ? 'approved' : 'rejected'} and logged.`);
      await loadGovernanceData();
    } catch (err) {
      setError(err?.message || 'Failed to review request.');
    } finally {
      setBusyKey(null);
    }
  };

  const roleCounts = {
    manager: staffUsers.filter((u) => u.role === 'manager').length,
    technician: staffUsers.filter((u) => u.role === 'technician').length,
    auditor: staffUsers.filter((u) => u.role === 'auditor').length,
    feature_user: staffUsers.filter((u) => u.role === 'feature_user').length
  };

  return (
    <div className="min-h-screen bg-[#FAF8F4] dark:bg-[#0F151C] text-[#1F2933] dark:text-[#FAF8F4] transition-colors duration-200">
      {/* Header */}
      <header className="sticky top-0 z-40 bg-[#FAF8F4]/95 dark:bg-[#0F151C]/95 backdrop-blur-md border-b border-[#E6E0D6] dark:border-[#2C3847]">
        <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 h-16 flex items-center justify-between gap-4">
          <div className="flex items-center gap-3">
            <div className="w-9 h-9 rounded-xl bg-[#7B3FE4] text-white flex items-center justify-center font-mono font-bold shadow-[2px_2px_0_#1F2933] dark:shadow-[2px_2px_0_#0F151C]">
              <Shield size={18} />
            </div>
            <div>
              <div className="font-display text-[15px] font-bold flex items-center gap-2">
                <span>AEGIS Facility Admin Console</span>
                <span className="font-mono text-[9px] px-1.5 py-0.5 rounded bg-[#7B3FE4]/15 text-[#7B3FE4] border border-[#7B3FE4]/30 uppercase">
                  Gatekeeper
                </span>
              </div>
              <div className="font-mono text-[10px] text-[#8A8175]">
                Overseeing Facility Operational Roles • Access Approvals • Governance Audit
              </div>
            </div>
          </div>

          <div className="flex items-center gap-2.5">
            <button
              type="button"
              onClick={loadGovernanceData}
              className="px-2.5 py-1.5 rounded-lg border border-[#D2C9BA] dark:border-[#2C3847] bg-white dark:bg-[#1A222B] font-mono text-[11px] flex items-center gap-1.5 hover:border-[#2C6E9B] cursor-pointer"
              title="Refresh governance data"
            >
              <RefreshCw size={12} className={loading ? 'animate-spin text-[#2C6E9B]' : ''} />
              <span className="hidden sm:inline">Refresh</span>
            </button>
            <button
              type="button"
              onClick={toggleTheme}
              className="w-8 h-8 flex items-center justify-center rounded-lg border border-[#D2C9BA] dark:border-[#2C3847] bg-white dark:bg-[#1A222B] cursor-pointer"
              title={darkMode ? 'Light mode' : 'Dark mode'}
            >
              {darkMode ? <Sun size={14} className="text-[#E0A83B]" /> : <Moon size={14} className="text-[#2C6E9B]" />}
            </button>
            <UserRoleDropdown />
          </div>
        </div>
      </header>

      <main className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 py-6 space-y-6">
        {/* Feedback Banners */}
        {error && (
          <div className="p-3.5 rounded-xl bg-[#C05043]/10 border border-[#C05043]/30 text-[#C05043] flex items-center gap-2.5 text-[12px] font-mono">
            <AlertCircle size={16} className="shrink-0" />
            <span>{error}</span>
          </div>
        )}
        {notice && (
          <div className="p-3.5 rounded-xl bg-[#2E7D5B]/10 border border-[#2E7D5B]/30 text-[#2E7D5B] flex items-center gap-2.5 text-[12px] font-mono">
            <CheckCircle2 size={16} className="shrink-0" />
            <span>{notice}</span>
          </div>
        )}

        {/* Navigation Tabs */}
        <div className="flex flex-wrap gap-2 border-b border-[#E6E0D6] dark:border-[#2C3847] pb-3">
          {[
            { id: 'overview', label: 'Role Usage Monitor', icon: Activity },
            { id: 'staff', label: `Facility Staff & Permissions (${staffUsers.length})`, icon: Users },
            { id: 'requests', label: `Pending Requests (${pendingRequests.length})`, icon: ClipboardCheck },
            { id: 'audit', label: `Approval & Denial Logs (${auditLogs.length})`, icon: History }
          ].map((t) => {
            const Icon = t.icon;
            const active = activeTab === t.id;
            return (
              <button
                key={t.id}
                type="button"
                onClick={() => setActiveTab(t.id)}
                className={`px-3.5 py-2 rounded-xl font-mono text-[11px] font-bold flex items-center gap-2 transition-all cursor-pointer border ${
                  active
                    ? 'bg-[#1F2933] dark:bg-[#2C6E9B] text-white border-[#1F2933] dark:border-[#2C6E9B]'
                    : 'bg-white dark:bg-[#1A222B] text-[#6E6558] dark:text-[#A0988A] border-[#D2C9BA] dark:border-[#2C3847] hover:border-[#2C6E9B]'
                }`}
              >
                <Icon size={13} />
                <span>{t.label}</span>
              </button>
            );
          })}
        </div>

        {loading ? (
          <div className="p-12 flex flex-col items-center justify-center gap-3 text-[#8A8175] font-mono text-[12px]">
            <Loader2 size={24} className="animate-spin text-[#7B3FE4]" />
            <span>Loading facility role governance records...</span>
          </div>
        ) : (
          <>
            {/* Tab 1: Overview & Role Usage Monitor */}
            {activeTab === 'overview' && (
              <div className="space-y-6">
                <div className="grid sm:grid-cols-2 lg:grid-cols-4 gap-4">
                  {[
                    { id: 'manager', label: 'Operations Managers', count: roleCounts.manager, color: '#2C6E9B' },
                    { id: 'technician', label: 'Field Technicians', count: roleCounts.technician, color: '#2E7D5B' },
                    { id: 'auditor', label: 'Reliability Auditors', count: roleCounts.auditor, color: '#B07B1C' },
                    { id: 'feature_user', label: 'Onboarding (Unassigned)', count: roleCounts.feature_user, color: '#6E6558' }
                  ].map((c) => (
                    <div key={c.id} className="p-4 rounded-2xl bg-white dark:bg-[#1A222B] border border-[#D2C9BA] dark:border-[#2C3847]">
                      <div className="font-mono text-[10px] uppercase tracking-wider text-[#8A8175] font-bold">
                        {c.label}
                      </div>
                      <div className="font-mono text-[28px] font-bold mt-2" style={{ color: c.color }}>
                        {c.count}
                      </div>
                      <div className="font-mono text-[10px] text-[#8A8175] mt-1">
                        Active provisioned accounts
                      </div>
                    </div>
                  ))}
                </div>

                <div className="grid md:grid-cols-2 gap-6">
                  <div className="p-5 rounded-2xl bg-white dark:bg-[#1A222B] border border-[#D2C9BA] dark:border-[#2C3847] space-y-3">
                    <h3 className="font-display text-[15px] font-bold">Work Order Role Activity</h3>
                    <p className="font-mono text-[10px] text-[#8A8175]">
                      Monitors operational workload distribution across facility staff assignments.
                    </p>
                    {workOrderStats.length === 0 ? (
                      <div className="font-mono text-[11px] text-[#8A8175] py-4">No work order records recorded.</div>
                    ) : (
                      <div className="space-y-2">
                        {workOrderStats.map((w, idx) => (
                          <div key={idx} className="flex items-center justify-between px-3 py-2 rounded-lg bg-[#FAF8F4] dark:bg-[#141B22] font-mono text-[11px]">
                            <span>{w.assigned_to || 'Unassigned'} • <strong className="uppercase">{w.status}</strong></span>
                            <span className="font-bold text-[#2C6E9B]">{w.cnt} task(s)</span>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>

                  <div className="p-5 rounded-2xl bg-white dark:bg-[#1A222B] border border-[#D2C9BA] dark:border-[#2C3847] space-y-3">
                    <h3 className="font-display text-[15px] font-bold">Preventive Schedule Usage</h3>
                    <p className="font-mono text-[10px] text-[#8A8175]">
                      Status distribution of maintenance events managed by facility operations.
                    </p>
                    {maintenanceStats.length === 0 ? (
                      <div className="font-mono text-[11px] text-[#8A8175] py-4">No scheduled maintenance records found.</div>
                    ) : (
                      <div className="space-y-2">
                        {maintenanceStats.map((m, idx) => (
                          <div key={idx} className="flex items-center justify-between px-3 py-2 rounded-lg bg-[#FAF8F4] dark:bg-[#141B22] font-mono text-[11px]">
                            <span className="uppercase font-bold">{m.status}</span>
                            <span className="font-bold text-[#2E7D5B]">{m.cnt} event(s)</span>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                </div>
              </div>
            )}

            {/* Tab 2: Facility Staff, Request Permissions, & Grants */}
            {activeTab === 'staff' && (
              <div className="space-y-4">
                {staffUsers.map((u) => {
                  const reqPerm = Array.isArray(u.requestable_roles) ? u.requestable_roles : [];
                  const grants = Array.isArray(u.granted_roles) ? u.granted_roles : [];
                  const rCfg = ROLES[u.role] || ROLES.feature_user;
                  const chosenAddRole = addGrantRole[u.id] || 'technician';
                  const chosenAddDur = addGrantDuration[u.id] || '24h';
                  const chosenPrimary = primaryRoleEdit[u.id] || u.role || 'feature_user';
                  const chosenFac = primaryFacilityEdit[u.id] || u.facility_id || 'FACILITY-01';

                  return (
                    <div key={u.id} className="p-5 rounded-2xl bg-white dark:bg-[#1A222B] border border-[#D2C9BA] dark:border-[#2C3847] space-y-4">
                      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 border-b border-[#E6E0D6] dark:border-[#2C3847] pb-3">
                        <div>
                          <div className="flex items-center gap-2 flex-wrap">
                            <span className="font-display text-[15px] font-bold">{u.name || u.email}</span>
                            <span className={`font-mono text-[9px] px-2 py-0.5 rounded border uppercase font-bold ${rCfg.badgeClass}`}>
                              Primary: {rCfg.shortName}
                            </span>
                            {u.facility_id && (
                              <span className="font-mono text-[9px] px-2 py-0.5 rounded bg-[#2E7D5B]/10 text-[#2E7D5B] border border-[#2E7D5B]/30 font-bold uppercase flex items-center gap-1">
                                <Building2 size={10} />
                                {u.facility_id}
                              </span>
                            )}
                          </div>
                          <div className="font-mono text-[11px] text-[#8A8175] mt-0.5">
                            {u.email} • Active Role: <strong>{u.active_role || u.role}</strong>
                          </div>
                        </div>

                        {/* Direct Primary Role Selector */}
                        <div className="flex flex-wrap items-center gap-2">
                          <select
                            value={chosenPrimary}
                            onChange={(e) => setPrimaryRoleEdit((p) => ({ ...p, [u.id]: e.target.value }))}
                            className="px-2.5 py-1.5 rounded-lg border border-[#D2C9BA] dark:border-[#2C3847] bg-[#FAF8F4] dark:bg-[#141B22] font-mono text-[11px]"
                          >
                            {GOVERNED_ROLE_OPTIONS.map((rOpt) => (
                              <option key={rOpt} value={rOpt}>{ROLES[rOpt]?.shortName || rOpt}</option>
                            ))}
                          </select>
                          <select
                            value={chosenFac}
                            onChange={(e) => setPrimaryFacilityEdit((p) => ({ ...p, [u.id]: e.target.value }))}
                            className="px-2.5 py-1.5 rounded-lg border border-[#D2C9BA] dark:border-[#2C3847] bg-[#FAF8F4] dark:bg-[#141B22] font-mono text-[11px]"
                          >
                            {FACILITY_OPTIONS.map((f) => (
                              <option key={f} value={f}>{f}</option>
                            ))}
                          </select>
                          <button
                            type="button"
                            disabled={busyKey === `grant-${u.id}-set_primary-${chosenPrimary}`}
                            onClick={() => handleManageGrant(u, 'set_primary', chosenPrimary, 'permanent', chosenFac)}
                            className="px-3 py-1.5 rounded-lg bg-[#2C6E9B] hover:bg-[#245b80] text-white font-mono text-[11px] font-bold cursor-pointer disabled:opacity-50"
                          >
                            Save Primary
                          </button>
                        </div>
                      </div>

                      <div className="grid md:grid-cols-2 gap-4">
                        {/* Cross-Role Request Permission Toggles */}
                        <div className="p-3.5 rounded-xl bg-[#FAF8F4] dark:bg-[#141B22] border border-[#E6E0D6] dark:border-[#2C3847] space-y-2">
                          <div className="font-mono text-[10px] uppercase font-bold text-[#8A8175] flex items-center gap-1.5">
                            <Unlock size={11} className="text-[#7B3FE4]" />
                            <span>Permitted Cross-Role Requests (Default Disabled)</span>
                          </div>
                          <div className="flex flex-wrap gap-2">
                            {FACILITY_ROLE_IDS.map((rId) => {
                              const enabled = reqPerm.includes(rId);
                              const busy = busyKey === `req-perm-${u.id}-${rId}`;
                              return (
                                <button
                                  key={rId}
                                  type="button"
                                  disabled={busy}
                                  onClick={() => handleToggleRequestableRole(u, rId)}
                                  className={`px-2.5 py-1.5 rounded-lg font-mono text-[10px] font-bold border flex items-center gap-1.5 cursor-pointer transition-all ${
                                    enabled
                                      ? 'bg-[#2E7D5B]/15 text-[#2E7D5B] border-[#2E7D5B]/40'
                                      : 'bg-white dark:bg-[#1A222B] text-[#8A8175] border-[#D2C9BA] dark:border-[#2C3847]'
                                  }`}
                                >
                                  {enabled ? <Unlock size={10} /> : <Lock size={10} />}
                                  <span>{ROLES[rId]?.shortName || rId}</span>
                                </button>
                              );
                            })}
                          </div>
                        </div>

                        {/* Active Multi-Role Grants + Grant Provisioning */}
                        <div className="p-3.5 rounded-xl bg-[#FAF8F4] dark:bg-[#141B22] border border-[#E6E0D6] dark:border-[#2C3847] space-y-2.5">
                          <div className="font-mono text-[10px] uppercase font-bold text-[#8A8175] flex items-center gap-1.5">
                            <Clock size={11} className="text-[#2C6E9B]" />
                            <span>Additional Role Grants ({grants.length})</span>
                          </div>
                          <div className="flex flex-wrap gap-2">
                            {grants.length === 0 ? (
                              <span className="font-mono text-[10px] text-[#8A8175]">No additional cross-role grants assigned.</span>
                            ) : (
                              grants.map((g) => (
                                <div key={g.role} className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-white dark:bg-[#1A222B] border border-[#D2C9BA] dark:border-[#2C3847] font-mono text-[10px]">
                                  <span className="font-bold">{ROLES[g.role]?.shortName || g.role}</span>
                                  <span className="text-[#8A8175]">({formatDurationBadge(g.expires_at, g.duration_type)})</span>
                                  <button
                                    type="button"
                                    onClick={() => handleManageGrant(u, 'revoke_grant', g.role, 'permanent', u.facility_id || 'FACILITY-01')}
                                    className="text-[#C05043] hover:opacity-80 cursor-pointer"
                                    title="Revoke grant"
                                  >
                                    <Trash2 size={11} />
                                  </button>
                                </div>
                              ))
                            )}
                          </div>
                          <div className="flex flex-wrap items-center gap-2 pt-1">
                            <select
                              value={chosenAddRole}
                              onChange={(e) => setAddGrantRole((p) => ({ ...p, [u.id]: e.target.value }))}
                              className="px-2 py-1 rounded border border-[#D2C9BA] dark:border-[#2C3847] bg-white dark:bg-[#1A222B] font-mono text-[10px]"
                            >
                              {FACILITY_ROLE_IDS.map((rId) => (
                                <option key={rId} value={rId}>{ROLES[rId]?.shortName || rId}</option>
                              ))}
                            </select>
                            <select
                              value={chosenAddDur}
                              onChange={(e) => setAddGrantDuration((p) => ({ ...p, [u.id]: e.target.value }))}
                              className="px-2 py-1 rounded border border-[#D2C9BA] dark:border-[#2C3847] bg-white dark:bg-[#1A222B] font-mono text-[10px]"
                            >
                              <option value="24h">24 Hours</option>
                              <option value="7d">7 Days</option>
                              <option value="permanent">Permanent</option>
                            </select>
                            <button
                              type="button"
                              onClick={() => handleManageGrant(u, 'add_grant', chosenAddRole, chosenAddDur, chosenFac)}
                              className="px-2.5 py-1 rounded bg-[#7B3FE4] hover:bg-[#662ec9] text-white font-mono text-[10px] font-bold flex items-center gap-1 cursor-pointer"
                            >
                              <Plus size={10} />
                              <span>Add Grant</span>
                            </button>
                          </div>
                        </div>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}

            {/* Tab 3: Pending Access Requests */}
            {activeTab === 'requests' && (
              <div className="space-y-4">
                {pendingRequests.length === 0 ? (
                  <div className="p-8 rounded-2xl bg-white dark:bg-[#1A222B] border border-[#D2C9BA] dark:border-[#2C3847] text-center font-mono text-[12px] text-[#8A8175]">
                    No pending facility role access requests right now.
                  </div>
                ) : (
                  pendingRequests.map((req) => {
                    const durVal = decisionDuration[req.id] || req.requested_duration || 'permanent';
                    const facVal = decisionFacility[req.id] || req.facility_id || 'FACILITY-01';
                    return (
                      <div key={req.id} className="p-5 rounded-2xl bg-white dark:bg-[#1A222B] border-2 border-[#B07B1C]/40 space-y-4">
                        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
                          <div>
                            <div className="font-display text-[15px] font-bold">{req.email}</div>
                            <div className="font-mono text-[11px] text-[#8A8175]">
                              Requesting: <strong className="text-[#2C6E9B] uppercase">{req.requested_role}</strong> • Submitted: {req.created_at}
                            </div>
                          </div>
                          <span className="font-mono text-[10px] px-2 py-0.5 rounded bg-[#B07B1C]/15 text-[#B07B1C] border border-[#B07B1C]/30 font-bold uppercase self-start">
                            Pending Review #{req.id}
                          </span>
                        </div>

                        <div className="flex flex-wrap items-center gap-3 pt-2 border-t border-[#E6E0D6] dark:border-[#2C3847]">
                          <select
                            value={facVal}
                            onChange={(e) => setDecisionFacility((p) => ({ ...p, [req.id]: e.target.value }))}
                            className="px-2.5 py-1.5 rounded-lg border border-[#D2C9BA] dark:border-[#2C3847] bg-[#FAF8F4] dark:bg-[#141B22] font-mono text-[11px]"
                          >
                            {FACILITY_OPTIONS.map((f) => <option key={f} value={f}>{f}</option>)}
                          </select>
                          <select
                            value={durVal}
                            onChange={(e) => setDecisionDuration((p) => ({ ...p, [req.id]: e.target.value }))}
                            className="px-2.5 py-1.5 rounded-lg border border-[#D2C9BA] dark:border-[#2C3847] bg-[#FAF8F4] dark:bg-[#141B22] font-mono text-[11px]"
                          >
                            <option value="permanent">Permanent Grant</option>
                            <option value="24h">24 Hours</option>
                            <option value="7d">7 Days</option>
                            <option value="custom">Custom Expiry</option>
                          </select>
                          {durVal === 'custom' && (
                            <input
                              type="datetime-local"
                              value={decisionCustomExpiry[req.id] || ''}
                              onChange={(e) => setDecisionCustomExpiry((p) => ({ ...p, [req.id]: e.target.value }))}
                              className="px-2.5 py-1.5 rounded-lg border border-[#D2C9BA] dark:border-[#2C3847] bg-[#FAF8F4] dark:bg-[#141B22] font-mono text-[11px]"
                            />
                          )}
                          <div className="flex items-center gap-2 ml-auto">
                            <button
                              type="button"
                              disabled={busyKey === `review-${req.id}-reject`}
                              onClick={() => handleReviewRequest(req, 'reject')}
                              className="px-3.5 py-1.5 rounded-lg border border-[#C05043]/40 bg-[#C05043]/10 hover:bg-[#C05043]/20 text-[#C05043] font-mono text-[11px] font-bold flex items-center gap-1.5 cursor-pointer"
                            >
                              <XCircle size={13} />
                              <span>Deny</span>
                            </button>
                            <button
                              type="button"
                              disabled={busyKey === `review-${req.id}-approve`}
                              onClick={() => handleReviewRequest(req, 'approve')}
                              className="px-3.5 py-1.5 rounded-lg bg-[#2E7D5B] hover:bg-[#246348] text-white font-mono text-[11px] font-bold flex items-center gap-1.5 cursor-pointer"
                            >
                              <CheckCircle2 size={13} />
                              <span>Approve Grant</span>
                            </button>
                          </div>
                        </div>
                      </div>
                    );
                  })
                )}
              </div>
            )}

            {/* Tab 4: Audit Trail */}
            {activeTab === 'audit' && (
              <div className="rounded-2xl bg-white dark:bg-[#1A222B] border border-[#D2C9BA] dark:border-[#2C3847] overflow-hidden">
                <div className="overflow-x-auto">
                  <table className="w-full text-left border-collapse font-mono text-[11px]">
                    <thead>
                      <tr className="bg-[#FAF8F4] dark:bg-[#141B22] border-b border-[#E6E0D6] dark:border-[#2C3847] text-[10px] uppercase text-[#8A8175]">
                        <th className="py-3 px-4">Timestamp</th>
                        <th className="py-3 px-4">Admin Actor</th>
                        <th className="py-3 px-4">Action</th>
                        <th className="py-3 px-4">Target Account</th>
                        <th className="py-3 px-4">Role</th>
                        <th className="py-3 px-4">Duration / Expiry</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[#E6E0D6] dark:divide-[#2C3847]">
                      {auditLogs.length === 0 ? (
                        <tr>
                          <td colSpan={6} className="py-8 text-center text-[#8A8175]">No governance audit entries recorded yet.</td>
                        </tr>
                      ) : (
                        auditLogs.map((log) => (
                          <tr key={log.id} className="hover:bg-[#FAF8F4]/50 dark:hover:bg-[#141B22]/50">
                            <td className="py-2.5 px-4 text-[#8A8175] whitespace-nowrap">{log.created_at}</td>
                            <td className="py-2.5 px-4">{log.actor_email}</td>
                            <td className="py-2.5 px-4 uppercase font-bold text-[#2C6E9B]">{log.action}</td>
                            <td className="py-2.5 px-4">{log.target_email}</td>
                            <td className="py-2.5 px-4 uppercase">{log.target_role}</td>
                            <td className="py-2.5 px-4 text-[#8A8175]">
                              {log.expires_at ? `${log.duration_type || 'timed'} (${log.expires_at})` : (log.duration_type || 'permanent')}
                            </td>
                          </tr>
                        ))
                      )}
                    </tbody>
                  </table>
                </div>
              </div>
            )}
          </>
        )}
      </main>
    </div>
  );
}
