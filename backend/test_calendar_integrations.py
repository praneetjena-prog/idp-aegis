import os
import sys
import time
import shutil
import tempfile
import unittest
from urllib.parse import urlparse, parse_qs

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import app as app_module
from security import create_hs256_jwt, verify_oauth_state


TEST_JWT_SECRET = "test-calendar-hs256-secret-key-0123456789"
TEST_ADMIN_SECRET = "test-calendar-admin-secret-0123"


def make_jwt(sub, email, secret=TEST_JWT_SECRET):
    claims = {
        "sub": sub,
        "email": email,
        "role": "authenticated",
        "iat": int(time.time()),
        "exp": int(time.time()) + 3600,
    }
    return create_hs256_jwt(claims, secret)


class TestCalendarIntegrations(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.orig_db = app_module.DATABASE
        cls.orig_jwt_secret = app_module.app.config.get("JWT_SECRET")
        cls.orig_admin_secret = app_module.app.config.get("ADMIN_SECRET")

        cls.tmp_dir = tempfile.mkdtemp(prefix="aegis_cal_test_")
        app_module.DATABASE = os.path.join(cls.tmp_dir, "test_calendar.db")
        app_module.app.config["TESTING"] = True
        app_module.app.config["JWT_SECRET"] = TEST_JWT_SECRET
        app_module.app.config["ADMIN_SECRET"] = TEST_ADMIN_SECRET
        app_module.init_db()

        client = app_module.app.test_client()
        for uid, email, role, fac in [
            ("cal-mgr-1", "cal.mgr@facility.org", "manager", "FACILITY-01"),
            ("cal-tech-1", "cal.tech@facility.org", "technician", "FACILITY-01"),
            ("cal-aud-1", "cal.aud@facility.org", "auditor", "FACILITY-01"),
            ("cal-feat-1", "cal.feat@example.com", "feature_user", None),
        ]:
            res = client.post(
                "/api/users/assign-role",
                headers={"X-Admin-Secret": TEST_ADMIN_SECRET},
                json={"id": uid, "email": email, "role": role, "facility_id": fac},
            )
            assert res.status_code == 200, f"Seed role failed for {email}: {res.get_data(as_text=True)}"

    @classmethod
    def tearDownClass(cls):
        app_module.DATABASE = cls.orig_db
        if cls.orig_jwt_secret is None:
            app_module.app.config.pop("JWT_SECRET", None)
        else:
            app_module.app.config["JWT_SECRET"] = cls.orig_jwt_secret
        if cls.orig_admin_secret is None:
            app_module.app.config.pop("ADMIN_SECRET", None)
        else:
            app_module.app.config["ADMIN_SECRET"] = cls.orig_admin_secret
        shutil.rmtree(cls.tmp_dir, ignore_errors=True)

    def setUp(self):
        self.client = app_module.app.test_client()
        self.mgr_headers = {"Authorization": f"Bearer {make_jwt('cal-mgr-1', 'cal.mgr@facility.org')}"}
        self.tech_headers = {"Authorization": f"Bearer {make_jwt('cal-tech-1', 'cal.tech@facility.org')}"}
        self.aud_headers = {"Authorization": f"Bearer {make_jwt('cal-aud-1', 'cal.aud@facility.org')}"}
        self.feat_headers = {"Authorization": f"Bearer {make_jwt('cal-feat-1', 'cal.feat@example.com')}"}
        for env_key in ["GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET", "MICROSOFT_CLIENT_ID", "MICROSOFT_CLIENT_SECRET"]:
            os.environ.pop(env_key, None)

    def test_calendar_endpoints_fail_closed(self):
        # Unauthenticated requests -> 401
        self.assertEqual(self.client.get("/api/calendar/events").status_code, 401)
        self.assertEqual(self.client.post("/api/calendar/events", json={"title": "X"}).status_code, 401)
        self.assertEqual(self.client.get("/api/calendar/google/auth-url").status_code, 401)

        # feature_user -> 403
        self.assertEqual(self.client.get("/api/calendar/events", headers=self.feat_headers).status_code, 403)
        self.assertEqual(self.client.post("/api/calendar/events", headers=self.feat_headers, json={"title": "X"}).status_code, 403)
        self.assertEqual(self.client.get("/api/calendar/google/auth-url", headers=self.feat_headers).status_code, 403)

    def test_calendar_status_endpoint(self):
        res = self.client.get("/api/calendar/status", headers=self.mgr_headers)
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertIn("google", data)
        self.assertIn("microsoft", data)
        self.assertIn("ical", data)
        self.assertFalse(data["google"]["configured"])
        self.assertFalse(data["google"]["connected"])
        self.assertFalse(data["microsoft"]["configured"])
        self.assertFalse(data["microsoft"]["connected"])
        self.assertTrue(data["ical"]["export_supported"])

    def test_calendar_events_retrieval(self):
        res = self.client.get("/api/calendar/events", headers=self.tech_headers)
        self.assertEqual(res.status_code, 200)
        events = res.get_json()
        self.assertIsInstance(events, list)
        self.assertGreaterEqual(len(events), 6)
        self.assertTrue(any(e["id"] == "pm-ahu03-urgent" for e in events))

    def test_create_and_update_event_rbac(self):
        new_event = {
            "asset_id": "cw-pump-02",
            "asset_code": "CW-PUMP-02",
            "title": "Unit Test Mechanical Seal Flush",
            "date": "2026-10-30",
            "start_time": "10:00",
            "end_time": "12:00",
            "priority": "attention",
            "technician": "A. Kumar",
        }

        # Technicians and auditors cannot schedule new PM events
        self.assertEqual(self.client.post("/api/calendar/events", headers=self.tech_headers, json=new_event).status_code, 403)
        self.assertEqual(self.client.post("/api/calendar/events", headers=self.aud_headers, json=new_event).status_code, 403)

        create_res = self.client.post("/api/calendar/events", headers=self.mgr_headers, json=new_event)
        self.assertEqual(create_res.status_code, 201)
        event_id = create_res.get_json()["id"]

        # Technician cannot alter non-status fields alone, but can mark completed
        self.assertEqual(
            self.client.put(
                f"/api/calendar/events/{event_id}",
                headers=self.tech_headers,
                json={"date": "2026-11-01"},
            ).status_code,
            403,
        )
        tech_upd = self.client.put(
            f"/api/calendar/events/{event_id}",
            headers=self.tech_headers,
            json={"status": "completed"},
        )
        self.assertEqual(tech_upd.status_code, 200)

        # Auditor is read-only
        self.assertEqual(
            self.client.put(f"/api/calendar/events/{event_id}", headers=self.aud_headers, json={"status": "scheduled"}).status_code,
            403,
        )

        # Manager can reschedule and delete
        mgr_upd = self.client.put(
            f"/api/calendar/events/{event_id}",
            headers=self.mgr_headers,
            json={"status": "scheduled", "date": "2026-10-31"},
        )
        self.assertEqual(mgr_upd.status_code, 200)

        self.assertEqual(self.client.delete(f"/api/calendar/events/{event_id}", headers=self.tech_headers).status_code, 403)
        self.assertEqual(self.client.delete(f"/api/calendar/events/{event_id}", headers=self.mgr_headers).status_code, 200)

    def test_ical_feed_generation(self):
        res = self.client.get("/api/calendar/feed.ics", headers=self.mgr_headers)
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.mimetype, "text/calendar")
        text = res.get_data(as_text=True)
        self.assertIn("BEGIN:VCALENDAR", text)
        self.assertIn("BEGIN:VEVENT", text)
        self.assertIn("END:VCALENDAR", text)

    def test_ical_import_and_deduplication(self):
        ics_payload = """BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//Test Suite//EN
BEGIN:VEVENT
UID:test-import-dedup-001
DTSTART:20261115T090000Z
DTEND:20261115T110000Z
SUMMARY:Aegis PM: CHILLER-01 • Annual Eddy Current Inspection
DESCRIPTION:Test imported event
LOCATION:Plant Room A
END:VEVENT
END:VCALENDAR
"""
        # Non-manager blocked
        self.assertEqual(
            self.client.post("/api/calendar/ics/import", headers=self.tech_headers, json={"content": ics_payload}).status_code,
            403,
        )

        res1 = self.client.post("/api/calendar/ics/import", headers=self.mgr_headers, json={"content": ics_payload})
        self.assertEqual(res1.status_code, 200)
        self.assertEqual(res1.get_json()["imported_count"], 1)

        res2 = self.client.post("/api/calendar/ics/import", headers=self.mgr_headers, json={"content": ics_payload})
        self.assertEqual(res2.status_code, 200)
        self.assertEqual(res2.get_json()["imported_count"], 0)
        self.assertEqual(res2.get_json()["duplicate_count"], 1)

    def test_unconfigured_google_calendar_reports_clear_error(self):
        res = self.client.get("/api/calendar/google/auth-url", headers=self.mgr_headers)
        self.assertEqual(res.status_code, 400)
        data = res.get_json()
        self.assertIn("GOOGLE_CLIENT_ID", data.get("required_env_vars", []))

    def test_configured_google_calendar_generates_auth_url(self):
        os.environ["GOOGLE_CLIENT_ID"] = "mock-google-client-id"
        os.environ["GOOGLE_CLIENT_SECRET"] = "mock-google-client-secret"
        res = self.client.get("/api/calendar/google/auth-url", headers=self.mgr_headers)
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertTrue(data["configured"])
        self.assertIn("accounts.google.com", data["auth_url"])

        parsed = urlparse(data["auth_url"])
        state_val = parse_qs(parsed.query).get("state", [""])[0]
        claims = verify_oauth_state(state_val, app_module.app.config)
        self.assertIsNotNone(claims)
        self.assertEqual(claims["user_id"], "cal-mgr-1")

    def test_google_callback_rejects_tampered_state(self):
        os.environ["GOOGLE_CLIENT_ID"] = "mock-google-client-id"
        os.environ["GOOGLE_CLIENT_SECRET"] = "mock-google-client-secret"

        res_tampered = self.client.get("/api/calendar/google/callback?code=authcode123&state=forged.signature")
        self.assertEqual(res_tampered.status_code, 400)
        self.assertIn("state", res_tampered.get_json()["error"].lower())

    def test_unconfigured_microsoft_calendar_reports_clear_error(self):
        res = self.client.get("/api/calendar/microsoft/auth-url", headers=self.mgr_headers)
        self.assertEqual(res.status_code, 400)
        data = res.get_json()
        self.assertIn("MICROSOFT_CLIENT_ID", data.get("required_env_vars", []))

    def test_configured_microsoft_calendar_generates_auth_url(self):
        os.environ["MICROSOFT_CLIENT_ID"] = "mock-ms-client-id"
        os.environ["MICROSOFT_CLIENT_SECRET"] = "mock-ms-client-secret"
        res = self.client.get("/api/calendar/microsoft/auth-url", headers=self.mgr_headers)
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertTrue(data["configured"])
        self.assertIn("login.microsoftonline.com", data["auth_url"])

    def test_calendar_disconnect_is_user_isolated(self):
        conn = app_module.get_db()
        conn.execute("""
            INSERT OR REPLACE INTO calendar_integrations (
                user_id, provider, account_email, access_token, created_at, updated_at
            ) VALUES
                ('cal-mgr-1', 'google', 'mgr@gmail.com', 'tok-mgr', '2026-10-01', '2026-10-01'),
                ('cal-tech-1', 'google', 'tech@gmail.com', 'tok-tech', '2026-10-01', '2026-10-01')
        """)
        conn.commit()
        conn.close()

        res = self.client.post("/api/calendar/google/disconnect", headers=self.mgr_headers)
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.get_json()["status"], "disconnected")

        conn = app_module.get_db()
        mgr_row = conn.execute("SELECT * FROM calendar_integrations WHERE user_id = 'cal-mgr-1' AND provider = 'google'").fetchone()
        tech_row = conn.execute("SELECT * FROM calendar_integrations WHERE user_id = 'cal-tech-1' AND provider = 'google'").fetchone()
        conn.close()
        self.assertIsNone(mgr_row)
        self.assertIsNotNone(tech_row)


if __name__ == "__main__":
    unittest.main()
