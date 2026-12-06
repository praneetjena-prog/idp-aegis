import React, { useState, useEffect, useCallback } from 'react';
import {
  Cpu,
  Server,
  Database,
  FileCode2,
  ShieldAlert,
  RefreshCw,
  Sun,
  Moon,
  CheckCircle2,
  Loader2,
  Terminal
} from 'lucide-react';
import { useAuth, ROLES } from '../../context/AuthContext';
import { apiFetch } from '../../lib/api';
import { UserRoleDropdown } from '../layout/UserRoleDropdown';

export function DeveloperConsole({ darkMode, toggleTheme }) {
  const { user, isSupabaseConfigured, switchActiveRole } = useAuth();
  const [switchingTo, setSwitchingTo] = useState(null);
  const [statusData, setStatusData] = useState(null);
  const [checkResult, setCheckResult] = useState(null);
  const [loading, setLoading] = useState(true);
  const [runningCheck, setRunningCheck] = useState(false);

  const loadDiagnostics = useCallback(async () => {
    setLoading(true);
    try {
      const res = await apiFetch('/api/developer/status', { timeoutMs: 2500 });
      if (res?.ok) {
        const data = await res.json();
        setStatusData(data);
      } else {
        setStatusData({
          service: 'aegis-frontend-static',
          status: 'healthy',
          checked_at: new Date().toISOString(),
          integrations: {
            supabase_configured: isSupabaseConfigured,
            backend_reachable: false
          }
        });
      }
    } catch {
      setStatusData({
        service: 'aegis-frontend-static',
        status: 'healthy',
        checked_at: new Date().toISOString(),
        integrations: {
          supabase_configured: isSupabaseConfigured,
          backend_reachable: false
        }
      });
    } finally {
      setLoading(false);
    }
  }, [isSupabaseConfigured]);

  useEffect(() => {
    loadDiagnostics();
  }, [loadDiagnostics]);

  const handleMaintenanceCheck = async () => {
    setRunningCheck(true);
    try {
      const res = await apiFetch('/api/developer/maintenance-check', { method: 'POST', timeoutMs: 3000 });
      if (res?.ok) {
        setCheckResult(await res.json());
      } else {
        setCheckResult({
          status: 'static-mode',
          database_quick_check: 'Frontend build operational; backend Flask server offline in static host mode.',
          checked_at: new Date().toISOString()
        });
      }
    } catch {
      setCheckResult({
        status: 'offline',
        database_quick_check: 'Backend maintenance endpoint unreachable.',
        checked_at: new Date().toISOString()
      });
    } finally {
      setRunningCheck(false);
    }
  };

  return (
    <div className="min-h-screen bg-[#FAF8F4] dark:bg-[#0F151C] text-[#1F2933] dark:text-[#FAF8F4] transition-colors duration-200">
      <header className="sticky top-0 z-40 bg-[#FAF8F4]/95 dark:bg-[#0F151C]/95 backdrop-blur-md border-b border-[#E6E0D6] dark:border-[#2C3847]">
        <div className="max-w-5xl mx-auto px-4 sm:px-6 lg:px-8 h-16 flex items-center justify-between gap-4">
          <div className="flex items-center gap-3">
            <div className="w-9 h-9 rounded-xl bg-slate-700 text-white flex items-center justify-center font-mono font-bold shadow-[2px_2px_0_#1F2933] dark:shadow-[2px_2px_0_#0F151C]">
              <Cpu size={18} />
            </div>
            <div>
              <div className="font-display text-[15px] font-bold flex items-center gap-2">
                <span>AEGIS Infrastructure Maintenance</span>
                <span className="font-mono text-[9px] px-1.5 py-0.5 rounded bg-slate-500/15 text-slate-600 dark:text-slate-300 border border-slate-500/30 uppercase">
                  Isolated Scope
                </span>
              </div>
              <div className="font-mono text-[10px] text-[#8A8175]">
                Server Runtime • Service Health • Software Updates
              </div>
            </div>
          </div>

          <div className="flex items-center gap-2.5">
            <button
              type="button"
              onClick={loadDiagnostics}
              className="px-2.5 py-1.5 rounded-lg border border-[#D2C9BA] dark:border-[#2C3847] bg-white dark:bg-[#1A222B] font-mono text-[11px] flex items-center gap-1.5 cursor-pointer"
            >
              <RefreshCw size={12} className={loading ? 'animate-spin' : ''} />
              <span className="hidden sm:inline">Refresh</span>
            </button>
            <button
              type="button"
              onClick={toggleTheme}
              className="w-8 h-8 flex items-center justify-center rounded-lg border border-[#D2C9BA] dark:border-[#2C3847] bg-white dark:bg-[#1A222B] cursor-pointer"
            >
              {darkMode ? <Sun size={14} className="text-[#E0A83B]" /> : <Moon size={14} className="text-[#2C6E9B]" />}
            </button>
            <UserRoleDropdown />
          </div>
        </div>
      </header>

      <main className="max-w-5xl mx-auto px-4 sm:px-6 lg:px-8 py-8 space-y-6">
        {/* Strict Operational Isolation Notice */}
        <div className="p-5 rounded-2xl bg-white dark:bg-[#1A222B] border-2 border-[#1F2933] dark:border-[#2C3847] flex items-start gap-3">
          <ShieldAlert size={20} className="text-slate-600 dark:text-slate-300 shrink-0 mt-0.5" />
          <div className="space-y-1">
            <div className="font-display text-[14px] font-bold">
              Developer Maintenance Boundary Active ({user?.email})
            </div>
            <p className="font-sans text-[12px] text-[#554D42] dark:text-[#C5BCAD] leading-relaxed">
              This account is isolated for server maintenance, dependency verification, and platform service diagnostics. Routine facility telemetry, work orders, maintenance schedules, and facility role rosters are blocked at the API and database RLS layers unless explicit cross-workspace grants are assigned in the database.
            </p>
          </div>
        </div>

        {/* Development Owner Workspace Switcher (Rendered strictly from DB-assigned grantedRoles) */}
        {(user?.grantedRoles?.length || 0) > 0 && (
          <div className="p-5 rounded-2xl bg-[#2C6E9B]/5 dark:bg-[#2C6E9B]/10 border border-[#2C6E9B]/30 space-y-3">
            <div className="flex items-center justify-between gap-2 flex-wrap">
              <div className="font-display text-[14px] font-bold text-[#1F2933] dark:text-[#FAF8F4]">
                DB-Granted Development Scopes ({user.facility_id || 'FACILITY-01'})
              </div>
              <span className="font-mono text-[10px] px-2 py-0.5 rounded bg-[#2C6E9B]/15 text-[#2C6E9B] font-bold uppercase">
                Full Dev Access Active
              </span>
            </div>
            <p className="font-mono text-[11px] text-[#554D42] dark:text-[#C5BCAD]">
              Switch directly into any authorized workspace below (also accessible anytime from the top-right account menu). Your primary developer record remains hidden from Admin rosters.
            </p>
            <div className="flex flex-wrap gap-2">
              {user.grantedRoles.map((g) => {
                const cfg = ROLES[g.role];
                const busy = switchingTo === g.role;
                return (
                  <button
                    key={g.role}
                    type="button"
                    disabled={Boolean(switchingTo)}
                    onClick={async () => {
                      setSwitchingTo(g.role);
                      try {
                        await switchActiveRole(g.role);
                      } finally {
                        setSwitchingTo(null);
                      }
                    }}
                    className="px-3.5 py-2 rounded-xl bg-white dark:bg-[#1A222B] border border-[#D2C9BA] dark:border-[#2C3847] hover:border-[#2C6E9B] font-mono text-[11px] font-bold flex items-center gap-2 cursor-pointer transition-all"
                  >
                    {busy && <Loader2 size={12} className="animate-spin text-[#2C6E9B]" />}
                    <span>Open {cfg?.name || g.role}</span>
                  </button>
                );
              })}
            </div>
          </div>
        )}

        {loading ? (
          <div className="p-10 flex items-center justify-center gap-2 font-mono text-[12px] text-[#8A8175]">
            <Loader2 size={18} className="animate-spin" />
            <span>Collecting runtime telemetry...</span>
          </div>
        ) : (
          <div className="grid sm:grid-cols-2 gap-4">
            <div className="p-5 rounded-2xl bg-white dark:bg-[#1A222B] border border-[#D2C9BA] dark:border-[#2C3847] space-y-2.5">
              <div className="flex items-center gap-2 font-mono text-[10px] uppercase font-bold text-[#8A8175]">
                <Server size={14} className="text-[#2E7D5B]" />
                <span>Service Runtime Status</span>
              </div>
              <div className="font-mono text-[18px] font-bold uppercase text-[#2E7D5B]">
                {statusData?.status || 'healthy'}
              </div>
              <div className="font-mono text-[11px] text-[#6E6558] dark:text-[#A0988A] space-y-1">
                <div>Service: <strong>{statusData?.service}</strong></div>
                <div>Python: <strong>{statusData?.runtime?.python_version || 'N/A (Static Client)'}</strong></div>
                <div>Started: <strong>{statusData?.server_started_at || 'N/A'}</strong></div>
              </div>
            </div>

            <div className="p-5 rounded-2xl bg-white dark:bg-[#1A222B] border border-[#D2C9BA] dark:border-[#2C3847] space-y-2.5">
              <div className="flex items-center gap-2 font-mono text-[10px] uppercase font-bold text-[#8A8175]">
                <Database size={14} className="text-[#2C6E9B]" />
                <span>Storage & WAL Diagnostics</span>
              </div>
              <div className="font-mono text-[18px] font-bold">
                {statusData?.database?.journal_mode ? `SQLite (${statusData.database.journal_mode.toUpperCase()})` : 'Managed Postgres'}
              </div>
              <div className="font-mono text-[11px] text-[#6E6558] dark:text-[#A0988A] space-y-1">
                <div>DB File: <strong>{statusData?.database?.file || 'Supabase Managed'}</strong></div>
                <div>Size: <strong>{statusData?.database?.size_bytes ?? 'N/A'} bytes</strong></div>
                <div>Supabase Auth Link: <strong>{statusData?.integrations?.supabase_configured ? 'Configured' : 'Off'}</strong></div>
              </div>
            </div>
          </div>
        )}

        <div className="p-5 rounded-2xl bg-white dark:bg-[#1A222B] border border-[#D2C9BA] dark:border-[#2C3847] space-y-4">
          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
            <div className="flex items-center gap-2">
              <FileCode2 size={16} className="text-[#2C6E9B]" />
              <h3 className="font-display text-[15px] font-bold">Service Integrity Verification</h3>
            </div>
            <button
              type="button"
              disabled={runningCheck}
              onClick={handleMaintenanceCheck}
              className="px-4 py-2 rounded-xl bg-[#1F2933] dark:bg-[#2C6E9B] text-white font-mono text-[11px] font-bold flex items-center gap-2 cursor-pointer disabled:opacity-50"
            >
              {runningCheck ? <Loader2 size={13} className="animate-spin" /> : <Terminal size={13} />}
              <span>Run Integrity Check</span>
            </button>
          </div>

          {checkResult && (
            <div className="p-3.5 rounded-xl bg-[#FAF8F4] dark:bg-[#141B22] border border-[#E6E0D6] dark:border-[#2C3847] font-mono text-[11px] flex items-center gap-2 text-[#2E7D5B]">
              <CheckCircle2 size={14} className="shrink-0" />
              <span>Quick Check: <strong>{checkResult.database_quick_check}</strong> ({checkResult.checked_at})</span>
            </div>
          )}
        </div>
      </main>
    </div>
  );
}
