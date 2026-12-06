# Security Policy

## Supported Versions

Security fixes and hardening updates are applied to the latest state on the `main` branch and its deployed GitHub Pages release (`gh-pages`).

| Version / Target | Supported |
| :--- | :---: |
| `main` (Frontend + Flask Backend + Supabase Migrations) | Yes |
| `drizzle/migrations/0005_five_role_rbac.sql` RLS Policy Set | Yes |
| Legacy unauthenticated / pre-`0003` schemas | No |

---

## Security Architecture & Boundaries

AEGIS enforces defense-in-depth at the browser, Flask API, Edge Function, and PostgreSQL Row-Level Security (RLS) layers:

1. **Fail-Closed Authentication (`feature_user` Default)**
   - Google OAuth identity verification is handled via Supabase Auth. New users automatically start with `role = 'feature_user'` and `facility_id = NULL`, with zero access to live telemetry, work orders, or device keys.
   - All Flask API endpoints cryptographically validate Bearer JWTs (`HS256` with `SUPABASE_JWT_SECRET` or live Supabase token verification) and ignore unverified client role claims.

2. **5-Role RBAC & Strict Visibility Isolation**
   - Facility staff (`manager`, `technician`, `auditor`) can view and operate strictly within their own assigned role and `facility_id`; cross-user role rosters are hidden.
   - **Cross-role requests are disabled by default** (`requestable_roles = []`) and require explicit per-user Admin enablement plus Admin approval (logged in `role_audit_logs`). Time-limited grants (`24h`, `7d`, custom `expires_at`) automatically lose access upon expiration.
   - **Developer isolation**: The `developer` role is limited to server and service maintenance and is excluded from every Admin-facing query, roster, RLS policy, and audit log (`role <> 'developer'`).

3. **Edge Device Telemetry Authentication**
   - ESP32 nodes authenticate against `/functions/v1/ingest-telemetry`, `/api/sensor-data`, and `/api/public/ingest` using constant-time verification (`hmac.compare_digest`) against `X-Ingest-Key` / `devices.ingest_key`.
   - Keys are rotatable by authorized Operations Managers via `POST /api/devices/rotate-key`.

4. **Secret & Key Management**
   - Never commit `.env` files, `SUPABASE_SERVICE_ROLE_KEY`, `SUPABASE_JWT_SECRET`, `AEGIS_ADMIN_SECRET`, `AEGIS_INGEST_KEY`, or OAuth client secrets to Git or client-side `VITE_*` variables.
   - Public Vite builds include only `VITE_SUPABASE_URL` and the RLS-constrained `VITE_SUPABASE_PUBLISHABLE_KEY`.

---

## Reporting a Vulnerability

Please **do not** report security vulnerabilities through public GitHub issues, pull requests, or discussions.

Instead, report vulnerabilities privately via one of the following channels:
- **GitHub Security Advisories**: Open a private report under this repository's **Security -> Advisories -> Report a vulnerability** tab.
- **Direct Email**: Send details to `praneetjena@gmail.com` with `[SECURITY] AEGIS` in the subject line.

Please include:
- A description of the vulnerability and affected component (endpoint, RLS policy, Edge Function, or frontend route).
- Minimal steps to reproduce or a proof-of-concept request/payload.
- Potential impact (e.g., privilege escalation, cross-facility leakage, unauthorized ingestion).

Reports are acknowledged within 72 hours, and verified fixes are patched and migrated prior to public disclosure.
