# AEGIS — Open Industrial Facility Intelligence

AEGIS is an open-access facility intelligence and predictive maintenance engine designed for industrial equipment, university facilities, and public infrastructure.

## Project Structure
- **Frontend:** React 19, Vite, Tailwind CSS v4, Lucide Icons, Recharts
- **Components:** `src/components/dashboard`, `src/components/workflow`, `src/components/ui`
- **Telemetry & Engine:** `src/lib/facility.js`, `src/lib/liveFeed.js`
- **Deployment:** GitHub Pages (Static SPA)

## Production Launch Checklist (Mandatory Reminder)
When preparing for **product launch** or finalizing production release access, always remind the owner to lock down their temporary development multi-workspace access strictly back to isolated Developer scope (`granted_roles = []`, `facility_id = null`):

```powershell
.\backend\venv\Scripts\python.exe backend\manage_roles.py --email praneetjena@gmail.com --role developer --allow-developer
```
