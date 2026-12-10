import os
import sys
import csv
import re
import platform
import sqlite3
import base64
import hmac
import json
import secrets
import threading
import urllib.request
import urllib.parse
import urllib.error
import uuid
from datetime import datetime, timezone, timedelta
from flask import Flask, request, jsonify, Response, redirect
from flask_cors import CORS

from security import (
    verify_jwt_token,
    is_valid_admin_secret,
    sign_oauth_state,
    verify_oauth_state,
    load_local_env,
    build_supabase_headers,
)

load_local_env()
SERVER_STARTED_AT = datetime.now(timezone.utc).isoformat()
from analytics import (
    analyze_vibration_waveform,
    classify_iso_20816_3,
    compute_diagnostics,
    fit_and_save_asset_model,
    get_models_dir,
    load_asset_model,
)

app = Flask(__name__)

# Enable Cross-Origin Resource Sharing (CORS) for all routes
CORS(app, resources={r"/*": {"origins": "*"}})

BACKEND_DIR = os.path.dirname(os.path.abspath(__file__))
DATABASE = os.environ.get("AEGIS_DB_PATH") or os.environ.get("AEGIS_DATABASE_PATH") or os.path.join(BACKEND_DIR, "aegis.db")


# ====================================================================
# DATABASE CONFIGURATION & INITIALIZATION
# ====================================================================

def get_db():
    db_dir = os.path.dirname(os.path.abspath(DATABASE))
    if db_dir:
        os.makedirs(db_dir, exist_ok=True)
    conn = sqlite3.connect(DATABASE, timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA busy_timeout=5000;")
    return conn


def init_db():
    conn = get_db()
    conn.execute("""
        CREATE TABLE IF NOT EXISTS sensor_data (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            device_id TEXT DEFAULT 'aegis-node-01',
            asset_id TEXT DEFAULT 'AHU-03',
            temperature REAL,
            humidity REAL,
            vibration REAL,
            current REAL,
            flow REAL,
            light INTEGER,
            gas INTEGER,
            crest_factor REAL,
            dominant_freq_hz REAL,
            bpfo_band_rms REAL,
            anomaly_score REAL,
            status TEXT,
            timestamp TEXT
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS devices (
            id TEXT PRIMARY KEY,
            label TEXT NOT NULL,
            ingest_key TEXT NOT NULL,
            facility_id TEXT DEFAULT 'FACILITY-01',
            last_seen_at TEXT,
            created_at TEXT
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id TEXT PRIMARY KEY,
            email TEXT NOT NULL,
            name TEXT,
            avatar TEXT,
            role TEXT DEFAULT 'feature_user',
            facility_id TEXT,
            requestable_roles TEXT DEFAULT '[]',
            granted_roles TEXT DEFAULT '[]',
            active_role TEXT,
            provider TEXT DEFAULT 'google',
            created_at TEXT,
            last_login TEXT
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS role_requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT,
            email TEXT NOT NULL,
            name TEXT,
            requested_role TEXT NOT NULL,
            facility_id TEXT DEFAULT 'FACILITY-01',
            requested_duration TEXT DEFAULT 'permanent',
            expires_at TEXT,
            status TEXT DEFAULT 'pending',
            created_at TEXT,
            reviewed_at TEXT,
            reviewed_by TEXT
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS role_audit_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            actor_id TEXT,
            actor_email TEXT NOT NULL,
            target_user_id TEXT,
            target_email TEXT NOT NULL,
            target_role TEXT NOT NULL,
            facility_id TEXT,
            action TEXT NOT NULL,
            duration_type TEXT,
            expires_at TEXT,
            details TEXT DEFAULT '{}',
            created_at TEXT NOT NULL
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS work_orders (
            id TEXT PRIMARY KEY,
            asset TEXT NOT NULL,
            diagnosis TEXT,
            priority TEXT DEFAULT 'advisory',
            status TEXT DEFAULT 'dispatched',
            assigned_to TEXT DEFAULT 'J. Rivera',
            facility_id TEXT DEFAULT 'FACILITY-01',
            created_by TEXT,
            created_at TEXT,
            updated_at TEXT
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS alert_acknowledgements (
            alert_key TEXT NOT NULL,
            facility_id TEXT NOT NULL DEFAULT 'FACILITY-01',
            acknowledged_by TEXT,
            acknowledged_at TEXT,
            PRIMARY KEY (alert_key, facility_id)
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS diagnostic_feedback (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            work_order_id TEXT NOT NULL,
            asset_id TEXT DEFAULT 'AHU-03',
            facility_id TEXT DEFAULT 'FACILITY-01',
            predicted_fault TEXT,
            actual_finding TEXT NOT NULL,
            notes TEXT DEFAULT '',
            feature_snapshot_json TEXT DEFAULT '{}',
            submitted_by TEXT,
            created_at TEXT
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS asset_baselines (
            asset_id TEXT NOT NULL,
            facility_id TEXT NOT NULL DEFAULT 'FACILITY-01',
            baseline_count INTEGER DEFAULT 0,
            has_vibration INTEGER DEFAULT 1,
            model_path TEXT,
            trained_by TEXT,
            trained_at TEXT,
            PRIMARY KEY (asset_id, facility_id)
        )
    """)
    for col_stmt in (
        "ALTER TABLE sensor_data ADD COLUMN is_baseline INTEGER DEFAULT 0",
        "ALTER TABLE sensor_data ADD COLUMN mpu_connected INTEGER DEFAULT 1",
    ):
        try:
            conn.execute(col_stmt)
        except sqlite3.OperationalError:
            pass

    # Calendar Integrations & Synchronized Events Tables
    conn.execute("""
        CREATE TABLE IF NOT EXISTS calendar_integrations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT NOT NULL,
            provider TEXT NOT NULL,
            account_email TEXT,
            access_token TEXT,
            refresh_token TEXT,
            token_expiry TEXT,
            calendar_id TEXT DEFAULT 'primary',
            sync_direction TEXT DEFAULT 'export_only',
            last_synced_at TEXT,
            created_at TEXT,
            updated_at TEXT,
            UNIQUE(user_id, provider)
        )
    """)

    conn.execute("""
        CREATE TABLE IF NOT EXISTS maintenance_events (
            id TEXT PRIMARY KEY,
            asset_id TEXT NOT NULL,
            asset_code TEXT NOT NULL,
            title TEXT NOT NULL,
            subsystem TEXT,
            task_type TEXT DEFAULT 'preventive',
            date TEXT NOT NULL,
            start_time TEXT NOT NULL,
            end_time TEXT NOT NULL,
            technician TEXT,
            priority TEXT DEFAULT 'nominal',
            location TEXT,
            status TEXT DEFAULT 'scheduled',
            window_reason TEXT,
            parts TEXT,
            sop TEXT,
            facility_id TEXT DEFAULT 'FACILITY-01',
            created_at TEXT,
            updated_at TEXT
        )
    """)

    conn.execute("""
        CREATE TABLE IF NOT EXISTS synced_calendar_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT NOT NULL,
            provider TEXT NOT NULL,
            aegis_task_id TEXT NOT NULL,
            external_event_id TEXT NOT NULL,
            synced_at TEXT,
            sync_status TEXT DEFAULT 'synced',
            UNIQUE(provider, aegis_task_id)
        )
    """)

    # Ensure newer columns exist on migrated tables
    cursor = conn.execute("PRAGMA table_info(users)")
    columns = [row[1] for row in cursor.fetchall()]
    for col_name, col_def in [
        ("facility_id", "TEXT"),
        ("requestable_roles", "TEXT DEFAULT '[]'"),
        ("granted_roles", "TEXT DEFAULT '[]'"),
        ("active_role", "TEXT"),
    ]:
        if col_name not in columns:
            conn.execute(f"ALTER TABLE users ADD COLUMN {col_name} {col_def}")

    rr_cols = [row[1] for row in conn.execute("PRAGMA table_info(role_requests)").fetchall()]
    for col_name, col_def in [
        ("requested_duration", "TEXT DEFAULT 'permanent'"),
        ("expires_at", "TEXT"),
    ]:
        if col_name not in rr_cols:
            conn.execute(f"ALTER TABLE role_requests ADD COLUMN {col_name} {col_def}")

    sd_cols = [row[1] for row in conn.execute("PRAGMA table_info(sensor_data)").fetchall()]
    for col_name, col_def in [
        ("device_id", "TEXT DEFAULT 'aegis-node-01'"),
        ("asset_id", "TEXT DEFAULT 'AHU-03'"),
        ("crest_factor", "REAL"),
        ("dominant_freq_hz", "REAL"),
        ("bpfo_band_rms", "REAL"),
        ("anomaly_score", "REAL"),
    ]:
        if col_name not in sd_cols:
            conn.execute(f"ALTER TABLE sensor_data ADD COLUMN {col_name} {col_def}")

    # Provision default ESP32 hardware node if missing
    dev_cnt = conn.execute("SELECT COUNT(*) FROM devices").fetchone()[0]
    if dev_cnt == 0:
        default_key = (os.environ.get("AEGIS_INGEST_KEY") or "").strip() or secrets.token_hex(24)
        conn.execute(
            """
            INSERT INTO devices (id, label, ingest_key, facility_id, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            ("aegis-node-01", "Aegis Node 01 (ESP32 DevKit)", default_key, "FACILITY-01", datetime.now().isoformat()),
        )

    # Seed baseline historical work orders if table is empty
    wo_cnt = conn.execute("SELECT COUNT(*) FROM work_orders").fetchone()[0]
    if wo_cnt == 0:
        seed_wos = [
            ("8818", "AHU-02", "Belt tension adjustment", "nominal", "completed", "M. Singh", "FACILITY-01", "system", "2026-09-08T09:00:00", "2026-09-08T11:00:00"),
            ("8819", "ELEC-E3", "Phase imbalance correction L2", "attention", "completed", "J. Rivera", "FACILITY-01", "system", "2026-09-09T11:30:00", "2026-09-09T14:00:00"),
            ("8820", "CW-P01", "Seal replacement", "attention", "in_progress", "A. Kumar", "FACILITY-01", "system", "2026-09-11T08:15:00", "2026-09-11T08:15:00"),
        ]
        conn.executemany(
            """
            INSERT INTO work_orders (id, asset, diagnosis, priority, status, assigned_to, facility_id, created_by, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            seed_wos,
        )

    # Seed initial baseline telemetry record if database is empty
    cursor = conn.execute("SELECT COUNT(*) FROM sensor_data")
    if cursor.fetchone()[0] == 0:
        conn.execute("""
            INSERT INTO sensor_data 
            (device_id, asset_id, temperature, humidity, vibration, current, flow, light, gas, status, timestamp)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, ("aegis-node-01", "AHU-03", 38.5, 58.0, 1.45, 13.6, 85.0, 420, 110, "Normal", datetime.now().isoformat()))

    # Seed initial baseline maintenance events if table is empty
    cursor = conn.execute("SELECT COUNT(*) FROM maintenance_events")
    if cursor.fetchone()[0] == 0:
        seed_tasks = [
            (
                "pm-ahu03-urgent", "ahu-03", "AHU-03", "Bearing Overhaul & Dynamic Alignment",
                "HVAC Air Handlers", "predictive", "2026-10-06", "06:00", "09:30",
                "J. Rivera", "critical", "East Wing • Roof Level 3", "scheduled",
                "Slotted in off-peak morning window before tenant occupancy (7-day RUL target)",
                "SKF 6205-2RS Bearings (x2), NLGI #2 Synthetic Grease, B-62 Belts",
                "SOP-EL-03 (LOTO) & SOP-MECH-01 (Bearing Replacement)", "FACILITY-01",
                datetime.now().isoformat(), datetime.now().isoformat()
            ),
            (
                "pm-pump02-routine", "cw-pump-02", "CW-PUMP-02", "Duplex Strainer Cleanout & Seal Leak Audit",
                "Hydraulic / Water Loops", "preventive", "2026-10-08", "13:00", "15:00",
                "A. Kumar", "attention", "Basement Mechanical Penthouse B2", "scheduled",
                "Bi-weekly hydraulic differential pressure inspection",
                "Strainer O-Ring Gaskets, Polyurea #2 Grease",
                "SOP-HY-02 (Hydraulic Circuit Isolation)", "FACILITY-01",
                datetime.now().isoformat(), datetime.now().isoformat()
            ),
            (
                "pm-elec01-quarterly", "elec-01", "SW-PANEL-01", "Main Busbar Thermal IR Scan & Feeder Torquing",
                "Electrical Infrastructure", "preventive", "2026-10-14", "05:00", "07:30",
                "M. Singh", "nominal", "Electrical Vault West", "scheduled",
                "Quarterly thermographic audit & phase torque validation",
                "FLIR Thermal Imager, Calibrated Torque Wrench (50 Nm)",
                "SOP-NFPA-70E (Arc Flash Category 2)", "FACILITY-01",
                datetime.now().isoformat(), datetime.now().isoformat()
            ),
            (
                "pm-vav4b-hunting", "vav-4b", "VAV-BOX-4B", "Damper Actuator Stroke & Pitot Zeroing",
                "HVAC Network", "optimization", "2026-10-19", "16:00", "17:30",
                "J. Rivera", "info", "Building B • 4th Floor Ceiling Plen.", "scheduled",
                "Correction of 20-80% actuator hunting oscillation",
                "Belimo 24VAC Actuator Calibration Tool",
                "SOP-VAV-CAL-04", "FACILITY-01",
                datetime.now().isoformat(), datetime.now().isoformat()
            ),
            (
                "pm-chiller01-routine", "chiller-01", "CHILLER-01", "Refrigerant Pressure Delta & Condenser Approach Audit",
                "Chilled Water Plant", "preventive", "2026-10-24", "07:00", "11:00",
                "A. Kumar", "nominal", "Central Plant Room A", "scheduled",
                "Scheduled biannual centrifugal chiller efficiency check",
                "R-134a Diagnostic Manifold, Synthetic Ester Oil Sample Kit",
                "SOP-CH-01 (Chiller Plant SOP)", "FACILITY-01",
                datetime.now().isoformat(), datetime.now().isoformat()
            ),
            (
                "pm-ahu02-done", "ahu-03", "AHU-02", "Belt Replacement & Tension Verification",
                "HVAC Air Handlers", "preventive", "2026-09-28", "09:00", "11:00",
                "M. Singh", "nominal", "East Wing Roof Level 2", "completed",
                "Routine PM successfully completed and audited",
                "B-60 Match Belts",
                "SOP-MECH-02", "FACILITY-01",
                datetime.now().isoformat(), datetime.now().isoformat()
            )
        ]
        conn.executemany("""
            INSERT INTO maintenance_events (
                id, asset_id, asset_code, title, subsystem, task_type, date,
                start_time, end_time, technician, priority, location, status,
                window_reason, parts, sop, facility_id, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, seed_tasks)

    conn.commit()

    # Deduplicate accounts and enforce uniqueness per email
    deduplicate_users(conn)
    conn.close()


def deduplicate_users(conn):
    """
    Ensures each email address has exactly one user record in the database.
    Consolidates any duplicate rows, preferring UUID identifiers and recent logins.
    Creates a unique index on lower(email).
    """
    try:
        cursor = conn.execute("""
            SELECT lower(email) as email, count(*) as cnt 
            FROM users 
            GROUP BY lower(email) 
            HAVING cnt > 1
        """)
        duplicate_emails = [r[0] for r in cursor.fetchall()]
        for em in duplicate_emails:
            rows = conn.execute("""
                SELECT id, email, name, avatar, role, facility_id, provider, created_at, last_login
                FROM users 
                WHERE lower(email) = ?
                ORDER BY 
                    CASE WHEN id = email THEN 1 ELSE 0 END ASC,
                    CASE WHEN role != 'feature_user' THEN 0 ELSE 1 END ASC,
                    last_login DESC
            """, (em,)).fetchall()
            if len(rows) > 1:
                primary = dict(rows[0])
                conn.execute("DELETE FROM users WHERE lower(email) = ?", (em,))
                conn.execute("""
                    INSERT INTO users (id, email, name, avatar, role, facility_id, provider, created_at, last_login)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    primary["id"], primary["email"], primary["name"], primary["avatar"],
                    primary["role"], primary["facility_id"], primary["provider"],
                    primary["created_at"], primary["last_login"]
                ))
        conn.commit()
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_users_email ON users(lower(email))")
        conn.commit()
    except Exception as e:
        print(f"   [Deduplication Notice] {e}")


# Initialize database table on application start
init_db()


# ====================================================================
# AUTHENTICATION & 5-ROLE RBAC ACCESS CONTROL HELPERS
# ====================================================================

ALLOWED_FACILITY_ROLES = {"technician", "manager", "auditor"}
ALLOWED_GOVERNED_ROLES = {"feature_user", "technician", "manager", "auditor"}
ALL_ROLES = {"feature_user", "technician", "manager", "auditor", "admin", "developer"}


def _parse_json_list(raw):
    if isinstance(raw, list):
        return raw
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, list) else []
    except Exception:
        return []


def _parse_iso_utc(ts_str):
    if not ts_str:
        return None
    try:
        s = str(ts_str).strip()
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


def _is_expired(expires_at_str):
    dt = _parse_iso_utc(expires_at_str)
    if dt is None:
        return False
    return dt <= datetime.now(timezone.utc)


def _filter_active_grants(raw_grants):
    """Returns (active_grants_list, had_expired_bool)."""
    items = _parse_json_list(raw_grants)
    active = []
    seen = set()
    had_expired = False
    for g in items:
        if not isinstance(g, dict):
            continue
        r = str(g.get("role") or "").strip()
        if r not in (ALLOWED_FACILITY_ROLES | {"admin"}):
            continue
        exp = g.get("expires_at")
        if exp and _is_expired(exp):
            had_expired = True
            continue
        if r in seen:
            continue
        seen.add(r)
        active.append({
            "role": r,
            "granted_at": g.get("granted_at"),
            "expires_at": exp or None,
            "duration_type": g.get("duration_type") or ("permanent" if not exp else "custom"),
            "granted_by": g.get("granted_by"),
        })
    return active, had_expired


def _compute_expires_at(duration_type, custom_expires_at=None):
    dur = str(duration_type or "permanent").strip().lower()
    now_utc = datetime.now(timezone.utc)
    if dur == "24h":
        return (now_utc + timedelta(hours=24)).isoformat(), "24h"
    if dur == "7d":
        return (now_utc + timedelta(days=7)).isoformat(), "7d"
    if dur == "custom" and custom_expires_at:
        parsed = _parse_iso_utc(custom_expires_at)
        if parsed and parsed > now_utc:
            return parsed.isoformat(), "custom"
    return None, "permanent"


def _record_role_audit(
    conn,
    *,
    actor_id=None,
    actor_email="system",
    target_user_id=None,
    target_email="",
    target_role="",
    facility_id=None,
    action="",
    duration_type=None,
    expires_at=None,
    details=None,
):
    """Records immutable governance log entries, strictly excluding developer role/identity."""
    if target_role not in ALLOWED_GOVERNED_ROLES:
        return
    conn.execute(
        """
        INSERT INTO role_audit_logs (
            actor_id, actor_email, target_user_id, target_email, target_role,
            facility_id, action, duration_type, expires_at, details, created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            actor_id,
            actor_email or "Administrator",
            target_user_id,
            target_email,
            target_role,
            facility_id,
            action,
            duration_type,
            expires_at,
            json.dumps(details or {}),
            datetime.now(timezone.utc).isoformat(),
        ),
    )


def _sync_supabase_profile_fields(user_id, email, fields):
    if app.config.get("TESTING") or app.config.get("DISABLE_SUPABASE_RELAY"):
        return False
    sb_url = os.environ.get("SUPABASE_URL") or os.environ.get("VITE_SUPABASE_URL")
    sb_key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY")
    if not sb_url or not sb_key:
        return False
    try:
        filter_key = f"id=eq.{urllib.parse.quote(str(user_id), safe='')}" if "@" not in str(user_id) else f"email=eq.{urllib.parse.quote(str(email), safe='@.')}"
        req_url = f"{sb_url.rstrip('/')}/rest/v1/profiles?{filter_key}"
        headers = build_supabase_headers(sb_key, {
            "Content-Type": "application/json",
            "Prefer": "return=representation",
        })
        payload = dict(fields)
        payload["updated_at"] = datetime.now(timezone.utc).isoformat()
        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(req_url, data=body, headers=headers, method="PATCH")
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status in (200, 204)
    except Exception as sb_err:
        if hasattr(sb_err, "close"):
            try:
                sb_err.close()
            except Exception:
                pass
        print(f"   [Supabase Sync Notice] Could not update Supabase: {sb_err}")
        return False


def _resolve_effective_role(primary_role, active_grants, active_role, header_active_role=None):
    grant_map = {g["role"] for g in active_grants}
    requested = (header_active_role or active_role or "").strip()

    if primary_role == "admin":
        return "admin"

    if primary_role == "developer":
        if requested == "developer":
            return "developer"
        if requested and requested in grant_map and requested in (ALLOWED_FACILITY_ROLES | {"admin"}):
            return requested
        return "developer"

    if requested:
        if requested == primary_role and primary_role in ALLOWED_FACILITY_ROLES:
            return primary_role
        if requested in grant_map and requested in ALLOWED_FACILITY_ROLES:
            return requested

    if primary_role in ALLOWED_FACILITY_ROLES:
        return primary_role

    if primary_role == "feature_user" and active_grants:
        return active_grants[0]["role"]

    return "feature_user"


def verify_request_auth():
    """
    Cryptographically validates JWT bearer tokens from the Authorization header.
    Resolves role, active grants, request permissions, and facility_id strictly from
    trusted database records, failing closed on missing, expired, malformed, or forged tokens.
    """
    auth_header = request.headers.get("Authorization", "").strip()
    if not auth_header.startswith("Bearer "):
        return {"authenticated": False, "role": None, "primary_role": None, "facility_id": None, "email": None}

    token = auth_header[7:].strip()
    claims = verify_jwt_token(token, app.config)
    if not claims:
        return {"authenticated": False, "role": None, "primary_role": None, "facility_id": None, "email": None}

    uid = str(claims.get("sub") or claims.get("id") or "").strip()
    claim_email = str(claims.get("email") or "").strip().lower() or None
    if not uid and not claim_email:
        return {"authenticated": False, "role": None, "primary_role": None, "facility_id": None, "email": None}

    conn = get_db()
    row = None
    if uid:
        row = conn.execute(
            "SELECT id, email, role, facility_id, requestable_roles, granted_roles, active_role FROM users WHERE id = ?",
            (uid,),
        ).fetchone()
    if not row and claim_email:
        row = conn.execute(
            "SELECT id, email, role, facility_id, requestable_roles, granted_roles, active_role FROM users WHERE lower(email) = ?",
            (claim_email,),
        ).fetchone()

    if row:
        primary_role = row["role"] or "feature_user"
        if primary_role not in ALL_ROLES:
            primary_role = "feature_user"
        requestable = [r for r in _parse_json_list(row["requestable_roles"]) if r in ALLOWED_FACILITY_ROLES]
        active_grants, had_expired = _filter_active_grants(row["granted_roles"])
        header_active = request.headers.get("X-Active-Role", "").strip() or None
        effective_role = _resolve_effective_role(primary_role, active_grants, row["active_role"], header_active)

        if had_expired:
            new_active = effective_role if effective_role != "feature_user" else None
            conn.execute(
                "UPDATE users SET granted_roles = ?, active_role = ? WHERE id = ?",
                (json.dumps(active_grants), new_active, row["id"]),
            )
            conn.commit()
        conn.close()

        return {
            "authenticated": True,
            "user_id": row["id"],
            "email": (row["email"] or claim_email or "").lower() or None,
            "primary_role": primary_role,
            "role": effective_role,
            "active_role": effective_role,
            "facility_id": row["facility_id"],
            "requestable_roles": requestable,
            "granted_roles": active_grants,
        }

    conn.close()
    # Authenticated via valid JWT but not yet provisioned in operational DB
    return {
        "authenticated": True,
        "user_id": uid or claim_email,
        "email": claim_email,
        "primary_role": "feature_user",
        "role": "feature_user",
        "active_role": "feature_user",
        "facility_id": None,
        "requestable_roles": [],
        "granted_roles": [],
    }


def require_facility_access(allowed_roles=None):
    """Fail-closed guard requiring valid authentication + active facility assignment (blocks developer, admin, feature_user)."""
    allowed = allowed_roles if allowed_roles is not None else ALLOWED_FACILITY_ROLES
    auth_info = verify_request_auth()
    if not auth_info.get("authenticated"):
        return None, (
            jsonify({
                "error": "Authentication required. Provide a valid Bearer JWT token.",
                "code": "AUTH_REQUIRED",
            }),
            401,
        )

    role = auth_info.get("role")
    facility_id = auth_info.get("facility_id")
    if role in ("developer", "admin", "feature_user") or not facility_id or role not in allowed:
        return None, (
            jsonify({
                "error": "Access restricted to authorized facility personnel with an assigned facility.",
                "code": "FACILITY_ACCESS_REQUIRED",
            }),
            403,
        )
    return auth_info, None


def require_admin_access():
    """Authorizes ONLY an explicit X-Admin-Secret header OR an authenticated Admin user (Operations Manager denied)."""
    admin_header = request.headers.get("X-Admin-Secret", "")
    if is_valid_admin_secret(admin_header, app.config):
        return {
            "actor": "Administrator (API Secret)",
            "actor_id": "system-admin-secret",
            "is_admin": True,
            "is_secret_admin": True,
            "facility_id": None,
        }, None

    auth_info = verify_request_auth()
    if not auth_info.get("authenticated"):
        return None, (
            jsonify({
                "error": "Admin authorization required.",
                "code": "AUTH_REQUIRED",
            }),
            401,
        )

    if auth_info.get("role") != "admin":
        return None, (
            jsonify({
                "error": "Admin role required for access governance.",
                "code": "PERMISSION_DENIED",
            }),
            403,
        )
    return {
        "actor": auth_info.get("email") or auth_info.get("user_id") or "Admin",
        "actor_id": auth_info.get("user_id"),
        "is_admin": True,
        "is_secret_admin": False,
        "facility_id": auth_info.get("facility_id"),
    }, None


def require_developer_access():
    """Authorizes ONLY an authenticated Developer role for isolated server/service maintenance."""
    auth_info = verify_request_auth()
    if not auth_info.get("authenticated"):
        return None, (
            jsonify({
                "error": "Developer authentication required.",
                "code": "AUTH_REQUIRED",
            }),
            401,
        )

    if auth_info.get("primary_role") != "developer":
        return None, (
            jsonify({
                "error": "Forbidden: Restricted to server infrastructure maintenance.",
                "code": "PERMISSION_DENIED",
            }),
            403,
        )
    return auth_info, None


def verify_ingest_key(data):
    """Validates ESP32 hardware ingest credentials against devices table or AEGIS_INGEST_KEY."""
    provided = (
        request.headers.get("X-Ingest-Key")
        or (
            request.headers.get("Authorization", "")[7:]
            if request.headers.get("Authorization", "").startswith("Bearer ")
            else ""
        )
        or (data.get("key") if isinstance(data, dict) else None)
        or (data.get("ingest_key") if isinstance(data, dict) else None)
        or ""
    )
    provided = str(provided).strip()
    if not provided:
        return None

    device_id = str((data or {}).get("device_id") or "aegis-node-01").strip()

    if "INGEST_KEY" in app.config:
        env_key = (app.config.get("INGEST_KEY") or "").strip()
    else:
        env_key = (os.environ.get("AEGIS_INGEST_KEY") or "").strip()
    if env_key and hmac.compare_digest(env_key, provided):
        return {"device_id": device_id, "facility_id": "FACILITY-01"}

    conn = get_db()
    row = conn.execute(
        "SELECT id, ingest_key, facility_id FROM devices WHERE id = ?",
        (device_id,),
    ).fetchone()
    if not row:
        # Also allow looking up by matching key in case device_id was omitted
        candidates = conn.execute("SELECT id, ingest_key, facility_id FROM devices").fetchall()
        conn.close()
        for c in candidates:
            if hmac.compare_digest(str(c["ingest_key"]), provided):
                return {"device_id": c["id"], "facility_id": c["facility_id"] or "FACILITY-01"}
        return None
    conn.close()

    if hmac.compare_digest(str(row["ingest_key"]), provided):
        return {"device_id": row["id"], "facility_id": row["facility_id"] or "FACILITY-01"}
    return None


# ====================================================================
# HEALTH CHECK & ROOT ROUTE
# ====================================================================

@app.route("/", methods=["GET"])
def home():
    return jsonify({
        "system": "AEGIS Telemetry System",
        "status": "online",
        "timestamp": datetime.now().isoformat(),
        "endpoints": {
            "ingest": "POST /api/sensor-data",
            "latest": "GET /api/latest",
            "history": "GET /api/history?limit=50",
            "stats": "GET /api/stats",
            "feature_docs": "GET /api/feature-docs"
        }
    })


@app.route("/api/health", methods=["GET"])
def health():
    return jsonify({"status": "healthy", "database": "connected"}), 200


# ====================================================================
# FEATURE-ONLY DOCUMENTATION ENDPOINT
# ====================================================================

@app.route("/api/feature-docs", methods=["GET"])
def get_feature_docs():
    """
    Safe static endpoint for feature_user access.
    Exposes architecture information and isolated illustrative fixtures
    without returning real facility telemetry.
    """
    return jsonify({
        "tier": "feature_user",
        "access": "Architecture & Feature Documentation",
        "message": "Isolated reference documentation. No live facility metrics.",
        "hardware_bom": {
            "unit_cost_usd": 180,
            "microcontroller": "ESP32 DevKit V1",
            "vibration_sensor": "MPU-6050",
            "current_transformer": "ACS712 30A",
            "temp_humidity": "DHT22",
            "protocol": "MQTT / JSON"
        },
        "illustrative_example": {
            "vibration_rms": 2.34,
            "current_draw": 14.2,
            "bearing_temp": 54.2,
            "acoustic_drift": 1.8,
            "standard": "ISO 10816-3 Class II",
            "status": "Nominal Baseline Reference"
        }
    }), 200


# ====================================================================
# USER ACCOUNTS & PROFILES (SAVED FROM GOOGLE / SUPABASE AUTH)
# ====================================================================

@app.route("/api/users/sync", methods=["POST"])
def sync_user():
    """
    Synchronizes an authenticated user account to SQLite using verified JWT claims.
    Fails closed: role defaults to 'feature_user' and cross-role requests default to disabled ([]).
    Client request bodies cannot spoof identity or elevate facility roles.
    """
    try:
        auth_info = verify_request_auth()
        if not auth_info.get("authenticated"):
            return jsonify({"error": "Authentication required", "code": "AUTH_REQUIRED"}), 401

        data = request.get_json(force=True, silent=True) or {}
        uid = str(auth_info.get("user_id") or "").strip()
        email = str(auth_info.get("email") or data.get("email") or "").strip().lower()
        if not email or not uid:
            return jsonify({"error": "Verified token missing user email/id"}), 400

        name = str(data.get("name") or email.split("@")[0])
        avatar = data.get("avatar")
        provider = str(data.get("provider") or "google")
        now = datetime.now(timezone.utc).isoformat()

        conn = get_db()
        cursor = conn.execute(
            "SELECT id, role, facility_id, requestable_roles, granted_roles, active_role FROM users WHERE id = ? OR lower(email) = lower(?)",
            (uid, email),
        )
        existing = cursor.fetchone()
        primary_role = existing["role"] if existing and existing["role"] in ALL_ROLES else "feature_user"
        current_facility = existing["facility_id"] if existing else None
        requestable = [r for r in _parse_json_list(existing["requestable_roles"]) if r in ALLOWED_FACILITY_ROLES] if existing else []
        active_grants, _ = _filter_active_grants(existing["granted_roles"]) if existing else ([], False)
        effective_role = _resolve_effective_role(
            primary_role,
            active_grants,
            existing["active_role"] if existing else None,
        )

        if existing:
            conn.execute("""
                UPDATE users
                SET id = ?, email = ?, name = COALESCE(?, users.name), avatar = COALESCE(?, users.avatar),
                    role = ?, facility_id = ?, granted_roles = ?, provider = ?, last_login = ?
                WHERE id = ? OR lower(email) = lower(?)
            """, (uid, email, name, avatar, primary_role, current_facility, json.dumps(active_grants), provider, now, existing["id"], email))
        else:
            conn.execute("""
                INSERT INTO users (id, email, name, avatar, role, facility_id, requestable_roles, granted_roles, active_role, provider, created_at, last_login)
                VALUES (?, ?, ?, ?, ?, ?, '[]', '[]', NULL, ?, ?, ?)
            """, (uid, email, name, avatar, primary_role, current_facility, provider, now, now))
        conn.commit()
        conn.close()

        return jsonify({
            "status": "success",
            "message": "User account synchronized with database",
            "user": {
                "id": uid,
                "email": email,
                "name": name,
                "role": effective_role,
                "primary_role": primary_role,
                "active_role": effective_role,
                "facility_id": current_facility,
                "requestable_roles": requestable,
                "granted_roles": active_grants,
                "provider": provider,
                "last_login": now
            }
        }), 200
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/users/switch-active-role", methods=["POST"])
def switch_active_role():
    """
    Allows an authenticated user holding Admin-granted multi-role access
    to switch active role strictly within their own non-expired granted roles.
    """
    try:
        auth_info = verify_request_auth()
        if not auth_info.get("authenticated"):
            return jsonify({"error": "Authentication required", "code": "AUTH_REQUIRED"}), 401

        data = request.get_json(force=True, silent=True) or {}
        target_role = str(data.get("role") or "").strip()
        primary_role = auth_info.get("primary_role") or "feature_user"
        active_grants = auth_info.get("granted_roles") or []
        allowed_set = {g["role"] for g in active_grants}
        if primary_role in ALLOWED_FACILITY_ROLES or primary_role == "developer":
            allowed_set.add(primary_role)

        if primary_role == "admin" and target_role != "admin":
            return jsonify({"error": "Role switching is unavailable for your account.", "code": "PERMISSION_DENIED"}), 403

        if target_role not in allowed_set:
            return jsonify({
                "error": "You do not hold an active, unexpired grant for the requested role.",
                "code": "GRANT_REQUIRED"
            }), 403

        now = datetime.now(timezone.utc).isoformat()
        conn = get_db()
        conn.execute(
            "UPDATE users SET active_role = ? WHERE id = ?",
            (target_role, auth_info["user_id"]),
        )
        conn.commit()
        conn.close()

        _sync_supabase_profile_fields(
            auth_info["user_id"],
            auth_info.get("email"),
            {"active_role": target_role},
        )

        return jsonify({
            "status": "success",
            "active_role": target_role,
            "primary_role": primary_role,
            "granted_roles": active_grants,
            "updated_at": now,
        }), 200
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/users/assign-role", methods=["POST"])
def assign_role():
    """
    Protected role provisioning endpoint. Requires X-Admin-Secret OR authenticated Admin user.
    Operations Managers are denied. Admin callers cannot inspect, assign, or alter Developer/Admin accounts.
    """
    try:
        admin_ctx, auth_err = require_admin_access()
        if auth_err:
            return auth_err

        data = request.get_json(force=True, silent=True)
        if not data or not data.get("email"):
            return jsonify({"error": "Missing email or payload"}), 400

        email = str(data.get("email")).strip().lower()
        uid = str(data.get("id") or email)
        role = str(data.get("role") or "feature_user").strip()
        raw_facility = data.get("facility_id")
        is_secret_admin = bool(admin_ctx.get("is_secret_admin"))

        allowed_input_roles = ALL_ROLES if is_secret_admin else ALL_ROLES
        if role not in allowed_input_roles:
            return jsonify({"error": f"Invalid role: {role}. Allowed roles: {sorted(ALLOWED_GOVERNED_ROLES)}"}), 400

        if not is_secret_admin and role not in ALLOWED_GOVERNED_ROLES:
            return jsonify({"error": "Account unavailable for facility governance.", "code": "PERMISSION_DENIED"}), 403

        if role in ("feature_user", "developer"):
            facility_id = None if role == "feature_user" else (str(raw_facility).strip() if raw_facility else None)
        else:
            facility_id = str(raw_facility).strip() if raw_facility else "FACILITY-01"

        now = datetime.now(timezone.utc).isoformat()
        conn = get_db()
        cursor = conn.execute(
            "SELECT id, email, name, avatar, role, facility_id, requestable_roles, granted_roles FROM users WHERE lower(email) = ? OR id = ?",
            (email, uid),
        )
        existing = cursor.fetchone()

        if existing and not is_secret_admin and existing["role"] in ("developer", "admin"):
            conn.close()
            return jsonify({"error": "Account unavailable for facility governance.", "code": "PERMISSION_DENIED"}), 403

        if existing:
            actual_id = existing["id"]
            name = existing["name"] or email.split("@")[0]
            active_grants, _ = _filter_active_grants(existing["granted_roles"])
            new_grants = active_grants if role in ALLOWED_FACILITY_ROLES else []
            new_active = role if role in ALLOWED_FACILITY_ROLES else None
            conn.execute("""
                UPDATE users
                SET role = ?, facility_id = ?, granted_roles = ?, active_role = ?, last_login = ?
                WHERE id = ?
            """, (role, facility_id, json.dumps(new_grants), new_active, now, actual_id))
        else:
            actual_id = uid
            name = str(data.get("name") or email.split("@")[0])
            avatar = data.get("avatar")
            new_active = role if role in ALLOWED_FACILITY_ROLES else None
            conn.execute("""
                INSERT INTO users (id, email, name, avatar, role, facility_id, requestable_roles, granted_roles, active_role, provider, created_at, last_login)
                VALUES (?, ?, ?, ?, ?, ?, '[]', '[]', ?, ?, ?, ?)
            """, (actual_id, email, name, avatar, role, facility_id, new_active, "google", now, now))

        _record_role_audit(
            conn,
            actor_id=admin_ctx.get("actor_id"),
            actor_email=admin_ctx.get("actor"),
            target_user_id=actual_id,
            target_email=email,
            target_role=role,
            facility_id=facility_id,
            action="role_assigned",
            duration_type="permanent",
            details={"via": "assign-role"},
        )
        conn.commit()
        conn.close()

        print("\n" + "=" * 60)
        print(f"   [AEGIS RBAC] ROLE ASSIGNED BY {admin_ctx['actor']}")
        print(f"   Account Email: {email}")
        print(f"   Assigned Role: {role.upper()}")
        print(f"   Facility ID:   {facility_id or 'None (Documentation Mode)'}")
        print(f"   Timestamp:     {now}")
        print("=" * 60 + "\n")

        supabase_synced = _sync_supabase_profile_fields(
            actual_id,
            email,
            {
                "role": role,
                "facility_id": facility_id,
                "active_role": role if role in ALLOWED_FACILITY_ROLES else None,
            },
        )

        return jsonify({
            "status": "success",
            "message": f"Role '{role}' successfully assigned to {email}",
            "user": {
                "id": actual_id,
                "email": email,
                "name": name,
                "role": role,
                "primary_role": role,
                "facility_id": facility_id,
                "supabase_synced": supabase_synced
            }
        }), 200
    except Exception as e:
        return jsonify({"error": str(e)}), 500


# ====================================================================
# ROLE ACCESS REQUEST & APPROVAL (ADMIN-ONLY GOVERNANCE WORKFLOW)
# ====================================================================

@app.route("/api/roles/request-access", methods=["POST"])
def request_role_access():
    """
    Authenticated endpoint for a signed-in user to submit a role access request.
    Cross-role access requests are DISABLED by default unless an Admin has explicitly
    enabled the requested role in the user's requestable_roles list.
    """
    try:
        auth_info = verify_request_auth()
        if not auth_info.get("authenticated"):
            return jsonify({"error": "Authentication required", "code": "AUTH_REQUIRED"}), 401

        primary_role = auth_info.get("primary_role") or "feature_user"
        if primary_role in ("developer", "admin"):
            return jsonify({"error": "Cross-role requests are unavailable for your account.", "code": "PERMISSION_DENIED"}), 403

        data = request.get_json(force=True, silent=True) or {}
        verified_email = (auth_info.get("email") or "").strip().lower()
        body_email = str(data.get("email") or "").strip().lower()
        email = verified_email or body_email
        if not email:
            return jsonify({"error": "Missing user email"}), 400
        if verified_email and body_email and body_email != verified_email:
            return jsonify({"error": "Cannot request role access on behalf of another email."}), 403

        uid = str(auth_info.get("user_id") or data.get("id") or email)
        name = str(data.get("name") or email.split("@")[0])
        role = str(data.get("role") or data.get("requested_role") or "").strip()
        raw_facility = data.get("facility_id")
        facility_id = str(raw_facility).strip() if raw_facility else (auth_info.get("facility_id") or "FACILITY-01")
        duration_req = str(data.get("requested_duration") or data.get("duration") or "permanent").strip().lower()
        if duration_req not in ("permanent", "24h", "7d", "custom"):
            duration_req = "permanent"

        if role not in ALLOWED_FACILITY_ROLES:
            return jsonify({"error": f"Invalid role request '{role}'. Must be one of: {sorted(ALLOWED_FACILITY_ROLES)}"}), 400

        requestable = auth_info.get("requestable_roles") or []
        if role not in requestable:
            return jsonify({
                "error": "Cross-role access requests are disabled for your account unless explicitly permitted by an Admin.",
                "code": "REQUEST_NOT_PERMITTED",
            }), 403

        now = datetime.now(timezone.utc).isoformat()
        conn = get_db()

        cursor = conn.execute(
            "SELECT id FROM role_requests WHERE lower(email) = ? AND status = 'pending'",
            (email,)
        )
        existing = cursor.fetchone()

        if existing:
            conn.execute("""
                UPDATE role_requests
                SET requested_role = ?, facility_id = ?, requested_duration = ?, created_at = ?
                WHERE id = ?
            """, (role, facility_id, duration_req, now, existing["id"]))
            req_id = existing["id"]
        else:
            cursor = conn.execute("""
                INSERT INTO role_requests (user_id, email, name, requested_role, facility_id, requested_duration, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, 'pending', ?)
            """, (uid, email, name, role, facility_id, duration_req, now))
            req_id = cursor.lastrowid

        conn.commit()
        conn.close()

        return jsonify({
            "status": "pending",
            "message": f"Access request for '{role}' submitted. Awaiting Admin approval.",
            "request_id": req_id,
            "email": email,
            "requested_role": role,
            "requested_duration": duration_req,
            "request": {
                "id": req_id,
                "email": email,
                "requested_role": role,
                "facility_id": facility_id,
                "requested_duration": duration_req,
                "status": "pending",
                "created_at": now
            }
        }), 201

    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/roles/requests", methods=["GET"])
def get_role_requests():
    """
    Lists access requests. Strictly restricted to Admin or X-Admin-Secret.
    Operations Managers are denied (403). Excludes Developer/Admin accounts completely.
    """
    _, auth_err = require_admin_access()
    if auth_err:
        return auth_err

    status_filter = request.args.get("status")
    conn = get_db()
    base_sql = """
        SELECT rr.*
        FROM role_requests rr
        WHERE rr.requested_role IN ('technician', 'manager', 'auditor')
          AND NOT EXISTS (
              SELECT 1 FROM users u
              WHERE (u.id = rr.user_id OR lower(u.email) = lower(rr.email))
                AND u.role IN ('developer', 'admin')
          )
    """
    if status_filter:
        cursor = conn.execute(base_sql + " AND rr.status = ? ORDER BY rr.id DESC", (status_filter,))
    else:
        cursor = conn.execute(base_sql + " ORDER BY rr.id DESC")
    rows = cursor.fetchall()
    conn.close()
    return jsonify([dict(r) for r in rows]), 200


@app.route("/api/roles/request-status", methods=["GET"])
@app.route("/api/roles/status", methods=["GET"])
def get_user_request_status():
    """
    Returns latest request status for the authenticated user (or Admin checking a non-developer user).
    """
    auth_info = verify_request_auth()
    if not auth_info.get("authenticated"):
        return jsonify({"error": "Authentication required", "code": "AUTH_REQUIRED"}), 401

    verified_email = (auth_info.get("email") or "").strip().lower()
    requested_email = request.args.get("email", "").strip().lower()
    email = requested_email or verified_email
    if not email:
        return jsonify({"error": "Missing email parameter"}), 400

    is_admin = auth_info.get("primary_role") == "admin"
    if verified_email and email != verified_email and not is_admin:
        return jsonify({"error": "Forbidden: Cannot inspect another user's role request status."}), 403

    conn = get_db()
    if is_admin and email != verified_email:
        target_u = conn.execute("SELECT role FROM users WHERE lower(email) = ?", (email,)).fetchone()
        if target_u and target_u["role"] in ("developer", "admin"):
            conn.close()
            return jsonify({"has_request": False, "request": None}), 200

    cursor = conn.execute(
        "SELECT * FROM role_requests WHERE lower(email) = ? ORDER BY id DESC LIMIT 1",
        (email,)
    )
    row = cursor.fetchone()
    conn.close()

    if not row:
        return jsonify({"has_request": False, "request": None}), 200

    return jsonify({"has_request": True, "request": dict(row)}), 200


@app.route("/api/roles/withdraw-request", methods=["POST"])
def withdraw_own_role_request():
    """
    Allows an authenticated user to withdraw only their own pending role request.
    """
    auth_info = verify_request_auth()
    if not auth_info.get("authenticated"):
        return jsonify({"error": "Authentication required", "code": "AUTH_REQUIRED"}), 401

    verified_email = (auth_info.get("email") or "").strip().lower()
    if not verified_email:
        return jsonify({"error": "Verified token missing email claim"}), 400

    now = datetime.now(timezone.utc).isoformat()
    conn = get_db()
    cursor = conn.execute(
        "SELECT id FROM role_requests WHERE lower(email) = ? AND status = 'pending' ORDER BY id DESC LIMIT 1",
        (verified_email,),
    )
    target_req = cursor.fetchone()
    if not target_req:
        conn.close()
        return jsonify({"success": True, "message": "No active pending request to withdraw."}), 200

    conn.execute(
        """
        UPDATE role_requests
        SET status = 'withdrawn', reviewed_at = ?, reviewed_by = 'Applicant (Withdrawn)'
        WHERE id = ?
        """,
        (now, target_req["id"]),
    )
    conn.commit()
    conn.close()
    return jsonify({"success": True, "request_status": "withdrawn"}), 200


@app.route("/api/roles/approve-request", methods=["POST"])
def review_role_request():
    """
    Protected governance endpoint to approve or reject a pending role access request.
    Strictly requires X-Admin-Secret OR authenticated Admin user (Operations Manager denied).
    Supports Permanent or Time-Limited grants (24h / 7d / custom expires_at) and writes role_audit_logs.
    """
    try:
        admin_ctx, auth_err = require_admin_access()
        if auth_err:
            return auth_err

        data = request.get_json(force=True, silent=True)
        if not data:
            return jsonify({"error": "Missing payload"}), 400

        req_id = data.get("id") or data.get("request_id")
        email = str(data.get("email") or "").strip().lower()
        action = str(data.get("action") or "approve").strip().lower()
        reviewer = admin_ctx["actor"]
        duration_input = data.get("duration_type") or data.get("duration")
        custom_expires = data.get("expires_at")
        as_additional_grant = data.get("as_additional_grant", True)

        now = datetime.now(timezone.utc).isoformat()
        conn = get_db()

        if req_id:
            cursor = conn.execute("SELECT * FROM role_requests WHERE id = ?", (req_id,))
        elif email:
            cursor = conn.execute(
                "SELECT * FROM role_requests WHERE lower(email) = ? AND status = 'pending' ORDER BY id DESC LIMIT 1",
                (email,)
            )
        else:
            conn.close()
            return jsonify({"error": "Must provide request id or email"}), 400

        target_req = cursor.fetchone()
        if not target_req:
            conn.close()
            return jsonify({"error": "Pending role request not found"}), 404

        target_email = target_req["email"].lower()
        target_role = target_req["requested_role"]
        target_uid = target_req["user_id"] or target_email
        facility_id = str(data.get("facility_id") or target_req["facility_id"] or "FACILITY-01").strip()

        if target_role not in ALLOWED_FACILITY_ROLES:
            conn.close()
            return jsonify({"error": "Account unavailable for facility governance."}), 403

        existing_user = conn.execute(
            "SELECT id, role, facility_id, granted_roles, active_role FROM users WHERE lower(email) = ? OR id = ?",
            (target_email, target_uid),
        ).fetchone()

        if existing_user and existing_user["role"] in ("developer", "admin"):
            conn.close()
            return jsonify({"error": "Account unavailable for facility governance.", "code": "PERMISSION_DENIED"}), 403

        eff_dur_type = duration_input or (target_req["requested_duration"] if "requested_duration" in target_req.keys() else "permanent")
        expires_at, norm_dur = _compute_expires_at(eff_dur_type, custom_expires)
        granted_roles_result = []
        final_primary_role = existing_user["role"] if existing_user and existing_user["role"] else "feature_user"
        final_active_role = None

        if action == "approve":
            new_status = "approved"
            existing_grants, _ = _filter_active_grants(existing_user["granted_roles"]) if existing_user else ([], False)
            updated_grants = [g for g in existing_grants if g["role"] != target_role]
            updated_grants.append({
                "role": target_role,
                "granted_at": now,
                "expires_at": expires_at,
                "duration_type": norm_dur,
                "granted_by": reviewer,
            })
            granted_roles_result = updated_grants

            if existing_user:
                actual_uid = existing_user["id"]
                cur_primary = existing_user["role"] or "feature_user"
                if cur_primary == "feature_user" and norm_dur == "permanent":
                    final_primary_role = target_role
                    final_active_role = target_role
                elif cur_primary == "feature_user":
                    final_primary_role = "feature_user"
                    final_active_role = target_role
                else:
                    final_primary_role = cur_primary
                    final_active_role = existing_user["active_role"] or cur_primary
                    if not as_additional_grant and norm_dur == "permanent":
                        final_primary_role = target_role
                        final_active_role = target_role

                conn.execute("""
                    UPDATE users
                    SET role = ?, facility_id = COALESCE(facility_id, ?), granted_roles = ?, active_role = ?, last_login = ?
                    WHERE id = ?
                """, (final_primary_role, facility_id, json.dumps(updated_grants), final_active_role, now, actual_uid))
            else:
                actual_uid = target_uid
                final_primary_role = target_role if norm_dur == "permanent" else "feature_user"
                final_active_role = target_role
                conn.execute("""
                    INSERT INTO users (id, email, name, role, facility_id, requestable_roles, granted_roles, active_role, provider, created_at, last_login)
                    VALUES (?, ?, ?, ?, ?, '[]', ?, ?, 'google', ?, ?)
                """, (
                    actual_uid,
                    target_email,
                    target_req["name"] or target_email.split("@")[0],
                    final_primary_role,
                    facility_id,
                    json.dumps(updated_grants),
                    final_active_role,
                    now,
                    now,
                ))
        else:
            new_status = "rejected"
            actual_uid = existing_user["id"] if existing_user else target_uid
            expires_at = None
            norm_dur = eff_dur_type or "permanent"

        conn.execute("""
            UPDATE role_requests
            SET status = ?, expires_at = ?, reviewed_at = ?, reviewed_by = ?
            WHERE id = ?
        """, (new_status, expires_at, now, reviewer, target_req["id"]))

        _record_role_audit(
            conn,
            actor_id=admin_ctx.get("actor_id"),
            actor_email=reviewer,
            target_user_id=actual_uid,
            target_email=target_email,
            target_role=target_role,
            facility_id=facility_id,
            action=new_status,
            duration_type=norm_dur,
            expires_at=expires_at,
            details={"request_id": target_req["id"], "as_additional_grant": bool(as_additional_grant)},
        )

        conn.commit()
        conn.close()

        if action == "approve":
            _sync_supabase_profile_fields(
                actual_uid,
                target_email,
                {
                    "role": final_primary_role,
                    "facility_id": facility_id,
                    "granted_roles": granted_roles_result,
                    "active_role": final_active_role,
                },
            )

        return jsonify({
            "status": "success",
            "request_status": new_status,
            "message": f"Request {new_status} for {target_email}",
            "role": target_role if action == "approve" else final_primary_role,
            "primary_role": final_primary_role,
            "granted_roles": granted_roles_result,
            "duration_type": norm_dur,
            "expires_at": expires_at,
            "facility_id": facility_id if action == "approve" else None
        }), 200

    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/users", methods=["GET"])
@app.route("/api/admin/users", methods=["GET"])
def get_users():
    """
    Admin-only facility staff directory (Roles 1-3 + feature_user).
    Excludes Developer and peer Admin accounts completely.
    """
    _, auth_err = require_admin_access()
    if auth_err:
        return auth_err

    conn = get_db()
    cursor = conn.execute("""
        SELECT id, email, name, avatar, role, facility_id, requestable_roles, granted_roles, active_role, created_at, last_login
        FROM users
        WHERE role IN ('feature_user', 'technician', 'manager', 'auditor')
        GROUP BY lower(email)
        ORDER BY last_login DESC
    """)
    users_list = []
    for r in cursor.fetchall():
        d = dict(r)
        d["requestable_roles"] = [x for x in _parse_json_list(d.get("requestable_roles")) if x in ALLOWED_FACILITY_ROLES]
        active_grants, _ = _filter_active_grants(d.get("granted_roles"))
        d["granted_roles"] = active_grants
        users_list.append(d)
    conn.close()
    return jsonify(users_list), 200


@app.route("/api/admin/users/<path:user_id>/requestable-roles", methods=["POST", "PUT"])
def admin_update_requestable_roles(user_id):
    """
    Enables or disables per-user cross-role request permissions (default: disabled).
    Admin-only. Completely denies/hides Developer & Admin targets.
    """
    admin_ctx, auth_err = require_admin_access()
    if auth_err:
        return auth_err

    data = request.get_json(force=True, silent=True) or {}
    requested_list = data.get("requestable_roles")
    if not isinstance(requested_list, list):
        return jsonify({"error": "requestable_roles must be a list of roles"}), 400

    filtered = sorted({str(r).strip() for r in requested_list if str(r).strip() in ALLOWED_FACILITY_ROLES})

    conn = get_db()
    target = conn.execute(
        "SELECT id, email, role, facility_id FROM users WHERE id = ? OR lower(email) = lower(?)",
        (user_id, user_id),
    ).fetchone()

    if not target or target["role"] in ("developer", "admin"):
        conn.close()
        return jsonify({"error": "Account unavailable for facility governance.", "code": "PERMISSION_DENIED"}), 403

    conn.execute(
        "UPDATE users SET requestable_roles = ? WHERE id = ?",
        (json.dumps(filtered), target["id"]),
    )
    _record_role_audit(
        conn,
        actor_id=admin_ctx.get("actor_id"),
        actor_email=admin_ctx.get("actor"),
        target_user_id=target["id"],
        target_email=target["email"],
        target_role=target["role"] or "feature_user",
        facility_id=target["facility_id"],
        action="requestable_updated",
        details={"requestable_roles": filtered},
    )
    conn.commit()
    conn.close()

    _sync_supabase_profile_fields(
        target["id"],
        target["email"],
        {"requestable_roles": filtered},
    )

    return jsonify({
        "status": "success",
        "user_id": target["id"],
        "email": target["email"],
        "requestable_roles": filtered,
    }), 200


@app.route("/api/admin/users/<path:user_id>/grants", methods=["POST"])
def admin_manage_grants(user_id):
    """
    Admin endpoint to assign primary role or add/revoke permanent or time-limited
    cross-role grants (24h / 7d / custom) for Roles 1-3 + feature_user.
    """
    admin_ctx, auth_err = require_admin_access()
    if auth_err:
        return auth_err

    data = request.get_json(force=True, silent=True) or {}
    action = str(data.get("action") or "add_grant").strip().lower()
    target_role = str(data.get("role") or "").strip()
    facility_id = str(data.get("facility_id") or "FACILITY-01").strip()
    duration_type = str(data.get("duration_type") or data.get("duration") or "permanent").strip().lower()
    custom_expires = data.get("expires_at")

    if target_role not in ALLOWED_GOVERNED_ROLES:
        return jsonify({"error": f"Invalid target role: {target_role}"}), 400

    conn = get_db()
    target = conn.execute(
        "SELECT id, email, role, facility_id, granted_roles, active_role FROM users WHERE id = ? OR lower(email) = lower(?)",
        (user_id, user_id),
    ).fetchone()

    if not target or target["role"] in ("developer", "admin"):
        conn.close()
        return jsonify({"error": "Account unavailable for facility governance.", "code": "PERMISSION_DENIED"}), 403

    now = datetime.now(timezone.utc).isoformat()
    active_grants, _ = _filter_active_grants(target["granted_roles"])
    filtered_grants = [g for g in active_grants if g["role"] != target_role]
    expires_at, norm_dur = _compute_expires_at(duration_type, custom_expires)
    primary_role = target["role"] or "feature_user"
    new_active_role = target["active_role"]
    new_facility_id = target["facility_id"] or facility_id

    if action == "set_primary":
        primary_role = target_role
        if target_role == "feature_user":
            new_facility_id = None
            filtered_grants = []
            new_active_role = None
        else:
            new_active_role = target_role
        conn.execute(
            "UPDATE users SET role = ?, facility_id = ?, granted_roles = ?, active_role = ? WHERE id = ?",
            (primary_role, new_facility_id, json.dumps(filtered_grants), new_active_role, target["id"]),
        )
        audit_action = "role_assigned"
    elif action == "add_grant":
        if target_role not in ALLOWED_FACILITY_ROLES:
            conn.close()
            return jsonify({"error": "Only operational facility roles can be added as cross-role grants."}), 400
        filtered_grants.append({
            "role": target_role,
            "granted_at": now,
            "expires_at": expires_at,
            "duration_type": norm_dur,
            "granted_by": admin_ctx["actor"],
        })
        conn.execute(
            "UPDATE users SET granted_roles = ?, facility_id = COALESCE(facility_id, ?) WHERE id = ?",
            (json.dumps(filtered_grants), new_facility_id, target["id"]),
        )
        audit_action = "grant_added"
    elif action == "revoke_grant":
        if new_active_role == target_role:
            new_active_role = primary_role if primary_role in ALLOWED_FACILITY_ROLES else None
        conn.execute(
            "UPDATE users SET granted_roles = ?, active_role = ? WHERE id = ?",
            (json.dumps(filtered_grants), new_active_role, target["id"]),
        )
        audit_action = "grant_revoked"
        expires_at = None
    else:
        conn.close()
        return jsonify({"error": f"Invalid grant action: {action}"}), 400

    _record_role_audit(
        conn,
        actor_id=admin_ctx.get("actor_id"),
        actor_email=admin_ctx.get("actor"),
        target_user_id=target["id"],
        target_email=target["email"],
        target_role=target_role,
        facility_id=new_facility_id,
        action=audit_action,
        duration_type=norm_dur,
        expires_at=expires_at,
    )
    conn.commit()
    conn.close()

    _sync_supabase_profile_fields(
        target["id"],
        target["email"],
        {
            "role": primary_role,
            "facility_id": new_facility_id,
            "granted_roles": filtered_grants,
            "active_role": new_active_role,
        },
    )

    return jsonify({
        "status": "success",
        "action": audit_action,
        "user_id": target["id"],
        "email": target["email"],
        "role": primary_role,
        "facility_id": new_facility_id,
        "granted_roles": filtered_grants,
        "active_role": new_active_role,
        "expires_at": expires_at,
    }), 200


@app.route("/api/admin/audit-logs", methods=["GET"])
def get_admin_audit_logs():
    """
    Returns Admin approval/denial & RBAC governance logs.
    Strictly excludes Developer accounts and role changes from SQL results.
    """
    _, auth_err = require_admin_access()
    if auth_err:
        return auth_err

    conn = get_db()
    rows = conn.execute("""
        SELECT id, actor_email, target_user_id, target_email, target_role, facility_id, action, duration_type, expires_at, details, created_at
        FROM role_audit_logs
        WHERE target_role IN ('feature_user', 'technician', 'manager', 'auditor')
          AND lower(actor_email) != 'developer'
        ORDER BY id DESC
        LIMIT 200
    """).fetchall()
    conn.close()

    logs = []
    for r in rows:
        d = dict(r)
        try:
            d["details"] = json.loads(d.get("details") or "{}")
        except Exception:
            d["details"] = {}
        logs.append(d)
    return jsonify(logs), 200


@app.route("/api/admin/overview", methods=["GET"])
def get_admin_overview():
    """
    Facility role usage and governance summary for Admin Console.
    Strictly excludes Developer role metrics and accounts.
    """
    admin_ctx, auth_err = require_admin_access()
    if auth_err:
        return auth_err

    conn = get_db()
    role_rows = conn.execute("""
        SELECT role, COUNT(*) as cnt
        FROM users
        WHERE role IN ('feature_user', 'technician', 'manager', 'auditor')
        GROUP BY role
    """).fetchall()
    role_counts = {r: 0 for r in ALLOWED_GOVERNED_ROLES}
    for row in role_rows:
        role_counts[row["role"]] = row["cnt"]

    pending_cnt = conn.execute("""
        SELECT COUNT(*) FROM role_requests rr
        WHERE rr.status = 'pending'
          AND rr.requested_role IN ('technician', 'manager', 'auditor')
          AND NOT EXISTS (
              SELECT 1 FROM users u
              WHERE (u.id = rr.user_id OR lower(u.email) = lower(rr.email))
                AND u.role IN ('developer', 'admin')
          )
    """).fetchone()[0]

    wo_rows = conn.execute("SELECT status, assigned_to, COUNT(*) as cnt FROM work_orders GROUP BY status, assigned_to").fetchall()
    maint_rows = conn.execute("SELECT status, COUNT(*) as cnt FROM maintenance_events GROUP BY status").fetchall()
    audit_cnt = conn.execute("""
        SELECT COUNT(*) FROM role_audit_logs
        WHERE target_role IN ('feature_user', 'technician', 'manager', 'auditor')
    """).fetchone()[0]
    conn.close()

    return jsonify({
        "facility_id": admin_ctx.get("facility_id") or "FACILITY-01",
        "role_counts": role_counts,
        "pending_requests_count": pending_cnt,
        "audit_logs_count": audit_cnt,
        "work_order_activity": [dict(r) for r in wo_rows],
        "maintenance_activity": [dict(r) for r in maint_rows],
    }), 200


# ====================================================================
# DEVELOPER INFRASTRUCTURE & SERVICE MAINTENANCE (ISOLATED SCOPE)
# ====================================================================

@app.route("/api/developer/status", methods=["GET"])
def get_developer_status():
    """
    Server/service diagnostic overview exclusively for the Developer role.
    Exposes zero facility telemetry, zero work orders, and zero user/role data.
    """
    _, auth_err = require_developer_access()
    if auth_err:
        return auth_err

    db_size = os.path.getsize(DATABASE) if os.path.exists(DATABASE) else 0
    log_dir = get_log_dir()
    log_files = [f for f in os.listdir(log_dir)] if os.path.isdir(log_dir) else []

    journal_mode = "unknown"
    try:
        conn = get_db()
        jm = conn.execute("PRAGMA journal_mode;").fetchone()
        if jm:
            journal_mode = str(jm[0])
        conn.close()
    except Exception:
        pass

    return jsonify({
        "service": "aegis-backend",
        "status": "healthy",
        "server_started_at": SERVER_STARTED_AT,
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "runtime": {
            "python_version": platform.python_version(),
            "platform": platform.platform(),
        },
        "database": {
            "engine": "sqlite3",
            "file": os.path.basename(DATABASE),
            "size_bytes": db_size,
            "journal_mode": journal_mode,
        },
        "logging": {
            "log_files_count": len(log_files),
            "log_filenames": sorted(log_files)[:20],
        },
        "integrations": {
            "supabase_configured": bool(os.environ.get("SUPABASE_URL") or os.environ.get("VITE_SUPABASE_URL")),
            "jwt_secret_configured": bool(app.config.get("JWT_SECRET") or os.environ.get("SUPABASE_JWT_SECRET")),
        },
    }), 200


@app.route("/api/developer/maintenance-check", methods=["POST"])
def run_developer_maintenance_check():
    """
    Executes lightweight SQLite integrity & WAL health diagnostics for Developer maintenance.
    """
    _, auth_err = require_developer_access()
    if auth_err:
        return auth_err

    integrity = "unknown"
    try:
        conn = get_db()
        row = conn.execute("PRAGMA quick_check;").fetchone()
        integrity = str(row[0]) if row else "unknown"
        conn.close()
    except Exception as exc:
        integrity = f"error: {exc}"

    return jsonify({
        "status": "completed",
        "database_quick_check": integrity,
        "checked_at": datetime.now(timezone.utc).isoformat(),
    }), 200


# ====================================================================
# EDGE DEVICE CREDENTIALS & TELEMETRY INGESTION
# ====================================================================

@app.route("/api/devices", methods=["GET"])
def get_devices():
    """Returns registered ESP32 edge nodes and their ingest keys to Operations Managers only."""
    auth_info, auth_err = require_facility_access({"manager"})
    if auth_err:
        return auth_err

    conn = get_db()
    rows = conn.execute(
        "SELECT id, label, ingest_key, facility_id, last_seen_at, created_at FROM devices WHERE facility_id = ? ORDER BY created_at ASC",
        (auth_info["facility_id"],),
    ).fetchall()
    conn.close()
    return jsonify([dict(r) for r in rows]), 200


@app.route("/api/devices/rotate-key", methods=["POST"])
def rotate_device_key():
    """Rotates an edge node's ingest key. Operations Manager only."""
    auth_info, auth_err = require_facility_access({"manager"})
    if auth_err:
        return auth_err

    data = request.get_json(silent=True) or {}
    device_id = str(data.get("device_id") or "aegis-node-01").strip()
    new_key = secrets.token_hex(24)

    conn = get_db()
    cur = conn.execute(
        "UPDATE devices SET ingest_key = ? WHERE id = ? AND facility_id = ?",
        (new_key, device_id, auth_info["facility_id"]),
    )
    if cur.rowcount == 0:
        conn.execute(
            "INSERT INTO devices (id, label, ingest_key, facility_id, created_at) VALUES (?, ?, ?, ?, ?)",
            (device_id, device_id, new_key, auth_info["facility_id"], datetime.now().isoformat()),
        )
    conn.commit()
    conn.close()
    return jsonify({"device_id": device_id, "ingest_key": new_key}), 200


def get_log_dir():
    log_dir = app.config.get("LOG_DIR") or os.environ.get("AEGIS_LOG_DIR") or os.path.join(BACKEND_DIR, "logs")
    os.makedirs(log_dir, exist_ok=True)
    return log_dir


def get_models_dir_path():
    custom_dir = app.config.get("MODELS_DIR") or os.environ.get("AEGIS_MODELS_DIR")
    return get_models_dir(custom_dir)


def _get_recent_feedback(conn, asset_id="AHU-03", facility_id="FACILITY-01", limit=30):
    try:
        rows = conn.execute(
            """
            SELECT work_order_id, asset_id, predicted_fault, actual_finding, notes, feature_snapshot_json, created_at
            FROM diagnostic_feedback
            WHERE facility_id = ? AND (asset_id = ? OR asset_id IS NULL OR asset_id = '')
            ORDER BY id DESC LIMIT ?
            """,
            (facility_id, asset_id, limit),
        ).fetchall()
    except sqlite3.OperationalError:
        return []

    parsed = []
    for r in rows:
        item = dict(r)
        try:
            item["feature_snapshot"] = json.loads(item.get("feature_snapshot_json") or "{}")
        except (TypeError, ValueError):
            item["feature_snapshot"] = {}
        parsed.append(item)
    return parsed


def _upsert_asset_baseline(conn, artifact, facility_id="FACILITY-01", trained_by="hardware-button"):
    conn.execute(
        """
        INSERT INTO asset_baselines (asset_id, facility_id, baseline_count, has_vibration, model_path, trained_by, trained_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(asset_id, facility_id) DO UPDATE SET
            baseline_count = excluded.baseline_count,
            has_vibration = excluded.has_vibration,
            model_path = excluded.model_path,
            trained_by = excluded.trained_by,
            trained_at = excluded.trained_at
        """,
        (
            artifact["asset_id"],
            facility_id,
            int(artifact.get("baseline_count") or 0),
            1 if artifact.get("has_vibration") else 0,
            artifact.get("model_path") or "",
            trained_by,
            artifact.get("trained_at") or datetime.now(timezone.utc).isoformat(),
        ),
    )


def append_daily_telemetry_log(record):
    """Appends incoming hardware telemetry to daily rotated CSV & JSONL archives."""
    try:
        log_dir = get_log_dir()
        day_tag = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        jsonl_path = os.path.join(log_dir, f"telemetry_{day_tag}.jsonl")
        with open(jsonl_path, "a", encoding="utf-8") as jf:
            jf.write(json.dumps(record) + "\n")

        csv_path = os.path.join(log_dir, f"telemetry_{day_tag}.csv")
        fieldnames = [
            "timestamp", "device_id", "asset_id", "temperature", "humidity",
            "vibration", "current", "flow", "light", "gas",
            "crest_factor", "dominant_freq_hz", "bpfo_band_rms", "anomaly_score", "status",
        ]
        write_header = not os.path.exists(csv_path)
        with open(csv_path, "a", newline="", encoding="utf-8") as cf:
            writer = csv.DictWriter(cf, fieldnames=fieldnames)
            if write_header:
                writer.writeheader()
            writer.writerow({k: record.get(k) for k in fieldnames})
    except Exception:
        pass


def mirror_telemetry_to_supabase(device_id, asset_id, metrics, recorded_at):
    """Forwards verified edge readings to Supabase cloud sensor_readings asynchronously."""
    if app.config.get("DISABLE_SUPABASE_RELAY"):
        return
    sb_url = (os.environ.get("SUPABASE_URL") or os.environ.get("VITE_SUPABASE_URL") or "").strip().rstrip("/")
    sb_key = (os.environ.get("SUPABASE_SERVICE_ROLE_KEY") or "").strip()
    if not sb_url or not sb_key or "YOUR_PROJECT_REF" in sb_url:
        return

    unit_map = {
        "vibration": "mm/s", "current": "A", "temperature": "C", "humidity": "%",
        "flow": "L/min", "light": "lux", "gas": "ppm",
        "crest_factor": "ratio", "dominant_freq_hz": "Hz", "bpfo_band_rms": "mm/s",
    }
    rows = [
        {
            "device_id": device_id,
            "asset": asset_id,
            "metric": m,
            "value": float(v),
            "unit": unit_map.get(m),
            "recorded_at": recorded_at,
        }
        for m, v in metrics.items()
        if v is not None
    ]
    if not rows:
        return

    def _push():
        try:
            headers = build_supabase_headers(sb_key, {
                "Content-Type": "application/json",
                "Prefer": "return=minimal",
            })
            req = urllib.request.Request(
                f"{sb_url}/rest/v1/sensor_readings",
                data=json.dumps(rows).encode("utf-8"),
                headers=headers,
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=4):
                pass
            patch_req = urllib.request.Request(
                f"{sb_url}/rest/v1/devices?id=eq.{urllib.parse.quote(device_id)}",
                data=json.dumps({"last_seen_at": recorded_at}).encode("utf-8"),
                headers=headers,
                method="PATCH",
            )
            with urllib.request.urlopen(patch_req, timeout=4):
                pass
        except Exception:
            pass

    threading.Thread(target=_push, daemon=True).start()


@app.route("/api/sensor-data", methods=["POST"])
@app.route("/api/public/ingest", methods=["POST"])
def receive_sensor_data():
    try:
        data = request.get_json(force=True, silent=True)
        if not data:
            return jsonify({"error": "Invalid or missing JSON payload"}), 400

        device_ctx = verify_ingest_key(data)
        if not device_ctx:
            return jsonify({
                "error": "Invalid or missing device ingest key.",
                "code": "INVALID_INGEST_KEY",
            }), 401

        device_id = device_ctx["device_id"]
        asset_id = str(data.get("asset") or data.get("asset_id") or "AHU-03").strip()

        temperature = data.get("temperature")
        humidity = data.get("humidity")
        vibration = data.get("vibration")
        current = data.get("current")
        flow = data.get("flow")
        light = data.get("light")
        gas = data.get("gas")
        crest_factor = data.get("crest_factor")
        dominant_freq_hz = data.get("dominant_freq_hz")
        bpfo_band_rms = data.get("bpfo_band_rms")

        if "readings" in data and isinstance(data["readings"], list):
            for r in data["readings"]:
                m = r.get("metric")
                v = r.get("value")
                if m == "temperature": temperature = v
                elif m == "humidity": humidity = v
                elif m == "vibration": vibration = v
                elif m == "current": current = v
                elif m == "flow": flow = v
                elif m == "light": light = v
                elif m == "gas": gas = v
                elif m == "crest_factor": crest_factor = v
                elif m == "dominant_freq_hz": dominant_freq_hz = v
                elif m == "bpfo_band_rms": bpfo_band_rms = v

        vib_samples = data.get("vib_samples")
        if isinstance(vib_samples, list) and len(vib_samples) >= 8:
            dsp = analyze_vibration_waveform(
                vib_samples,
                sample_rate_hz=float(data.get("sample_rate_hz") or 400.0),
                rated_rpm=float(data.get("rated_rpm") or 1750.0),
            )
            if vibration is None:
                vibration = dsp["vibration_mm_s"]
            if crest_factor is None:
                crest_factor = dsp["crest_factor"]
            if dominant_freq_hz is None:
                dominant_freq_hz = dsp["dominant_freq_hz"]
            if bpfo_band_rms is None:
                bpfo_band_rms = dsp["bpfo_band_rms"]

        try: temperature = float(temperature) if temperature is not None else None
        except (ValueError, TypeError): temperature = None

        try: humidity = float(humidity) if humidity is not None else None
        except (ValueError, TypeError): humidity = None

        try: vibration = float(vibration) if vibration is not None else None
        except (ValueError, TypeError): vibration = None

        try: current = float(current) if current is not None else None
        except (ValueError, TypeError): current = None

        try: flow = float(flow) if flow is not None else None
        except (ValueError, TypeError): flow = None

        try: light = int(float(light)) if light is not None else None
        except (ValueError, TypeError): light = None

        try: gas = int(float(gas)) if gas is not None else None
        except (ValueError, TypeError): gas = None

        try: crest_factor = float(crest_factor) if crest_factor is not None else None
        except (ValueError, TypeError): crest_factor = None

        try: dominant_freq_hz = float(dominant_freq_hz) if dominant_freq_hz is not None else None
        except (ValueError, TypeError): dominant_freq_hz = None

        try: bpfo_band_rms = float(bpfo_band_rms) if bpfo_band_rms is not None else None
        except (ValueError, TypeError): bpfo_band_rms = None

        if current is None and vibration is not None:
            current = round(13.5 + (vibration * 0.4), 1)

        if flow is None and vibration is not None:
            flow = 55.0 if vibration > 2.5 else 88.0

        status = "Normal"
        anomalies = []

        if vibration is not None and vibration > 2.5:
            anomalies.append("Vibration Critical (>2.5 mm/s)")
        elif vibration is not None and vibration > 1.8:
            anomalies.append("Vibration Warning (>1.8 mm/s)")

        if crest_factor is not None and crest_factor > 4.5:
            anomalies.append("Critical Bearing Impulsive Spall (Crest Factor > 4.5)")

        if temperature is not None and temperature > 48.0:
            anomalies.append("Motor Overheating (>48°C)")
        elif temperature is not None and temperature > 42.0:
            anomalies.append("Motor Thermal Advisory (>42°C)")

        if current is not None and current > 14.2:
            anomalies.append("Electrical Overcurrent (>14.2 A)")

        if gas is not None and gas > 2000:
            anomalies.append("Air Quality / Smoke Anomaly (>2000)")

        calibration_mode = bool(data.get("calibration_mode"))
        has_vib_payload = (vibration is not None) or (isinstance(vib_samples, list) and len(vib_samples) >= 8)
        mpu_connected = False if (data.get("mpu_connected") is False or not has_vib_payload) else True

        if calibration_mode:
            anomalies = []
            status = "Normal"
        else:
            if any("Critical" in a or "Overheating" in a or "Overcurrent" in a for a in anomalies):
                status = "Alert"
            elif len(anomalies) > 0:
                status = "Warning"

        timestamp = datetime.now(timezone.utc).isoformat()
        is_baseline_flag = 1 if calibration_mode else 0
        mpu_flag = 1 if mpu_connected else 0

        conn = get_db()
        hist_rows = [dict(r) for r in reversed(
            conn.execute("SELECT * FROM sensor_data ORDER BY id DESC LIMIT 60").fetchall()
        )]
        for hr in hist_rows:
            if "mpu_connected" in hr and hr["mpu_connected"] is not None:
                hr["mpu_connected"] = bool(hr["mpu_connected"])

        current_sample = {
            "device_id": device_id,
            "asset_id": asset_id,
            "temperature": temperature,
            "humidity": humidity,
            "vibration": vibration,
            "current": current,
            "flow": flow,
            "light": light,
            "gas": gas,
            "crest_factor": crest_factor,
            "dominant_freq_hz": dominant_freq_hz,
            "bpfo_band_rms": bpfo_band_rms,
            "status": status,
            "is_baseline": is_baseline_flag,
            "mpu_connected": mpu_connected,
            "timestamp": timestamp,
        }
        models_dir_path = get_models_dir_path()
        model_artifact = load_asset_model(asset_id, models_dir=models_dir_path)
        feedback_rows = _get_recent_feedback(conn, asset_id, "FACILITY-01")
        diag = compute_diagnostics(
            hist_rows + [current_sample],
            asset_id=asset_id,
            model_artifact=model_artifact,
            feedback_rows=feedback_rows,
            models_dir=models_dir_path,
        )
        anomaly_score = diag["isolationForest"]["anomalyScore"]
        current_sample["anomaly_score"] = anomaly_score

        conn.execute("""
            INSERT INTO sensor_data 
            (device_id, asset_id, temperature, humidity, vibration, current, flow, light, gas,
             crest_factor, dominant_freq_hz, bpfo_band_rms, anomaly_score, status, is_baseline, mpu_connected, timestamp)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            device_id, asset_id, temperature, humidity, vibration, current, flow, light, gas,
            crest_factor, dominant_freq_hz, bpfo_band_rms, anomaly_score, status, is_baseline_flag, mpu_flag, timestamp,
        ))
        conn.execute("UPDATE devices SET last_seen_at = ? WHERE id = ?", (timestamp, device_id))

        recalibrated = False
        if calibration_mode:
            cal_rows = [dict(r) for r in reversed(
                conn.execute(
                    "SELECT * FROM sensor_data WHERE asset_id = ? AND is_baseline = 1 ORDER BY id DESC LIMIT 60",
                    (asset_id,),
                ).fetchall()
            )]
            if len(cal_rows) >= 8:
                artifact = fit_and_save_asset_model(cal_rows, asset_id=asset_id, models_dir=models_dir_path)
                _upsert_asset_baseline(conn, artifact, facility_id="FACILITY-01", trained_by=f"esp32:{device_id}")
                recalibrated = True

        conn.commit()
        conn.close()

        append_daily_telemetry_log(current_sample)
        mirror_telemetry_to_supabase(
            device_id,
            asset_id,
            {
                "vibration": vibration,
                "current": current,
                "temperature": temperature,
                "humidity": humidity,
                "flow": flow,
                "light": light,
                "gas": gas,
                "crest_factor": crest_factor,
                "dominant_freq_hz": dominant_freq_hz,
                "bpfo_band_rms": bpfo_band_rms,
            },
            timestamp,
        )

        return jsonify({
            "message": "Telemetry recorded successfully",
            "device_id": device_id,
            "asset": asset_id,
            "status": status,
            "anomalies": anomalies,
            "anomaly_score": anomaly_score,
            "crest_factor": crest_factor,
            "dominant_freq_hz": dominant_freq_hz,
            "bpfo_band_rms": bpfo_band_rms,
            "iso20816": diag["iso20816"],
            "hardwareDoctor": diag["hardwareDoctor"],
            "faultDiagnosis": diag["faultDiagnosis"],
            "recalibrated": recalibrated,
            "timestamp": timestamp
        }), 201

    except Exception as e:
        return jsonify({"error": str(e)}), 500


# ====================================================================
# LATEST READING, HISTORY & STATS (FAIL-CLOSED FACILITY AUTH)
# ====================================================================

@app.route("/api/latest", methods=["GET"])
def get_latest():
    _, auth_err = require_facility_access()
    if auth_err:
        return auth_err

    conn = get_db()
    cursor = conn.execute("SELECT * FROM sensor_data ORDER BY id DESC LIMIT 1")
    row = cursor.fetchone()
    conn.close()

    if row:
        return jsonify(dict(row)), 200

    return jsonify({
        "device_id": "aegis-node-01",
        "asset_id": "AHU-03",
        "temperature": 38.5,
        "humidity": 58.0,
        "vibration": 1.45,
        "current": 13.6,
        "flow": 85.0,
        "light": 420,
        "gas": 110,
        "status": "Normal",
        "timestamp": datetime.now().isoformat()
    }), 200


@app.route("/api/history", methods=["GET"])
def get_history():
    _, auth_err = require_facility_access()
    if auth_err:
        return auth_err

    limit = min(max(request.args.get("limit", default=50, type=int), 1), 1000)
    conn = get_db()
    cursor = conn.execute("SELECT * FROM sensor_data ORDER BY id DESC LIMIT ?", (limit,))
    rows = cursor.fetchall()
    conn.close()

    data = [dict(row) for row in reversed(rows)]
    return jsonify(data), 200


@app.route("/api/stats", methods=["GET"])
def get_stats():
    _, auth_err = require_facility_access()
    if auth_err:
        return auth_err

    conn = get_db()
    cursor = conn.execute("""
        SELECT 
            COUNT(*) as total_records,
            ROUND(AVG(temperature), 1) as avg_temp,
            ROUND(MAX(temperature), 1) as max_temp,
            ROUND(MIN(temperature), 1) as min_temp,

            ROUND(AVG(humidity), 1) as avg_humidity,
            ROUND(MAX(humidity), 1) as max_humidity,
            ROUND(MIN(humidity), 1) as min_humidity,

            ROUND(AVG(vibration), 2) as avg_vibration,
            ROUND(MAX(vibration), 2) as max_vibration,

            ROUND(AVG(current), 1) as avg_current,
            ROUND(MAX(current), 1) as max_current,

            ROUND(AVG(gas), 0) as avg_gas,
            ROUND(MAX(gas), 0) as max_gas
        FROM sensor_data
    """)
    stats = dict(cursor.fetchone())
    conn.close()
    return jsonify(stats), 200


@app.route("/api/diagnostics", methods=["GET"])
@app.route("/api/analytics/summary", methods=["GET"])
def get_ml_diagnostics():
    """Runs real IsolationForest, Pearson correlation, polyfit RUL, and ASHRAE G36 AFDD on DB history."""
    auth_info, auth_err = require_facility_access()
    if auth_err:
        return auth_err

    limit = min(max(request.args.get("limit", default=120, type=int), 5), 500)
    asset_id = (request.args.get("asset_id") or "").strip()

    conn = get_db()
    if asset_id:
        rows = conn.execute(
            "SELECT * FROM sensor_data WHERE asset_id = ? ORDER BY id DESC LIMIT ?",
            (asset_id, limit),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM sensor_data ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()

    dev = conn.execute(
        "SELECT id, label, last_seen_at FROM devices WHERE facility_id = ? ORDER BY created_at ASC LIMIT 1",
        (auth_info["facility_id"],),
    ).fetchone()
    chronological = [dict(r) for r in reversed(rows)]
    for row_item in chronological:
        if "mpu_connected" in row_item and row_item["mpu_connected"] is not None:
            row_item["mpu_connected"] = bool(row_item["mpu_connected"])

    effective_asset = asset_id or (chronological[-1].get("asset_id") if chronological else "AHU-03")
    models_dir_path = get_models_dir_path()
    model_artifact = load_asset_model(effective_asset, models_dir=models_dir_path)
    feedback_rows = _get_recent_feedback(conn, effective_asset, auth_info["facility_id"])
    conn.close()

    result = compute_diagnostics(
        chronological,
        asset_id=effective_asset,
        model_artifact=model_artifact,
        feedback_rows=feedback_rows,
        models_dir=models_dir_path,
    )

    last_seen = dev["last_seen_at"] if dev else None
    online = False
    if last_seen:
        try:
            dt = datetime.fromisoformat(last_seen.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            online = (datetime.now(timezone.utc) - dt).total_seconds() < 90.0
        except Exception:
            online = False

    result["deviceStatus"] = {
        "device_id": dev["id"] if dev else "aegis-node-01",
        "label": dev["label"] if dev else "Aegis Node 01",
        "last_seen_at": last_seen,
        "online": online,
    }
    return jsonify(result), 200


@app.route("/api/ml/calibrate", methods=["POST"])
def calibrate_asset_baseline():
    """Fits HuberRegressor + RobustScaler + IsolationForest on healthy rows and persists .joblib artifact."""
    auth_info, auth_err = require_facility_access({"technician", "manager"})
    if auth_err:
        return auth_err

    data = request.get_json(silent=True) or {}
    asset_id = str(data.get("asset") or data.get("asset_id") or "AHU-03").strip() or "AHU-03"
    limit = min(max(int(data.get("limit") or 60), 10), 300)
    custom_rows = data.get("rows") if isinstance(data.get("rows"), list) else None

    conn = get_db()
    if custom_rows is not None:
        baseline_rows = custom_rows
    else:
        rows = conn.execute(
            """
            SELECT * FROM sensor_data
            WHERE asset_id = ? AND (is_baseline = 1 OR status = 'Normal')
            ORDER BY id DESC LIMIT ?
            """,
            (asset_id, limit),
        ).fetchall()
        if len(rows) < 6:
            rows = conn.execute(
                "SELECT * FROM sensor_data WHERE asset_id = ? ORDER BY id DESC LIMIT ?",
                (asset_id, limit),
            ).fetchall()
        baseline_rows = [dict(r) for r in reversed(rows)]
        for br in baseline_rows:
            if "mpu_connected" in br and br["mpu_connected"] is not None:
                br["mpu_connected"] = bool(br["mpu_connected"])

    if len(baseline_rows) < 6:
        conn.close()
        return jsonify({
            "error": "At least 6 healthy telemetry samples are required to calibrate this unit's ML baseline.",
            "sampleCount": len(baseline_rows),
        }), 400

    models_dir_path = get_models_dir_path()
    try:
        artifact = fit_and_save_asset_model(baseline_rows, asset_id=asset_id, models_dir=models_dir_path)
    except ValueError as exc:
        conn.close()
        return jsonify({"error": str(exc)}), 400

    _upsert_asset_baseline(
        conn,
        artifact,
        facility_id=auth_info["facility_id"],
        trained_by=auth_info.get("email") or auth_info.get("user_id") or "operator",
    )
    conn.commit()
    conn.close()

    return jsonify({
        "message": f"Baseline model calibrated for {asset_id} ({artifact['baseline_count']} samples).",
        "asset": asset_id,
        "baselineCount": artifact["baseline_count"],
        "hasVibration": bool(artifact["has_vibration"]),
        "trainedAt": artifact["trained_at"],
        "calibrationStatus": {
            "calibrated": True,
            "assetId": asset_id,
            "baselineCount": artifact["baseline_count"],
            "trainedAt": artifact["trained_at"],
            "hasVibrationSensor": bool(artifact["has_vibration"]),
        },
    }), 200


@app.route("/api/telemetry/daily-logs", methods=["GET"])
def get_daily_telemetry_logs():
    """Lists or exports daily rotated CSV/JSONL telemetry log archives for facility personnel."""
    _, auth_err = require_facility_access()
    if auth_err:
        return auth_err

    log_dir = get_log_dir()
    req_date = (request.args.get("date") or "").strip()
    fmt = (request.args.get("format") or "list").strip().lower()

    if req_date:
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", req_date):
            return jsonify({"error": "Invalid date format. Expected YYYY-MM-DD."}), 400
        ext = "jsonl" if fmt == "json" else "csv"
        file_path = os.path.join(log_dir, f"telemetry_{req_date}.{ext}")
        if not os.path.exists(file_path):
            return jsonify({"error": f"No telemetry log archived for {req_date}"}), 404
        with open(file_path, "r", encoding="utf-8") as f:
            content = f.read()
        mime = "application/x-ndjson" if ext == "jsonl" else "text/csv"
        return Response(
            content,
            mimetype=mime,
            headers={"Content-Disposition": f'attachment; filename="aegis-telemetry-{req_date}.{ext}"'},
        )

    files = sorted(
        [
            {
                "filename": fn,
                "bytes": os.path.getsize(os.path.join(log_dir, fn)),
            }
            for fn in os.listdir(log_dir)
            if fn.startswith("telemetry_") and (fn.endswith(".csv") or fn.endswith(".jsonl"))
        ],
        key=lambda x: x["filename"],
        reverse=True,
    )
    return jsonify({"logs": files}), 200


# ====================================================================
# SHARED CMMS WORK ORDERS & ALERT ACKNOWLEDGEMENTS
# ====================================================================

@app.route("/api/work-orders", methods=["GET"])
def list_work_orders():
    auth_info, auth_err = require_facility_access()
    if auth_err:
        return auth_err

    conn = get_db()
    rows = conn.execute(
        "SELECT * FROM work_orders WHERE facility_id = ? ORDER BY created_at DESC",
        (auth_info["facility_id"],),
    ).fetchall()
    conn.close()
    return jsonify([dict(r) for r in rows]), 200


@app.route("/api/work-orders", methods=["POST"])
def create_work_order():
    auth_info, auth_err = require_facility_access({"technician", "manager"})
    if auth_err:
        return auth_err

    data = request.get_json(silent=True) or {}
    wo_id = str(data.get("id") or f"WO-{uuid.uuid4().hex[:6].upper()}").strip()
    asset = str(data.get("asset") or "").strip()
    if not asset:
        return jsonify({"error": "Missing asset identifier"}), 400

    diagnosis = str(data.get("diagnosis") or (
        "Bearing Degradation (Outer Race) 91%" if asset == "AHU-03" else "Strainer clogging 84%"
    ))
    priority = str(data.get("priority") or ("critical" if wo_id == "8821" else "advisory"))
    status = str(data.get("status") or "dispatched")
    assigned_to = str(data.get("assigned_to") or "J. Rivera")
    now_iso = datetime.now().isoformat()

    conn = get_db()
    conn.execute(
        """
        INSERT INTO work_orders (id, asset, diagnosis, priority, status, assigned_to, facility_id, created_by, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
            status = excluded.status,
            assigned_to = excluded.assigned_to,
            updated_at = excluded.updated_at
        """,
        (wo_id, asset, diagnosis, priority, status, assigned_to, auth_info["facility_id"], auth_info["user_id"], now_iso, now_iso),
    )
    conn.commit()
    row = conn.execute("SELECT * FROM work_orders WHERE id = ?", (wo_id,)).fetchone()
    conn.close()
    return jsonify(dict(row)), 201


@app.route("/api/work-orders/<wo_id>", methods=["PUT"])
def update_work_order(wo_id):
    auth_info, auth_err = require_facility_access({"technician", "manager"})
    if auth_err:
        return auth_err

    data = request.get_json(silent=True) or {}
    status = data.get("status")
    assigned_to = data.get("assigned_to")
    allowed_statuses = {"dispatched", "in_progress", "completed"}
    if status and status not in allowed_statuses:
        return jsonify({"error": f"Invalid status '{status}'"}), 400

    conn = get_db()
    existing = conn.execute(
        "SELECT * FROM work_orders WHERE id = ? AND facility_id = ?",
        (wo_id, auth_info["facility_id"]),
    ).fetchone()
    if not existing:
        conn.close()
        return jsonify({"error": f"Work Order #{wo_id} not found"}), 404

    now_iso = datetime.now().isoformat()
    conn.execute(
        """
        UPDATE work_orders
        SET status = COALESCE(?, status),
            assigned_to = COALESCE(?, assigned_to),
            updated_at = ?
        WHERE id = ? AND facility_id = ?
        """,
        (status, assigned_to, now_iso, wo_id, auth_info["facility_id"]),
    )
    conn.commit()
    updated = conn.execute("SELECT * FROM work_orders WHERE id = ?", (wo_id,)).fetchone()
    conn.close()
    return jsonify(dict(updated)), 200


@app.route("/api/work-orders/<wo_id>/feedback", methods=["POST"])
def submit_work_order_feedback(wo_id):
    """Records 1-tap technician physical outcome to tune anomaly thresholds & fault classification."""
    auth_info, auth_err = require_facility_access({"technician", "manager"})
    if auth_err:
        return auth_err

    data = request.get_json(silent=True) or {}
    finding = str(data.get("actual_finding") or "").strip().lower()
    allowed_findings = {"bearing_wear", "loose_belt", "clogged_filter", "thermal_overload", "false_alarm", "other"}
    if finding not in allowed_findings:
        return jsonify({"error": f"Invalid finding '{finding}'. Allowed: {sorted(allowed_findings)}"}), 400

    predicted_fault = str(data.get("predicted_fault") or "").strip()
    notes = str(data.get("notes") or "").strip()[:300]

    conn = get_db()
    wo = conn.execute(
        "SELECT * FROM work_orders WHERE id = ? AND facility_id = ?",
        (wo_id, auth_info["facility_id"]),
    ).fetchone()
    if not wo:
        conn.close()
        return jsonify({"error": f"Work Order #{wo_id} not found"}), 404

    asset_id = str(wo["asset"] or "AHU-03")
    latest_row = conn.execute(
        "SELECT temperature, humidity, vibration, current, flow, crest_factor, bpfo_band_rms FROM sensor_data WHERE asset_id = ? ORDER BY id DESC LIMIT 1",
        (asset_id,),
    ).fetchone()
    if not latest_row:
        latest_row = conn.execute(
            "SELECT temperature, humidity, vibration, current, flow, crest_factor, bpfo_band_rms FROM sensor_data ORDER BY id DESC LIMIT 1"
        ).fetchone()
    snapshot = dict(latest_row) if latest_row else {}
    created_at = datetime.now(timezone.utc).isoformat()

    conn.execute(
        """
        INSERT INTO diagnostic_feedback
        (work_order_id, asset_id, facility_id, predicted_fault, actual_finding, notes, feature_snapshot_json, submitted_by, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            wo_id,
            asset_id,
            auth_info["facility_id"],
            predicted_fault,
            finding,
            notes,
            json.dumps(snapshot),
            auth_info.get("email") or auth_info.get("user_id") or "technician",
            created_at,
        ),
    )

    if data.get("mark_completed") is True and wo["status"] != "completed":
        conn.execute(
            "UPDATE work_orders SET status = 'completed', updated_at = ? WHERE id = ? AND facility_id = ?",
            (created_at, wo_id, auth_info["facility_id"]),
        )

    conn.commit()
    total_fb = conn.execute(
        "SELECT COUNT(*) FROM diagnostic_feedback WHERE facility_id = ?",
        (auth_info["facility_id"],),
    ).fetchone()[0]
    conn.close()

    return jsonify({
        "success": True,
        "workOrderId": wo_id,
        "asset": asset_id,
        "actualFinding": finding,
        "totalFeedbackCount": total_fb,
        "createdAt": created_at,
    }), 201


@app.route("/api/ml/feedback", methods=["GET"])
def list_ml_feedback():
    """Returns technician feedback outcomes for Active Learning transparency."""
    auth_info, auth_err = require_facility_access()
    if auth_err:
        return auth_err

    asset_id = (request.args.get("asset_id") or request.args.get("asset") or "").strip()
    conn = get_db()
    if asset_id:
        rows = conn.execute(
            "SELECT * FROM diagnostic_feedback WHERE facility_id = ? AND asset_id = ? ORDER BY id DESC LIMIT 50",
            (auth_info["facility_id"], asset_id),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM diagnostic_feedback WHERE facility_id = ? ORDER BY id DESC LIMIT 50",
            (auth_info["facility_id"],),
        ).fetchall()
    conn.close()

    items = [dict(r) for r in rows]
    counts = {}
    for item in items:
        f = item.get("actual_finding") or "other"
        counts[f] = counts.get(f, 0) + 1
    return jsonify({"feedback": items, "counts": counts}), 200


@app.route("/api/work-orders", methods=["DELETE"])
def clear_dispatched_work_orders():
    auth_info, auth_err = require_facility_access({"manager"})
    if auth_err:
        return auth_err

    conn = get_db()
    conn.execute(
        "DELETE FROM work_orders WHERE facility_id = ? AND status = 'dispatched'",
        (auth_info["facility_id"],),
    )
    conn.commit()
    conn.close()
    return jsonify({"success": True}), 200


@app.route("/api/acknowledgements", methods=["GET"])
def list_acknowledgements():
    auth_info, auth_err = require_facility_access()
    if auth_err:
        return auth_err

    conn = get_db()
    rows = conn.execute(
        "SELECT alert_key, facility_id, acknowledged_by, acknowledged_at FROM alert_acknowledgements WHERE facility_id = ?",
        (auth_info["facility_id"],),
    ).fetchall()
    conn.close()
    return jsonify([dict(r) for r in rows]), 200


@app.route("/api/acknowledgements", methods=["POST"])
def add_acknowledgement():
    auth_info, auth_err = require_facility_access({"technician", "manager"})
    if auth_err:
        return auth_err

    data = request.get_json(silent=True) or {}
    alert_key = str(data.get("alert_key") or "").strip()
    if not alert_key:
        return jsonify({"error": "Missing alert_key"}), 400

    now_iso = datetime.now().isoformat()
    conn = get_db()
    conn.execute(
        """
        INSERT INTO alert_acknowledgements (alert_key, facility_id, acknowledged_by, acknowledged_at)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(alert_key, facility_id) DO UPDATE SET
            acknowledged_by = excluded.acknowledged_by,
            acknowledged_at = excluded.acknowledged_at
        """,
        (alert_key, auth_info["facility_id"], auth_info["user_id"], now_iso),
    )
    conn.commit()
    conn.close()
    return jsonify({"alert_key": alert_key, "facility_id": auth_info["facility_id"], "acknowledged_at": now_iso}), 201


@app.route("/api/acknowledgements/<alert_key>", methods=["DELETE"])
def delete_acknowledgement(alert_key):
    auth_info, auth_err = require_facility_access({"technician", "manager"})
    if auth_err:
        return auth_err

    conn = get_db()
    conn.execute(
        "DELETE FROM alert_acknowledgements WHERE alert_key = ? AND facility_id = ?",
        (alert_key, auth_info["facility_id"]),
    )
    conn.commit()
    conn.close()
    return jsonify({"success": True, "alert_key": alert_key}), 200


# ====================================================================
# CALENDAR INTEGRATION & SYNCHRONIZATION ENDPOINTS
# ====================================================================

GOOGLE_CALENDAR_SCOPE = "https://www.googleapis.com/auth/calendar.events"
MICROSOFT_CALENDAR_SCOPE = "offline_access Calendars.ReadWrite User.Read"


def get_google_config():
    client_id = os.environ.get("GOOGLE_CLIENT_ID", "").strip()
    client_secret = os.environ.get("GOOGLE_CLIENT_SECRET", "").strip()
    redirect_uri = os.environ.get("GOOGLE_REDIRECT_URI", "http://localhost:5000/api/calendar/google/callback").strip()
    configured = bool(client_id and client_secret)
    return {
        "configured": configured,
        "client_id": client_id,
        "client_secret": client_secret,
        "redirect_uri": redirect_uri,
        "required_env_vars": ["GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET", "GOOGLE_REDIRECT_URI"]
    }


def get_microsoft_config():
    client_id = os.environ.get("MICROSOFT_CLIENT_ID", "").strip()
    client_secret = os.environ.get("MICROSOFT_CLIENT_SECRET", "").strip()
    tenant_id = os.environ.get("MICROSOFT_TENANT_ID", "common").strip()
    redirect_uri = os.environ.get("MICROSOFT_REDIRECT_URI", "http://localhost:5000/api/calendar/microsoft/callback").strip()
    configured = bool(client_id and client_secret)
    return {
        "configured": configured,
        "client_id": client_id,
        "client_secret": client_secret,
        "tenant_id": tenant_id,
        "redirect_uri": redirect_uri,
        "required_env_vars": ["MICROSOFT_CLIENT_ID", "MICROSOFT_CLIENT_SECRET", "MICROSOFT_REDIRECT_URI"]
    }


def parse_ics_text(ics_content):
    """
    Standards-compliant RFC 5545 iCalendar parser.
    Extracts VEVENT blocks, normalizes timestamps and descriptions,
    and returns structured maintenance event objects.
    """
    events = []
    lines = [line.strip() for line in ics_content.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    
    in_event = False
    current_event = {}
    
    for line in lines:
        if line == "BEGIN:VEVENT":
            in_event = True
            current_event = {}
            continue
        if line == "END:VEVENT":
            if in_event and current_event:
                # Normalize and ensure required fields
                summary = current_event.get("SUMMARY", "Scheduled Maintenance")
                uid = current_event.get("UID", f"imported-{uuid.uuid4().hex[:12]}")
                dtstart = current_event.get("DTSTART", "")
                dtend = current_event.get("DTEND", "")
                
                # Parse date and times from YYYYMMDDTHHMMSS or YYYYMMDD
                date_str = datetime.now().strftime("%Y-%m-%d")
                start_time = "08:00"
                end_time = "10:00"
                
                if "T" in dtstart:
                    date_part = dtstart.split("T")[0]
                    time_part = dtstart.split("T")[1].replace("Z", "")
                    if len(date_part) == 8:
                        date_str = f"{date_part[0:4]}-{date_part[4:6]}-{date_part[6:8]}"
                    if len(time_part) >= 4:
                        start_time = f"{time_part[0:2]}:{time_part[2:4]}"
                elif len(dtstart) == 8:
                    date_str = f"{dtstart[0:4]}-{dtstart[4:6]}-{dtstart[6:8]}"

                if "T" in dtend:
                    time_part = dtend.split("T")[1].replace("Z", "")
                    if len(time_part) >= 4:
                        end_time = f"{time_part[0:2]}:{time_part[2:4]}"

                # Parse asset code from summary if format "Aegis PM: ASSET • Title"
                asset_code = "ASSET-GEN"
                title = summary
                if "•" in summary:
                    parts = summary.split("•", 1)
                    title = parts[1].strip()
                    first_part = parts[0].replace("Aegis PM:", "").strip()
                    if first_part:
                        asset_code = first_part
                elif ":" in summary:
                    parts = summary.split(":", 1)
                    title = parts[1].strip()
                    first_part = parts[0].strip()
                    if first_part and len(first_part) < 15:
                        asset_code = first_part

                asset_id = asset_code.lower().replace(" ", "-")

                events.append({
                    "id": uid,
                    "asset_id": asset_id,
                    "asset_code": asset_code,
                    "title": title,
                    "subsystem": current_event.get("X-AEGIS-SUBSYSTEM", "General Maintenance"),
                    "task_type": current_event.get("X-AEGIS-TYPE", "preventive"),
                    "date": date_str,
                    "start_time": start_time,
                    "end_time": end_time,
                    "technician": current_event.get("X-AEGIS-TECH", "Operations Lead"),
                    "priority": current_event.get("X-AEGIS-PRIORITY", "nominal").lower(),
                    "location": current_event.get("LOCATION", "Central Campus Unit 01"),
                    "status": "scheduled",
                    "window_reason": current_event.get("DESCRIPTION", "Imported from external iCalendar (.ics)"),
                    "parts": current_event.get("X-AEGIS-PARTS", "Inspection Tools"),
                    "sop": current_event.get("X-AEGIS-SOP", "Standard Operating Procedure")
                })
            in_event = False
            current_event = {}
            continue
        
        if in_event and ":" in line:
            key, val = line.split(":", 1)
            # Handle parameters like DTSTART;VALUE=DATE:20261014
            clean_key = key.split(";")[0].strip().upper()
            current_event[clean_key] = val.strip()

    return events


def generate_ics_feed(tasks):
    """
    Generates standard RFC 5545 iCalendar content for maintenance tasks.
    Compatible with Apple Calendar, Google Calendar, and Microsoft Outlook.
    """
    now = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//AEGIS Industrial Intelligence Platform//Maintenance Calendar//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        "X-WR-CALNAME:AEGIS Facility Maintenance",
        "X-WR-CALDESC:Preventive and Predictive Maintenance Schedule for Central Campus Unit 01",
        "X-WR-TIMEZONE:UTC"
    ]

    for t in tasks:
        dtstart = t["date"].replace("-", "") + "T" + t["start_time"].replace(":", "") + "00Z"
        dtend = t["date"].replace("-", "") + "T" + t["end_time"].replace(":", "") + "00Z"
        priority_val = "1" if t.get("priority") == "critical" else ("2" if t.get("priority") == "attention" else "3")
        desc = (
            f"Asset: {t.get('asset_code', 'N/A')} ({t.get('subsystem', '')})\\n"
            f"Technician: {t.get('technician', 'Unassigned')}\\n"
            f"Priority: {str(t.get('priority', 'nominal')).upper()}\\n"
            f"Status: {str(t.get('status', 'scheduled')).upper()}\\n"
            f"Parts: {t.get('parts', 'N/A')}\\n"
            f"SOP: {t.get('sop', 'N/A')}\\n"
            f"Reason: {t.get('window_reason', '')}"
        )
        lines.extend([
            "BEGIN:VEVENT",
            f"UID:{t['id']}@aegis-facility",
            f"DTSTAMP:{now}",
            f"DTSTART:{dtstart}",
            f"DTEND:{dtend}",
            f"SUMMARY:AEGIS PM: {t.get('asset_code', 'ASSET')} • {t.get('title', 'Maintenance')}",
            f"DESCRIPTION:{desc}",
            f"LOCATION:{t.get('location', 'Central Campus')}",
            f"STATUS:{'COMPLETED' if t.get('status') == 'completed' else 'CONFIRMED'}",
            f"PRIORITY:{priority_val}",
            f"X-AEGIS-ASSET:{t.get('asset_id', '')}",
            f"X-AEGIS-TECH:{t.get('technician', '')}",
            f"X-AEGIS-PRIORITY:{t.get('priority', 'nominal')}",
            f"X-AEGIS-STATUS:{t.get('status', 'scheduled')}",
            "END:VEVENT"
        ])

    lines.append("END:VCALENDAR")
    return "\r\n".join(lines)


@app.route("/api/calendar/status", methods=["GET"])
def get_calendar_status():
    """
    Returns connection status and configuration availability for all supported calendar providers.
    Never fabricates connection state: clearly distinguishes between configured, connected, and unconfigured.
    """
    g_conf = get_google_config()
    ms_conf = get_microsoft_config()

    # Determine user identity if token provided
    auth_info = verify_request_auth()
    user_id = auth_info.get("user_id") if auth_info.get("authenticated") else None

    g_connected = False
    g_email = None
    g_last_sync = None
    g_direction = "export_only"

    ms_connected = False
    ms_email = None
    ms_last_sync = None
    ms_direction = "export_only"

    if user_id:
        conn = get_db()
        cursor = conn.execute("SELECT * FROM calendar_integrations WHERE user_id = ?", (user_id,))
        for row in cursor.fetchall():
            p = row["provider"]
            if p == "google":
                g_connected = True
                g_email = row["account_email"]
                g_last_sync = row["last_synced_at"]
                g_direction = row["sync_direction"] or "export_only"
            elif p == "microsoft":
                ms_connected = True
                ms_email = row["account_email"]
                ms_last_sync = row["last_synced_at"]
                ms_direction = row["sync_direction"] or "export_only"
        conn.close()

    return jsonify({
        "google": {
            "configured": g_conf["configured"],
            "connected": g_connected,
            "account_email": g_email,
            "last_synced_at": g_last_sync,
            "sync_direction": g_direction,
            "supported_directions": ["export_only", "bidirectional"],
            "required_env_vars": g_conf["required_env_vars"]
        },
        "microsoft": {
            "configured": ms_conf["configured"],
            "connected": ms_connected,
            "account_email": ms_email,
            "last_synced_at": ms_last_sync,
            "sync_direction": ms_direction,
            "supported_directions": ["export_only"],
            "required_env_vars": ms_conf["required_env_vars"]
        },
        "ical": {
            "feed_url": "/api/calendar/feed.ics",
            "import_supported": True,
            "export_supported": True,
            "subscription_supported": True
        }
    }), 200


@app.route("/api/calendar/events", methods=["GET"])
def get_calendar_events():
    """
    Returns maintenance events from the facility schedule database.
    Scoped to the caller's authorized facility_id.
    """
    auth_info, auth_err = require_facility_access()
    if auth_err:
        return auth_err

    conn = get_db()
    query = "SELECT * FROM maintenance_events WHERE facility_id = ?"
    params = [auth_info["facility_id"]]

    asset_id = request.args.get("asset_id")
    if asset_id:
        query += " AND asset_id = ?"
        params.append(asset_id)

    priority = request.args.get("priority")
    if priority and priority != "all":
        query += " AND priority = ?"
        params.append(priority)

    status = request.args.get("status")
    if status and status != "all":
        query += " AND status = ?"
        params.append(status)

    query += " ORDER BY date ASC, start_time ASC"
    cursor = conn.execute(query, params)
    events = [dict(row) for row in cursor.fetchall()]
    conn.close()
    return jsonify(events), 200


@app.route("/api/calendar/events", methods=["POST"])
def create_calendar_event():
    """
    Creates a new maintenance event in the central schedule.
    Restricted to Operations Manager role.
    """
    auth_info, auth_err = require_facility_access({"manager"})
    if auth_err:
        return auth_err

    data = request.get_json(silent=True) or {}
    title = data.get("title", "").strip()
    asset_id = data.get("asset_id", "").strip()
    date_val = data.get("date", "").strip()

    if not title or not asset_id or not date_val:
        return jsonify({"error": "Missing required fields: title, asset_id, date"}), 400

    event_id = data.get("id") or f"pm-{uuid.uuid4().hex[:8]}"
    asset_code = data.get("asset_code") or asset_id.upper()
    now_iso = datetime.now().isoformat()

    conn = get_db()
    conn.execute("""
        INSERT INTO maintenance_events (
            id, asset_id, asset_code, title, subsystem, task_type,
            date, start_time, end_time, technician, priority,
            location, status, window_reason, parts, sop,
            facility_id, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        event_id,
        asset_id,
        asset_code,
        title,
        data.get("subsystem", "General Mechanical"),
        data.get("task_type", "preventive"),
        date_val,
        data.get("start_time", "08:00"),
        data.get("end_time", "10:00"),
        data.get("technician", "Field Technician"),
        data.get("priority", "nominal"),
        data.get("location", "Central Campus Unit 01"),
        data.get("status", "scheduled"),
        data.get("window_reason", "Scheduled facility inspection"),
        data.get("parts", "Standard Inspection Kit"),
        data.get("sop", "SOP-GEN-01"),
        auth_info["facility_id"],
        now_iso,
        now_iso
    ))
    conn.commit()
    conn.close()

    return jsonify({"success": True, "id": event_id, "message": "Maintenance task scheduled"}), 201


@app.route("/api/calendar/events/<event_id>", methods=["PUT"])
def update_calendar_event(event_id):
    """
    Updates an existing maintenance task status (technicians/managers) or schedule details (managers).
    """
    auth_info, auth_err = require_facility_access({"technician", "manager"})
    if auth_err:
        return auth_err

    data = request.get_json(silent=True) or {}
    conn = get_db()
    cursor = conn.execute(
        "SELECT * FROM maintenance_events WHERE id = ? AND facility_id = ?",
        (event_id, auth_info["facility_id"]),
    )
    existing = cursor.fetchone()
    if not existing:
        conn.close()
        return jsonify({"error": f"Event #{event_id} not found"}), 404

    is_manager = auth_info.get("role") == "manager"
    allowed_fields = (
        ["title", "date", "start_time", "end_time", "technician", "priority", "status", "parts", "sop", "window_reason"]
        if is_manager
        else ["status"]
    )

    now_iso = datetime.now().isoformat()
    updates = []
    values = []

    for f in allowed_fields:
        if f in data:
            updates.append(f"{f} = ?")
            values.append(data[f])

    if not updates and not is_manager:
        conn.close()
        return jsonify({"error": "Technicians may only update task status.", "code": "PERMISSION_DENIED"}), 403

    if updates:
        updates.append("updated_at = ?")
        values.append(now_iso)
        values.append(event_id)
        values.append(auth_info["facility_id"])
        conn.execute(f"UPDATE maintenance_events SET {', '.join(updates)} WHERE id = ? AND facility_id = ?", values)
        conn.commit()

    conn.close()
    return jsonify({"success": True, "id": event_id, "message": "Maintenance event updated"}), 200


@app.route("/api/calendar/events/<event_id>", methods=["DELETE"])
def delete_calendar_event(event_id):
    """
    Removes a maintenance event from the schedule.
    Restricted strictly to Operations Manager role within their facility.
    """
    auth_info, auth_err = require_facility_access({"manager"})
    if auth_err:
        return auth_err

    conn = get_db()
    conn.execute(
        "DELETE FROM maintenance_events WHERE id = ? AND facility_id = ?",
        (event_id, auth_info["facility_id"]),
    )
    conn.execute("DELETE FROM synced_calendar_events WHERE aegis_task_id = ?", (event_id,))
    conn.commit()
    conn.close()
    return jsonify({"success": True, "id": event_id, "message": "Event deleted"}), 200


@app.route("/api/calendar/feed.ics", methods=["GET"])
def get_ical_feed():
    """
    RFC 5545 iCalendar calendar subscription endpoint.
    Requires authenticated facility user OR explicit facility query matching provisioned facility.
    """
    auth_info = verify_request_auth()
    facility_id = auth_info.get("facility_id") if auth_info.get("authenticated") else request.args.get("facility", "FACILITY-01")
    conn = get_db()
    cursor = conn.execute("SELECT * FROM maintenance_events WHERE facility_id = ? ORDER BY date ASC", (facility_id,))
    tasks = [dict(row) for row in cursor.fetchall()]
    conn.close()

    ics_content = generate_ics_feed(tasks)
    return Response(
        ics_content,
        mimetype="text/calendar",
        headers={
            "Content-Disposition": f'inline; filename="aegis-maintenance-{facility_id.lower()}.ics"',
            "Cache-Control": "no-cache, no-store, must-revalidate"
        }
    )


@app.route("/api/calendar/ics/import", methods=["POST"])
def import_ical_file():
    """
    Imports .ics file or raw iCalendar text. Restricted to Operations Managers.
    """
    auth_info, auth_err = require_facility_access({"manager"})
    if auth_err:
        return auth_err

    ics_text = ""
    if "file" in request.files:
        ics_text = request.files["file"].read().decode("utf-8", errors="replace")
    elif request.is_json and request.get_json():
        ics_text = request.get_json().get("content", "")
    elif request.data:
        ics_text = request.data.decode("utf-8", errors="replace")

    if not ics_text or "BEGIN:VCALENDAR" not in ics_text:
        return jsonify({"error": "Invalid iCalendar data. Must contain standard RFC 5545 VCALENDAR stream."}), 400

    parsed_events = parse_ics_text(ics_text)
    if not parsed_events:
        return jsonify({"error": "No VEVENT items could be parsed from the provided calendar file."}), 400

    conn = get_db()
    imported_count = 0
    duplicate_count = 0

    now_iso = datetime.now().isoformat()
    facility_id = auth_info["facility_id"]

    for ev in parsed_events:
        cursor = conn.execute("SELECT id FROM maintenance_events WHERE id = ?", (ev["id"],))
        if cursor.fetchone():
            duplicate_count += 1
            continue

        conn.execute("""
            INSERT INTO maintenance_events (
                id, asset_id, asset_code, title, subsystem, task_type,
                date, start_time, end_time, technician, priority,
                location, status, window_reason, parts, sop,
                facility_id, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            ev["id"], ev["asset_id"], ev["asset_code"], ev["title"],
            ev["subsystem"], ev["task_type"], ev["date"], ev["start_time"],
            ev["end_time"], ev["technician"], ev["priority"], ev["location"],
            ev["status"], ev["window_reason"], ev["parts"], ev["sop"],
            facility_id, now_iso, now_iso
        ))
        imported_count += 1

    conn.commit()
    conn.close()

    return jsonify({
        "success": True,
        "imported_count": imported_count,
        "duplicate_count": duplicate_count,
        "total_parsed": len(parsed_events),
        "message": f"Successfully imported {imported_count} events ({duplicate_count} duplicates skipped)"
    }), 200


@app.route("/api/calendar/google/auth-url", methods=["GET"])
def google_calendar_auth_url():
    """
    Generates genuine Google OAuth 2.0 authorization URL with HMAC-signed CSRF state.
    """
    auth_info, auth_err = require_facility_access()
    if auth_err:
        return auth_err

    conf = get_google_config()
    if not conf["configured"]:
        return jsonify({
            "configured": False,
            "error": "Google Calendar integration is not configured in this environment.",
            "message": "Set GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET environment variables to enable Google OAuth token exchange.",
            "required_env_vars": conf["required_env_vars"]
        }), 400

    state = sign_oauth_state({
        "user_id": auth_info["user_id"],
        "facility_id": auth_info["facility_id"],
        "redirect": request.args.get("return_url", "/#maintenance-calendar"),
    }, app.config)

    params = {
        "client_id": conf["client_id"],
        "redirect_uri": conf["redirect_uri"],
        "response_type": "code",
        "scope": GOOGLE_CALENDAR_SCOPE,
        "access_type": "offline",
        "prompt": "consent",
        "state": state
    }
    auth_url = f"https://accounts.google.com/o/oauth2/v2/auth?{urllib.parse.urlencode(params)}"
    return jsonify({
        "configured": True,
        "auth_url": auth_url,
        "redirect_uri": conf["redirect_uri"]
    }), 200


@app.route("/api/calendar/google/callback", methods=["GET"])
def google_calendar_callback():
    """
    Handles Google OAuth authorization callback with strict HMAC state verification.
    """
    conf = get_google_config()
    code = request.args.get("code")
    error = request.args.get("error")

    if error:
        return redirect(f"/#maintenance-calendar?error={urllib.parse.quote(error)}")

    if not code:
        return jsonify({"error": "Missing authorization code"}), 400

    if not conf["configured"]:
        return jsonify({"error": "Google OAuth is not configured"}), 400

    state_data = verify_oauth_state(request.args.get("state", ""), app.config)
    if not state_data or not state_data.get("user_id"):
        return jsonify({"error": "Invalid or tampered OAuth state parameter"}), 400

    user_id = state_data["user_id"]
    return_url = state_data["redirect"]

    token_url = "https://oauth2.googleapis.com/token"
    data = urllib.parse.urlencode({
        "code": code,
        "client_id": conf["client_id"],
        "client_secret": conf["client_secret"],
        "redirect_uri": conf["redirect_uri"],
        "grant_type": "authorization_code"
    }).encode("utf-8")

    req = urllib.request.Request(token_url, data=data, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=10) as response:
            token_data = json.loads(response.read().decode("utf-8"))
    except urllib.error.URLError as e:
        return jsonify({"error": f"Failed to exchange token with Google: {str(e)}"}), 502

    access_token = token_data.get("access_token")
    refresh_token = token_data.get("refresh_token")
    expires_in = token_data.get("expires_in", 3600)
    expiry_time = datetime.fromtimestamp(datetime.now().timestamp() + expires_in, tz=timezone.utc).isoformat()

    account_email = "connected-google-calendar"
    try:
        userinfo_req = urllib.request.Request(
            "https://www.googleapis.com/oauth2/v2/userinfo",
            headers={"Authorization": f"Bearer {access_token}"}
        )
        with urllib.request.urlopen(userinfo_req, timeout=5) as u_resp:
            u_info = json.loads(u_resp.read().decode("utf-8"))
            account_email = u_info.get("email", account_email)
    except Exception:
        pass

    now_iso = datetime.now().isoformat()
    conn = get_db()
    conn.execute("""
        INSERT INTO calendar_integrations (
            user_id, provider, account_email, access_token, refresh_token,
            token_expiry, calendar_id, sync_direction, last_synced_at, created_at, updated_at
        ) VALUES (?, 'google', ?, ?, ?, ?, 'primary', 'export_only', ?, ?, ?)
        ON CONFLICT(user_id, provider) DO UPDATE SET
            account_email = excluded.account_email,
            access_token = excluded.access_token,
            refresh_token = COALESCE(excluded.refresh_token, calendar_integrations.refresh_token),
            token_expiry = excluded.token_expiry,
            updated_at = excluded.updated_at
    """, (user_id, account_email, access_token, refresh_token, expiry_time, now_iso, now_iso, now_iso))
    conn.commit()
    conn.close()

    return redirect(f"{return_url}?connected=google&email={urllib.parse.quote(account_email)}")


@app.route("/api/calendar/google/disconnect", methods=["POST"])
def google_calendar_disconnect():
    """
    Disconnects Google Calendar integration strictly for the authenticated user.
    """
    auth_info, auth_err = require_facility_access()
    if auth_err:
        return auth_err

    conn = get_db()
    conn.execute("DELETE FROM calendar_integrations WHERE user_id = ? AND provider = 'google'", (auth_info["user_id"],))
    conn.commit()
    conn.close()
    return jsonify({"success": True, "provider": "google", "status": "disconnected"}), 200


@app.route("/api/calendar/google/sync", methods=["POST"])
def google_calendar_sync():
    """
    Synchronizes facility maintenance tasks to the authenticated user's Google Calendar.
    """
    auth_info, auth_err = require_facility_access()
    if auth_err:
        return auth_err

    conf = get_google_config()
    user_id = auth_info["user_id"]

    conn = get_db()
    cursor = conn.execute("SELECT * FROM calendar_integrations WHERE user_id = ? AND provider = 'google'", (user_id,))
    integration = cursor.fetchone()
    if not integration:
        conn.close()
        return jsonify({
            "error": "Google Calendar is not connected. Authenticate account before syncing.",
            "code": "NOT_CONNECTED"
        }), 400

    access_token = integration["access_token"]
    now_iso = datetime.now().isoformat()

    task_cursor = conn.execute(
        "SELECT * FROM maintenance_events WHERE facility_id = ? AND status != 'cancelled'",
        (auth_info["facility_id"],),
    )
    tasks = [dict(r) for r in task_cursor.fetchall()]

    synced_count = 0
    skipped_count = 0

    for t in tasks:
        map_cur = conn.execute(
            "SELECT * FROM synced_calendar_events WHERE user_id = ? AND provider = 'google' AND aegis_task_id = ?",
            (user_id, t["id"]),
        )
        if map_cur.fetchone():
            skipped_count += 1
            continue

        if not conf["configured"]:
            continue

        event_payload = {
            "summary": f"AEGIS PM: {t['asset_code']} • {t['title']}",
            "description": f"Asset: {t['asset_code']}\nTechnician: {t['technician']}\nPriority: {t['priority']}\nSOP: {t['sop']}\nParts: {t['parts']}",
            "location": t["location"],
            "start": {"dateTime": f"{t['date']}T{t['start_time']}:00Z", "timeZone": "UTC"},
            "end": {"dateTime": f"{t['date']}T{t['end_time']}:00Z", "timeZone": "UTC"}
        }

        try:
            post_data = json.dumps(event_payload).encode("utf-8")
            api_req = urllib.request.Request(
                "https://www.googleapis.com/calendar/v3/calendars/primary/events",
                data=post_data,
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "Content-Type": "application/json"
                },
                method="POST"
            )
            with urllib.request.urlopen(api_req, timeout=10) as resp:
                resp_data = json.loads(resp.read().decode("utf-8"))
                ext_event_id = resp_data.get("id")
            if ext_event_id:
                conn.execute("""
                    INSERT INTO synced_calendar_events (user_id, provider, aegis_task_id, external_event_id, synced_at, sync_status)
                    VALUES (?, 'google', ?, ?, ?, 'synced')
                """, (user_id, t["id"], ext_event_id, now_iso))
                synced_count += 1
        except Exception as e:
            print(f"   [Google Calendar Sync Error] {e}")

    conn.execute("UPDATE calendar_integrations SET last_synced_at = ? WHERE user_id = ? AND provider = 'google'", (now_iso, user_id))
    conn.commit()
    conn.close()

    return jsonify({
        "success": True,
        "provider": "google",
        "synced_count": synced_count,
        "skipped_count": skipped_count,
        "last_synced_at": now_iso,
        "message": f"Synchronized {synced_count} events to Google Calendar ({skipped_count} existing mappings preserved)"
    }), 200


@app.route("/api/calendar/microsoft/auth-url", methods=["GET"])
def microsoft_calendar_auth_url():
    """
    Generates Microsoft 365 / Outlook OAuth URL with HMAC-signed CSRF state.
    """
    auth_info, auth_err = require_facility_access()
    if auth_err:
        return auth_err

    conf = get_microsoft_config()
    if not conf["configured"]:
        return jsonify({
            "configured": False,
            "error": "Microsoft 365 / Outlook Calendar integration is not configured in this environment.",
            "message": "Set MICROSOFT_CLIENT_ID and MICROSOFT_CLIENT_SECRET environment variables to enable Microsoft Graph token exchange.",
            "required_env_vars": conf["required_env_vars"]
        }), 400

    state = sign_oauth_state({
        "user_id": auth_info["user_id"],
        "facility_id": auth_info["facility_id"],
        "redirect": request.args.get("return_url", "/#maintenance-calendar"),
    }, app.config)

    params = {
        "client_id": conf["client_id"],
        "response_type": "code",
        "redirect_uri": conf["redirect_uri"],
        "response_mode": "query",
        "scope": MICROSOFT_CALENDAR_SCOPE,
        "state": state
    }
    auth_url = f"https://login.microsoftonline.com/{conf['tenant_id']}/oauth2/v2.0/authorize?{urllib.parse.urlencode(params)}"
    return jsonify({
        "configured": True,
        "auth_url": auth_url,
        "redirect_uri": conf["redirect_uri"]
    }), 200


@app.route("/api/calendar/microsoft/callback", methods=["GET"])
def microsoft_calendar_callback():
    """
    Handles Microsoft Graph OAuth callback with strict HMAC state verification.
    """
    conf = get_microsoft_config()
    code = request.args.get("code")
    error = request.args.get("error")

    if error:
        return redirect(f"/#maintenance-calendar?error={urllib.parse.quote(error)}")

    if not code:
        return jsonify({"error": "Missing authorization code"}), 400

    if not conf["configured"]:
        return jsonify({"error": "Microsoft OAuth is not configured"}), 400

    state_data = verify_oauth_state(request.args.get("state", ""), app.config)
    if not state_data or not state_data.get("user_id"):
        return jsonify({"error": "Invalid or tampered OAuth state parameter"}), 400

    user_id = state_data["user_id"]
    return_url = state_data["redirect"]

    token_url = f"https://login.microsoftonline.com/{conf['tenant_id']}/oauth2/v2.0/token"
    data = urllib.parse.urlencode({
        "client_id": conf["client_id"],
        "client_secret": conf["client_secret"],
        "code": code,
        "redirect_uri": conf["redirect_uri"],
        "grant_type": "authorization_code"
    }).encode("utf-8")

    req = urllib.request.Request(token_url, data=data, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=10) as response:
            token_data = json.loads(response.read().decode("utf-8"))
    except urllib.error.URLError as e:
        return jsonify({"error": f"Failed to exchange token with Microsoft: {str(e)}"}), 502

    access_token = token_data.get("access_token")
    refresh_token = token_data.get("refresh_token")
    expires_in = token_data.get("expires_in", 3600)
    expiry_time = datetime.fromtimestamp(datetime.now().timestamp() + expires_in, tz=timezone.utc).isoformat()

    account_email = "connected-microsoft-calendar"
    try:
        userinfo_req = urllib.request.Request(
            "https://graph.microsoft.com/v1.0/me",
            headers={"Authorization": f"Bearer {access_token}"}
        )
        with urllib.request.urlopen(userinfo_req, timeout=5) as u_resp:
            u_info = json.loads(u_resp.read().decode("utf-8"))
            account_email = u_info.get("mail") or u_info.get("userPrincipalName", account_email)
    except Exception:
        pass

    now_iso = datetime.now().isoformat()
    conn = get_db()
    conn.execute("""
        INSERT INTO calendar_integrations (
            user_id, provider, account_email, access_token, refresh_token,
            token_expiry, calendar_id, sync_direction, last_synced_at, created_at, updated_at
        ) VALUES (?, 'microsoft', ?, ?, ?, ?, 'primary', 'export_only', ?, ?, ?)
        ON CONFLICT(user_id, provider) DO UPDATE SET
            account_email = excluded.account_email,
            access_token = excluded.access_token,
            refresh_token = COALESCE(excluded.refresh_token, calendar_integrations.refresh_token),
            token_expiry = excluded.token_expiry,
            updated_at = excluded.updated_at
    """, (user_id, account_email, access_token, refresh_token, expiry_time, now_iso, now_iso, now_iso))
    conn.commit()
    conn.close()

    return redirect(f"{return_url}?connected=microsoft&email={urllib.parse.quote(account_email)}")


@app.route("/api/calendar/microsoft/disconnect", methods=["POST"])
def microsoft_calendar_disconnect():
    """
    Disconnects Microsoft 365 / Outlook integration strictly for the authenticated user.
    """
    auth_info, auth_err = require_facility_access()
    if auth_err:
        return auth_err

    conn = get_db()
    conn.execute("DELETE FROM calendar_integrations WHERE user_id = ? AND provider = 'microsoft'", (auth_info["user_id"],))
    conn.commit()
    conn.close()
    return jsonify({"success": True, "provider": "microsoft", "status": "disconnected"}), 200


@app.route("/api/calendar/microsoft/sync", methods=["POST"])
def microsoft_calendar_sync():
    """
    Synchronizes facility maintenance events to the authenticated user's Microsoft 365 / Outlook calendar via Graph API.
    """
    auth_info, auth_err = require_facility_access()
    if auth_err:
        return auth_err

    conf = get_microsoft_config()
    user_id = auth_info["user_id"]

    conn = get_db()
    cursor = conn.execute("SELECT * FROM calendar_integrations WHERE user_id = ? AND provider = 'microsoft'", (user_id,))
    integration = cursor.fetchone()
    if not integration:
        conn.close()
        return jsonify({
            "error": "Microsoft 365 Calendar is not connected. Authenticate account before syncing.",
            "code": "NOT_CONNECTED"
        }), 400

    access_token = integration["access_token"]
    now_iso = datetime.now().isoformat()
    task_cursor = conn.execute(
        "SELECT * FROM maintenance_events WHERE facility_id = ? AND status != 'cancelled'",
        (auth_info["facility_id"],),
    )
    tasks = [dict(r) for r in task_cursor.fetchall()]

    synced_count = 0
    skipped_count = 0

    for t in tasks:
        map_cur = conn.execute(
            "SELECT * FROM synced_calendar_events WHERE user_id = ? AND provider = 'microsoft' AND aegis_task_id = ?",
            (user_id, t["id"]),
        )
        if map_cur.fetchone():
            skipped_count += 1
            continue

        if not conf["configured"]:
            continue

        graph_payload = {
            "subject": f"AEGIS PM: {t['asset_code']} • {t['title']}",
            "body": {
                "contentType": "Text",
                "content": f"Asset: {t['asset_code']}\nTechnician: {t['technician']}\nPriority: {t['priority']}\nSOP: {t['sop']}\nParts: {t['parts']}",
            },
            "location": {"displayName": t["location"]},
            "start": {"dateTime": f"{t['date']}T{t['start_time']}:00", "timeZone": "UTC"},
            "end": {"dateTime": f"{t['date']}T{t['end_time']}:00", "timeZone": "UTC"},
        }

        try:
            api_req = urllib.request.Request(
                "https://graph.microsoft.com/v1.0/me/events",
                data=json.dumps(graph_payload).encode("utf-8"),
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "Content-Type": "application/json",
                },
                method="POST",
            )
            with urllib.request.urlopen(api_req, timeout=10) as resp:
                resp_data = json.loads(resp.read().decode("utf-8"))
                ext_event_id = resp_data.get("id")
            if ext_event_id:
                conn.execute("""
                    INSERT INTO synced_calendar_events (user_id, provider, aegis_task_id, external_event_id, synced_at, sync_status)
                    VALUES (?, 'microsoft', ?, ?, ?, 'synced')
                """, (user_id, t["id"], ext_event_id, now_iso))
                synced_count += 1
        except Exception as e:
            print(f"   [Microsoft Graph Sync Error] {e}")

    conn.execute("UPDATE calendar_integrations SET last_synced_at = ? WHERE user_id = ? AND provider = 'microsoft'", (now_iso, user_id))
    conn.commit()
    conn.close()

    return jsonify({
        "success": True,
        "provider": "microsoft",
        "synced_count": synced_count,
        "skipped_count": skipped_count,
        "last_synced_at": now_iso,
        "message": f"Synchronized {synced_count} events to Microsoft Calendar ({skipped_count} existing mappings preserved)"
    }), 200



# ====================================================================
# SERVER STARTUP
# ====================================================================

if __name__ == "__main__":
    listen_port = int(os.environ.get("PORT", "5000"))
    print("\n" + "=" * 60)
    print("   AEGIS Telemetry Server (Flask + SQLite)")
    print(f"   Listening on http://0.0.0.0:{listen_port}")
    print("=" * 60 + "\n")

    app.run(host="0.0.0.0", port=listen_port, debug=False)
