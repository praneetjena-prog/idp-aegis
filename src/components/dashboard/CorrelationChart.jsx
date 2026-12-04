import React, { useMemo } from 'react';
import { Card, CardHeader, CardTitle } from '../ui/Card';
import { Badge } from '../ui/Badge';
import { computePearsonCorrelation } from '@/lib/diagnostics';
import { DEFAULT_PARAMS, simulateState } from '@/lib/facility';

export const CorrelationChart = ({ mode = 'fault', diagnostics = null }) => {
  const { data, pearsonR, slope, intercept, sourceLabel } = useMemo(() => {
    if (diagnostics?.correlation?.points?.length >= 2) {
      return {
        data: diagnostics.correlation.points,
        pearsonR: diagnostics.correlation.pearsonR ?? 0,
        slope: diagnostics.correlation.slope ?? 0,
        intercept: diagnostics.correlation.intercept ?? 14,
        sourceLabel: diagnostics.source === 'python-ml' ? 'NumPy Pearson + IsolationForest' : 'Physics Scatter Model',
      };
    }

    // Deterministic physics wear curve fallback when rendered standalone
    const pts = [];
    for (let i = 0; i < 18; i++) {
      const wear = mode === 'fault' ? 0.05 + (i / 17) * 0.55 : 0.03 + (i % 6) * 0.012;
      const load = 0.72 + (i % 5) * 0.06;
      const st = simulateState(DEFAULT_PARAMS, { load, ambientC: 30, wear });
      pts.push({ vib: st.vibration, cur: st.current, status: st.vibration > 2.5 ? 'Alert' : 'Normal' });
    }
    const stats = computePearsonCorrelation(pts);
    return {
      data: pts,
      ...stats,
      sourceLabel: 'Physics Scatter Model',
    };
  }, [diagnostics, mode]);

  const width = 360;
  const height = 200;
  const pad = { top: 20, right: 20, bottom: 30, left: 40 };
  const innerW = width - pad.left - pad.right;
  const innerH = height - pad.top - pad.bottom;

  const maxVib = 9;
  const minCur = 12;
  const maxCur = 20;
  const toX = (v) => pad.left + (Math.min(maxVib, Math.max(0, v)) / maxVib) * innerW;
  const toY = (c) => pad.top + innerH - ((Math.min(maxCur, Math.max(minCur, c)) - minCur) / (maxCur - minCur)) * innerH;

  const strongCorr = Math.abs(pearsonR) >= 0.55;
  const x1 = 1.0;
  const x2 = 8.0;
  const y1 = slope * x1 + intercept;
  const y2 = slope * x2 + intercept;

  return (
    <Card>
      <CardHeader>
        <div className="flex items-center gap-2">
          <CardTitle>Cross-System Correlation • Vibration vs Current</CardTitle>
          <span className="font-mono text-[9px] px-1.5 py-0.5 rounded bg-[#FAF8F4] dark:bg-[#141B22] border border-[#D2C9BA] dark:border-[#2C3847] text-[#8A8175]">
            {sourceLabel}
          </span>
        </div>
        <Badge variant={strongCorr ? 'critical' : 'nominal'}>
          {strongCorr ? `Correlated (r=${pearsonR})` : `Nominal (r=${pearsonR})`}
        </Badge>
      </CardHeader>
      <div className="bg-[#F1EDE6] dark:bg-[#141B22] border border-[#E6E0D6] dark:border-[#2C3847] rounded-lg p-2">
        <svg viewBox={`0 0 ${width} ${height}`} className="w-full h-[200px]">
          {[0, 2, 4, 6, 8].map(v => (
            <line key={`v${v}`} x1={toX(v)} x2={toX(v)} y1={pad.top} y2={pad.top + innerH} stroke="#E6E0D6" strokeDasharray="2 3" opacity={0.5} />
          ))}
          {[14, 16, 18, 20].map(c => (
            <line key={`c${c}`} x1={pad.left} x2={pad.left + innerW} y1={toY(c)} y2={toY(c)} stroke="#E6E0D6" strokeDasharray="2 3" opacity={0.5} />
          ))}
          <rect x={toX(0)} y={toY(15.2)} width={toX(2.8) - toX(0)} height={toY(13.2) - toY(15.2)} fill="#2E7D5B" opacity={0.08} />
          <text x={toX(0) + 4} y={toY(15.2) - 4} fontSize="7" fontFamily="JetBrains Mono" fill="#2E7D5B">ISO ZONE A/B ENVELOPE</text>

          {(mode === 'fault' || strongCorr) && (
            <>
              <rect x={toX(2.8)} y={toY(20)} width={toX(9) - toX(2.8)} height={toY(15.5) - toY(20)} fill="#C05043" opacity={0.08} />
              <text x={toX(2.9) + 4} y={toY(20) + 8} fontSize="7" fontFamily="JetBrains Mono" fill="#C05043">ISO ZONE C/D • Mechanical Drag</text>
            </>
          )}

          {data.map((d, i) => (
            <circle
              key={i}
              cx={toX(d.vib)}
              cy={toY(d.cur)}
              r={3}
              fill={d.vib > 2.8 ? '#C05043' : '#2C6E9B'}
              opacity={0.85}
              stroke="#F1EDE6"
              strokeWidth={0.5}
            />
          ))}

          {Math.abs(slope) > 0.01 && (
            <line x1={toX(x1)} y1={toY(y1)} x2={toX(x2)} y2={toY(y2)} stroke="#B07B1C" strokeWidth={1.5} strokeDasharray="4 3" opacity={0.7} />
          )}

          <text x={width / 2} y={height - 4} textAnchor="middle" fontSize="9" fontFamily="JetBrains Mono" fill="#8A8175">VIBRATION mm/s • MPU6050 FFT</text>
          <text x={10} y={height / 2} textAnchor="middle" fontSize="9" fontFamily="JetBrains Mono" fill="#8A8175" transform={`rotate(-90 10 ${height / 2})`}>CURRENT A • ACS712</text>
        </svg>
      </div>
      <div className="mt-2 font-mono text-[10px] text-[#8A8175] leading-relaxed">
        {strongCorr ? (
          <span className="text-[#B07B1C]">
            Strong positive correlation (Pearson r={pearsonR}, slope={slope} A/mm·s⁻¹): rising mechanical vibration directly elevates motor current drag.
          </span>
        ) : (
          <span>
            Low coupling (Pearson r={pearsonR}): operating within nominal ASHRAE 36 / ISO 20816-3 boundaries across {data.length} samples.
          </span>
        )}
      </div>
    </Card>
  );
};
