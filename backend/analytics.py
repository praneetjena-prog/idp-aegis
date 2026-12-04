"""
AEGIS Scientific Predictive Maintenance & DSP Analytics Engine.
Uses NumPy + scikit-learn IsolationForest for real multivariate anomaly detection,
Pearson correlation, linear wear regression forecasting, FFT harmonic analysis,
ISO 20816-3 vibration severity grading, and ASHRAE Guideline 36 AFDD rules.
"""

import math
import numpy as np
from sklearn.ensemble import IsolationForest


ISO_20816_ZONES = [
    {"zone": "Zone A", "range": "< 1.4 mm/s", "max": 1.4, "label": "Good (Newly Commissioned)"},
    {"zone": "Zone B", "range": "1.4 - 2.8 mm/s", "max": 2.8, "label": "Acceptable (Unrestricted Run)"},
    {"zone": "Zone C", "range": "2.8 - 7.1 mm/s", "max": 7.1, "label": "Unsatisfactory (Limited Run)"},
    {"zone": "Zone D", "range": "> 7.1 mm/s", "max": None, "label": "Unacceptable (Shutdown Hazard)"},
]


def classify_iso_20816_3(vib_mm_s: float) -> dict:
    """Classifies RMS velocity (mm/s) per ISO 20816-3 Group 2 (Class II equivalence)."""
    v = float(vib_mm_s) if vib_mm_s is not None else 0.0
    if v > 7.1:
        zone, severity, advice = "Zone D", "critical", "Unacceptable severity — immediate shutdown inspection recommended."
    elif v >= 2.8:
        zone, severity, advice = "Zone C", "warning", "Unsatisfactory severity — schedule bearing/alignment overhaul within RUL window."
    elif v >= 1.4:
        zone, severity, advice = "Zone B", "acceptable", "Acceptable severity for continuous long-term operation."
    else:
        zone, severity, advice = "Zone A", "nominal", "Good severity — newly commissioned nominal envelope."

    return {
        "standard": "ISO 20816-3 (Class II / Group 2 equiv.)",
        "zone": zone,
        "severity": severity,
        "vibration_mm_s": round(v, 3),
        "zone_c_utilization_pct": round(min(200.0, (v / 7.1) * 100.0), 1),
        "assessment": advice,
    }


def analyze_vibration_waveform(samples, sample_rate_hz: float = 400.0, rated_rpm: float = 1750.0) -> dict:
    """
    Runs DC removal, Crest Factor, and Hann-windowed real FFT on raw acceleration samples (m/s^2).
    """
    arr = np.asarray([float(x) for x in samples], dtype=float)
    if arr.size < 8:
        raise ValueError("Waveform requires at least 8 samples")

    ac = arr - np.mean(arr)
    rms_accel = float(np.sqrt(np.mean(ac ** 2)))
    peak_accel = float(np.max(np.abs(ac)))
    crest_factor = float(peak_accel / rms_accel) if rms_accel > 1e-6 else 1.0

    # Real FFT with Hann window to suppress spectral leakage
    window = np.hanning(ac.size)
    norm_factor = max(float(np.sum(window)) / 2.0, 1.0)
    spectrum = np.abs(np.fft.rfft(ac * window)) / norm_factor
    freqs = np.fft.rfftfreq(ac.size, d=1.0 / max(sample_rate_hz, 1.0))

    # Skip near-DC bins (< 5 Hz) when searching mechanical dominant frequency
    valid_mask = freqs >= 5.0
    if np.any(valid_mask):
        masked_spec = np.where(valid_mask, spectrum, 0.0)
        dom_idx = int(np.argmax(masked_spec))
    else:
        dom_idx = int(np.argmax(spectrum))

    dominant_freq_hz = float(freqs[dom_idx]) if freqs.size > 0 else 50.0
    safe_freq = max(dominant_freq_hz, 10.0)
    rms_velocity_mm_s = float((rms_accel / (2.0 * math.pi * safe_freq)) * 1000.0)

    # Bearing Outer Race Pass Frequency (~3.2x shaft frequency) energy ratio
    shaft_hz = max(rated_rpm / 60.0, 5.0)
    bpfo_target = 3.2 * shaft_hz
    bpfo_mask = (freqs >= bpfo_target * 0.85) & (freqs <= bpfo_target * 1.15)
    if np.any(bpfo_mask):
        bpfo_accel_rms = float(np.sqrt(np.mean(spectrum[bpfo_mask] ** 2)))
        bpfo_band_mm_s = float((bpfo_accel_rms / (2.0 * math.pi * bpfo_target)) * 1000.0)
    else:
        bpfo_band_mm_s = 0.0

    top_indices = np.argsort(spectrum)[::-1][:5]
    peaks = [
        {"freq_hz": round(float(freqs[i]), 2), "accel_amplitude": round(float(spectrum[i]), 4)}
        for i in top_indices
        if freqs[i] >= 1.0
    ]

    return {
        "rms_accel_m_s2": round(rms_accel, 4),
        "vibration_mm_s": round(rms_velocity_mm_s, 3),
        "crest_factor": round(crest_factor, 2),
        "dominant_freq_hz": round(dominant_freq_hz, 2),
        "bpfo_target_hz": round(bpfo_target, 2),
        "bpfo_band_rms": round(bpfo_band_mm_s, 3),
        "peaks": peaks,
    }


def _healthy_reference_vectors() -> np.ndarray:
    """
    Baseline nominal Class II HVAC envelope (~24 points) used to anchor IsolationForest
    so multivariate anomaly scoring remains well-calibrated even on a fresh database.
    """
    base = np.array([1.45, 13.8, 39.0, 56.0, 88.0], dtype=float)
    vectors = []
    for i in range(24):
        phase = (i / 24.0) * 2.0 * math.pi
        delta = np.array([
            0.22 * math.sin(phase),
            0.35 * math.cos(phase),
            2.1 * math.sin(phase * 0.5),
            3.5 * math.cos(phase),
            2.5 * math.sin(phase),
        ])
        vectors.append(base + delta)
    return np.vstack(vectors)


def _extract_feature_matrix(rows: list) -> np.ndarray:
    matrix = []
    for r in rows:
        vib = float(r.get("vibration") if r.get("vibration") is not None else 1.45)
        cur = float(r.get("current") if r.get("current") is not None else 13.8)
        temp = float(r.get("temperature") if r.get("temperature") is not None else 39.0)
        hum = float(r.get("humidity") if r.get("humidity") is not None else 56.0)
        flow = float(r.get("flow") if r.get("flow") is not None else 88.0)
        matrix.append([vib, cur, temp, hum, flow])
    return np.asarray(matrix, dtype=float)


def _safe_pearson(x: np.ndarray, y: np.ndarray) -> float:
    if x.size < 2 or y.size < 2:
        return 0.0
    if float(np.std(x)) < 1e-6 or float(np.std(y)) < 1e-6:
        return 0.0
    r = float(np.corrcoef(x, y)[0, 1])
    return 0.0 if math.isnan(r) else round(r, 3)


def compute_diagnostics(rows: list, params: dict | None = None) -> dict:
    """
    Computes live predictive maintenance diagnostics over chronological telemetry rows (oldest -> newest).
    """
    cfg = {
        "vibration_warn": 1.8,
        "vibration_critical": 2.5,
        "current_warn": 12.5,
        "current_critical": 14.2,
        "temp_warn": 45.0,
        "temp_critical": 52.0,
        "flow_min": 60.0,
    }
    if params:
        cfg.update(params)

    has_history = bool(rows)
    if not has_history:
        rows = [{
            "vibration": 1.45,
            "current": 13.6,
            "temperature": 38.5,
            "humidity": 58.0,
            "flow": 88.0,
            "crest_factor": 2.1,
            "dominant_freq_hz": 29.2,
            "bpfo_band_rms": 0.28,
            "status": "Normal",
            "timestamp": "",
        }]

    feat = _extract_feature_matrix(rows)
    latest_vec = feat[-1]
    latest_row = rows[-1]

    # Fit IsolationForest on healthy historical subset when >= 12 normal rows exist;
    # otherwise blend healthy baseline envelope so model stays calibrated on small datasets.
    healthy_mask = np.array([
        str(r.get("status") or "Normal") == "Normal" for r in rows[:-1]
    ], dtype=bool)
    healthy_hist = feat[:-1][healthy_mask] if feat.shape[0] > 1 else np.empty((0, 5))

    if healthy_hist.shape[0] >= 30:
        train_X = healthy_hist
        baseline_source = "historical_nominal"
    else:
        train_X = np.vstack([_healthy_reference_vectors(), healthy_hist]) if healthy_hist.size else _healthy_reference_vectors()
        baseline_source = "hybrid_envelope"

    # Normalize across minimum physical sensor noise tolerances so steady features don't over-amplify noise
    mean_base = np.mean(train_X, axis=0)
    std_base = np.maximum(np.std(train_X, axis=0), np.array([0.35, 0.45, 2.0, 4.0, 5.0]))
    train_scaled = (train_X - mean_base) / std_base
    latest_scaled = (latest_vec - mean_base) / std_base

    iso_forest = IsolationForest(n_estimators=100, contamination="auto", random_state=42)
    iso_forest.fit(train_scaled)
    raw_decision = float(iso_forest.decision_function(latest_scaled.reshape(1, -1))[0])
    is_anomalous = int(iso_forest.predict(latest_scaled.reshape(1, -1))[0]) == -1

    # Convert decision_function smoothly to 0..100 anomaly likelihood
    anomaly_score = round(100.0 / (1.0 + math.exp(12.0 * raw_decision)), 1)

    # Statistical Z-score against training baseline
    z_vec = latest_scaled
    vib_z = round(float(z_vec[0]), 2)
    cur_z = round(float(z_vec[1]), 2)
    temp_z = round(float(z_vec[2]), 2)
    max_z = round(float(np.max(np.abs(z_vec[:3]))), 2)

    # Pearson correlation & regression trend across recent history (vibration vs current)
    scatter_rows = rows[-40:]
    scatter_feat = _extract_feature_matrix(scatter_rows)
    vib_arr = scatter_feat[:, 0]
    cur_arr = scatter_feat[:, 1]
    pearson_r = _safe_pearson(vib_arr, cur_arr)

    if vib_arr.size >= 2 and float(np.std(vib_arr)) > 1e-4:
        slope_vc, intercept_vc = np.polyfit(vib_arr, cur_arr, 1)
        slope_vc = round(float(slope_vc), 3)
        intercept_vc = round(float(intercept_vc), 3)
    else:
        slope_vc, intercept_vc = 0.0, round(float(np.mean(cur_arr)), 3)

    scatter_points = [
        {
            "vib": round(float(scatter_feat[i, 0]), 3),
            "cur": round(float(scatter_feat[i, 1]), 3),
            "status": str(scatter_rows[i].get("status") or "Normal"),
        }
        for i in range(scatter_feat.shape[0])
    ]

    # Wear trend & 14-day risk regression
    n_pts = feat.shape[0]
    if n_pts >= 3:
        x_idx = np.arange(n_pts, dtype=float)
        vib_slope_step, _ = np.polyfit(x_idx, feat[:, 0], 1)
        cur_slope_step, _ = np.polyfit(x_idx, feat[:, 1], 1)
        vib_res_std = float(np.std(feat[:, 0] - np.polyval([vib_slope_step, _], x_idx)))
    else:
        vib_slope_step, cur_slope_step, vib_res_std = 0.0, 0.0, 0.15

    # Normalize risk horizon (0..1) from current strain vs ISO limits + trend
    current_vib = float(latest_vec[0])
    current_cur = float(latest_vec[1])
    current_temp = float(latest_vec[2])
    current_flow = float(latest_vec[4])

    base_risk = max(
        0.04,
        min(0.95, 0.65 * (current_vib / 7.1) + 0.25 * max(0.0, (current_cur - 12.0) / 8.0)),
    )
    daily_risk_delta = max(0.005, min(0.08, 0.008 + max(0.0, float(vib_slope_step)) * 0.25 + (anomaly_score / 100.0) * 0.035))
    band_spread = max(0.04, min(0.14, 0.05 + vib_res_std * 0.06))

    forecast_series = []
    days_to_action = None
    for day in range(14):
        risk = min(0.99, base_risk + day * daily_risk_delta)
        upper = min(0.99, risk + band_spread)
        lower = max(0.0, risk - band_spread * 0.65)
        if days_to_action is None and risk >= 0.85:
            days_to_action = day
        forecast_series.append({
            "day": day,
            "base": round(risk, 3),
            "upper": round(upper, 3),
            "lower": round(lower, 3),
        })

    estimated_rul_hours = round(max(12.0, ((days_to_action if days_to_action is not None else 14) * 24.0) if base_risk > 0.25 else 720.0), 0)

    # ASHRAE Guideline 36 State-Aware AFDD Fault Evaluation
    unit_running = current_cur > 1.5
    afdd_flags = []
    if not unit_running:
        afdd_state = "Standby / Off (thermal and current alarms suppressed)"
    else:
        afdd_state = "Active Run"
        if current_vib > cfg["vibration_critical"] and current_cur > cfg["current_critical"]:
            afdd_flags.append("ASHRAE G36 AFDD: Mechanical Bearing Drag (High Vibration + Overcurrent Correlation)")
        elif current_vib > cfg["vibration_warn"]:
            afdd_flags.append("ASHRAE G36 AFDD: Rotating Element Imbalance / Early Wear")
        if current_flow < cfg["flow_min"] and current_cur > cfg["current_warn"]:
            afdd_flags.append("ASHRAE G36 AFDD: Strainer Restriction / Flow Starvation Under Load")
        if current_temp > cfg["temp_critical"]:
            afdd_flags.append("ASHRAE G36 AFDD: Winding / Bearing Over-Temperature Trip")

    crest_val = latest_row.get("crest_factor")
    dom_freq = latest_row.get("dominant_freq_hz")
    bpfo_rms = latest_row.get("bpfo_band_rms")

    return {
        "hasHistory": has_history,
        "sampleCount": n_pts,
        "baselineSource": baseline_source,
        "model": "scikit-learn IsolationForest + NumPy Pearson/Polyfit + FFT",
        "latest": {
            "vibration": round(current_vib, 3),
            "current": round(current_cur, 2),
            "temperature": round(current_temp, 1),
            "humidity": round(float(latest_vec[3]), 1),
            "flow": round(current_flow, 1),
            "crest_factor": round(float(crest_val), 2) if crest_val is not None else None,
            "dominant_freq_hz": round(float(dom_freq), 2) if dom_freq is not None else None,
            "bpfo_band_rms": round(float(bpfo_rms), 3) if bpfo_rms is not None else None,
            "status": str(latest_row.get("status") or "Normal"),
            "timestamp": latest_row.get("timestamp") or "",
        },
        "iso20816": classify_iso_20816_3(current_vib),
        "isolationForest": {
            "anomalyScore": anomaly_score,
            "isAnomalous": is_anomalous,
            "rawDecision": round(raw_decision, 4),
            "maxZScore": max_z,
            "zScores": {"vibration": vib_z, "current": cur_z, "temperature": temp_z},
        },
        "correlation": {
            "pearsonR": pearson_r,
            "slope": slope_vc,
            "intercept": intercept_vc,
            "points": scatter_points,
        },
        "forecast": {
            "series": forecast_series,
            "daysToActionLimit": days_to_action,
            "estimatedRulHours": estimated_rul_hours,
            "currentSlopePerReading": round(float(cur_slope_step), 4),
            "vibrationSlopePerReading": round(float(vib_slope_step), 4),
        },
        "ashrae36": {
            "unitRunning": unit_running,
            "operatingState": afdd_state,
            "flags": afdd_flags,
        },
    }
