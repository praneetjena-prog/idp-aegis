# Roadmap

## Done
- [x] Migrate idp-aegis repo into this project (replaces Book Library) — build OK
- [x] Fix typecheck error (allowJs for .jsx imports)
- [x] Light cloud-white / pastel-beige theme across all dashboard components
- [x] Reorganise dashboard into 5 ordered tabs with persistent live sensor bus
- [x] Revamp the interface into a reference-led operations console without changing content or functions

## Active
- [x] Simplify dashboard labels and reading hierarchy for facility teams without changing features or data
- [x] Sensor backend: readings table + device ingest endpoint + device key (ESP32 kit)
- [x] Live Console reads real readings when present, demo bus otherwise
- [x] Settings panel for facility parameters driving Live Console + forecasts
- [x] Scenario Simulator: real predictive model over readings/params
- [x] ESP32 firmware sketch + wiring notes for the listed sensor kit
- [ ] Optional: flash the sketch to the real board and confirm end-to-end readings
- [ ] **Pre-Launch Security Lockdown:** Restrict owner account strictly back to isolated Developer scope before production launch by running `.\backend\venv\Scripts\python.exe backend\manage_roles.py --email praneetjena@gmail.com --role developer --allow-developer`
