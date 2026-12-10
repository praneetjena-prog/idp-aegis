"""AEGIS DSP, Physics-Informed Feature Engineering & Predictive Analytics Engine.

Implements:
1. Pre-ML Hardware Doctor (sensor wiring & timeout sanity diagnostics).
2. On-backend Vibration FFT + Frequency-Domain Velocity Integration (ISO 20816-3).
3. Per-asset Calibration Pipeline (`HuberRegressor` electrical residual + `RobustScaler` + `IsolationForest`)
   persisted with `joblib`, plus adaptive 4-sensor mode when `MPU6050` is absent.
4. Timestamp-aware Stage 1-4 Exponential RUL Forecast (`Crest Factor -> BPFO -> RMS -> Current Drag`).
5. Hybrid Physics + `RandomForestClassifier` Fault Diagnosis with 1-Tap Technician Feedback adaptation.
"""

from __future__ import annotations

from datetime import datetime, timezone
import os
import re
from typing import Any

import joblib
import numpy as np
from sklearn.ensemble import IsolationForest, RandomForestClassifier
from sklearn.linear_model import HuberRegressor
from sklearn.preprocessing import RobustScaler

BACKEND_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_MODELS_DIR = os.environ.get("AEGIS_MODELS_DIR") or os.path.join(BACKEND_DIR, "models")

ISO_20816_ZONES = [
    {"zone": "Zone A", "max": 1.8, "severity": "nominal", "label": "Newly Commissioned"},
    {"zone": "Zone B", "max": 4.5, "severity": "acceptable", "label": "Unrestricted Operation"},
    {"zone": "Zone C", "max": 7.1, "severity": "warning", "label": "Restricted Operation"},
    {"zone": "Zone D", "max": float("inf"), "severity": "critical", "label": "Damage Imminent"},
]

WEAR_STAGES = {
    0: {"stage": 0, "label": "Stage 0 • Healthy Baseline", "short": "Healthy"},
    1: {"stage": 1, "label": "Stage 1 • Early Micro-Impacts (Crest Rise)", "short": "Stage 1 Impact"},
    2: {"stage": 2, "label": "Stage 2 • Harmonic Excitation (BPFO / 1x RPM)", "short": "Stage 2 Harmonic"},
    3: {"stage": 3, "label": "Stage 3 • Mechanical Drag (RMS + Current Rise)", "short": "Stage 3 Drag"},
    4: {"stage": 4, "label": "Stage 4 • Severe Degradation (Failure Risk)", "short": "Stage 4 Severe"},
}

FAULT_DISPLAY_MAP = {
    "normal": "Normal Operation",
    "bearing_wear": "Bearing Wear (Outer Race / Spalling)",
    "loose_belt": "Loose Belt / Rotor Imbalance",
    "clogged_filter": "Clogged Filter / Flow Restriction",
    "thermal_overload": "Thermal / Electrical Overload",
    "false_alarm": "False Alarm (Nominal Load Shift)",
}

_CACHED_FAULT_CLF: RandomForestClassifier | None = None


def get_models_dir(models_dir: str | None = None) -> str:
    """Resolve directory where per-asset calibrated .joblib artifacts are stored."""
    target = models_dir or os.environ.get("AEGIS_MODELS_DIR") or DEFAULT_MODELS_DIR
    os.makedirs(target, exist_ok=True)
    return target


def sanitize_asset_id(asset_id: str | None) -> str:
    """Sanitize asset identifier to a safe single filename stem."""
    raw = str(asset_id or "AHU-03").strip() or "AHU-03"
    cleaned = re.sub(r"[^A-Za-z0-9._-]", "_", raw)
    return cleaned[:64] or "AHU-03"


def _safe_float(val: Any, default: float | None = 0.0) -> float | None:
    if val is None or val == "":
        return default
    try:
        num = float(val)
        return default if np.isnan(num) or np.isinf(num) else num
    except (TypeError, ValueError):
        return default


def classify_iso_20816_3(vibration_mm_s: float | None) -> dict[str, Any]:
    """Classify RMS vibration velocity (mm/s) under ISO 20816-3 Class II."""
    if vibration_mm_s is None:
        return {
            "zone": "N/A",
            "label": "Vibration Sensor Absent",
            "severity": "unknown",
            "vibrationMmS": None,
            "standard": "ISO 20816-3 (Class II Medium Machines 15-300 kW)",
        }

    vib = max(0.0, float(vibration_mm_s))
    for band in ISO_20816_ZONES:
        if vib <= band["max"]:
            return {
                "zone": band["zone"],
                "label": band["label"],
                "severity": band["severity"],
                "vibrationMmS": round(vib, 3),
                "standard": "ISO 20816-3 (Class II Medium Machines 15-300 kW)",
            }
    return {
        "zone": "Zone D",
        "label": "Damage Imminent",
        "severity": "critical",
        "vibrationMmS": round(vib, 3),
        "standard": "ISO 20816-3 (Class II Medium Machines 15-300 kW)",
    }


def analyze_vibration_waveform(
    samples_m_s2: list[float] | np.ndarray,
    sample_rate_hz: float = 256.0,
    rated_rpm: float = 1450.0,
) -> dict[str, float]:
    """Compute time- and frequency-domain DSP features from raw acceleration (m/s^2).

    Uses exact frequency-domain Parseval integration over 8 Hz .. Nyquist to derive
    ISO 20816-3 RMS velocity (mm/s), alongside Crest Factor and bearing pass band RMS.
    """
    arr = np.asarray(samples_m_s2, dtype=float)
    if arr.size < 8 or sample_rate_hz <= 0:
        return {
            "rms_accel_m_s2": 0.0,
            "vibration_mm_s": 0.0,
            "crest_factor": 1.0,
            "dominant_freq_hz": 0.0,
            "bpfo_band_rms": 0.0,
            "sample_rate_hz": float(sample_rate_hz),
            "sample_count": int(arr.size),
        }

    ac = arr - np.mean(arr)
    rms_accel = float(np.sqrt(np.mean(ac ** 2)))
    peak_accel = float(np.max(np.abs(ac)))
    crest_factor = float(peak_accel / rms_accel) if rms_accel > 1e-6 else 1.0

    n = ac.size
    window = np.hanning(n)
    win_power_sum = float(np.sum(window ** 2)) or 1.0
    coherent_gain = float(np.sum(window)) / 2.0 or 1.0

    spectrum_raw = np.fft.rfft(ac * window)
    spectrum_mag = np.abs(spectrum_raw) / coherent_gain
    freqs = np.fft.rfftfreq(n, d=1.0 / float(sample_rate_hz))

    if spectrum_mag.size > 1:
        dom_idx = int(np.argmax(spectrum_mag[1:]) + 1)
        dominant_freq_hz = float(freqs[dom_idx])
    else:
        dominant_freq_hz = 0.0

    # Parseval-accurate frequency-domain velocity integration (10 Hz .. Nyquist, >= 8 Hz floor)
    weights = np.full(freqs.shape, 2.0, dtype=float)
    weights[0] = 1.0
    if n % 2 == 0 and freqs.size > 1:
        weights[-1] = 1.0

    vel_mask = freqs >= 8.0
    if np.any(vel_mask) and rms_accel > 1e-6:
        bin_ms_accel = (weights[vel_mask] * (np.abs(spectrum_raw[vel_mask]) ** 2)) / (n * win_power_sum)
        omega = 2.0 * np.pi * freqs[vel_mask]
        bin_ms_vel_mm_s = bin_ms_accel * ((1000.0 / omega) ** 2)
        vibration_mm_s = float(np.sqrt(np.sum(bin_ms_vel_mm_s)))
    else:
        vibration_mm_s = 0.0

    # Bearing outer-race passband (2.6x .. 4.2x shaft rotational frequency)
    shaft_hz = max(1.0, float(rated_rpm) / 60.0)
    bpfo_low = max(40.0, 2.6 * shaft_hz)
    bpfo_high = max(bpfo_low + 20.0, 4.2 * shaft_hz)
    bpfo_mask = (freqs >= bpfo_low) & (freqs <= min(bpfo_high, float(sample_rate_hz) * 0.49))
    if np.any(bpfo_mask):
        bpfo_band_rms = float(np.sqrt(np.mean(spectrum_mag[bpfo_mask] ** 2)))
    else:
        bpfo_band_rms = 0.0

    return {
        "rms_accel_m_s2": round(rms_accel, 4),
        "vibration_mm_s": round(vibration_mm_s, 3),
        "crest_factor": round(crest_factor, 3),
        "dominant_freq_hz": round(dominant_freq_hz, 2),
        "bpfo_band_rms": round(bpfo_band_rms, 4),
        "sample_rate_hz": float(sample_rate_hz),
        "sample_count": int(n),
    }


def diagnose_sensor_health(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Pre-ML Hardware Doctor: detect disconnected or malfunctioning ESP32 sensors.

    Prevents loose breadboard wires or unmounted sensors from generating fake motor alarms.
    """
    if not rows:
        return {
            "status": "ok",
            "hasWiringFault": False,
            "issues": [],
            "sensorsDetected": {
                "mpu6050": "absent",
                "acs712": "absent",
                "dht22": "absent",
                "yfs201": "absent",
                "mq2": "absent",
            },
            "summary": "Waiting for first ESP32 telemetry packet.",
        }

    recent = rows[-min(6, len(rows)):]
    latest = rows[-1]
    issues: list[dict[str, str]] = []

    vib_vals = [_safe_float(r.get("vibration"), None) for r in recent]
    cur_vals = [_safe_float(r.get("current"), None) for r in recent]
    temp_vals = [_safe_float(r.get("temperature"), None) for r in recent]
    hum_vals = [_safe_float(r.get("humidity"), None) for r in recent]
    flow_vals = [_safe_float(r.get("flow"), None) for r in recent]
    gas_vals = [_safe_float(r.get("gas_level"), None) for r in recent]

    latest_cur = _safe_float(latest.get("current"), 0.0) or 0.0
    latest_flow = _safe_float(latest.get("flow"), 0.0) or 0.0
    latest_vib = _safe_float(latest.get("vibration"), None)
    latest_temp = _safe_float(latest.get("temperature"), None)
    latest_hum = _safe_float(latest.get("humidity"), None)
    latest_gas = _safe_float(latest.get("gas_level"), None)

    mpu_explicit_absent = latest.get("mpu_connected") is False

    # 1. MPU6050 accelerometer check
    mpu_state = "connected"
    if latest_vib is None or mpu_explicit_absent:
        mpu_state = "absent"
        issues.append({
            "sensor": "MPU6050",
            "code": "mpu6050_not_attached",
            "severity": "info",
            "title": "MPU6050 Not Attached (4-Sensor Mode)",
            "hint": "Running predictive ML on ACS712 current, DHT22 temp/humidity, YF-S201 flow & MQ-2 gas. Attach MPU6050 to GPIO 21 (SDA) / GPIO 22 (SCL) to enable FFT vibration.",
            "gpio": "GPIO 21 / 22",
        })
    elif (
        len([v for v in vib_vals if v is not None]) >= 3
        and all(v == 0.0 for v in vib_vals if v is not None)
        and latest_cur > 1.5
    ):
        mpu_state = "flatline"
        issues.append({
            "sensor": "MPU6050",
            "code": "mpu6050_flatline",
            "severity": "warning",
            "title": "MPU6050 Flatline Detected",
            "hint": "Motor current indicates active load, but vibration is stuck at 0.00 mm/s. Check SDA (GPIO 21), SCL (GPIO 22), and 3.3V VCC.",
            "gpio": "GPIO 21 / 22",
        })

    # 2. DHT22 check
    dht_state = "ok"
    if latest_temp is None and latest_hum is None:
        dht_state = "absent"
    elif (
        (latest_temp == 0.0 and latest_hum == 0.0)
        or (latest_temp is not None and (latest_temp < -20.0 or latest_temp > 120.0))
        or (latest_hum is not None and (latest_hum < 0.0 or latest_hum > 100.0))
    ):
        dht_state = "warning"
        issues.append({
            "sensor": "DHT22",
            "code": "dht22_timeout",
            "severity": "warning",
            "title": "DHT22 Timeout / Out-of-Range",
            "hint": "DHT22 reported 0°C / 0% or invalid bounds. Check DATA pin on GPIO 4, 3.3V power, and the 10kΩ pull-up resistor between DATA and VCC.",
            "gpio": "GPIO 4",
        })

    # 3. ACS712 current sensor check
    acs_state = "ok"
    valid_curs = [c for c in cur_vals if c is not None]
    if not valid_curs:
        acs_state = "absent"
    elif len(valid_curs) >= 3 and all(c == 0.0 for c in valid_curs) and latest_flow > 15.0:
        acs_state = "warning"
        issues.append({
            "sensor": "ACS712",
            "code": "acs712_zero_under_load",
            "severity": "warning",
            "title": "ACS712 Reads 0.0 A Under Active Flow",
            "hint": "YF-S201 shows active water flow, but ACS712 reads 0.00 A. Inspect the 1kΩ + 1kΩ voltage divider into GPIO 34 and 5V supply.",
            "gpio": "GPIO 34",
        })
    elif latest_cur > 29.5 or latest_cur < 0.0:
        acs_state = "warning"
        issues.append({
            "sensor": "ACS712",
            "code": "acs712_clipping",
            "severity": "warning",
            "title": "ACS712 Signal Clipping",
            "hint": "Current ADC reading is pinned near rail. Verify GPIO 34 voltage divider (5V -> <=3.3V) and reboot ESP32 to auto-tare zero offset.",
            "gpio": "GPIO 34",
        })

    # 4. YF-S201 flow sensor check
    yfs_state = "ok"
    if latest_flow is None and all(f is None for f in flow_vals):
        yfs_state = "absent"
    elif latest_flow < 0.0 or latest_flow > 200.0:
        yfs_state = "warning"
        issues.append({
            "sensor": "YF-S201",
            "code": "yfs201_glitch",
            "severity": "warning",
            "title": "YF-S201 Flow Pulse Out of Range",
            "hint": "Flow reading exceeded physical limits (0-200 L/min). Check GPIO 27 interrupt wire and pull-up resistor.",
            "gpio": "GPIO 27",
        })

    # 5. MQ-2 gas sensor check (optional in minimal synthetic test payloads)
    mq2_state = "absent"
    if latest_gas is not None or any(g is not None for g in gas_vals):
        mq2_state = "ok"
        if latest_gas is not None and (latest_gas < 0.0 or latest_gas >= 4095.0):
            mq2_state = "warning"
            issues.append({
                "sensor": "MQ-2",
                "code": "mq2_saturated",
                "severity": "warning",
                "title": "MQ-2 Gas ADC Saturated",
                "hint": "MQ-2 reading pinned at ADC ceiling (4095). Check GPIO 32 wiring and analog divider.",
                "gpio": "GPIO 32",
            })

    wiring_faults = [iss for iss in issues if iss["severity"] != "info"]
    if wiring_faults:
        summary = f"{len(wiring_faults)} sensor wiring check(s) flagged: {wiring_faults[0]['title']}."
    elif mpu_state == "absent":
        summary = "Core electrical, thermal, flow & gas sensors healthy (MPU6050 not yet attached)."
    else:
        summary = "All connected ESP32 hardware channels passing sanity checks."

    return {
        "status": "warning" if wiring_faults else "ok",
        "hasWiringFault": bool(wiring_faults),
        "issues": issues,
        "sensorsDetected": {
            "mpu6050": mpu_state,
            "acs712": acs_state,
            "dht22": dht_state,
            "yfs201": yfs_state,
            "mq2": mq2_state,
        },
        "summary": summary,
    }


def _sanitize_rows(rows: list[dict[str, Any]], hw_doctor: dict[str, Any]) -> list[dict[str, Any]]:
    """Replace obvious bad-sensor sentinel readings (e.g. 0/0 DHT timeout) with last valid values."""
    bad_codes = {iss["code"] for iss in hw_doctor.get("issues", [])}
    sanitized: list[dict[str, Any]] = []
    last_good_temp = 28.0
    last_good_hum = 50.0
    last_good_vib = 1.2

    for r in rows:
        item = dict(r)
        temp = _safe_float(item.get("temperature"), None)
        hum = _safe_float(item.get("humidity"), None)
        vib = _safe_float(item.get("vibration"), None)

        if (temp == 0.0 and hum == 0.0) or "dht22_timeout" in bad_codes and (
            temp is None or temp < -20.0 or temp > 120.0 or (temp == 0.0 and hum == 0.0)
        ):
            item["temperature"] = last_good_temp
            item["humidity"] = last_good_hum
        else:
            if temp is not None:
                last_good_temp = temp
            if hum is not None:
                last_good_hum = hum

        if "mpu6050_flatline" in bad_codes and vib == 0.0:
            item["vibration"] = last_good_vib
        elif vib is not None and vib > 0.0:
            last_good_vib = vib

        sanitized.append(item)
    return sanitized


def _ewma_series(values: list[float], span: int = 5) -> list[float]:
    if not values:
        return []
    alpha = 2.0 / (max(1, min(span, len(values))) + 1.0)
    out = [float(values[0])]
    for v in values[1:]:
        out.append(alpha * float(v) + (1.0 - alpha) * out[-1])
    return out


def _healthy_reference_vectors(
    params: dict[str, Any] | None = None,
    has_vibration: bool = True,
) -> np.ndarray:
    """Deterministic multi-load nominal operating manifold used during cold-start before 30+ real rows."""
    p = params or {}
    nom_cur = float(p.get("nominalCurrentA", 13.8))
    nom_vib = float(p.get("nominalVibrationMmS", 1.35))
    nom_temp = float(p.get("nominalTempC", 38.0))
    nom_hum = float(p.get("nominalHumidityPct", 55.0))
    nom_flow = float(p.get("nominalFlowLpm", 88.0))

    rng = np.random.default_rng(42)
    n = 48
    flow_load = np.linspace(nom_flow * 0.88, nom_flow * 1.06, n)
    temp = np.linspace(max(22.0, nom_temp - 10.0), nom_temp + 4.0, n) + rng.normal(0.0, 0.8, n)
    humidity = nom_hum + rng.normal(0.0, 3.5, n)
    expected_cur = nom_cur + 0.045 * (flow_load - nom_flow) + rng.normal(0.0, 0.25, n)
    residual = expected_cur - (nom_cur + 0.045 * (flow_load - nom_flow))

    if has_vibration:
        vib = nom_vib + 0.015 * (flow_load - nom_flow) + rng.normal(0.0, 0.14, n)
        crest = 1.65 + rng.normal(0.0, 0.12, n)
        return np.column_stack([vib, crest, expected_cur, residual, temp, humidity, flow_load])
    return np.column_stack([expected_cur, residual, temp, humidity, flow_load])


def _fit_huber_residual_model(
    rows: list[dict[str, Any]],
    params: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Fit `HuberRegressor`: expected_current = f(flow, temperature) on healthy baseline rows."""
    valid = [
        r for r in rows
        if (_safe_float(r.get("current"), 0.0) or 0.0) > 1.5
        and _safe_float(r.get("flow"), None) is not None
        and _safe_float(r.get("temperature"), None) is not None
    ]
    if len(valid) < 8:
        return None

    X = np.array(
        [[float(_safe_float(r.get("flow"), 85.0)), float(_safe_float(r.get("temperature"), 32.0))] for r in valid],
        dtype=float,
    )
    y = np.array([float(_safe_float(r.get("current"), 13.8)) for r in valid], dtype=float)

    # Guard against perfectly constant degenerate calibration series
    if float(np.std(X[:, 0])) < 0.2 and float(np.std(X[:, 1])) < 0.2:
        mean_cur = float(np.median(y))
        return {
            "kind": "median",
            "baseline_current": mean_cur,
            "coef": [0.0, 0.0],
            "intercept": mean_cur,
            "mae": float(np.mean(np.abs(y - mean_cur))),
        }

    huber = HuberRegressor(max_iter=500, epsilon=1.35)
    huber.fit(X, y)
    preds = huber.predict(X)
    return {
        "kind": "huber",
        "regressor": huber,
        "coef": [float(c) for c in huber.coef_],
        "intercept": float(huber.intercept_),
        "mae": float(np.mean(np.abs(y - preds))),
    }


def _predict_expected_current(
    huber_bundle: dict[str, Any] | None,
    flow: float,
    temperature: float,
    params: dict[str, Any] | None = None,
) -> float:
    if huber_bundle is not None:
        if huber_bundle.get("kind") == "huber" and huber_bundle.get("regressor") is not None:
            pred = float(huber_bundle["regressor"].predict(np.array([[flow, temperature]], dtype=float))[0])
            return max(0.0, pred)
        if "baseline_current" in huber_bundle:
            return float(huber_bundle["baseline_current"])

    p = params or {}
    nom_cur = float(p.get("nominalCurrentA", 13.8))
    nom_flow = float(p.get("nominalFlowLpm", 88.0))
    nom_temp = float(p.get("nominalTempC", 38.0))
    return max(0.0, nom_cur + 0.045 * (flow - nom_flow) + 0.015 * (temperature - nom_temp))


def _extract_feature_matrix(
    rows: list[dict[str, Any]],
    include_vibration: bool = True,
    residuals: list[float] | None = None,
) -> np.ndarray:
    """Build feature vectors aligned with calibrated or synthetic baseline manifolds."""
    matrix = []
    for idx, r in enumerate(rows):
        cur = float(_safe_float(r.get("current"), 0.0) or 0.0)
        temp = float(_safe_float(r.get("temperature"), 30.0) or 30.0)
        hum = float(_safe_float(r.get("humidity"), 50.0) or 50.0)
        flow = float(_safe_float(r.get("flow"), 85.0) or 85.0)
        res = float(residuals[idx]) if residuals is not None and idx < len(residuals) else 0.0

        if include_vibration:
            vib = float(_safe_float(r.get("vibration"), 1.2) or 1.2)
            crest = float(_safe_float(r.get("crest_factor"), 1.65) or 1.65)
            matrix.append([vib, crest, cur, res, temp, hum, flow])
        else:
            matrix.append([cur, res, temp, hum, flow])
    return np.array(matrix, dtype=float)


def fit_and_save_asset_model(
    baseline_rows: list[dict[str, Any]],
    asset_id: str = "AHU-03",
    models_dir: str | None = None,
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Fit RobustScaler + HuberRegressor + IsolationForest on healthy baseline rows and persist via joblib."""
    active_rows = [r for r in baseline_rows if (_safe_float(r.get("current"), 0.0) or 0.0) > 1.5]
    if len(active_rows) < 8:
        active_rows = baseline_rows

    if len(active_rows) < 6:
        raise ValueError("Need at least 6 baseline samples to calibrate an equipment model.")

    vib_present_count = sum(1 for r in active_rows if _safe_float(r.get("vibration"), None) is not None)
    has_vibration = vib_present_count >= max(3, len(active_rows) // 2)

    huber_bundle = _fit_huber_residual_model(active_rows, params=params)
    residuals = [
        float(_safe_float(r.get("current"), 0.0) or 0.0)
        - _predict_expected_current(
            huber_bundle,
            float(_safe_float(r.get("flow"), 85.0) or 85.0),
            float(_safe_float(r.get("temperature"), 30.0) or 30.0),
            params=params,
        )
        for r in active_rows
    ]

    X_base = _extract_feature_matrix(active_rows, include_vibration=has_vibration, residuals=residuals)
    scaler = RobustScaler().fit(X_base)
    X_scaled = scaler.transform(X_base)

    iso = IsolationForest(n_estimators=100, contamination=0.05, random_state=42)
    iso.fit(X_scaled)

    trained_at = datetime.now(timezone.utc).isoformat()
    safe_id = sanitize_asset_id(asset_id)
    target_dir = get_models_dir(models_dir)
    model_path = os.path.join(target_dir, f"{safe_id}.joblib")

    feature_names = (
        ["vibration", "crest_factor", "current", "current_residual", "temperature", "humidity", "flow"]
        if has_vibration
        else ["current", "current_residual", "temperature", "humidity", "flow"]
    )

    artifact = {
        "asset_id": asset_id,
        "trained_at": trained_at,
        "baseline_count": len(active_rows),
        "has_vibration": has_vibration,
        "feature_names": feature_names,
        "huber": huber_bundle,
        "scaler": scaler,
        "iso_forest": iso,
        "baseline_medians": {
            "vibration": float(np.median([_safe_float(r.get("vibration"), 1.2) or 1.2 for r in active_rows])) if has_vibration else None,
            "crest_factor": float(np.median([_safe_float(r.get("crest_factor"), 1.65) or 1.65 for r in active_rows])) if has_vibration else None,
            "bpfo_band_rms": float(np.median([_safe_float(r.get("bpfo_band_rms"), 0.05) or 0.05 for r in active_rows])) if has_vibration else None,
            "current": float(np.median([_safe_float(r.get("current"), 13.8) or 13.8 for r in active_rows])),
            "temperature": float(np.median([_safe_float(r.get("temperature"), 32.0) or 32.0 for r in active_rows])),
            "flow": float(np.median([_safe_float(r.get("flow"), 85.0) or 85.0 for r in active_rows])),
        },
        "model_path": model_path,
    }
    joblib.dump(artifact, model_path)
    return artifact


def load_asset_model(asset_id: str = "AHU-03", models_dir: str | None = None) -> dict[str, Any] | None:
    """Load persisted joblib model artifact for `asset_id` if present."""
    safe_id = sanitize_asset_id(asset_id)
    target_dir = get_models_dir(models_dir)
    model_path = os.path.join(target_dir, f"{safe_id}.joblib")
    if not os.path.isfile(model_path):
        return None
    try:
        artifact = joblib.load(model_path)
        return artifact if isinstance(artifact, dict) else None
    except Exception:
        return None


def _safe_pearson(xs: list[float], ys: list[float]) -> dict[str, float | str]:
    """Compute Pearson r & OLS slope between vibration and motor current."""
    if len(xs) < 2 or len(ys) < 2:
        return {"pearsonR": 0.0, "slope": 0.0, "intercept": 0.0, "strength": "Insufficient Data"}

    x_arr = np.asarray(xs, dtype=float)
    y_arr = np.asarray(ys, dtype=float)
    if np.std(x_arr) < 1e-6 or np.std(y_arr) < 1e-6:
        return {
            "pearsonR": 0.0,
            "slope": 0.0,
            "intercept": round(float(np.mean(y_arr)), 3),
            "strength": "No Variance",
        }

    r_val = float(np.corrcoef(x_arr, y_arr)[0, 1])
    if np.isnan(r_val):
        r_val = 0.0
    slope, intercept = np.polyfit(x_arr, y_arr, 1)

    abs_r = abs(r_val)
    if abs_r >= 0.7:
        strength = "Strong Positive" if r_val > 0 else "Strong Inverse"
    elif abs_r >= 0.4:
        strength = "Moderate"
    else:
        strength = "Weak / Independent"

    return {
        "pearsonR": round(r_val, 3),
        "slope": round(float(slope), 3),
        "intercept": round(float(intercept), 3),
        "strength": strength,
    }


def _get_fault_classifier() -> RandomForestClassifier:
    """Lazy-build compact physics-informed RandomForestClassifier across 5 industrial failure modes."""
    global _CACHED_FAULT_CLF
    if _CACHED_FAULT_CLF is not None:
        return _CACHED_FAULT_CLF

    rng = np.random.default_rng(42)
    X_parts = []
    y_parts = []

    # Features: [vib, crest, bpfo, current_residual, flow_deficit_pct, temp_excess]
    # 0: normal
    n = 80
    X_parts.append(np.column_stack([
        rng.uniform(0.6, 2.0, n),
        rng.uniform(1.3, 2.1, n),
        rng.uniform(0.01, 0.08, n),
        rng.normal(0.0, 0.4, n),
        rng.normal(0.0, 4.0, n),
        rng.uniform(0.0, 8.0, n),
    ]))
    y_parts.extend(["normal"] * n)

    # 1: bearing_wear (high crest, elevated BPFO, rising vib & drag residual)
    X_parts.append(np.column_stack([
        rng.uniform(2.8, 8.5, n),
        rng.uniform(2.8, 6.2, n),
        rng.uniform(0.18, 0.95, n),
        rng.uniform(0.8, 4.5, n),
        rng.uniform(2.0, 18.0, n),
        rng.uniform(6.0, 26.0, n),
    ]))
    y_parts.extend(["bearing_wear"] * n)

    # 2: loose_belt (high RMS vib, normal/moderate crest, low BPFO, slight slip current wave)
    X_parts.append(np.column_stack([
        rng.uniform(2.6, 7.2, n),
        rng.uniform(1.4, 2.35, n),
        rng.uniform(0.02, 0.14, n),
        rng.uniform(0.3, 2.4, n),
        rng.uniform(4.0, 22.0, n),
        rng.uniform(2.0, 14.0, n),
    ]))
    y_parts.extend(["loose_belt"] * n)

    # 3: clogged_filter (high flow drop, high current residual, modest vibration)
    X_parts.append(np.column_stack([
        rng.uniform(1.1, 2.8, n),
        rng.uniform(1.4, 2.2, n),
        rng.uniform(0.01, 0.10, n),
        rng.uniform(1.5, 5.0, n),
        rng.uniform(24.0, 62.0, n),
        rng.uniform(5.0, 20.0, n),
    ]))
    y_parts.extend(["clogged_filter"] * n)

    # 4: thermal_overload (high temp excess + sustained high current without severe bearing impulse)
    X_parts.append(np.column_stack([
        rng.uniform(1.2, 3.4, n),
        rng.uniform(1.4, 2.4, n),
        rng.uniform(0.02, 0.12, n),
        rng.uniform(2.0, 6.0, n),
        rng.uniform(0.0, 20.0, n),
        rng.uniform(18.0, 38.0, n),
    ]))
    y_parts.extend(["thermal_overload"] * n)

    X = np.vstack(X_parts)
    y = np.asarray(y_parts)
    clf = RandomForestClassifier(
        n_estimators=80,
        max_depth=8,
        class_weight="balanced",
        random_state=42,
    )
    clf.fit(X, y)
    _CACHED_FAULT_CLF = clf
    return clf


def _compute_degradation_stage(
    latest: dict[str, Any],
    residual: float,
    pearson_r: float,
    has_vibration: bool,
    baseline_medians: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Classify machine into Stage 0-4 degradation progression."""
    vib = float(_safe_float(latest.get("vibration"), 1.2) or 1.2) if has_vibration else 1.2
    crest = float(_safe_float(latest.get("crest_factor"), 1.65) or 1.65) if has_vibration else 1.65
    bpfo = float(_safe_float(latest.get("bpfo_band_rms"), 0.04) or 0.04) if has_vibration else 0.04
    temp = float(_safe_float(latest.get("temperature"), 32.0) or 32.0)
    cur = float(_safe_float(latest.get("current"), 0.0) or 0.0)

    base_bpfo = float((baseline_medians or {}).get("bpfo_band_rms") or 0.05)

    if cur <= 1.5:
        return dict(WEAR_STAGES[0], short="Standby")

    if (has_vibration and vib > 4.5) or temp > 58.0 or residual > 3.2:
        return dict(WEAR_STAGES[4])
    if (has_vibration and vib > 2.5) or (residual > 1.3 and (not has_vibration or pearson_r > 0.45)):
        return dict(WEAR_STAGES[3])
    if has_vibration and (bpfo > max(0.16, base_bpfo * 2.2) or (crest >= 2.6 and vib > 1.9)):
        return dict(WEAR_STAGES[2])
    if has_vibration and crest >= 2.2:
        return dict(WEAR_STAGES[1])
    if not has_vibration and (residual > 0.9 or temp > 48.0):
        return dict(WEAR_STAGES[2])
    return dict(WEAR_STAGES[0])


def _feedback_adjustment(
    feedback_rows: list[dict[str, Any]] | None,
    latest: dict[str, Any],
    residual: float,
) -> dict[str, Any]:
    """Compute Active Learning anomaly threshold offset and class boost from closed technician outcomes."""
    if not feedback_rows:
        return {"falseAlarmCount": 0, "thresholdOffset": 0.0, "classBoosts": {}, "nearbyFalseAlarm": False}

    false_alarms = 0
    nearby_fa = False
    class_counts: dict[str, int] = {}

    cur = float(_safe_float(latest.get("current"), 13.8) or 13.8)
    temp = float(_safe_float(latest.get("temperature"), 35.0) or 35.0)
    flow = float(_safe_float(latest.get("flow"), 85.0) or 85.0)

    for fb in feedback_rows:
        finding = str(fb.get("actual_finding") or "").strip().lower()
        if not finding:
            continue
        if finding == "false_alarm":
            false_alarms += 1
            snap = fb.get("feature_snapshot") or {}
            s_cur = _safe_float(snap.get("current"), None)
            s_temp = _safe_float(snap.get("temperature"), None)
            s_flow = _safe_float(snap.get("flow"), None)
            if (
                s_cur is not None
                and s_temp is not None
                and abs(cur - s_cur) <= 1.2
                and abs(temp - s_temp) <= 4.0
                and (s_flow is None or abs(flow - s_flow) <= 10.0)
                and abs(residual) <= 1.6
            ):
                nearby_fa = True
        else:
            class_counts[finding] = class_counts.get(finding, 0) + 1

    # Gentle false-positive suppression when technicians verified conditions as benign
    offset = min(0.14, false_alarms * 0.03) + (0.08 if nearby_fa else 0.0)
    boosts: dict[str, float] = {}
    total_confirmed = sum(class_counts.values())
    if total_confirmed > 0:
        for k, cnt in class_counts.items():
            boosts[k] = min(0.25, 0.12 * (cnt / total_confirmed))

    return {
        "falseAlarmCount": false_alarms,
        "thresholdOffset": round(offset, 4),
        "classBoosts": boosts,
        "nearbyFalseAlarm": nearby_fa,
    }


def classify_fault_mode(
    latest: dict[str, Any],
    residual: float,
    wear_stage: dict[str, Any],
    has_vibration: bool,
    nominal_flow: float = 88.0,
    nominal_temp: float = 38.0,
    feedback_adj: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Predict dominant physical fault category using RandomForest + Active Learning adjustments."""
    cur = float(_safe_float(latest.get("current"), 0.0) or 0.0)
    if cur <= 1.5:
        return {
            "primaryCode": "normal",
            "primaryFault": "Standby / Unit Idle",
            "confidencePct": 96,
            "wearStage": 0,
            "stageLabel": wear_stage["label"],
            "explanation": "Motor current <= 1.5 A; equipment is powered down or idling cleanly.",
            "recommendedAction": "No intervention needed during idle state.",
            "probabilities": {"normal": 0.96},
            "feedbackAdjusted": False,
        }

    vib = float(_safe_float(latest.get("vibration"), 1.2) or 1.2) if has_vibration else (1.3 + max(0.0, residual) * 0.8)
    crest = float(_safe_float(latest.get("crest_factor"), 1.65) or 1.65) if has_vibration else 1.65
    bpfo = float(_safe_float(latest.get("bpfo_band_rms"), 0.04) or 0.04) if has_vibration else 0.04
    temp = float(_safe_float(latest.get("temperature"), 32.0) or 32.0)
    flow = float(_safe_float(latest.get("flow"), nominal_flow) or nominal_flow)

    flow_deficit_pct = max(0.0, ((nominal_flow - flow) / max(10.0, nominal_flow)) * 100.0)
    temp_excess = max(0.0, temp - nominal_temp)

    clf = _get_fault_classifier()
    vec = np.array([[vib, crest, bpfo, residual, flow_deficit_pct, temp_excess]], dtype=float)
    raw_probs = clf.predict_proba(vec)[0]
    classes = list(clf.classes_)
    probs = {cls_name: float(p) for cls_name, p in zip(classes, raw_probs)}

    # Physics tie-breakers & active-learning weights
    fb = feedback_adj or {}
    boosts = fb.get("classBoosts") or {}
    for cls_name, delta in boosts.items():
        if cls_name in probs:
            probs[cls_name] += float(delta)

    if fb.get("nearbyFalseAlarm") and wear_stage["stage"] <= 2:
        probs["normal"] = probs.get("normal", 0.0) + 0.35

    total_p = sum(probs.values()) or 1.0
    probs = {k: round(v / total_p, 3) for k, v in probs.items()}

    # If everything sits cleanly within nominal stage 0 and no large electrical/flow loss, stay Normal
    if wear_stage["stage"] == 0 and flow_deficit_pct < 18.0 and temp_excess < 15.0 and abs(residual) < 1.2:
        probs["normal"] = max(probs.get("normal", 0.0), 0.72)

    primary_code = max(probs.items(), key=lambda item: item[1])[0]
    confidence_pct = int(min(99, max(42, round(probs[primary_code] * 100))))

    action_map = {
        "normal": "Continue automated monitoring; next scheduled routine check stands.",
        "bearing_wear": "Inspect bearing housing, re-lubricate with NLGI #2 grease, and verify 3.2x BPFO spectrum.",
        "loose_belt": "Check drive belt tension, sheave alignment, and mounting bolt torque (Lockout/Tagout first).",
        "clogged_filter": "Clean suction strainer / flush intake valve and inspect AHU filter differential pressure.",
        "thermal_overload": "Check cooling airflow, ambient cabinet temperature, and verify 3-phase current balance.",
    }

    if primary_code == "bearing_wear":
        explanation = f"Crest Factor ({crest:.2f}) & BPFO energy ({bpfo:.2f}) with +{residual:+.2f}A residual drag point to bearing spalling."
    elif primary_code == "loose_belt":
        explanation = f"Elevated RMS vibration ({vib:.2f} mm/s) with moderate Crest Factor ({crest:.2f}) indicates belt slip or imbalance."
    elif primary_code == "clogged_filter":
        explanation = f"Flow dropped {flow_deficit_pct:.0f}% below baseline while current residual is {residual:+.2f}A -> flow restriction."
    elif primary_code == "thermal_overload":
        explanation = f"Thermal excess (+{temp_excess:.1f}°C) accompanied by +{residual:.2f}A motor current draw."
    else:
        explanation = "Vibration, residual motor current, and flow remain consistent with learned healthy baseline."

    return {
        "primaryCode": primary_code,
        "primaryFault": FAULT_DISPLAY_MAP.get(primary_code, primary_code),
        "confidencePct": confidence_pct,
        "wearStage": wear_stage["stage"],
        "stageLabel": wear_stage["label"],
        "explanation": explanation,
        "recommendedAction": action_map.get(primary_code, action_map["normal"]),
        "probabilities": probs,
        "feedbackAdjusted": bool(boosts or fb.get("nearbyFalseAlarm")),
    }


def _parse_elapsed_days(rows: list[dict[str, Any]]) -> np.ndarray:
    """Extract elapsed operating days from timestamps, falling back to 6-hr step spacing."""
    parsed: list[datetime | None] = []
    for r in rows:
        ts = r.get("timestamp")
        if isinstance(ts, str) and ts.strip():
            try:
                norm = ts.strip().replace("Z", "+00:00")
                dt = datetime.fromisoformat(norm)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                else:
                    dt = dt.astimezone(timezone.utc)
                parsed.append(dt)
                continue
            except ValueError:
                pass
        parsed.append(None)

    valid_pts = [(idx, dt) for idx, dt in enumerate(parsed) if dt is not None]
    if len(valid_pts) >= 2:
        t0 = valid_pts[0][1]
        t_last = valid_pts[-1][1]
        total_days = (t_last - t0).total_seconds() / 86400.0
        if total_days >= 0.01:
            out = np.zeros(len(rows), dtype=float)
            for idx, dt in enumerate(parsed):
                if dt is not None:
                    out[idx] = max(0.0, (dt - t0).total_seconds() / 86400.0)
                else:
                    out[idx] = (idx / max(1, len(rows) - 1)) * total_days
            return out

    # Fallback: synthetic/burst rows without multi-hour span use 6-hour virtual progression step
    return np.arange(len(rows), dtype=float) * (1.0 / 6.0)


def _compute_stage_exponential_forecast(
    rows: list[dict[str, Any]],
    latest: dict[str, Any],
    residual: float,
    wear_stage: dict[str, Any],
    has_vibration: bool,
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Fit exponential wear curve ln(D) = k*t + c anchored to elapsed time & Stage 1-4 severity."""
    p = params or {}
    nom_cur = float(p.get("nominalCurrentA", 13.8))
    cur_list = [float(_safe_float(r.get("current"), nom_cur) or nom_cur) for r in rows]
    vib_list = [float(_safe_float(r.get("vibration"), 1.2) or 1.2) for r in rows] if has_vibration else [1.2] * len(rows)

    # Current slope per reading (preserved for UI/test continuity)
    x_idx = np.arange(len(cur_list), dtype=float)
    current_slope = float(np.polyfit(x_idx, cur_list, 1)[0]) if len(cur_list) >= 3 and np.std(cur_list) > 1e-6 else 0.0

    # Normalized composite health risk index D(t) in [0.05, 0.99]
    def row_damage(r_vib: float, r_cur: float, r_temp: float, r_crest: float) -> float:
        vib_term = max(0.0, (r_vib - 1.2) / 6.5) if has_vibration else 0.0
        crest_term = max(0.0, (r_crest - 1.8) / 5.5) * 0.45 if has_vibration else 0.0
        cur_term = max(0.0, (r_cur - nom_cur) / 6.0)
        temp_term = max(0.0, (r_temp - 40.0) / 35.0)
        return float(np.clip(0.06 + 0.48 * vib_term + 0.30 * cur_term + 0.16 * temp_term + crest_term, 0.05, 0.96))

    d_series = np.array([
        row_damage(
            vib_list[i],
            cur_list[i],
            float(_safe_float(rows[i].get("temperature"), 35.0) or 35.0),
            float(_safe_float(rows[i].get("crest_factor"), 1.65) or 1.65),
        )
        for i in range(len(rows))
    ])

    t_days = _parse_elapsed_days(rows)
    if len(d_series) >= 3 and np.std(d_series) > 1e-4 and float(t_days[-1] - t_days[0]) > 1e-4:
        tail_n = min(len(d_series), 24)
        t_tail = t_days[-tail_n:] - t_days[-tail_n]
        y_log = np.log(np.maximum(d_series[-tail_n:], 0.04))
        exp_growth = float(np.polyfit(t_tail, y_log, 1)[0]) if np.std(t_tail) > 1e-6 else 0.0
        exp_growth = float(np.clip(exp_growth, -0.02, 0.22))
    else:
        exp_growth = 0.0

    latest_d = float(d_series[-1])
    stage_num = int(wear_stage["stage"])
    # Ensure Stage 1-4 reflects non-linear acceleration
    stage_rate_floor = {0: 0.004, 1: 0.035, 2: 0.068, 3: 0.115, 4: 0.165}.get(stage_num, 0.01)
    if stage_num == 0 and abs(residual) < 1.2 and current_slope <= 0.03:
        eff_rate = max(0.002, min(exp_growth, 0.025))
    else:
        eff_rate = max(exp_growth, stage_rate_floor)

    if stage_num == 0 and latest_d < 0.15:
        latest_d = max(0.05, min(0.14, latest_d))

    series = []
    for day in range(14):
        base = float(np.clip(latest_d * np.exp(eff_rate * day), 0.03, 0.99))
        band = 0.04 + (day * 0.006)
        series.append({
            "day": day,
            "base": round(base, 3),
            "upper": round(min(0.99, base + band), 3),
            "lower": round(max(0.0, base - band * 0.75), 3),
        })

    hit_day = next((pt["day"] for pt in series if pt["base"] >= 0.85), None)
    return {
        "method": "Stage-Based Exponential RUL (ISO 20816-3 + Arrhenius)",
        "currentSlopePerReading": round(current_slope, 4),
        "exponentialGrowthPerDay": round(eff_rate, 4),
        "degradationStage": stage_num,
        "stageLabel": wear_stage["label"],
        "daysToActionLimit": hit_day,
        "series": series,
    }


def _compute_cost_analysis(
    current: float,
    wear_stage: dict[str, Any],
    is_anomalous: bool,
    fault_name: str,
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute 'Wait vs. Act' economics matching src/lib/facility.js excessKw formula."""
    p = params or {}
    nom_cur = float(p.get("nominalCurrentA", 13.8))
    voltage = float(p.get("ratedVoltageV", 400.0))
    pf = float(p.get("powerFactor", 0.85))
    tariff_usd = float(p.get("electricityCostPerKwh", 0.12))

    nom_kw = (voltage * np.sqrt(3.0) * nom_cur * pf) / 1000.0
    actual_kw = (voltage * np.sqrt(3.0) * max(0.0, current) * pf) / 1000.0 if current > 1.5 else 0.0
    excess_kw = max(0.0, actual_kw - nom_kw) if current > 1.5 else 0.0
    daily_waste_usd = excess_kw * 24.0 * tariff_usd

    stage_num = int(wear_stage["stage"])
    if current <= 1.5 or (stage_num == 0 and not is_anomalous):
        return {
            "excessKw": round(excess_kw, 2),
            "dailyWasteUsd": round(daily_waste_usd, 2),
            "actTodayCostUsd": 0,
            "wait7dRiskCostUsd": round(daily_waste_usd * 7.0, 2),
            "recommendation": "Nominal efficiency — no corrective downtime spend required.",
        }

    act_cost = 18 if stage_num <= 2 else 45
    wait_risk = round(daily_waste_usd * 7.0 + (220 if stage_num == 1 else 420 if stage_num == 2 else 640), 2)
    return {
        "excessKw": round(excess_kw, 2),
        "dailyWasteUsd": round(daily_waste_usd, 2),
        "actTodayCostUsd": act_cost,
        "wait7dRiskCostUsd": wait_risk,
        "recommendation": (
            f"45-min preventive service today (~${act_cost} & 0h unplanned downtime) vs. "
            f"waiting 7 days (~${int(round(wait_risk))} reactive {fault_name.split('(')[0].strip().lower()} & energy loss)."
        ),
    }


def compute_diagnostics(
    rows: list[dict[str, Any]],
    params: dict[str, Any] | None = None,
    asset_id: str = "AHU-03",
    model_artifact: dict[str, Any] | None = None,
    feedback_rows: list[dict[str, Any]] | None = None,
    models_dir: str | None = None,
) -> dict[str, Any]:
    """Run full AEGIS diagnostic pipeline over recent telemetry history (oldest -> newest)."""
    if not rows:
        return {
            "hasHistory": False,
            "sampleCount": 0,
            "baselineSource": "none",
            "model": "IsolationForest + HuberRegressor + Stage-Based RUL",
            "iso20816": classify_iso_20816_3(None),
            "hardwareDoctor": diagnose_sensor_health([]),
            "ashrae36": {"unitRunning": False, "flags": []},
            "calibrationStatus": {
                "calibrated": False,
                "assetId": asset_id,
                "baselineCount": 0,
                "trainedAt": None,
                "hasVibrationSensor": False,
            },
        }

    hw_doctor = diagnose_sensor_health(rows)
    clean_rows = _sanitize_rows(rows, hw_doctor)
    latest = dict(clean_rows[-1])
    raw_latest = dict(rows[-1])

    loaded_artifact = model_artifact if model_artifact is not None else load_asset_model(asset_id, models_dir=models_dir)

    latest_vib = _safe_float(raw_latest.get("vibration"), None)
    has_vibration = latest_vib is not None and raw_latest.get("mpu_connected") is not False

    cur = float(_safe_float(latest.get("current"), 0.0) or 0.0)
    temp = float(_safe_float(latest.get("temperature"), 30.0) or 30.0)
    hum = float(_safe_float(latest.get("humidity"), 50.0) or 50.0)
    flow = float(_safe_float(latest.get("flow"), 85.0) or 85.0)
    vib_val = float(_safe_float(latest.get("vibration"), 1.2) or 1.2)
    unit_running = cur > 1.5

    # Step 1: HuberRegressor electrical residual model
    huber_bundle = loaded_artifact.get("huber") if loaded_artifact else None
    residual_source = "calibrated_huber" if huber_bundle else "physics_nominal"
    if huber_bundle is None and len(clean_rows) >= 12:
        healthy_subset = [
            r for r in clean_rows[:-1]
            if (_safe_float(r.get("current"), 0.0) or 0.0) > 1.5
            and _safe_float(r.get("temperature"), 0.0) <= 46.0
            and (_safe_float(r.get("vibration"), 1.2) or 1.2) <= 2.4
        ]
        if len(healthy_subset) >= 10:
            huber_bundle = _fit_huber_residual_model(healthy_subset, params=params)
            if huber_bundle is not None:
                residual_source = "adaptive_huber"

    expected_cur = _predict_expected_current(huber_bundle, flow, temp, params=params)
    current_residual = (cur - expected_cur) if unit_running else 0.0

    # EWMA smoothing on active telemetry for residual telemetry insight
    cur_ewma = _ewma_series([float(_safe_float(r.get("current"), cur) or cur) for r in clean_rows], span=5)

    # Step 2: IsolationForest baseline selection & scoring
    residuals_all = [
        (float(_safe_float(r.get("current"), 0.0) or 0.0)
         - _predict_expected_current(
             huber_bundle,
             float(_safe_float(r.get("flow"), 85.0) or 85.0),
             float(_safe_float(r.get("temperature"), 30.0) or 30.0),
             params=params,
         ))
        if (_safe_float(r.get("current"), 0.0) or 0.0) > 1.5 else 0.0
        for r in clean_rows
    ]

    artifact_matches_vib = bool(loaded_artifact and loaded_artifact.get("has_vibration") == has_vibration)
    if artifact_matches_vib and loaded_artifact.get("iso_forest") is not None:
        baseline_source = "calibrated_model"
        scaler = loaded_artifact["scaler"]
        iso = loaded_artifact["iso_forest"]
        X_all = _extract_feature_matrix(clean_rows, include_vibration=has_vibration, residuals=residuals_all)
        X_scaled = scaler.transform(X_all)
        raw_decision = float(iso.decision_function(X_scaled[-1:].reshape(1, -1))[0])
        healthy_ref_count = int(loaded_artifact.get("baseline_count", 0))
    else:
        healthy_rows = [
            r for r in clean_rows[:-1]
            if (r.get("status") == "Normal" or str(r.get("status") or "").lower() == "normal")
            and (_safe_float(r.get("current"), 0.0) or 0.0) > 1.5
            and (_safe_float(r.get("vibration"), 1.2) or 1.2) <= 2.5
        ]
        if len(healthy_rows) >= 30:
            baseline_source = "historical_nominal"
            healthy_res = [
                float(_safe_float(r.get("current"), 0.0) or 0.0)
                - _predict_expected_current(
                    huber_bundle,
                    float(_safe_float(r.get("flow"), 85.0) or 85.0),
                    float(_safe_float(r.get("temperature"), 30.0) or 30.0),
                    params=params,
                )
                for r in healthy_rows
            ]
            X_healthy = _extract_feature_matrix(healthy_rows, include_vibration=has_vibration, residuals=healthy_res)
        else:
            baseline_source = "synthetic_nominal"
            X_healthy = _healthy_reference_vectors(params=params, has_vibration=has_vibration)

        healthy_ref_count = int(len(X_healthy))
        scaler = RobustScaler().fit(X_healthy)
        iso = IsolationForest(n_estimators=100, contamination=0.05, random_state=42)
        iso.fit(scaler.transform(X_healthy))

        X_latest = _extract_feature_matrix([latest], include_vibration=has_vibration, residuals=[current_residual])
        raw_decision = float(iso.decision_function(scaler.transform(X_latest))[0])

    # Active Learning feedback threshold adjustment
    fb_adj = _feedback_adjustment(feedback_rows, latest, current_residual)
    effective_decision = raw_decision + fb_adj["thresholdOffset"]
    anomaly_score = float(np.clip(50.0 + (-raw_decision * 160.0), 1.0, 99.0))
    is_anomalous = bool(unit_running and effective_decision < 0.0)

    # Standby units (off/idle) are not anomalous unless a hardware sensor fault occurred
    if not unit_running:
        anomaly_score = min(anomaly_score, 18.0)

    # Step 3: Vibration vs Current Pearson correlation
    pts = [
        {
            "vib": round(float(_safe_float(r.get("vibration"), 0.0) or 0.0), 2),
            "cur": round(float(_safe_float(r.get("current"), 0.0) or 0.0), 2),
            "status": r.get("status") or "Normal",
        }
        for r in clean_rows[-40:]
        if _safe_float(r.get("vibration"), None) is not None and (_safe_float(r.get("current"), 0.0) or 0.0) > 1.5
    ]
    corr_stats = _safe_pearson([pt["vib"] for pt in pts], [pt["cur"] for pt in pts])
    corr_stats["points"] = pts

    # Step 4: ASHRAE Guideline 36 active operating rule engine (suppressed when standby)
    ashrae_flags: list[str] = []
    if unit_running:
        if has_vibration and vib_val > 2.5:
            ashrae_flags.append(f"ISO 20816-3 Excess Vibration ({vib_val:.2f} mm/s)")
        if temp > 48.0:
            ashrae_flags.append(f"Thermal Rise Alert ({temp:.1f}°C > 48°C ceiling)")
        if flow < 65.0:
            ashrae_flags.append(f"Low Chilled-Water Flow ({flow:.1f} L/min < 65 L/min)")
        if current_residual > 1.6 or cur > 16.5:
            ashrae_flags.append(f"Motor Current Drag ({cur:.2f}A vs {expected_cur:.2f}A expected)")
        if hum > 80.0:
            ashrae_flags.append(f"High Ambient Condensation Risk ({hum:.0f}% RH)")

    # Step 5: Wear Stage, Fault Classification, Exponential RUL & Cost of Waiting
    baseline_medians = loaded_artifact.get("baseline_medians") if loaded_artifact else None
    wear_stage = _compute_degradation_stage(
        latest, current_residual, float(corr_stats["pearsonR"]), has_vibration, baseline_medians=baseline_medians
    )
    nominal_flow = float((baseline_medians or {}).get("flow") or (params or {}).get("nominalFlowLpm", 88.0))
    nominal_temp = float((baseline_medians or {}).get("temperature") or (params or {}).get("nominalTempC", 38.0))

    fault_diag = classify_fault_mode(
        latest,
        current_residual,
        wear_stage,
        has_vibration,
        nominal_flow=nominal_flow,
        nominal_temp=nominal_temp,
        feedback_adj=fb_adj,
    )

    forecast = _compute_stage_exponential_forecast(
        clean_rows, latest, current_residual, wear_stage, has_vibration, params=params
    )

    cost_analysis = _compute_cost_analysis(
        cur, wear_stage, is_anomalous or bool(ashrae_flags), fault_diag["primaryFault"], params=params
    )

    iso20816 = classify_iso_20816_3(latest_vib if has_vibration else None)

    latest_payload = dict(raw_latest)
    latest_payload["currentResidual"] = round(current_residual, 3)
    latest_payload["expectedCurrent"] = round(expected_cur, 2)
    latest_payload["currentEwma"] = round(float(cur_ewma[-1]), 2) if cur_ewma else round(cur, 2)
    latest_payload["wearStage"] = wear_stage["stage"]

    return {
        "hasHistory": True,
        "sampleCount": len(clean_rows),
        "baselineSource": baseline_source,
        "model": (
            f"RobustScaler + IsolationForest ({baseline_source}) + HuberRegressor ({residual_source}) + Stage RUL"
        ),
        "healthyReferenceCount": healthy_ref_count,
        "latest": latest_payload,
        "iso20816": iso20816,
        "isolationForest": {
            "isAnomalous": is_anomalous,
            "anomalyScore": round(anomaly_score, 1),
            "rawDecision": round(raw_decision, 4),
            "thresholdOffset": fb_adj["thresholdOffset"],
            "feedbackSuppressed": bool(fb_adj["nearbyFalseAlarm"] and not is_anomalous and raw_decision < 0.0),
        },
        "residualModel": {
            "active": True,
            "source": residual_source,
            "expectedCurrent": round(expected_cur, 2),
            "actualCurrent": round(cur, 2),
            "residualA": round(current_residual, 3),
            "baselineMaeA": round(float(huber_bundle.get("mae", 0.25)), 3) if huber_bundle else None,
        },
        "correlation": corr_stats,
        "forecast": forecast,
        "ashrae36": {
            "unitRunning": unit_running,
            "flags": ashrae_flags,
        },
        "hardwareDoctor": hw_doctor,
        "faultDiagnosis": fault_diag,
        "calibrationStatus": {
            "calibrated": bool(loaded_artifact),
            "assetId": asset_id,
            "baselineCount": int(loaded_artifact.get("baseline_count", 0)) if loaded_artifact else 0,
            "trainedAt": loaded_artifact.get("trained_at") if loaded_artifact else None,
            "hasVibrationSensor": has_vibration,
            "falseAlarmFeedbackCount": fb_adj["falseAlarmCount"],
        },
        "costAnalysis": cost_analysis,
    }
