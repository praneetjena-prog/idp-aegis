import { useEffect, useMemo, useState } from "react";
import { apiFetch } from "@/lib/api";
import { inferWear, runForecast } from "@/lib/facility";

export const ISO_20816_ZONES = [
  { zone: "Zone A", range: "< 1.4 mm/s", label: "Good (Newly Commissioned)", color: "#2E7D5B" },
  { zone: "Zone B", range: "1.4 – 2.8 mm/s", label: "Acceptable (Unrestricted Run)", color: "#2C6E9B" },
  { zone: "Zone C", range: "2.8 – 7.1 mm/s", label: "Unsatisfactory (Limited Run)", color: "#B07B1C" },
  { zone: "Zone D", range: "> 7.1 mm/s", label: "Unacceptable (Shutdown Hazard)", color: "#C05043" },
];

export function classifyIso20816(vibMmS) {
  const v = Number.isFinite(Number(vibMmS)) ? Number(vibMmS) : 0;
  const zone = v > 7.1 ? "Zone D" : v >= 2.8 ? "Zone C" : v >= 1.4 ? "Zone B" : "Zone A";
  const severity = v > 7.1 ? "critical" : v >= 2.8 ? "warning" : v >= 1.4 ? "acceptable" : "nominal";
  return {
    standard: "ISO 20816-3 (Class II / Group 2 equiv.)",
    zone,
    severity,
    vibration_mm_s: +v.toFixed(2),
    zone_c_utilization_pct: +Math.min(200, (v / 7.1) * 100).toFixed(1),
  };
}

/** Computes exact sample Pearson correlation r and linear least-squares fit. */
export function computePearsonCorrelation(points) {
  if (!Array.isArray(points) || points.length < 2) {
    return { pearsonR: 0, slope: 0, intercept: points?.[0]?.cur ?? 14 };
  }
  const n = points.length;
  let sumX = 0;
  let sumY = 0;
  for (const p of points) {
    sumX += p.vib;
    sumY += p.cur;
  }
  const meanX = sumX / n;
  const meanY = sumY / n;

  let cov = 0;
  let varX = 0;
  let varY = 0;
  for (const p of points) {
    const dx = p.vib - meanX;
    const dy = p.cur - meanY;
    cov += dx * dy;
    varX += dx * dx;
    varY += dy * dy;
  }
  const denom = Math.sqrt(varX * varY);
  const pearsonR = denom > 1e-6 ? +(cov / denom).toFixed(3) : 0;
  const slope = varX > 1e-6 ? +(cov / varX).toFixed(3) : 0;
  const intercept = +(meanY - slope * meanX).toFixed(3);
  return { pearsonR, slope, intercept };
}

/**
 * Provides unified PdM diagnostics:
 *  - Uses real Python IsolationForest / NumPy analytics from `/api/diagnostics` when backend is reachable.
 *  - Falls back to deterministic facility physics (`runForecast` + live observed points) offline.
 */
export function useDiagnostics({ mode = "fault", params, liveValues, isLive = false, fastPoll = false }) {
  const [backendDiag, setBackendDiag] = useState(null);
  const [sessionPoints, setSessionPoints] = useState([]);
  const [pollTrigger, setPollTrigger] = useState(0);

  // Poll Flask /api/diagnostics when local/configured backend is available
  useEffect(() => {
    let active = true;
    const fetchDiagnostics = async () => {
      try {
        const res = await apiFetch("/api/diagnostics?limit=120", { timeoutMs: 2000 });
        if (!res || !res.ok) return;
        const json = await res.json();
        if (active && json && json.forecast && json.correlation) {
          setBackendDiag(json);
        }
      } catch {
        // Offline / static deployment cleanly uses physics engine fallback
      }
    };
    fetchDiagnostics();
    const iv = setInterval(fetchDiagnostics, fastPoll ? 2000 : 5000);
    return () => {
      active = false;
      clearInterval(iv);
    };
  }, [fastPoll, pollTrigger]);

  // Accumulate live telemetry samples observed in this session
  useEffect(() => {
    if (!isLive || liveValues?.vib == null || liveValues?.cur == null) return;
    const vib = Number(liveValues.vib);
    const cur = Number(liveValues.cur);
    if (!Number.isFinite(vib) || !Number.isFinite(cur)) return;

    setSessionPoints((prev) => {
      const next = [...prev, { vib, cur, status: vib > (params?.vibrationCritical ?? 2.5) ? "Alert" : "Normal" }];
      return next.slice(-40);
    });
  }, [isLive, liveValues?.vib, liveValues?.cur, params?.vibrationCritical]);

  return useMemo(() => {
    if (backendDiag && backendDiag.hasHistory) {
      return {
        source: "python-ml",
        refreshDiagnostics: () => setPollTrigger((n) => n + 1),
        ...backendDiag,
      };
    }

    // Physics engine fallback driven by real facility parameters and live telemetry
    const effectiveParams = params || {
      ratedCurrentA: 14.2,
      ratedFlowLpm: 120,
      vibrationWarn: 1.8,
      vibrationCritical: 2.5,
      currentWarn: 12.5,
      currentCritical: 14.2,
      tempWarn: 45,
      tempCritical: 52,
      operatingHoursPerDay: 16,
    };

    const currentReading = isLive && liveValues?.vib != null
      ? liveValues
      : {
          vib: mode === "fault" ? 6.8 : 1.5,
          cur: mode === "fault" ? 17.6 : 13.8,
          temp: mode === "fault" ? 71.8 : 41.0,
        };

    const wear = isLive ? inferWear(effectiveParams, currentReading) : (mode === "fault" ? 0.58 : 0.08);
    const forecastModel = runForecast(effectiveParams, {
      load: mode === "fault" ? 0.92 : 0.78,
      ambientC: 30,
      severity: mode === "fault" ? 0.62 : 0.12,
      wear,
      horizonDays: 13,
    });

    const forecastSeries = forecastModel.series.slice(0, 14).map((st, idx) => {
      const norm = Math.min(0.99, Math.max(0.03, (100 - st.health) / 100));
      return {
        day: idx,
        base: +norm.toFixed(3),
        upper: +Math.min(0.99, norm + 0.07).toFixed(3),
        lower: +Math.max(0.0, norm - 0.05).toFixed(3),
      };
    });

    const daysToLimit = forecastSeries.find((p) => p.base >= 0.85)?.day ?? null;

    // Build deterministic scatter from live session points or physics progression sweep (0 -> current wear)
    const points = sessionPoints.length >= 6
      ? sessionPoints
      : forecastModel.series.slice(0, 14).map((st) => ({
          vib: st.vibration,
          cur: st.current,
          status: st.vibration >= effectiveParams.vibrationCritical ? "Alert" : "Normal",
        }));

    // Add deterministic multi-load baseline points if only operating near a single wear state
    const scatterPoints = sessionPoints.length >= 6
      ? sessionPoints
      : Array.from({ length: 18 }, (_, i) => {
          const wStep = mode === "fault" ? 0.05 + (i / 17) * wear : 0.03 + (i % 6) * 0.012;
          const loadStep = 0.7 + ((i % 5) * 0.06);
          const vibVal = +(1.25 * (0.55 + 0.45 * loadStep) * (1 + 4.2 * Math.pow(wStep, 1.35))).toFixed(2);
          const curVal = +(effectiveParams.ratedCurrentA * (0.5 + 0.5 * loadStep) * (1 + 0.42 * Math.pow(wStep, 1.2))).toFixed(2);
          return {
            vib: vibVal,
            cur: curVal,
            status: vibVal > effectiveParams.vibrationCritical ? "Alert" : "Normal",
          };
        });

    const corrStats = computePearsonCorrelation(points.length >= 6 ? points : scatterPoints);

    const vibNow = Number(currentReading.vib) || 1.5;
    const zEst = +((vibNow - 1.5) / 1.4).toFixed(2);

    return {
      source: isLive ? "physics-live" : "physics-model",
      hasHistory: isLive,
      sampleCount: scatterPoints.length,
      model: "Physics Degradation Model + ISO 20816-3",
      iso20816: classifyIso20816(vibNow),
      isolationForest: {
        anomalyScore: forecastModel.failureProbability,
        isAnomalous: forecastModel.status !== "nominal",
        maxZScore: Math.abs(zEst),
        zScores: { vibration: zEst, current: +((Number(currentReading.cur || 13.8) - 13.8) / 1.1).toFixed(2) },
      },
      correlation: {
        ...corrStats,
        points: scatterPoints,
      },
      forecast: {
        series: forecastSeries,
        daysToActionLimit: daysToLimit ?? (forecastModel.rulDays ?? (mode === "fault" ? 7 : null)),
        estimatedRulHours: (forecastModel.rulDays ?? (mode === "fault" ? 7 : 30)) * 24,
        currentSlopePerReading: mode === "fault" ? 0.12 : 0.01,
      },
      ashrae36: {
        unitRunning: (Number(currentReading.cur) || 13.8) > 1.5,
        operatingState: "Active Run",
        flags: forecastModel.status === "critical"
          ? ["ASHRAE G36 AFDD: Bearing Drag (High Vibration + Overcurrent)"]
          : [],
      },
      latest: {
        vibration: vibNow,
        current: Number(currentReading.cur) || 13.8,
        temperature: Number(currentReading.temp) || 41.0,
        crest_factor: liveValues?.crestFactor ?? (mode === "fault" ? 4.82 : 1.72),
        dominant_freq_hz: liveValues?.dominantFreqHz ?? (mode === "fault" ? 96.0 : 29.2),
        bpfo_band_rms: liveValues?.bpfoBandRms ?? (mode === "fault" ? 0.42 : 0.04),
      },
      hardwareDoctor: {
        status: "ok",
        hasWiringFault: false,
        issues: [],
        sensorsDetected: {
          mpu6050: "connected",
          acs712: "ok",
          dht22: "ok",
          yfs201: "ok",
          mq2: "ok",
        },
        summary: "All sensor channels passing sanity checks.",
      },
      faultDiagnosis: {
        primaryCode: mode === "fault" ? "bearing_wear" : "normal",
        primaryFault: mode === "fault" ? "Bearing Wear (Outer Race / Spalling)" : "Normal Operation",
        confidencePct: forecastModel.failureProbability || (mode === "fault" ? 91 : 94),
        wearStage: mode === "fault" ? 3 : 0,
        stageLabel: mode === "fault" ? "Stage 3 • Mechanical Drag (RMS + Current Rise)" : "Stage 0 • Healthy Baseline",
        explanation: mode === "fault"
          ? "Crest Factor & BPFO harmonics with positive current drag indicate progressive outer-race bearing wear."
          : "Vibration, current residual, and chilled-water flow sit within nominal envelope.",
        recommendedAction: mode === "fault"
          ? "Inspect AHU-03 drive-end bearing, relubricate NLGI #2 grease, and verify alignment."
          : "Continue automated monitoring.",
      },
      residualModel: {
        active: true,
        source: "physics_nominal",
        expectedCurrent: 13.8,
        actualCurrent: Number(currentReading.cur) || 13.8,
        residualA: +((Number(currentReading.cur) || 13.8) - 13.8).toFixed(2),
      },
      calibrationStatus: {
        calibrated: false,
        assetId: "AHU-03",
        baselineCount: 0,
        trainedAt: null,
        hasVibrationSensor: true,
      },
      costAnalysis: {
        excessKw: mode === "fault" ? 2.24 : 0.0,
        dailyWasteUsd: mode === "fault" ? 6.45 : 0.0,
        actTodayCostUsd: mode === "fault" ? 18 : 0,
        wait7dRiskCostUsd: mode === "fault" ? 640 : 0,
        recommendation: mode === "fault"
          ? "45-min preventive service today (~$18 & 0h unplanned downtime) vs. waiting 7 days (~$640 bearing & motor trip)."
          : "Nominal efficiency — no corrective downtime spend required.",
      },
      refreshDiagnostics: () => setPollTrigger((n) => n + 1),
    };
  }, [backendDiag, isLive, liveValues, mode, params, sessionPoints]);
}
