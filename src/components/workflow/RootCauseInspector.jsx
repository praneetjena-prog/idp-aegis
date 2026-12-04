import React from 'react';
import { Card, CardHeader, CardTitle } from '../ui/Card';
import { Badge } from '../ui/Badge';
import { GitBranch, Eye, AlertTriangle, Network } from 'lucide-react';
import { ASSET_REGISTRY } from '../asset/AssetQrModal';

export const RootCauseInspector = ({ mode = 'fault', liveValues = null, diagnostics = null }) => {
  const vib = liveValues?.vib != null ? Number(liveValues.vib) : (mode === 'fault' ? 6.8 : 1.5);
  const cur = liveValues?.cur != null ? Number(liveValues.cur) : (mode === 'fault' ? 17.6 : 13.8);
  const temp = liveValues?.temp != null ? Number(liveValues.temp) : (mode === 'fault' ? 71.8 : 41.0);
  const anomalyScore = diagnostics?.isolationForest?.anomalyScore ?? (mode === 'fault' ? 91 : 12);
  const domFreq = diagnostics?.latest?.dominant_freq_hz;
  const crestFactor = diagnostics?.latest?.crest_factor;
  const ashraeFlags = diagnostics?.ashrae36?.flags || [];

  const ahuAsset = ASSET_REGISTRY['ahu-03'];
  const downstreamVav = ASSET_REGISTRY['vav-4b'];
  const upstreamChiller = ASSET_REGISTRY['chiller-01'];

  const isFault = vib >= 2.8 || mode === 'fault';
  const vibPctDelta = Math.round(((vib / 2.5) - 1) * 100);
  const curPctDelta = Math.round(((cur / 14.2) - 1) * 100);

  return (
    <Card className="border-[#2C6E9B]/20">
      <CardHeader>
        <CardTitle>Root Cause Inspector • Explainable AI • Semantic Topology</CardTitle>
        <Badge variant="info">
          {diagnostics?.source === 'python-ml' ? 'Live Python IsolationForest' : 'Physics + Brick Topology'}
        </Badge>
      </CardHeader>
      <div className="grid md:grid-cols-12 gap-4">
        <div className="md:col-span-5 space-y-3">
          <div className="bg-[#F1EDE6] dark:bg-[#141B22] border border-[#E6E0D6] dark:border-[#2C3847] rounded-lg p-3">
            <div className="flex items-center gap-2 mb-2">
              <Eye size={12} className="text-[#2C6E9B]" />
              <span className="font-mono text-[10px] uppercase tracking-wider text-[#6E6558] dark:text-[#A0988A]">
                Multivariate Correlation Chain
              </span>
            </div>
            <div className="space-y-2">
              <div className="flex items-center gap-2 font-mono text-[11px]">
                <div className="w-6 h-6 rounded bg-[#C05043]/10 border border-[#C05043]/20 flex items-center justify-center text-[#C05043]">1</div>
                <span className="text-[#3E4650] dark:text-[#FAF8F4]">Vibration RMS</span>
                <span className="text-[#C05043] font-bold">
                  {vib} mm/s ({vibPctDelta >= 0 ? `+${vibPctDelta}%` : `${vibPctDelta}%`})
                </span>
                <span className="text-[#8A8175] text-[10px]">MPU6050</span>
              </div>
              <div className="ml-3 w-px h-4 bg-[#E6E0D6] dark:bg-[#2C3847]" />
              <div className="flex items-center gap-2 font-mono text-[11px]">
                <div className="w-6 h-6 rounded bg-[#B07B1C]/10 border border-[#B07B1C]/20 flex items-center justify-center text-[#B07B1C]">2</div>
                <span className="text-[#3E4650] dark:text-[#FAF8F4]">Current Draw</span>
                <span className="text-[#B07B1C] font-bold">
                  {cur} A ({curPctDelta >= 0 ? `+${curPctDelta}%` : `${curPctDelta}%`})
                </span>
                <span className="text-[#8A8175] text-[10px]">ACS712</span>
              </div>
              <div className="ml-3 w-px h-4 bg-[#E6E0D6] dark:bg-[#2C3847]" />
              <div className="flex items-center gap-2 font-mono text-[11px]">
                <div className="w-6 h-6 rounded bg-[#2C6E9B]/10 border border-[#2C6E9B]/20 flex items-center justify-center text-[#2C6E9B]">3</div>
                <span className="text-[#3E4650] dark:text-[#FAF8F4]">Bearing Temp</span>
                <span className="text-[#2C6E9B] font-bold">{temp}°C</span>
                <span className="text-[#8A8175] text-[10px]">DHT22</span>
              </div>
            </div>
            <div className={`mt-3 p-2 rounded border font-mono text-[11px] ${
              isFault
                ? 'bg-[#C05043]/5 border-[#C05043]/20 text-[#C05043]'
                : 'bg-[#2E7D5B]/5 border-[#2E7D5B]/20 text-[#2E7D5B]'
            }`}>
              {isFault
                ? `→ Bearing Drag & Spall (${anomalyScore}% anomaly score)${domFreq ? ` • FFT ${domFreq} Hz` : ''}${crestFactor ? ` • CF ${crestFactor}` : ''}`
                : `→ Balanced Rotation (${anomalyScore}% risk) • Within ISO 20816-3 limits`}
            </div>
          </div>

          <div className="grid grid-cols-2 gap-2">
            <div className="bg-[#F1EDE6] dark:bg-[#141B22] border border-[#E6E0D6] dark:border-[#2C3847] rounded-lg p-2.5">
              <div className="font-mono text-[9px] uppercase text-[#8A8175]">Model Stack</div>
              <div className="font-mono text-[11px] text-[#1F2933] dark:text-[#FAF8F4] mt-1">IsolationForest + FFT</div>
              <div className="font-mono text-[9px] text-[#A99F90] mt-1">
                {diagnostics?.ashrae36?.operatingState || 'ASHRAE G36 Active'}
              </div>
            </div>
            <div className="bg-[#F1EDE6] dark:bg-[#141B22] border border-[#E6E0D6] dark:border-[#2C3847] rounded-lg p-2.5">
              <div className="font-mono text-[9px] uppercase text-[#8A8175]">Haystack Class</div>
              <div className="font-mono text-[11px] text-[#2E7D5B] mt-1 truncate">{ahuAsset?.brickClass}</div>
              <div className="font-mono text-[9px] text-[#A99F90] mt-1 truncate">
                #{ahuAsset?.haystackTags?.slice(0, 4).join(' #')}
              </div>
            </div>
          </div>
        </div>

        <div className="md:col-span-7 space-y-3">
          <div className="bg-[#F1EDE6] dark:bg-[#141B22] border border-[#E6E0D6] dark:border-[#2C3847] rounded-lg p-3">
            <div className="flex items-center justify-between gap-2 mb-3">
              <div className="flex items-center gap-2">
                <GitBranch size={12} className="text-[#2F8A7E]" />
                <span className="font-mono text-[10px] uppercase tracking-wider text-[#6E6558] dark:text-[#A0988A]">
                  Brick / Haystack Upstream–Downstream Fault Propagation
                </span>
              </div>
              <Badge variant="neutral">AHU-03 → VAV-BOX-4B</Badge>
            </div>
            <div className="relative">
              <svg viewBox="0 0 360 120" className="w-full h-[120px]">
                <rect x="10" y="10" width="90" height="30" rx="6" fill="#E6E0D6" stroke="#D2C9BA" />
                <text x="55" y="24" textAnchor="middle" fontSize="8.5" fontFamily="JetBrains Mono" fill="#3E4650">{upstreamChiller.code}</text>
                <text x="55" y="34" textAnchor="middle" fontSize="7" fontFamily="JetBrains Mono" fill="#2E7D5B">#chiller feeds</text>

                <rect x="130" y="10" width="95" height="30" rx="6" fill="#C05043" fillOpacity="0.1" stroke="#C05043" strokeOpacity="0.35" />
                <text x="177" y="23" textAnchor="middle" fontSize="8.5" fontFamily="JetBrains Mono" fontWeight="bold" fill="#C05043">{ahuAsset.code}</text>
                <text x="177" y="33" textAnchor="middle" fontSize="7" fontFamily="JetBrains Mono" fill="#B07B1C">6205 Outer Race</text>

                <rect x="255" y="10" width="95" height="30" rx="6" fill="#B07B1C" fillOpacity="0.12" stroke="#B07B1C" strokeOpacity="0.35" />
                <text x="302" y="23" textAnchor="middle" fontSize="8.5" fontFamily="JetBrains Mono" fontWeight="bold" fill="#B07B1C">{downstreamVav.code}</text>
                <text x="302" y="33" textAnchor="middle" fontSize="7" fontFamily="JetBrains Mono" fill="#8A8175">
                  {isFault ? 'Downstream CFM Risk' : 'Nominal Static Pressure'}
                </text>

                <line x1="100" y1="25" x2="130" y2="25" stroke="#6E6558" strokeWidth="1" />
                <line x1="225" y1="25" x2="255" y2="25" stroke={isFault ? '#C05043' : '#6E6558'} strokeWidth="1.2" strokeDasharray={isFault ? '3 2' : undefined} />

                <rect x="10" y="70" width="85" height="24" rx="5" fill="#2C6E9B" fillOpacity="0.1" stroke="#2C6E9B" strokeOpacity="0.3" />
                <text x="52" y="85" textAnchor="middle" fontSize="8" fontFamily="JetBrains Mono" fill="#2C6E9B">Vib {vib} mm/s</text>

                <rect x="115" y="70" width="95" height="24" rx="5" fill="#B07B1C" fillOpacity="0.1" stroke="#B07B1C" strokeOpacity="0.3" />
                <text x="162" y="85" textAnchor="middle" fontSize="8" fontFamily="JetBrains Mono" fill="#B07B1C">Current {cur} A</text>

                <rect x="230" y="70" width="110" height="24" rx="5" fill="#2F8A7E" fillOpacity="0.1" stroke="#2F8A7E" strokeOpacity="0.3" />
                <text x="285" y="85" textAnchor="middle" fontSize="8" fontFamily="JetBrains Mono" fill="#2F8A7E">
                  {crestFactor ? `Crest ${crestFactor}` : `Temp ${temp}°C`}
                </text>

                <line x1="52" y1="70" x2="155" y2="40" stroke="#D2C9BA" strokeDasharray="3 2" />
                <line x1="162" y1="70" x2="177" y2="40" stroke="#D2C9BA" strokeDasharray="3 2" />
                <line x1="285" y1="70" x2="195" y2="40" stroke="#D2C9BA" strokeDasharray="3 2" />
              </svg>
            </div>
            <div className="mt-2 font-mono text-[10px] text-[#8A8175] flex items-center gap-1.5">
              <Network size={12} className="text-[#2C6E9B] shrink-0" />
              <span>
                Upstream fan slip on <strong>AHU-03</strong> propagates static-pressure starving downstream to <strong>VAV-BOX-4B</strong>. Inspect upstream supply fan before re-zeroing downstream VAV damper.
              </span>
            </div>
          </div>

          <div className="bg-[#B07B1C]/5 border border-[#B07B1C]/20 rounded-lg p-2.5 flex gap-2">
            <AlertTriangle size={14} className="text-[#B07B1C] shrink-0 mt-0.5" />
            <div className="font-mono text-[10px] leading-relaxed text-[#3E4650] dark:text-[#C5BCAD]">
              <span className="text-[#B07B1C] font-bold">ASHRAE G36 State-Aware AFDD:</span>{' '}
              {ashraeFlags.length > 0
                ? ashraeFlags.join(' • ')
                : 'Evaluates motor current draw, thermal rise, and vibration frequency together while equipment is actively running—preventing false positives during scheduled standby.'}
            </div>
          </div>
        </div>
      </div>
    </Card>
  );
};
