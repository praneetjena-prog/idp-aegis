"""
AEGIS Industrial Platform — Interactive Role Manager & Access Governance CLI
Higher-level authority tool to review, verify, and approve role access requests.

Usage:
  Interactive menu (checks for pending requests first):
    python manage_roles.py

  Direct CLI approval:
    python manage_roles.py --approve user@example.com
    python manage_roles.py --reject user@example.com

  Direct role assignment:
    python manage_roles.py --email user@example.com --role manager --facility FACILITY-01
"""

import os
import sys
import sqlite3
import argparse
import json
from datetime import datetime, timezone, timedelta

from security import load_local_env, build_supabase_headers

load_local_env()

BACKEND_DIR = os.path.dirname(os.path.abspath(__file__))
DATABASE = os.environ.get("AEGIS_DB_PATH") or os.path.join(BACKEND_DIR, "aegis.db")

ROLES = {
    "1": ("technician", "Field Technician", "Checklists, LOTO sign-off, work order execution"),
    "2": ("manager", "Operations Manager", "SCADA telemetry, automated PM calendar, triage dispatch"),
    "3": ("auditor", "Reliability Auditor", "ISO 10816 compliance, FFT spectral analysis, CSV audit export"),
    "4": ("admin", "Admin (Facility Manager)", "Oversees facility Roles 1-3, request approvals & audit logs"),
    "5": ("feature_user", "Feature Explorer", "Architecture specifications & educational documentation only"),
}
GOVERNED_ROLES = {"technician", "manager", "auditor", "feature_user"}


def get_db():
    db_dir = os.path.dirname(os.path.abspath(DATABASE))
    if db_dir:
        os.makedirs(db_dir, exist_ok=True)
    conn = sqlite3.connect(DATABASE)
    conn.row_factory = sqlite3.Row
    return conn


def ensure_tables():
    conn = get_db()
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
    cols = [r[1] for r in conn.execute("PRAGMA table_info(users)").fetchall()]
    for c_name, c_def in [
        ("requestable_roles", "TEXT DEFAULT '[]'"),
        ("granted_roles", "TEXT DEFAULT '[]'"),
        ("active_role", "TEXT"),
    ]:
        if c_name not in cols:
            conn.execute(f"ALTER TABLE users ADD COLUMN {c_name} {c_def}")
    conn.commit()
    deduplicate_users(conn)
    conn.close()


def sync_supabase_profile(user_id, email, role, facility_id):
    sb_url = (os.environ.get("SUPABASE_URL") or os.environ.get("VITE_SUPABASE_URL") or "").strip()
    sb_key = (os.environ.get("SUPABASE_SERVICE_ROLE_KEY") or "").strip()
    if not sb_url or not sb_key:
        return False

    try:
        import urllib.request
        now = datetime.now().isoformat()
        filter_param = f"id=eq.{user_id}" if "@" not in str(user_id) else f"email=eq.{email}"
        req_url = f"{sb_url.rstrip('/')}/rest/v1/profiles?{filter_param}"
        headers = build_supabase_headers(sb_key, {
            "Content-Type": "application/json",
            "Prefer": "return=representation",
        })
        body = json.dumps({"role": role, "facility_id": facility_id, "updated_at": now}).encode("utf-8")
        req = urllib.request.Request(req_url, data=body, headers=headers, method="PATCH")
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status in (200, 204)
    except Exception as exc:
        print(f"   [Supabase Sync Notice] Could not update Supabase: {exc}")
        return False


def deduplicate_users(conn):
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
    except Exception:
        pass


def list_pending_requests():
    ensure_tables()
    conn = get_db()
    cursor = conn.execute("""
        SELECT rr.* FROM role_requests rr
        WHERE rr.status = 'pending'
          AND rr.requested_role IN ('technician', 'manager', 'auditor')
          AND NOT EXISTS (
              SELECT 1 FROM users u
              WHERE (u.id = rr.user_id OR lower(u.email) = lower(rr.email))
                AND u.role IN ('developer', 'admin')
          )
        ORDER BY rr.id ASC
    """)
    rows = cursor.fetchall()
    conn.close()
    return [dict(r) for r in rows]


def list_users(include_developer=False):
    ensure_tables()
    conn = get_db()
    if include_developer:
        cursor = conn.execute("""
            SELECT id, email, name, role, facility_id, requestable_roles, granted_roles, last_login
            FROM users
            GROUP BY lower(email)
            ORDER BY last_login DESC
        """)
    else:
        cursor = conn.execute("""
            SELECT id, email, name, role, facility_id, requestable_roles, granted_roles, last_login
            FROM users
            WHERE role IN ('feature_user', 'technician', 'manager', 'auditor', 'admin')
            GROUP BY lower(email)
            ORDER BY last_login DESC
        """)
    rows = cursor.fetchall()
    conn.close()
    return [dict(r) for r in rows]


def _compute_cli_expiry(duration="permanent"):
    dur = (duration or "permanent").strip().lower()
    now_utc = datetime.now(timezone.utc)
    if dur == "24h":
        return (now_utc + timedelta(hours=24)).isoformat(), "24h"
    if dur == "7d":
        return (now_utc + timedelta(days=7)).isoformat(), "7d"
    return None, "permanent"


def review_request(identifier, action="approve", duration="permanent"):
    ensure_tables()
    conn = get_db()
    if isinstance(identifier, int) or str(identifier).isdigit():
        cursor = conn.execute("SELECT * FROM role_requests WHERE id = ?", (int(identifier),))
    else:
        cursor = conn.execute(
            "SELECT * FROM role_requests WHERE lower(email) = ? AND status = 'pending' ORDER BY id DESC LIMIT 1",
            (str(identifier).strip().lower(),)
        )
    req = cursor.fetchone()
    if not req:
        conn.close()
        return None

    req = dict(req)
    target_email = req["email"].lower()
    target_role = req["requested_role"]
    facility_id = req["facility_id"] or "FACILITY-01"
    now = datetime.now(timezone.utc).isoformat()
    expires_at, norm_dur = _compute_cli_expiry(duration)

    existing_user = conn.execute(
        "SELECT id, role, granted_roles, active_role FROM users WHERE lower(email) = ? OR id = ?",
        (target_email, req["user_id"] or target_email),
    ).fetchone()
    if existing_user and existing_user["role"] == "developer":
        conn.close()
        return None

    if action == "approve":
        status = "approved"
        try:
            existing_grants = json.loads(existing_user["granted_roles"]) if existing_user and existing_user["granted_roles"] else []
        except Exception:
            existing_grants = []
        updated_grants = [g for g in existing_grants if isinstance(g, dict) and g.get("role") != target_role]
        updated_grants.append({
            "role": target_role,
            "granted_at": now,
            "expires_at": expires_at,
            "duration_type": norm_dur,
            "granted_by": "CLI Administrator",
        })
        if existing_user:
            primary_role = target_role if (existing_user["role"] in (None, "", "feature_user") and norm_dur == "permanent") else (existing_user["role"] or "feature_user")
            active_role = target_role if existing_user["role"] in (None, "", "feature_user") else (existing_user["active_role"] or existing_user["role"])
            conn.execute("""
                UPDATE users
                SET role = ?, facility_id = COALESCE(facility_id, ?), granted_roles = ?, active_role = ?, last_login = ?
                WHERE id = ?
            """, (primary_role, facility_id, json.dumps(updated_grants), active_role, now, existing_user["id"]))
            target_uid = existing_user["id"]
        else:
            primary_role = target_role if norm_dur == "permanent" else "feature_user"
            target_uid = req["user_id"] or target_email
            conn.execute("""
                INSERT INTO users (id, email, name, role, facility_id, requestable_roles, granted_roles, active_role, provider, created_at, last_login)
                VALUES (?, ?, ?, ?, ?, '[]', ?, ?, 'google', ?, ?)
            """, (target_uid, target_email, req["name"] or target_email.split("@")[0], primary_role, facility_id, json.dumps(updated_grants), target_role, now, now))
    else:
        status = "rejected"
        target_uid = existing_user["id"] if existing_user else (req["user_id"] or target_email)
        expires_at = None

    conn.execute("""
        UPDATE role_requests
        SET status = ?, expires_at = ?, reviewed_at = ?, reviewed_by = 'CLI Administrator'
        WHERE id = ?
    """, (status, expires_at, now, req["id"]))
    conn.execute("""
        INSERT INTO role_audit_logs (actor_id, actor_email, target_user_id, target_email, target_role, facility_id, action, duration_type, expires_at, details, created_at)
        VALUES ('cli', 'CLI Administrator', ?, ?, ?, ?, ?, ?, ?, '{}', ?)
    """, (target_uid, target_email, target_role, facility_id, status, norm_dur, expires_at, now))
    conn.commit()
    conn.close()

    if action == "approve":
        sync_supabase_profile(target_uid, target_email, primary_role, facility_id)

    return {
        "id": req["id"],
        "email": target_email,
        "role": target_role,
        "facility_id": facility_id,
        "status": status
    }


def assign_role_db(email, role, facility_id="FACILITY-01", allow_developer=False, full_dev_access=False, initial_active_role=None):
    ensure_tables()
    email = email.strip().lower()
    role = role.strip()
    if role == "developer" and not allow_developer:
        raise ValueError("Assigning the isolated 'developer' role requires explicit --allow-developer confirmation.")

    granted_roles_list = []
    if role == "feature_user":
        facility_id = None
    elif role == "developer":
        if full_dev_access:
            facility_id = facility_id or "FACILITY-01"
            now_iso = datetime.now(timezone.utc).isoformat()
            granted_roles_list = [
                {"role": r, "granted_at": now_iso, "expires_at": None, "duration_type": "permanent", "granted_by": "CLI Owner Provision"}
                for r in ["manager", "admin", "technician", "auditor"]
            ]
        else:
            facility_id = None
    elif not facility_id:
        facility_id = "FACILITY-01"

    now = datetime.now(timezone.utc).isoformat()
    conn = get_db()
    cursor = conn.execute("SELECT id, name FROM users WHERE lower(email) = ?", (email,))
    existing = cursor.fetchone()
    if initial_active_role:
        active_role = initial_active_role
    elif role == "developer" and full_dev_access:
        active_role = "manager"
    elif role in ("technician", "manager", "auditor"):
        active_role = role
    else:
        active_role = None

    granted_json = json.dumps(granted_roles_list)

    if existing:
        user_id = existing["id"]
        conn.execute("""
            UPDATE users
            SET role = ?, facility_id = ?, granted_roles = ?, active_role = ?, last_login = ?
            WHERE id = ? OR lower(email) = ?
        """, (role, facility_id, granted_json, active_role, now, user_id, email))
    else:
        user_id = email
        name = email.split("@")[0]
        conn.execute("""
            INSERT INTO users (id, email, name, role, facility_id, requestable_roles, granted_roles, active_role, provider, created_at, last_login)
            VALUES (?, ?, ?, ?, ?, '[]', ?, ?, 'google', ?, ?)
        """, (user_id, email, name, role, facility_id, granted_json, active_role, now, now))

    # Never log 'developer' in Admin-visible audit logs
    if role in GOVERNED_ROLES:
        conn.execute("""
            INSERT INTO role_audit_logs (actor_id, actor_email, target_user_id, target_email, target_role, facility_id, action, duration_type, details, created_at)
            VALUES ('cli', 'CLI Administrator', ?, ?, ?, ?, 'role_assigned', 'permanent', '{}', ?)
        """, (user_id, email, role, facility_id, now))

    conn.commit()
    conn.close()

    # Sync full fields with Supabase
    sb_url = (os.environ.get("SUPABASE_URL") or os.environ.get("VITE_SUPABASE_URL") or "").strip()
    sb_key = (os.environ.get("SUPABASE_SERVICE_ROLE_KEY") or "").strip()
    if sb_url and sb_key:
        try:
            import urllib.request
            filter_param = f"id=eq.{user_id}" if "@" not in str(user_id) else f"email=eq.{email}"
            req_url = f"{sb_url.rstrip('/')}/rest/v1/profiles?{filter_param}"
            headers = build_supabase_headers(sb_key, {
                "Content-Type": "application/json",
                "Prefer": "return=representation",
            })
            patch_body = {
                "role": role,
                "facility_id": facility_id,
                "granted_roles": granted_roles_list,
                "active_role": active_role,
                "updated_at": now,
            }
            req = urllib.request.Request(req_url, data=json.dumps(patch_body).encode("utf-8"), headers=headers, method="PATCH")
            urllib.request.urlopen(req, timeout=5).close()
        except Exception as exc:
            print(f"   [Supabase Sync Notice] Could not update Supabase: {exc}")

    return {
        "email": email,
        "role": role,
        "facility_id": facility_id,
        "granted_roles": granted_roles_list,
        "active_role": active_role,
    }


def interactive_menu():
    print("\n" + "=" * 65)
    print("      AEGIS INDUSTRIAL PLATFORM — ROLE GOVERNANCE CONSOLE")
    print("=" * 65)

    pending = list_pending_requests()

    if pending:
        print(f"\n[!] NOTICE: {len(pending)} PENDING ROLE ACCESS REQUEST(S) WAITING FOR APPROVAL:\n")
        for idx, req in enumerate(pending, 1):
            print(f"  [{idx}] Applicant:       {req['email']}")
            print(f"      Requested Role:  {req['requested_role'].upper()} (Facility: {req.get('facility_id') or 'FACILITY-01'})")
            print(f"      Requested At:    {req.get('created_at', 'Unknown')}\n")

        print("Select an action:")
        print(f"  [1] Review & Approve Pending Requests ({len(pending)} pending)")
        print("  [2] Manually Assign / Change Role for Any Account")
        print("  [3] List All Registered Users")
        print("  [4] Exit")

        main_choice = input("\nEnter choice [1-4] (default: 1): ").strip() or "1"
        if main_choice == "1":
            for req in pending:
                print("\n" + "-" * 50)
                print(f"Reviewing Request #{req['id']}:")
                print(f"  Applicant:       {req['email']}")
                print(f"  Requested Role:  {req['requested_role'].upper()}")
                print(f"  Target Facility: {req.get('facility_id') or 'FACILITY-01'}")
                print(f"  Submitted At:    {req.get('created_at')}")
                
                decision = input("Decision -> [A]pprove / [R]eject / [S]kip (default: A): ").strip().lower() or "a"
                if decision in ("a", "approve", "y", "yes"):
                    res = review_request(req["id"], action="approve")
                    print(f"-> APPROVED! {res['email']} is now {res['role'].upper()} ({res['facility_id']}).")
                elif decision in ("r", "reject"):
                    res = review_request(req["id"], action="reject")
                    print(f"-> REJECTED request for {res['email']}.")
                else:
                    print("-> Skipped.")
            print("-" * 50 + "\nAll pending requests processed.")
            return
        elif main_choice == "3":
            show_users_list()
            return
        elif main_choice == "4":
            print("Exiting.")
            return

    # If no pending requests, or user selected manual assignment
    print("\nNo pending requests. Running manual role provisioning.")
    users = list_users()
    target_email = None

    if users:
        print("\nRegistered User Accounts in Database:")
        for idx, u in enumerate(users, 1):
            role_display = u.get("role") or "feature_user"
            fac_display = u.get("facility_id") or "Unassigned"
            print(f"  [{idx}] {u.get('email')}  |  Role: {role_display.upper()}  |  Facility: {fac_display}")
        print(f"  [{len(users) + 1}] Enter a different email manually...")

        try:
            choice = input(f"\nSelect an account [1-{len(users) + 1}]: ").strip()
            choice_num = int(choice)
            if 1 <= choice_num <= len(users):
                target_email = users[choice_num - 1]["email"]
        except (ValueError, IndexError):
            pass

    if not target_email:
        target_email = input("\nEnter Google account email to provision: ").strip()

    if not target_email or "@" not in target_email:
        print("Error: Valid email address is required.")
        return

    print(f"\nTarget Account: {target_email}")
    print("Which role should be assigned?")
    print("  [1] Field Technician       (Checklists, LOTO sign-off, work orders)")
    print("  [2] Operations Manager     (SCADA telemetry, calendar scheduling, triage)")
    print("  [3] Reliability Auditor    (ISO 10816 compliance, FFT spectral analysis)")
    print("  [4] Admin                  (Facility gatekeeper for Roles 1-3 & approvals)")
    print("  [5] Feature Explorer       (Platform architecture specifications only)")

    role_choice = input("Enter choice [1-5] (default: 2): ").strip() or "2"
    if role_choice not in ROLES:
        print("Invalid choice, defaulting to Operations Manager.")
        role_choice = "2"

    role_key, role_label, role_desc = ROLES[role_choice]

    facility_id = None
    if role_key != "feature_user":
        fac_input = input("Enter Facility ID (default: FACILITY-01): ").strip()
        facility_id = fac_input if fac_input else "FACILITY-01"

    print("\nUpdating database...")
    res = assign_role_db(target_email, role_key, facility_id)

    print("\n" + "-" * 65)
    print(f"SUCCESS: Role updated for {res['email']}")
    print(f"  Role:        {role_label} ({res['role']})")
    print(f"  Facility:    {res['facility_id'] or 'None (Documentation Mode)'}")
    print("-" * 65 + "\n")


def show_users_list():
    users = list_users()
    print("\nRegistered User Accounts:")
    for idx, u in enumerate(users, 1):
        print(f"  [{idx}] {u['email']} | {u.get('role', 'feature_user').upper()} | {u.get('facility_id') or 'None'}")
    print()


def main():
    parser = argparse.ArgumentParser(description="AEGIS Role Governance & Access Control Tool")
    parser.add_argument("--approve", help="Approve pending request for user email or request ID")
    parser.add_argument("--reject", help="Reject pending request for user email or request ID")
    parser.add_argument("--duration", choices=["permanent", "24h", "7d"], default="permanent", help="Grant duration when approving via CLI")
    parser.add_argument("--pending", action="store_true", help="List all pending access requests")
    parser.add_argument("--users", "--list", dest="list_users", action="store_true", help="List registered facility user accounts (excludes developer)")
    parser.add_argument("--include-developer", action="store_true", help="Include isolated developer accounts in CLI server listing")
    parser.add_argument("--email", help="Account email address (for manual assignment)")
    parser.add_argument("--role", choices=["technician", "manager", "auditor", "admin", "developer", "feature_user"], help="Role to assign manually")
    parser.add_argument("--allow-developer", action="store_true", help="Explicit confirmation flag required to provision isolated developer role")
    parser.add_argument("--full-dev-access", action="store_true", help="Grant DB-backed multi-workspace access (admin, manager, technician, auditor) alongside developer role")
    parser.add_argument("--active-role", help="Optional initial active workspace role when provisioning multi-role access")
    parser.add_argument("--facility", default="FACILITY-01", help="Facility ID (default: FACILITY-01)")
    args = parser.parse_args()

    if args.list_users:
        users = list_users(include_developer=args.include_developer)
        print("\nRegistered User Accounts:")
        for idx, u in enumerate(users, 1):
            print(f"  [{idx}] {u['email']} | {u.get('role', 'feature_user').upper()} | {u.get('facility_id') or 'None'}")
        print()
    elif args.pending:
        pending = list_pending_requests()
        print(f"\nPending Access Requests: {len(pending)}")
        for req in pending:
            print(f"  ID: {req['id']} | Email: {req['email']} | Requested: {req['requested_role']} | Facility: {req.get('facility_id')}")
        print()
    elif args.approve:
        res = review_request(args.approve, action="approve", duration=args.duration)
        if res:
            print(f"Success: Approved request for {res['email']} -> {res['role']} ({res['facility_id']}, duration={args.duration})")
        else:
            print(f"Error: No pending request found for '{args.approve}'")
    elif args.reject:
        res = review_request(args.reject, action="reject")
        if res:
            print(f"Success: Rejected request for {res['email']}")
        else:
            print(f"Error: No pending request found for '{args.reject}'")
    elif args.email and args.role:
        res = assign_role_db(
            args.email,
            args.role,
            args.facility,
            allow_developer=args.allow_developer,
            full_dev_access=args.full_dev_access,
            initial_active_role=args.active_role,
        )
        print(f"Success: Assigned '{res['role']}' to {res['email']} (Facility: {res['facility_id']}, Active: {res.get('active_role')})")
    else:
        interactive_menu()


if __name__ == "__main__":
    main()
