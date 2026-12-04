import React from 'react';
import { Card, CardHeader, CardTitle } from '../ui/Card';
import { Badge } from '../ui/Badge';
import { Button } from '../ui/Button';
import { Clock, Check, Wrench, FileText, CalendarDays, Lock, Play, CheckCircle2 } from 'lucide-react';
import { useAuth } from '../../context/AuthContext';
import { BASELINE_WORK_ORDERS } from '@/lib/cmms';

export const WorkOrderHistory = React.memo(({
  workOrders = [],
  onExport,
  onClear,
  onUpdateStatus,
  syncSource = 'local',
  onOpenCalendar
}) => {
  const { user } = useAuth();
  const role = user?.role || 'manager';
  const canMutate = role === 'technician' || role === 'manager';

  // Deduplicate seeded baseline with live workOrders, prioritizing persisted state
  const byId = new Map();
  for (const base of BASELINE_WORK_ORDERS) {
    byId.set(String(base.id), {
      id: String(base.id),
      asset: base.asset,
      title: base.diagnosis,
      status: base.status,
      date: base.created_at ? String(base.created_at).split('T')[0] : '2026-09-08',
      tech: base.assigned_to || 'J. Rivera',
    });
  }
  for (const wo of workOrders) {
    byId.set(String(wo.id), {
      id: String(wo.id),
      asset: wo.asset,
      title: wo.diagnosis || wo.title || (wo.asset === 'AHU-03' ? 'Bearing degradation — outer race' : 'Strainer clogging'),
      status: wo.status || 'dispatched',
      date: wo.created ? new Date(wo.created).toLocaleDateString() : (wo.created_at ? String(wo.created_at).split('T')[0] : new Date().toISOString().split('T')[0]),
      tech: wo.assigned_to || wo.tech || 'J. Rivera',
    });
  }
  const history = Array.from(byId.values()).sort((a, b) => Number(b.id) - Number(a.id) || String(b.id).localeCompare(String(a.id)));
  const hasDispatched = history.some(w => w.status === 'dispatched');

  return (
    <Card>
      <CardHeader>
        <div className="flex items-center gap-2">
          <CardTitle>Maintenance work orders</CardTitle>
          <span className="font-mono text-[9px] px-1.5 py-0.5 rounded bg-[#FAF8F4] dark:bg-[#141B22] border border-[#D2C9BA] dark:border-[#2C3847] text-[#8A8175] uppercase">
            {syncSource === 'supabase' ? 'Cloud Synced' : syncSource === 'backend' ? 'Backend DB' : 'Offline Cache'}
          </span>
        </div>
        <div className="flex gap-1.5 items-center flex-wrap">
          <Badge variant="neutral">{history.length} Total</Badge>
          <Button variant="secondary" size="xs" onClick={() => onExport('json')}><FileText size={10} className="mr-1" /> Export list</Button>
          {onOpenCalendar && role === 'manager' && (
            <Button variant="outline" size="xs" onClick={onOpenCalendar} className="border-[#2C6E9B] text-[#2C6E9B] hover:bg-[#2C6E9B] hover:text-white">
              <CalendarDays size={10} className="mr-1" /> PM Calendar
            </Button>
          )}
          {role === 'auditor' ? (
            <span className="font-mono text-[9px] text-[#B07B1C] bg-[#B07B1C]/10 px-2 py-0.5 rounded border border-[#B07B1C]/20 font-bold flex items-center gap-1">
              <Lock size={9} /> Ledger Immutable
            </span>
          ) : (
            hasDispatched && onClear && role === 'manager' && (
              <Button variant="ghost" size="xs" onClick={onClear} title="Clear dispatched work orders">Clear Dispatched</Button>
            )
          )}
        </div>
      </CardHeader>
      <div className="space-y-2 max-h-[320px] overflow-y-auto pr-1">
        {history.map((wo) => (
          <div key={wo.id} className="flex items-center gap-3 p-2.5 bg-[#F1EDE6] dark:bg-[#141B22] border border-[#E6E0D6] dark:border-[#2C3847] rounded-lg hover:border-[#D2C9BA] transition-colors">
            <div className={`w-7 h-7 rounded-md flex items-center justify-center border shrink-0 ${wo.status === 'completed' ? 'bg-[#2E7D5B]/10 border-[#2E7D5B]/20 text-[#2E7D5B]' : wo.status === 'in_progress' ? 'bg-[#B07B1C]/10 border-[#B07B1C]/20 text-[#B07B1C]' : 'bg-[#2C6E9B]/10 border-[#2C6E9B]/20 text-[#2C6E9B]'}`}>
              {wo.status === 'completed' ? <Check size={12} /> : wo.status === 'in_progress' ? <Clock size={12} /> : <Wrench size={12} />}
            </div>
            <div className="flex-1 min-w-0">
              <div className="flex items-center gap-2">
                <span className="font-mono text-[11px] font-bold text-[#1F2933] dark:text-[#FAF8F4]">#{wo.id}</span>
                <span className="font-mono text-[10px] text-[#6E6558] dark:text-[#A0988A]">{wo.asset}</span>
                <Badge variant={wo.status === 'completed' ? 'nominal' : wo.status === 'in_progress' ? 'attention' : 'info'}>{wo.status}</Badge>
              </div>
              <div className="font-mono text-[11px] text-[#3E4650] dark:text-[#C5BCAD] truncate mt-0.5">{wo.title}</div>
              <div className="font-mono text-[9px] text-[#8A8175] mt-0.5">{wo.date} • {wo.tech}</div>
            </div>
            {canMutate && onUpdateStatus && wo.status !== 'completed' && (
              <div className="flex items-center gap-1 shrink-0">
                {wo.status === 'dispatched' && (
                  <Button
                    variant="secondary"
                    size="xs"
                    onClick={() => onUpdateStatus(wo.id, 'in_progress')}
                    title="Start work order"
                  >
                    <Play size={10} className="mr-1" /> Start
                  </Button>
                )}
                <Button
                  variant="teal"
                  size="xs"
                  onClick={() => onUpdateStatus(wo.id, 'completed')}
                  title="Mark completed"
                >
                  <CheckCircle2 size={10} className="mr-1" /> Complete
                </Button>
              </div>
            )}
          </div>
        ))}
      </div>
    </Card>
  );
});
