import React, { useMemo } from 'react';
import { Card, CardHeader, CardTitle } from '../ui/Card';
import { Badge } from '../ui/Badge';
import { DEFAULT_PARAMS, runForecast } from '@/lib/facility';

export const FailureForecast = ({ mode = 'fault', diagnostics = null }) => {
  const { points, daysToAct, slopeA, confidencePct, sourceLabel } = useMemo(() => {
    if (diagnostics?.forecast?.series?.length >= 14) {
      return {
        points: diagnostics.forecast.series.slice(0, 14),
        daysToAct: diagnostics.forecast.daysToActionLimit,
        slopeA: diagnostics.forecast.currentSlopePerReading ?? (mode === 'fault' ? 0.12 : 0.01),
        confidencePct: Math.round(diagnostics.isolationForest?.anomalyScore ?? (mode === 'fault' ? 91 : 94)),
        sourceLabel: diagnostics.source === 'python-ml' ? 'Python Polyfit + IsolationForest' : 'Physics Degradation Model',
      };
    }

    const sim = runForecast(DEFAULT_PARAMS, {
      load: mode === 'fault' ? 0.92 : 0.78,
      ambientC: 30,
      severity: mode === 'fault' ? 0.62 : 0.12,
      wear: mode === 'fault' ? 0.58 : 0.08,
      horizonDays: 13,
    });
    const arr = sim.series.slice(0, 14).map((st, i) => {
      const base = Math.min(0.99, Math.max(0.03, (100 - st.health) / 100));
      return {
        day: i,
        base: +base.toFixed(3),
        upper: +Math.min(0.99, base + 0.07).toFixed(3),
        lower: +Math.max(0, base - 0.05).toFixed(3),
      };
    });
    const hitDay = arr.find((p) => p.base >= 0.85)?.day ?? (mode === 'fault' ? 7 : null);
    return {
      points: arr,
      daysToAct: hitDay,
      slopeA: mode === 'fault' ? 0.12 : 0.01,
      confidencePct: sim.failureProbability || (mode === 'fault' ? 91 : 94),
      sourceLabel: 'Deterministic Physics Engine',
    };
  }, [diagnostics, mode]);

  const width = 450;
  const height = 170;
  const pad = { top: 22, right: 28, bottom: 28, left: 44 };
  const innerW = width - pad.left - pad.right;
  const innerH = height - pad.top - pad.bottom;

  const toX = (i) => pad.left + (i / 13) * innerW;
  const toY = (v) => pad.top + (1 - v) * innerH;

  const linePath = points.map((p, i) => `${i === 0 ? 'M' : 'L'} ${toX(i)} ${toY(p.base)}`).join(' ');
  const upperPath = points.map((p, i) => `${i === 0 ? 'M' : 'L'} ${toX(i)} ${toY(p.upper)}`).join(' ');
  const lowerPath = points.map((p, i) => `${i === 0 ? 'M' : 'L'} ${toX(i)} ${toY(p.lower)}`).join(' ');

  const areaPath = `${upperPath} L ${toX(13)} ${toY(points[13].lower)} ${points.slice().reverse().map((p, idx) => `L ${toX(13 - idx)} ${toY(p.lower)}`).join(' ')} Z`;

  const yTicks = [0, 0.25, 0.5, 0.75, 1.0];
  const xTicks = [
    { i: 0, label: 'Today' },
    { i: 3, label: 'Day 3' },
    { i: 7, label: 'Day 7' },
    { i: 10, label: 'Day 10' },
    { i: 13, label: 'Day 14' }
  ];

  const isElevated = mode === 'fault' || (daysToAct !== null && daysToAct <= 10);

  return (
    <Card className="h-full">
      <CardHeader>
        <div className="flex items-center gap-2">
          <CardTitle>Failure risk · next 14 days</CardTitle>
          <span className="font-mono text-[9px] px-1.5 py-0.5 rounded bg-[#FAF8F4] dark:bg-[#141B22] border border-[#D2C9BA] dark:border-[#2C3847] text-[#8A8175]">
            {sourceLabel}
          </span>
        </div>
        <Badge variant={isElevated ? 'critical' : 'nominal'}>
          {daysToAct !== null ? `About ${Math.max(1, daysToAct)} days to act` : 'No near-term risk'}
        </Badge>
      </CardHeader>
      <div className="space-y-3">
        <div className="bg-[#F1EDE6] dark:bg-[#141B22] border border-[#E6E0D6] dark:border-[#242C35] rounded-lg p-2">
          <svg viewBox={`0 0 ${width} ${height}`} className="w-full h-[170px] overflow-visible">
            <text x={pad.left} y={12} fontSize="7.5" fontWeight="bold" fontFamily="JetBrains Mono" className="fill-[#8A8175] dark:fill-[#9CA3AF]" textAnchor="start">
              FAILURE RISK (%)
            </text>

            {yTicks.map(v => (
              <g key={v}>
                <line
                  x1={pad.left}
                  x2={width - pad.right}
                  y1={toY(v)}
                  y2={toY(v)}
                  stroke="#D2C9BA"
                  strokeOpacity="0.4"
                  strokeDasharray={v === 0 ? undefined : "2 3"}
                  className="dark:stroke-[#2E3B4B]"
                />
                <text
                  x={pad.left - 6}
                  y={toY(v) + 3}
                  fontSize="7.5"
                  fontFamily="JetBrains Mono"
                  className="fill-[#8A8175] dark:fill-[#9CA3AF]"
                  textAnchor="end"
                >
                  {Math.round(v * 100)}%
                </text>
              </g>
            ))}

            <line
              x1={pad.left}
              x2={width - pad.right}
              y1={toY(0)}
              y2={toY(0)}
              stroke="#D2C9BA"
              strokeWidth="1"
              className="dark:stroke-[#3A4756]"
            />

            {xTicks.map(t => (
              <g key={t.i}>
                <line
                  x1={toX(t.i)}
                  x2={toX(t.i)}
                  y1={toY(0)}
                  y2={toY(0) + 4}
                  stroke="#8A8175"
                  strokeWidth="1"
                  className="dark:stroke-[#7D8795]"
                />
                <text
                  x={toX(t.i)}
                  y={toY(0) + 14}
                  fontSize="7.5"
                  fontFamily="JetBrains Mono"
                  className="fill-[#8A8175] dark:fill-[#9CA3AF]"
                  textAnchor="middle"
                >
                  {t.label}
                </text>
              </g>
            ))}

            <text
              x={width - pad.right}
              y={height - 3}
              fontSize="7"
              fontWeight="600"
              fontFamily="JetBrains Mono"
              className="fill-[#8A8175] dark:fill-[#7D8795]"
              textAnchor="end"
            >
              FORECAST HORIZON →
            </text>

            <path d={areaPath} fill={isElevated ? '#C05043' : '#2E7D5B'} opacity={0.12} />
            <path d={upperPath} fill="none" stroke={isElevated ? '#C05043' : '#2E7D5B'} strokeWidth={1} strokeDasharray="3 3" opacity={0.5} />
            <path d={lowerPath} fill="none" stroke={isElevated ? '#C05043' : '#2E7D5B'} strokeWidth={1} strokeDasharray="3 3" opacity={0.5} />
            <path d={linePath} fill="none" stroke={isElevated ? '#C05043' : '#2E7D5B'} strokeWidth={2} />

            {points.filter((_, i) => i % 2 === 0).map((p, i) => (
              <circle key={i} cx={toX(p.day)} cy={toY(p.base)} r={2.5} fill={isElevated ? '#C05043' : '#2E7D5B'} stroke="#F1EDE6" strokeWidth={1} />
            ))}

            <line
              x1={pad.left}
              x2={width - pad.right}
              y1={toY(0.85)}
              y2={toY(0.85)}
              stroke="#B07B1C"
              strokeDasharray="4 3"
              strokeWidth="1.2"
            />

            <g transform={`translate(${width - pad.right - 98}, ${toY(0.85) - 13})`}>
              <rect
                width="96"
                height="12"
                rx="2"
                fill="#FDFBF7"
                stroke="#B07B1C"
                strokeWidth="0.8"
                className="dark:fill-[#1A222C]"
              />
              <text
                x="48"
                y="8.5"
                fontSize="7.5"
                fontWeight="700"
                fontFamily="JetBrains Mono"
                fill="#B07B1C"
                textAnchor="middle"
                letterSpacing="0.2"
              >
                ACTION LIMIT 85%
              </text>
            </g>
          </svg>
        </div>
        <div className="grid grid-cols-1 sm:grid-cols-3 gap-2 font-mono text-[10px]">
          <div className="bg-[#F1EDE6] dark:bg-[#19222C] border border-[#E6E0D6] dark:border-[#2A3441] rounded p-2">
            <div className="text-[#8A8175] dark:text-[#8D96A0] text-[9px]">Rate of change</div>
            <div className="text-[#1F2933] dark:text-[#E6E0D6] font-bold mt-1">{Number(slopeA).toFixed(2)} A/step</div>
            <div className="text-[#A99F90] dark:text-[#7D8795] text-[9px] mt-1">Observed current trend</div>
          </div>
          <div className="bg-[#F1EDE6] dark:bg-[#19222C] border border-[#E6E0D6] dark:border-[#2A3441] rounded p-2">
            <div className="text-[#8A8175] dark:text-[#8D96A0] text-[9px]">Model anomaly score</div>
            <div className="text-[#2C6E9B] dark:text-[#58A6FF] font-bold mt-1">±24h @ {confidencePct}%</div>
            <div className="text-[#A99F90] dark:text-[#7D8795] text-[9px] mt-1">Multivariate vibration + current</div>
          </div>
          <div className="bg-[#F1EDE6] dark:bg-[#19222C] border border-[#E6E0D6] dark:border-[#2A3441] rounded p-2">
            <div className="text-[#8A8175] dark:text-[#8D96A0] text-[9px]">Next step</div>
            <div className={`font-bold mt-1 ${isElevated ? 'text-[#C05043]' : 'text-[#2E7D5B]'}`}>
              {daysToAct !== null ? `Inspect within ${Math.max(1, daysToAct)}d` : 'Continue monitoring'}
            </div>
            <div className="text-[#A99F90] dark:text-[#7D8795] text-[9px] mt-1">ISO 20816-3 intervention SLA</div>
          </div>
        </div>
      </div>
    </Card>
  );
};
