import os
import sys
import json
import time
import shutil
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import app as app_module
from security import create_hs256_jwt


TEST_JWT_SECRET = "test-unit-hs256-jwt-secret-key-0123456789abcdef"
TEST_ADMIN_SECRET = "test-unit-admin-secret-987654321"
TEST_INGEST_KEY = "test-unit-device-ingest-key-abc123"


def make_jwt(sub="uid-user-1", email="user@example.com", exp_offset=3600, secret=TEST_JWT_SECRET):
    claims = {
        "sub": sub,
        "email": email,
        "role": "authenticated",
        "iat": int(time.time()),
        "exp": int(time.time()) + exp_offset,
    }
    return create_hs256_jwt(claims, secret)


class TestBackendAuthAndSecurity(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.orig_db = app_module.DATABASE
        cls.orig_jwt_secret = app_module.app.config.get("JWT_SECRET")
        cls.orig_admin_secret = app_module.app.config.get("ADMIN_SECRET")
        cls.orig_ingest_key = app_module.app.config.get("INGEST_KEY")

        cls.tmp_dir = tempfile.mkdtemp(prefix="aegis_auth_test_")
        app_module.DATABASE = os.path.join(cls.tmp_dir, "test_aegis.db")
        app_module.app.config["TESTING"] = True
        app_module.app.config["JWT_SECRET"] = TEST_JWT_SECRET
        app_module.app.config["ADMIN_SECRET"] = TEST_ADMIN_SECRET
        app_module.app.config["INGEST_KEY"] = TEST_INGEST_KEY
        app_module.init_db()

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
        if cls.orig_ingest_key is None:
            app_module.app.config.pop("INGEST_KEY", None)
        else:
            app_module.app.config["INGEST_KEY"] = cls.orig_ingest_key
        shutil.rmtree(cls.tmp_dir, ignore_errors=True)

    def setUp(self):
        self.client = app_module.app.test_client()
        app_module.app.config["INGEST_KEY"] = TEST_INGEST_KEY

    def _provision_user(self, uid, email, role, facility_id="FACILITY-01"):
        res = self.client.post(
            "/api/users/assign-role",
            headers={"X-Admin-Secret": TEST_ADMIN_SECRET},
            json={"id": uid, "email": email, "role": role, "facility_id": facility_id},
        )
        self.assertEqual(res.status_code, 200)
        return make_jwt(sub=uid, email=email)

    def test_feature_docs_accessible(self):
        res = self.client.get("/api/feature-docs")
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertEqual(data["tier"], "feature_user")
        self.assertIn("hardware_bom", data)

    def test_rejects_unauthenticated_forged_alg_none_and_expired_jwt(self):
        forged_payload = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJhZG1pbiIsImVtYWlsIjoiYWRtaW5AZXhhbXBsZS5jb20ifQ.signature"
        alg_none_token = "eyJhbGciOiJub25lIn0.eyJzdWIiOiJhZG1pbiIsImVtYWlsIjoiYWRtaW5AZXhhbXBsZS5jb20ifQ.sig"
        wrong_sig_token = make_jwt(sub="admin-spoof", email="spoof@example.com", secret="wrong-secret-key")
        expired_token = make_jwt(sub="expired-user", email="expired@example.com", exp_offset=-120)

        bad_headers_list = [
            {},
            {"Authorization": f"Bearer {forged_payload}"},
            {"Authorization": f"Bearer {alg_none_token}"},
            {"Authorization": f"Bearer {wrong_sig_token}"},
            {"Authorization": f"Bearer {expired_token}"},
        ]

        protected_gets = ["/api/latest", "/api/history", "/api/stats", "/api/work-orders", "/api/acknowledgements"]
        for hdrs in bad_headers_list:
            for ep in protected_gets:
                r = self.client.get(ep, headers=hdrs)
                self.assertEqual(r.status_code, 401, f"Expected 401 for {ep} with headers {hdrs}, got {r.status_code}")

            sync_res = self.client.post("/api/users/sync", headers=hdrs, json={"email": "x@example.com"})
            self.assertEqual(sync_res.status_code, 401)

    def test_sync_user_cannot_escalate_role(self):
        uid = "uid-sync-1"
        email = "newbie@example.com"
        token = make_jwt(sub=uid, email=email)
        res = self.client.post(
            "/api/users/sync",
            headers={"Authorization": f"Bearer {token}"},
            json={
                "id": uid,
                "email": email,
                "name": "Malicious Escalator",
                "role": "manager",
                "facility_id": "FACILITY-99",
            },
        )
        self.assertEqual(res.status_code, 200)
        body = res.get_json()
        self.assertEqual(body["user"]["role"], "feature_user")
        self.assertIsNone(body["user"]["facility_id"])

    def test_sync_user_preserves_admin_assigned_role(self):
        uid = "uid-tech-sync"
        email = "tech.sync@facility.org"
        token = self._provision_user(uid, email, "technician", "FACILITY-01")

        sync_res = self.client.post(
            "/api/users/sync",
            headers={"Authorization": f"Bearer {token}"},
            json={"id": uid, "email": email, "role": "feature_user"},
        )
        self.assertEqual(sync_res.status_code, 200)
        body = sync_res.get_json()
        self.assertEqual(body["user"]["role"], "technician")
        self.assertEqual(body["user"]["facility_id"], "FACILITY-01")

    def test_feature_user_denied_sensitive_endpoints(self):
        token = make_jwt(sub="uid-feat-only", email="feat@public.org")
        self.client.post(
            "/api/users/sync",
            headers={"Authorization": f"Bearer {token}"},
            json={"email": "feat@public.org"},
        )

        for ep in ["/api/latest", "/api/history", "/api/stats", "/api/users", "/api/devices", "/api/work-orders", "/api/acknowledgements"]:
            res = self.client.get(ep, headers={"Authorization": f"Bearer {token}"})
            self.assertEqual(res.status_code, 403, f"feature_user should receive 403 on {ep}")

    def test_facility_authorized_user_allowed_operational_endpoints(self):
        tech_token = self._provision_user("uid-tech-ops", "tech.ops@facility.org", "technician", "FACILITY-01")
        mgr_token = self._provision_user("uid-mgr-ops", "mgr.ops@facility.org", "manager", "FACILITY-01")
        admin_token = self._provision_user("uid-admin-ops", "admin.ops@facility.org", "admin", "FACILITY-01")

        for ep in ["/api/latest", "/api/history", "/api/stats"]:
            res = self.client.get(ep, headers={"Authorization": f"Bearer {tech_token}"})
            self.assertEqual(res.status_code, 200, f"Technician should access {ep}")

        # Operations Manager & Technician are strictly role-isolated and cannot view user rosters
        self.assertEqual(self.client.get("/api/users", headers={"Authorization": f"Bearer {tech_token}"}).status_code, 403)
        self.assertEqual(self.client.get("/api/users", headers={"Authorization": f"Bearer {mgr_token}"}).status_code, 403)
        self.assertEqual(self.client.get("/api/users", headers={"Authorization": f"Bearer {admin_token}"}).status_code, 200)

    def test_admin_endpoints_fail_closed_without_secret_or_admin(self):
        tech_token = self._provision_user("uid-tech-nonadmin", "tech.na@facility.org", "technician", "FACILITY-01")
        mgr_token = self._provision_user("uid-mgr-nonadmin", "mgr.na@facility.org", "manager", "FACILITY-01")

        for method, path, payload in [
            ("POST", "/api/users/assign-role", {"email": "x@y.com", "role": "manager"}),
            ("GET", "/api/roles/requests", None),
            ("POST", "/api/roles/approve-request", {"email": "x@y.com", "action": "approve"}),
            ("GET", "/api/admin/users", None),
            ("GET", "/api/admin/audit-logs", None),
            ("GET", "/api/admin/overview", None),
        ]:
            unauth = self.client.open(path, method=method, json=payload)
            self.assertEqual(unauth.status_code, 401, f"{method} {path} should require auth")

            non_admin_tech = self.client.open(path, method=method, headers={"Authorization": f"Bearer {tech_token}"}, json=payload)
            self.assertEqual(non_admin_tech.status_code, 403, f"{method} {path} should deny technician")

            non_admin_mgr = self.client.open(path, method=method, headers={"Authorization": f"Bearer {mgr_token}"}, json=payload)
            self.assertEqual(non_admin_mgr.status_code, 403, f"{method} {path} should deny Operations Manager")

            wrong_secret = self.client.open(path, method=method, headers={"X-Admin-Secret": "wrong-secret"}, json=payload)
            self.assertEqual(wrong_secret.status_code, 401)

    def test_assign_role_success_and_validation(self):
        res_ok = self.client.post(
            "/api/users/assign-role",
            headers={"X-Admin-Secret": TEST_ADMIN_SECRET},
            json={"email": "auditor1@facility.org", "role": "auditor", "facility_id": "FACILITY-02"},
        )
        self.assertEqual(res_ok.status_code, 200)
        self.assertEqual(res_ok.get_json()["user"]["role"], "auditor")
        self.assertEqual(res_ok.get_json()["user"]["facility_id"], "FACILITY-02")

        res_bad_role = self.client.post(
            "/api/users/assign-role",
            headers={"X-Admin-Secret": TEST_ADMIN_SECRET},
            json={"email": "bad@facility.org", "role": "superuser"},
        )
        self.assertEqual(res_bad_role.status_code, 400)

        res_missing_email = self.client.post(
            "/api/users/assign-role",
            headers={"X-Admin-Secret": TEST_ADMIN_SECRET},
            json={"role": "technician"},
        )
        self.assertEqual(res_missing_email.status_code, 400)

    def test_request_role_access_status_and_withdraw(self):
        email = "applicant.one@example.com"
        uid = "uid-applicant-1"
        token = make_jwt(sub=uid, email=email)
        other_token = make_jwt(sub="uid-applicant-2", email="other.person@example.com")

        # Sync user cleanly (defaults to feature_user with requestable_roles = [])
        self.client.post("/api/users/sync", headers={"Authorization": f"Bearer {token}"}, json={"email": email})

        # Disabled by default until Admin permits the requested role
        blocked_res = self.client.post(
            "/api/roles/request-access",
            headers={"Authorization": f"Bearer {token}"},
            json={"role": "technician", "facility_id": "FACILITY-01"},
        )
        self.assertEqual(blocked_res.status_code, 403)
        self.assertEqual(blocked_res.get_json()["code"], "REQUEST_NOT_PERMITTED")

        # Admin explicitly unlocks 'technician' request permission for this applicant
        unlock_res = self.client.post(
            f"/api/admin/users/{uid}/requestable-roles",
            headers={"X-Admin-Secret": TEST_ADMIN_SECRET},
            json={"requestable_roles": ["technician"]},
        )
        self.assertEqual(unlock_res.status_code, 200)

        # Unpermitted role still fails closed (403)
        still_blocked = self.client.post(
            "/api/roles/request-access",
            headers={"Authorization": f"Bearer {token}"},
            json={"role": "manager", "facility_id": "FACILITY-01"},
        )
        self.assertEqual(still_blocked.status_code, 403)

        # Permitted role succeeds (201)
        req_res = self.client.post(
            "/api/roles/request-access",
            headers={"Authorization": f"Bearer {token}"},
            json={"role": "technician", "facility_id": "FACILITY-01"},
        )
        self.assertEqual(req_res.status_code, 201)
        self.assertEqual(req_res.get_json()["status"], "pending")

        # Both canonical route and legacy alias work for own status
        for status_route in ["/api/roles/request-status", "/api/roles/status"]:
            st = self.client.get(
                f"{status_route}?email={email}",
                headers={"Authorization": f"Bearer {token}"},
            )
            self.assertEqual(st.status_code, 200)
            self.assertTrue(st.get_json()["has_request"])
            self.assertEqual(st.get_json()["request"]["requested_role"], "technician")

        # Other user cannot inspect applicant's request status
        forbidden_st = self.client.get(
            f"/api/roles/request-status?email={email}",
            headers={"Authorization": f"Bearer {other_token}"},
        )
        self.assertEqual(forbidden_st.status_code, 403)

        # Applicant withdraws own pending request
        wd_res = self.client.post(
            "/api/roles/withdraw-request",
            headers={"Authorization": f"Bearer {token}"},
        )
        self.assertEqual(wd_res.status_code, 200)
        self.assertEqual(wd_res.get_json()["request_status"], "withdrawn")

    def test_get_and_approve_or_reject_role_request(self):
        admin_token = self._provision_user("uid-admin-gov", "admin.gov@facility.org", "admin", "FACILITY-01")

        approve_email = "approve.target@example.com"
        approve_uid = "uid-approve-1"
        approve_token = make_jwt(sub=approve_uid, email=approve_email)
        self.client.post("/api/users/sync", headers={"Authorization": f"Bearer {approve_token}"}, json={"email": approve_email})
        self.client.post(
            f"/api/admin/users/{approve_uid}/requestable-roles",
            headers={"Authorization": f"Bearer {admin_token}"},
            json={"requestable_roles": ["technician"]},
        )
        self.client.post(
            "/api/roles/request-access",
            headers={"Authorization": f"Bearer {approve_token}"},
            json={"role": "technician", "facility_id": "FACILITY-01"},
        )

        reject_email = "reject.target@example.com"
        reject_uid = "uid-reject-1"
        reject_token = make_jwt(sub=reject_uid, email=reject_email)
        self.client.post("/api/users/sync", headers={"Authorization": f"Bearer {reject_token}"}, json={"email": reject_email})
        self.client.post(
            f"/api/admin/users/{reject_uid}/requestable-roles",
            headers={"Authorization": f"Bearer {admin_token}"},
            json={"requestable_roles": ["manager"]},
        )
        self.client.post(
            "/api/roles/request-access",
            headers={"Authorization": f"Bearer {reject_token}"},
            json={"role": "manager", "facility_id": "FACILITY-01"},
        )

        pending_list = self.client.get(
            "/api/roles/requests?status=pending",
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        self.assertEqual(pending_list.status_code, 200)
        emails = {r["email"] for r in pending_list.get_json()}
        self.assertIn(approve_email, emails)
        self.assertIn(reject_email, emails)

        app_res = self.client.post(
            "/api/roles/approve-request",
            headers={"Authorization": f"Bearer {admin_token}"},
            json={"email": approve_email, "action": "approve", "duration_type": "24h"},
        )
        self.assertEqual(app_res.status_code, 200)
        self.assertEqual(app_res.get_json()["request_status"], "approved")
        self.assertEqual(app_res.get_json()["role"], "technician")
        self.assertIsNotNone(app_res.get_json()["expires_at"])

        rej_res = self.client.post(
            "/api/roles/approve-request",
            headers={"Authorization": f"Bearer {admin_token}"},
            json={"email": reject_email, "action": "reject"},
        )
        self.assertEqual(rej_res.status_code, 200)
        self.assertEqual(rej_res.get_json()["request_status"], "rejected")
        self.assertEqual(rej_res.get_json()["role"], "feature_user")

        # Audit log records both approval and denial without exposing any developer data
        logs_res = self.client.get("/api/admin/audit-logs", headers={"Authorization": f"Bearer {admin_token}"})
        self.assertEqual(logs_res.status_code, 200)
        actions_by_target = {(l["target_email"], l["action"]) for l in logs_res.get_json()}
        self.assertIn((approve_email, "approved"), actions_by_target)
        self.assertIn((reject_email, "rejected"), actions_by_target)

    def test_multi_role_switching_and_expired_grant_pruning(self):
        admin_token = self._provision_user("uid-admin-grant", "admin.grant@facility.org", "admin", "FACILITY-01")
        staff_token = self._provision_user("uid-staff-multi", "staff.multi@facility.org", "technician", "FACILITY-01")

        # Initially cannot switch to manager
        deny_sw = self.client.post(
            "/api/users/switch-active-role",
            headers={"Authorization": f"Bearer {staff_token}"},
            json={"role": "manager"},
        )
        self.assertEqual(deny_sw.status_code, 403)

        # Admin grants temporary 7d manager role in addition to technician primary
        grant_res = self.client.post(
            "/api/admin/users/uid-staff-multi/grants",
            headers={"Authorization": f"Bearer {admin_token}"},
            json={"action": "add_grant", "role": "manager", "duration_type": "7d", "facility_id": "FACILITY-01"},
        )
        self.assertEqual(grant_res.status_code, 200)

        # User can switch active role to manager and invoke manager-only routes
        ok_sw = self.client.post(
            "/api/users/switch-active-role",
            headers={"Authorization": f"Bearer {staff_token}"},
            json={"role": "manager"},
        )
        self.assertEqual(ok_sw.status_code, 200)
        self.assertEqual(self.client.get("/api/devices", headers={"Authorization": f"Bearer {staff_token}"}).status_code, 200)

        # Simulate expired grant directly in SQLite -> user automatically loses manager privileges
        conn = app_module.get_db()
        conn.execute(
            "UPDATE users SET granted_roles = ? WHERE id = ?",
            (json.dumps([{"role": "manager", "expires_at": "2020-01-01T00:00:00+00:00"}]), "uid-staff-multi"),
        )
        conn.commit()
        conn.close()

        self.assertEqual(self.client.get("/api/devices", headers={"Authorization": f"Bearer {staff_token}"}).status_code, 403)

    def test_developer_isolation_and_complete_invisibility_from_admin(self):
        admin_token = self._provision_user("uid-admin-blind", "admin.blind@facility.org", "admin", "FACILITY-01")
        dev_email = "ops.dev@internal.team"
        dev_uid = "uid-dev-hidden"
        dev_token = self._provision_user(dev_uid, dev_email, "developer", None)
        mgr_token = self._provision_user("uid-mgr-scope", "mgr.scope@facility.org", "manager", "FACILITY-01")

        # Admin listings & overview & logs NEVER expose developer
        for ep in ["/api/users", "/api/admin/users", "/api/roles/requests", "/api/admin/audit-logs"]:
            res = self.client.get(ep, headers={"Authorization": f"Bearer {admin_token}"})
            self.assertEqual(res.status_code, 200)
            serialized = json.dumps(res.get_json())
            self.assertNotIn(dev_email, serialized)
            self.assertNotIn("developer", serialized.lower())

        # Admin probing or mutating developer is rejected uniformly (403)
        self.assertEqual(
            self.client.post(
                "/api/users/assign-role",
                headers={"Authorization": f"Bearer {admin_token}"},
                json={"email": "newdev@internal.team", "role": "developer"},
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                f"/api/admin/users/{dev_uid}/requestable-roles",
                headers={"Authorization": f"Bearer {admin_token}"},
                json={"requestable_roles": ["technician"]},
            ).status_code,
            403,
        )
        req_status = self.client.get(
            f"/api/roles/request-status?email={dev_email}",
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        self.assertEqual(req_status.status_code, 200)
        self.assertFalse(req_status.get_json()["has_request"])

        # Developer has ZERO routine access to facility SCADA/CMMS/calendar/Admin routes
        for ep in ["/api/latest", "/api/history", "/api/stats", "/api/work-orders", "/api/calendar/events", "/api/devices", "/api/users", "/api/admin/overview"]:
            self.assertEqual(
                self.client.get(ep, headers={"Authorization": f"Bearer {dev_token}"}).status_code,
                403,
                f"Developer must be denied on {ep}",
            )

        # Developer CAN access server maintenance endpoints; Admin and Manager CANNOT
        self.assertEqual(self.client.get("/api/developer/status", headers={"Authorization": f"Bearer {dev_token}"}).status_code, 200)
        self.assertEqual(self.client.post("/api/developer/maintenance-check", headers={"Authorization": f"Bearer {dev_token}"}).status_code, 200)
        self.assertEqual(self.client.get("/api/developer/status", headers={"Authorization": f"Bearer {admin_token}"}).status_code, 403)
        self.assertEqual(self.client.get("/api/developer/status", headers={"Authorization": f"Bearer {mgr_token}"}).status_code, 403)

        # DB-granted full-access developer can switch into Admin & Operations Manager while remaining hidden from Admin rosters
        owner_uid = "uid-dev-owner"
        owner_email = "owner.dev@internal.team"
        owner_token = self._provision_user(owner_uid, owner_email, "developer", "FACILITY-01")
        conn = app_module.get_db()
        conn.execute(
            "UPDATE users SET granted_roles = ?, active_role = ? WHERE id = ?",
            (json.dumps([{"role": r, "expires_at": None} for r in ["manager", "admin", "technician", "auditor"]]), "manager", owner_uid),
        )
        conn.commit()
        conn.close()

        # Owner acts as Operations Manager on facility routes
        self.assertEqual(self.client.get("/api/latest", headers={"Authorization": f"Bearer {owner_token}"}).status_code, 200)
        # Switch to Admin -> accesses Admin routes, still invisible to peer Admin
        self.assertEqual(self.client.post("/api/users/switch-active-role", headers={"Authorization": f"Bearer {owner_token}"}, json={"role": "admin"}).status_code, 200)
        self.assertEqual(self.client.get("/api/admin/overview", headers={"Authorization": f"Bearer {owner_token}"}).status_code, 200)
        peer_admin_users = self.client.get("/api/admin/users", headers={"Authorization": f"Bearer {admin_token}"})
        self.assertNotIn(owner_email, json.dumps(peer_admin_users.get_json()))

    def test_device_ingest_authentication_and_key_rotation(self):
        payload = {
            "device_id": "aegis-node-01",
            "asset_id": "AHU-03",
            "temperature": 49.5,
            "humidity": 61.0,
            "vibration": 2.9,
            "current": 15.1,
            "gas": 300,
        }

        # Missing or invalid key -> 401 on both ingest endpoints
        for ep in ["/api/sensor-data", "/api/public/ingest"]:
            self.assertEqual(self.client.post(ep, json=payload).status_code, 401)
            self.assertEqual(
                self.client.post(ep, headers={"X-Ingest-Key": "invalid-key"}, json=payload).status_code,
                401,
            )

        # Valid X-Ingest-Key accepted
        ok_res = self.client.post(
            "/api/sensor-data",
            headers={"X-Ingest-Key": TEST_INGEST_KEY},
            json=payload,
        )
        self.assertEqual(ok_res.status_code, 201)
        ok_body = ok_res.get_json()
        self.assertEqual(ok_body["device_id"], "aegis-node-01")
        self.assertEqual(ok_body["asset"], "AHU-03")
        self.assertEqual(ok_body["status"], "Alert")

        # Device key inspection & rotation restricted to managers
        tech_token = self._provision_user("uid-tech-dev", "tech.dev@facility.org", "technician", "FACILITY-01")
        mgr_token = self._provision_user("uid-mgr-dev", "mgr.dev@facility.org", "manager", "FACILITY-01")

        self.assertEqual(self.client.get("/api/devices", headers={"Authorization": f"Bearer {tech_token}"}).status_code, 403)
        self.assertEqual(self.client.post("/api/devices/rotate-key", headers={"Authorization": f"Bearer {tech_token}"}).status_code, 403)

        devices_res = self.client.get("/api/devices", headers={"Authorization": f"Bearer {mgr_token}"})
        self.assertEqual(devices_res.status_code, 200)
        old_db_key = devices_res.get_json()[0]["ingest_key"]

        rot_res = self.client.post(
            "/api/devices/rotate-key",
            headers={"Authorization": f"Bearer {mgr_token}"},
            json={"device_id": "aegis-node-01"},
        )
        self.assertEqual(rot_res.status_code, 200)
        new_db_key = rot_res.get_json()["ingest_key"]
        self.assertNotEqual(old_db_key, new_db_key)

        # Disable global env key override so DB key validation path is exercised
        app_module.app.config["INGEST_KEY"] = ""
        self.assertEqual(
            self.client.post("/api/public/ingest", headers={"X-Ingest-Key": old_db_key}, json=payload).status_code,
            401,
        )
        self.assertEqual(
            self.client.post("/api/public/ingest", headers={"X-Ingest-Key": new_db_key}, json=payload).status_code,
            201,
        )

    def test_shared_cmms_work_orders_and_acknowledgements(self):
        tech_token = self._provision_user("uid-cmms-tech", "cmms.tech@fac1.org", "technician", "FACILITY-01")
        mgr_token = self._provision_user("uid-cmms-mgr", "cmms.mgr@fac1.org", "manager", "FACILITY-01")
        aud_token = self._provision_user("uid-cmms-aud", "cmms.aud@fac1.org", "auditor", "FACILITY-01")
        fac2_mgr_token = self._provision_user("uid-cmms-fac2", "cmms.mgr@fac2.org", "manager", "FACILITY-02")

        # Seeded work orders present for FACILITY-01
        list_res = self.client.get("/api/work-orders", headers={"Authorization": f"Bearer {tech_token}"})
        self.assertEqual(list_res.status_code, 200)
        ids = {w["id"] for w in list_res.get_json()}
        self.assertTrue({"8818", "8819", "8820"}.issubset(ids))

        # Technician creates & transitions work order status
        create_res = self.client.post(
            "/api/work-orders",
            headers={"Authorization": f"Bearer {tech_token}"},
            json={"id": "9901", "asset": "AHU-03", "priority": "critical"},
        )
        self.assertEqual(create_res.status_code, 201)
        self.assertEqual(create_res.get_json()["status"], "dispatched")

        # Invalid status rejected
        bad_status = self.client.put(
            "/api/work-orders/9901",
            headers={"Authorization": f"Bearer {tech_token}"},
            json={"status": "deleted"},
        )
        self.assertEqual(bad_status.status_code, 400)

        upd_res = self.client.put(
            "/api/work-orders/9901",
            headers={"Authorization": f"Bearer {tech_token}"},
            json={"status": "in_progress"},
        )
        self.assertEqual(upd_res.status_code, 200)
        self.assertEqual(upd_res.get_json()["status"], "in_progress")

        # Auditor is strictly read-only
        self.assertEqual(self.client.get("/api/work-orders", headers={"Authorization": f"Bearer {aud_token}"}).status_code, 200)
        self.assertEqual(
            self.client.post("/api/work-orders", headers={"Authorization": f"Bearer {aud_token}"}, json={"asset": "AHU-03"}).status_code,
            403,
        )
        self.assertEqual(
            self.client.put("/api/work-orders/9901", headers={"Authorization": f"Bearer {aud_token}"}, json={"status": "completed"}).status_code,
            403,
        )

        # Facility-02 manager is isolated from Facility-01 work orders
        fac2_list = self.client.get("/api/work-orders", headers={"Authorization": f"Bearer {fac2_mgr_token}"})
        self.assertEqual(fac2_list.status_code, 200)
        self.assertEqual(fac2_list.get_json(), [])
        self.assertEqual(
            self.client.put("/api/work-orders/9901", headers={"Authorization": f"Bearer {fac2_mgr_token}"}, json={"status": "completed"}).status_code,
            404,
        )

        # Technician cannot clear dispatched WOs; Manager can
        self.assertEqual(self.client.delete("/api/work-orders", headers={"Authorization": f"Bearer {tech_token}"}).status_code, 403)
        self.assertEqual(self.client.delete("/api/work-orders", headers={"Authorization": f"Bearer {mgr_token}"}).status_code, 200)

        # Shared alert acknowledgements
        ack_post = self.client.post(
            "/api/acknowledgements",
            headers={"Authorization": f"Bearer {tech_token}"},
            json={"alert_key": "ahu-03:bearing-outer-race"},
        )
        self.assertEqual(ack_post.status_code, 201)

        self.assertEqual(
            self.client.post(
                "/api/acknowledgements",
                headers={"Authorization": f"Bearer {aud_token}"},
                json={"alert_key": "audit-forbidden"},
            ).status_code,
            403,
        )

        ack_list = self.client.get("/api/acknowledgements", headers={"Authorization": f"Bearer {aud_token}"})
        self.assertEqual(ack_list.status_code, 200)
        self.assertEqual([r["alert_key"] for r in ack_list.get_json()], ["ahu-03:bearing-outer-race"])

        ack_del = self.client.delete(
            "/api/acknowledgements/ahu-03:bearing-outer-race",
            headers={"Authorization": f"Bearer {tech_token}"},
        )
        self.assertEqual(ack_del.status_code, 200)

    def test_supabase_key_headers_and_dotenv_loader(self):
        from security import build_supabase_headers, load_local_env

        # Opaque sb_secret_ keys must omit Authorization Bearer header
        opaque_hdrs = build_supabase_headers("sb_secret_abc123")
        self.assertEqual(opaque_hdrs.get("apikey"), "sb_secret_abc123")
        self.assertNotIn("Authorization", opaque_hdrs)

        # Legacy eyJ JWT service_role keys retain Authorization Bearer header
        legacy_hdrs = build_supabase_headers("eyJhbGciOiJIUzI1NiJ9.payload.sig")
        self.assertEqual(legacy_hdrs.get("apikey"), "eyJhbGciOiJIUzI1NiJ9.payload.sig")
        self.assertEqual(legacy_hdrs.get("Authorization"), "Bearer eyJhbGciOiJIUzI1NiJ9.payload.sig")

        # load_local_env populates unset variables without overriding existing os.environ
        tmp_env_dir = tempfile.mkdtemp(prefix="aegis_dotenv_")
        try:
            with open(os.path.join(tmp_env_dir, ".env"), "w", encoding="utf-8") as f:
                f.write("TEST_DOTENV_NEW=from_file\nTEST_DOTENV_KEEP=should_not_override\n")
            os.environ["TEST_DOTENV_KEEP"] = "explicit_env"
            os.environ.pop("TEST_DOTENV_NEW", None)
            load_local_env(tmp_env_dir)
            self.assertEqual(os.environ.get("TEST_DOTENV_NEW"), "from_file")
            self.assertEqual(os.environ.get("TEST_DOTENV_KEEP"), "explicit_env")
        finally:
            os.environ.pop("TEST_DOTENV_NEW", None)
            os.environ.pop("TEST_DOTENV_KEEP", None)
            shutil.rmtree(tmp_env_dir, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
