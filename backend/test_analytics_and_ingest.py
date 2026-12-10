import os
import sys
import json
import math
import time
import shutil
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import app as app_module
from security import create_hs256_jwt
from analytics import analyze_vibration_waveform, classify_iso_20816_3, compute_diagnostics


TEST_JWT_SECRET = "test-analytics-jwt-secret-key-0123456789"
TEST_ADMIN_SECRET = "test-analytics-admin-secret-01234"
TEST_INGEST_KEY = "test-analytics-ingest-key-012345"


def make_jwt(sub, email):
    claims = {
        "sub": sub,
        "email": email,
        "role": "authenticated",
        "iat": int(time.time()),
        "exp": int(time.time()) + 3600,
    }
    return create_hs256_jwt(claims, TEST_JWT_SECRET)


class TestAnalyticsAndHardwareIngest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.orig_db = app_module.DATABASE
        cls.orig_jwt_secret = app_module.app.config.get("JWT_SECRET")
        cls.orig_admin_secret = app_module.app.config.get("ADMIN_SECRET")
        cls.orig_ingest_key = app_module.app.config.get("INGEST_KEY")
        cls.orig_log_dir = app_module.app.config.get("LOG_DIR")
        cls.orig_models_dir = app_module.app.config.get("MODELS_DIR")
        cls.orig_relay = app_module.app.config.get("DISABLE_SUPABASE_RELAY")

        cls.tmp_dir = tempfile.mkdtemp(prefix="aegis_ml_test_")
        cls.log_dir = os.path.join(cls.tmp_dir, "logs")
        cls.models_dir = os.path.join(cls.tmp_dir, "models")
        app_module.DATABASE = os.path.join(cls.tmp_dir, "test_analytics.db")
        app_module.app.config["TESTING"] = True
        app_module.app.config["JWT_SECRET"] = TEST_JWT_SECRET
        app_module.app.config["ADMIN_SECRET"] = TEST_ADMIN_SECRET
        app_module.app.config["INGEST_KEY"] = TEST_INGEST_KEY
        app_module.app.config["LOG_DIR"] = cls.log_dir
        app_module.app.config["MODELS_DIR"] = cls.models_dir
        app_module.app.config["DISABLE_SUPABASE_RELAY"] = True
        app_module.init_db()

        client = app_module.app.test_client()
        client.post(
            "/api/users/assign-role",
            headers={"X-Admin-Secret": TEST_ADMIN_SECRET},
            json={"id": "ml-tech-1", "email": "ml.tech@facility.org", "role": "technician", "facility_id": "FACILITY-01"},
        )
        client.post(
            "/api/users/assign-role",
            headers={"X-Admin-Secret": TEST_ADMIN_SECRET},
            json={"id": "ml-feat-1", "email": "ml.feat@example.com", "role": "feature_user"},
        )

    @classmethod
    def tearDownClass(cls):
        app_module.DATABASE = cls.orig_db
        for key, val in [
            ("JWT_SECRET", cls.orig_jwt_secret),
            ("ADMIN_SECRET", cls.orig_admin_secret),
            ("INGEST_KEY", cls.orig_ingest_key),
            ("LOG_DIR", cls.orig_log_dir),
            ("MODELS_DIR", cls.orig_models_dir),
            ("DISABLE_SUPABASE_RELAY", cls.orig_relay),
        ]:
            if val is None:
                app_module.app.config.pop(key, None)
            else:
                app_module.app.config[key] = val
        shutil.rmtree(cls.tmp_dir, ignore_errors=True)

    def setUp(self):
        self.client = app_module.app.test_client()
        self.tech_headers = {"Authorization": f"Bearer {make_jwt('ml-tech-1', 'ml.tech@facility.org')}"}
        self.feat_headers = {"Authorization": f"Bearer {make_jwt('ml-feat-1', 'ml.feat@example.com')}"}

    def test_fft_waveform_analysis_detects_frequency_and_impulsive_spall(self):
        fs = 400.0
        n = 256
        # Pure 30 Hz healthy vibration sine wave + 9.81 gravity DC offset
        nominal_wave = [9.81 + 0.35 * math.sin(2.0 * math.pi * 30.0 * (i / fs)) for i in range(n)]
        nom_res = analyze_vibration_waveform(nominal_wave, sample_rate_hz=fs, rated_rpm=1800.0)
        self.assertAlmostEqual(nom_res["dominant_freq_hz"], 30.0, delta=3.5)
        self.assertLess(nom_res["crest_factor"], 2.2)

        # Bearing outer-race 96 Hz (~3.2x 30Hz) harmonic + sharp periodic impacts
        fault_wave = [
            9.81
            + 0.4 * math.sin(2.0 * math.pi * 30.0 * (i / fs))
            + 1.6 * math.sin(2.0 * math.pi * 96.0 * (i / fs))
            + (12.0 if i % 64 == 0 else 0.0)
            for i in range(n)
        ]
        fault_res = analyze_vibration_waveform(fault_wave, sample_rate_hz=fs, rated_rpm=1800.0)
        self.assertGreater(fault_res["crest_factor"], 3.5)
        self.assertGreater(fault_res["bpfo_band_rms"], nom_res["bpfo_band_rms"])

    def test_iso_20816_and_isolation_forest_and_ashrae36_rules(self):
        self.assertEqual(classify_iso_20816_3(1.1)["zone"], "Zone A")
        self.assertEqual(classify_iso_20816_3(2.2)["zone"], "Zone B")
        self.assertEqual(classify_iso_20816_3(6.4)["zone"], "Zone C")
        self.assertEqual(classify_iso_20816_3(8.5)["zone"], "Zone D")

        # Healthy correlated trajectory -> low anomaly score
        healthy_rows = [
            {"vibration": 1.3 + (i * 0.02), "current": 13.7 + (i * 0.02), "temperature": 39.0, "humidity": 56.0, "flow": 88.0, "status": "Normal"}
            for i in range(20)
        ]
        nom_diag = compute_diagnostics(healthy_rows)
        self.assertFalse(nom_diag["isolationForest"]["isAnomalous"])
        self.assertEqual(len(nom_diag["forecast"]["series"]), 14)

        # Fault escalation trajectory -> high positive Pearson r & high IsolationForest score + ASHRAE flag
        fault_rows = healthy_rows + [
            {"vibration": 6.8, "current": 18.2, "temperature": 66.0, "humidity": 58.0, "flow": 54.0, "status": "Alert"}
        ]
        fault_diag = compute_diagnostics(fault_rows)
        self.assertGreater(fault_diag["isolationForest"]["anomalyScore"], nom_diag["isolationForest"]["anomalyScore"])
        self.assertGreater(fault_diag["correlation"]["pearsonR"], 0.6)
        self.assertTrue(fault_diag["ashrae36"]["unitRunning"])
        self.assertGreater(len(fault_diag["ashrae36"]["flags"]), 0)

        # Standby mode (current <= 1.5 A) suppresses ASHRAE active drag alarms
        idle_rows = [{"vibration": 0.2, "current": 0.3, "temperature": 55.0, "humidity": 60.0, "flow": 0.0, "status": "Normal"}]
        idle_diag = compute_diagnostics(idle_rows)
        self.assertFalse(idle_diag["ashrae36"]["unitRunning"])
        self.assertEqual(idle_diag["ashrae36"]["flags"], [])

    def test_end_to_end_ingest_to_ml_diagnostics_and_daily_logs(self):
        fs = 400.0
        vib_samples = [
            9.81 + 2.2 * math.sin(2.0 * math.pi * 93.3 * (i / fs)) + (11.0 if i % 64 == 0 else 0.0)
            for i in range(128)
        ]

        # Post waveform + metrics authenticated by X-Ingest-Key
        ingest_res = self.client.post(
            "/api/sensor-data",
            headers={"X-Ingest-Key": TEST_INGEST_KEY},
            json={
                "device_id": "aegis-node-01",
                "asset": "AHU-03",
                "temperature": 54.2,
                "humidity": 60.5,
                "current": 17.4,
                "flow": 52.0,
                "gas": 220,
                "sample_rate_hz": fs,
                "rated_rpm": 1750.0,
                "vib_samples": vib_samples,
            },
        )
        self.assertEqual(ingest_res.status_code, 201)
        body = ingest_res.get_json()
        self.assertIsNotNone(body["crest_factor"])
        self.assertIsNotNone(body["dominant_freq_hz"])
        self.assertIsNotNone(body["anomaly_score"])
        self.assertIn("ISO 20816-3", body["iso20816"]["standard"])

        # Diagnostics route must fail closed for unauthenticated and feature_user callers
        self.assertEqual(self.client.get("/api/diagnostics").status_code, 401)
        self.assertEqual(self.client.get("/api/diagnostics", headers=self.feat_headers).status_code, 403)

        diag_res = self.client.get("/api/diagnostics?limit=50", headers=self.tech_headers)
        self.assertEqual(diag_res.status_code, 200)
        diag = diag_res.get_json()
        self.assertTrue(diag["hasHistory"])
        self.assertTrue(diag["deviceStatus"]["online"])
        self.assertEqual(diag["latest"]["crest_factor"], body["crest_factor"])

        # Daily logs endpoint lists created CSV/JSONL archives & rejects traversal
        self.assertEqual(self.client.get("/api/telemetry/daily-logs").status_code, 401)
        self.assertEqual(
            self.client.get("/api/telemetry/daily-logs?date=../../etc/passwd", headers=self.tech_headers).status_code,
            400,
        )
        logs_res = self.client.get("/api/telemetry/daily-logs", headers=self.tech_headers)
        self.assertEqual(logs_res.status_code, 200)
        filenames = [item["filename"] for item in logs_res.get_json()["logs"]]
        csv_files = [fn for fn in filenames if fn.endswith(".csv")]
        jsonl_files = [fn for fn in filenames if fn.endswith(".jsonl")]
        self.assertGreaterEqual(len(csv_files), 1)
        self.assertGreaterEqual(len(jsonl_files), 1)

        date_str = csv_files[0].replace("telemetry_", "").replace(".csv", "")
        dl_csv = self.client.get(f"/api/telemetry/daily-logs?date={date_str}&format=csv", headers=self.tech_headers)
        self.assertEqual(dl_csv.status_code, 200)
        self.assertIn("dominant_freq_hz", dl_csv.get_data(as_text=True))

    def test_hardware_doctor_detects_wiring_faults_and_4sensor_mode(self):
        # 1. DHT22 0/0 timeout + MPU6050 flatline under active current
        bad_rows = [
            {"vibration": 0.0, "current": 14.1, "temperature": 0.0, "humidity": 0.0, "flow": 85.0, "status": "Normal"}
            for _ in range(4)
        ]
        bad_diag = compute_diagnostics(bad_rows)
        codes = {iss["code"] for iss in bad_diag["hardwareDoctor"]["issues"]}
        self.assertTrue(bad_diag["hardwareDoctor"]["hasWiringFault"])
        self.assertIn("dht22_timeout", codes)
        self.assertIn("mpu6050_flatline", codes)

        # 2. Intentional 4-sensor bench kit mode without MPU6050
        four_sensor_rows = [
            {"vibration": None, "mpu_connected": False, "current": 13.8 + i * 0.02, "temperature": 34.0, "humidity": 52.0, "flow": 88.0, "status": "Normal"}
            for i in range(10)
        ]
        four_diag = compute_diagnostics(four_sensor_rows)
        self.assertFalse(four_diag["hardwareDoctor"]["hasWiringFault"])
        self.assertEqual(four_diag["hardwareDoctor"]["sensorsDetected"]["mpu6050"], "absent")
        self.assertEqual(four_diag["iso20816"]["zone"], "N/A")

    def test_calibration_endpoint_and_push_to_learn_joblib_persistence(self):
        # Must fail closed for unauthenticated & feature_user callers
        self.assertEqual(self.client.post("/api/ml/calibrate", json={"asset": "PUMP-CAL"}).status_code, 401)
        self.assertEqual(self.client.post("/api/ml/calibrate", headers=self.feat_headers, json={"asset": "PUMP-CAL"}).status_code, 403)

        # Push 9 calibration_mode bursts from ESP32 button (no MPU6050) -> auto-trains model on >=8 rows
        last_body = None
        for idx in range(9):
            res = self.client.post(
                "/api/sensor-data",
                headers={"X-Ingest-Key": TEST_INGEST_KEY},
                json={
                    "device_id": "aegis-node-01",
                    "asset": "PUMP-CAL",
                    "mpu_connected": False,
                    "calibration_mode": True,
                    "temperature": 31.0 + idx * 0.3,
                    "humidity": 54.0,
                    "current": 13.4 + idx * 0.05,
                    "flow": 86.0 + idx * 0.5,
                    "gas": 180,
                },
            )
            self.assertEqual(res.status_code, 201)
            last_body = res.get_json()

        self.assertTrue(last_body["recalibrated"])
        self.assertTrue(os.path.isfile(os.path.join(self.models_dir, "PUMP-CAL.joblib")))

        # Explicit technician recalibration endpoint also succeeds
        cal_res = self.client.post("/api/ml/calibrate", headers=self.tech_headers, json={"asset": "PUMP-CAL", "limit": 40})
        self.assertEqual(cal_res.status_code, 200)
        self.assertTrue(cal_res.get_json()["calibrationStatus"]["calibrated"])

        diag_res = self.client.get("/api/diagnostics?asset_id=PUMP-CAL&limit=30", headers=self.tech_headers)
        self.assertEqual(diag_res.status_code, 200)
        diag = diag_res.get_json()
        self.assertEqual(diag["baselineSource"], "calibrated_model")
        self.assertTrue(diag["calibrationStatus"]["calibrated"])

    def test_work_order_feedback_active_learning_loop(self):
        wo_res = self.client.post(
            "/api/work-orders",
            headers=self.tech_headers,
            json={"id": "9901", "asset": "AHU-03", "diagnosis": "Bearing micro-impact advisory"},
        )
        self.assertEqual(wo_res.status_code, 201)

        fb_res = self.client.post(
            "/api/work-orders/9901/feedback",
            headers=self.tech_headers,
            json={"actual_finding": "false_alarm", "predicted_fault": "Bearing Wear", "mark_completed": True},
        )
        self.assertEqual(fb_res.status_code, 201)
        self.assertEqual(fb_res.get_json()["actualFinding"], "false_alarm")

        list_res = self.client.get("/api/ml/feedback?asset=AHU-03", headers=self.tech_headers)
        self.assertEqual(list_res.status_code, 200)
        self.assertGreaterEqual(list_res.get_json()["counts"].get("false_alarm", 0), 1)

        diag_res = self.client.get("/api/diagnostics?asset_id=AHU-03&limit=30", headers=self.tech_headers)
        self.assertEqual(diag_res.status_code, 200)
        self.assertGreaterEqual(diag_res.get_json()["calibrationStatus"]["falseAlarmFeedbackCount"], 1)


if __name__ == "__main__":
    unittest.main()
