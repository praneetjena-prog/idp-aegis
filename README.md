# AEGIS: Explainable Predictive Maintenance & Facility Intelligence

[![React 19](https://img.shields.io/badge/React-19.2-61DAFB.svg)](https://react.dev/)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10+-blue.svg)](https://www.python.org/downloads/)
[![Flask 3.1](https://img.shields.io/badge/Flask-3.1+-000000.svg)](https://flask.palletsprojects.com/)
[![Supabase](https://img.shields.io/badge/Supabase-Postgres%20%2B%20RLS-3ECF8E.svg)](https://supabase.com/)
[![License: Apache 2.0](https://img.shields.io/badge/License-Apache%202.0-blue.svg)](LICENSE.md)

**AEGIS** is an open-architecture predictive maintenance and building condition-monitoring platform designed for public facilities, universities, and industrial utilities. Built around sub-$180 COTS sensor nodes, physics-informed DSP analytics, shared CMMS workflows, and fail-closed 5-role access control, AEGIS detects electromechanical degradation days before breakdown without proprietary BMS vendor lock-in.

**Live Deployment:** [praneetjena-prog.github.io/idp-aegis](https://praneetjena-prog.github.io/idp-aegis/)

---

## Key Features

- **Edge DSP & Hardware Telemetry**: Ingests live vibration, motor current, bearing temperature, humidity, water flow, ambient light, and gas metrics from ESP32 nodes (`MPU-6050`, `ACS712`, `DHT22`, `YF-S201`, `MQ-2`, `LDR`) with on-chip Hann-windowed FFT, Crest Factor, and BPFO bearing defect band energy.
- **Explainable Anomaly & RUL Engine**: Combines `scikit-learn` `IsolationForest`, multivariate Pearson correlation, ISO 20816-3 vibration severity grading (`Zone A`–`Zone D`), ASHRAE Guideline 36 AFDD rules, and Remaining Useful Life (RUL) linear wear forecasting.
- **Shared CMMS & Maintenance Calendar**: Real-time work order dispatching, alert acknowledgements, QR-linked Asset Passports with LOTO SOP checklists, and preventive/predictive scheduling synced via RFC 5545 `.ics` feeds, Google Calendar, and Microsoft Graph.
- **Physics Degradation Simulator**: Models coupled bearing drag, belt slip, power surges, and upstream-to-downstream fault propagation (`AHU-03` -> `VAV-4B`).
- **Fail-Closed 5-Role RBAC**: Strict database RLS and backend middleware isolating **Operations Manager**, **Field Technician**, **Reliability Auditor**, **Admin** (gatekeeper & usage monitor), and **Developer** (server maintenance), with default-disabled cross-role requests, time-limited or permanent grants, and immutable governance audit logs.

---

## Tech Stack

| Layer | Technologies |
| :--- | :--- |
| **Frontend** | React 19, Vite 8, Tailwind CSS v4, Radix UI, Recharts, Lucide Icons, TanStack Router/Query |
| **Backend & ML** | Python 3, Flask, Flask-CORS, NumPy, scikit-learn (`IsolationForest`) |
| **Database & Auth** | Supabase (PostgreSQL + Row-Level Security + Realtime + Edge Functions), Drizzle ORM schemas, SQLite (WAL mode) |
| **Edge Firmware** | ESP32 DevKit V1 (Arduino C++), on-device Cooley-Tukey radix-2 FFT, `X-Ingest-Key` auth |
| **Testing & Deploy** | Python `unittest`, Node `--test`, Multi-stage Docker + Nginx + GHCR CI, GitHub Pages (`gh-pages`) |

---

## System Architecture

```text
+-----------------------------------------------------------------------------------+
|                            Edge Sensor Acquisition                                |
|   ESP32 Node (MPU-6050 FFT, ACS712, DHT22, Flow, MQ-2, LDR) + X-Ingest-Key Auth   |
+-----------------------------------------+-----------------------------------------+
                                          |
                    +---------------------+---------------------+
                    v                                           v
+---------------------------------------+   +---------------------------------------+
|   Supabase Cloud Edge Function        |   |   Local / Cloud Flask Gateway         |
|   (/functions/v1/ingest-telemetry)    |   |   (/api/sensor-data, analytics.py)    |
+-------------------+-------------------+   +-------------------+-------------------+
                    |                                           |
                    +---------------------+---------------------+
                                          v
+-----------------------------------------------------------------------------------+
|                        Authoritative Storage & RBAC Layer                         |
|   - PostgreSQL RLS + SQLite WAL: sensor_readings, work_orders, maintenance_events |
|   - 5-Role Isolation: Manager | Technician | Auditor | Admin | Developer (hidden) |
|   - Fail-closed Google OAuth -> feature_user until Admin-approved + facility_id   |
+-----------------------------------------+-----------------------------------------+
                                          |
                                          v
+-----------------------------------------------------------------------------------+
|                        Role-Isolated React 19 Workspaces                          |
|   - OperationalCockpit (SCADA, Triage, Asset Passport, PM Calendar, Simulator)    |
|   - AdminConsole (Role permissions, 24h/7d/perm grants, approval audit logs)      |
|   - DeveloperConsole (Isolated server health, SQLite WAL & integrity checks)      |
+-----------------------------------------------------------------------------------+
```

---

## Access Control Summary

| Role | Scope & Visibility |
| :--- | :--- |
| **`feature_user`** | Fail-closed landing tier (`facility_id: null`). Accesses architecture & hardware specs only. |
| **`technician`** | Field checklists, LOTO sign-off, QR asset inspection, and work order updates (`Own only`). |
| **`manager`** | Fleet SCADA telemetry, threshold calibration, work order dispatch, and PM scheduling (`Own only`). |
| **`auditor`** | Read-only ISO 10816-3 compliance, FFT spectral diagnostics, and raw CSV/JSON audit exports (`Own only`). |
| **`admin`** | Gatekeeper overseeing facility roles (`manager`, `technician`, `auditor`, `feature_user`), request permissions, timed grants, and audit logs. Cannot view `developer`. |
| **`developer`** | Server runtime, service updates, and storage diagnostics only. Hidden from Admin and facility staff. |

---

## Quickstart

### 1. Environment Configuration
```sh
git clone https://github.com/praneetjena-prog/idp-aegis.git
cd idp-aegis
cp .env.example .env
```
Configure `VITE_SUPABASE_URL` and `VITE_SUPABASE_PUBLISHABLE_KEY` in `.env` (plus `SUPABASE_JWT_SECRET`, `SUPABASE_SERVICE_ROLE_KEY`, `AEGIS_INGEST_KEY`, and `AEGIS_ADMIN_SECRET` for backend operations).

### 2. Frontend Setup
```sh
npm install
npm run dev
```
The web app runs at `http://localhost:8080/`.

### 3. Backend & Analytics Server
```sh
python -m venv backend/venv
# Windows PowerShell:
.\backend\venv\Scripts\Activate.ps1
# Linux/macOS:
# source backend/venv/bin/activate

pip install -r backend/requirements.txt
python backend/app.py
```
The Flask API runs at `http://127.0.0.1:5000`.

### 4. Database Migrations & Role CLI
Run the SQL migrations in `drizzle/migrations/` (`0000` through `0005`) against your Supabase Postgres database, and manage local/CLI provisioning via:
```sh
python backend/manage_roles.py --pending
```

### 5. Run Test Suites & Production Build
```sh
python -m unittest discover -s backend -p "test_*.py" -v
node --test tests/*.test.mjs
npm run build
```

### 6. Docker & On-Premise Facility Deployment
Run both the Nginx frontend and Flask + SQLite backend (`aegis_data:/app/data`) via Compose, or deploy the portable all-in-one image from GHCR:
```sh
docker compose up -d --build
```
- **Web Console & API Proxy**: `http://<server-ip>:8080/` (`/api/` proxied to `backend:5000`)
- **Direct Edge Ingest Port**: `http://<server-ip>:5000/api/health`
- **All-in-One Container (GHCR)**:
  ```sh
  docker run -d -p 8080:8080 -v aegis_data:/app/data --env-file .env ghcr.io/praneetjena-prog/idp-aegis:latest
  ```
- **CLI Role Management inside Container**:
  ```sh
  docker compose exec backend python manage_roles.py --pending
  ```

---

## Project Structure

```text
idp-aegis/
├── backend/
│   ├── app.py                        # Flask REST API, RBAC enforcement & SQLite WAL engine
│   ├── analytics.py                  # IsolationForest, FFT DSP, ISO 20816-3 & ASHRAE 36 rules
│   ├── manage_roles.py               # Admin/Developer role provisioning CLI
│   ├── security.py                   # HS256/Supabase JWT verification & OAuth state signing
│   └── test_*.py                     # Auth, analytics & calendar integration test suites
├── docs/
│   ├── esp32/aegis_node.ino          # ESP32 hardware firmware (FFT + X-Ingest-Key telemetry)
│   └── SYSTEM_STATUS_AND_INGESTION_FRAMEWORK.md
├── drizzle/
│   ├── schema.ts                     # Drizzle PostgreSQL schema
│   └── migrations/                   # SQL migrations 0000..0005 (RLS & 5-role RBAC)
├── supabase/
│   └── functions/ingest-telemetry/   # Serverless hardware ingestion Edge Function
├── src/
│   ├── components/
│   │   ├── admin/                    # AdminConsole (RBAC gatekeeper & audit UI)
│   │   ├── analysis/                 # Triage & ISO 20816 audit views
│   │   ├── asset/                    # AssetPassport & QR Asset Tags
│   │   ├── auth/                     # GoogleSignInModal, RoleAssignmentModal, FeatureOnlyPage
│   │   ├── dashboard/                # SCADA telemetry, charts, simulator & PM calendar
│   │   ├── developer/                # DeveloperConsole (isolated maintenance diagnostics)
│   │   ├── home/                     # Role-blind public landing view
│   │   ├── layout/                   # TopHeader, SideRail, UserRoleDropdown, RoleContextBanner
│   │   ├── settings/                 # Facility calibration & device key integration UI
│   │   └── workflow/                 # Diagnostics inspector, checklists & BOM architecture
│   ├── context/AuthContext.jsx       # Fail-closed session, grant & workspace role resolver
│   ├── integrations/supabase/        # Supabase typed client
│   └── lib/                          # Live feed, shared CMMS hooks, diagnostics, API client
├── tests/
│   └── *.test.mjs                    # Node verification suites for auth, DSP, CMMS & IA
├── docker/
│   ├── docker-entrypoint.sh          # All-in-one Flask + Nginx supervisor entrypoint
│   └── nginx.conf.template           # Nginx SPA fallback + /api reverse proxy template
├── Dockerfile                        # Multi-stage targets: backend, frontend, all-in-one
└── docker-compose.yml                # Facility Compose stack + persistent /app/data volume
```

---

## Security & License

- **Security Policy**: See [SECURITY.md](SECURITY.md) for our RBAC isolation boundaries and vulnerability disclosure process.
- **License**: Licensed under the Apache License, Version 2.0 — see [LICENSE.md](LICENSE.md) for details.
