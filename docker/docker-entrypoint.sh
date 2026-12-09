#!/bin/sh
set -eu

AEGIS_BACKEND_URL="${AEGIS_BACKEND_URL:-http://127.0.0.1:5000}"
export AEGIS_BACKEND_URL

# Render Nginx reverse-proxy configuration
envsubst '${AEGIS_BACKEND_URL}' \
  < /etc/nginx/templates/default.conf.template \
  > /etc/nginx/conf.d/default.conf

BACKEND_PID=""
NGINX_PID=""

shutdown() {
  if [ -n "$NGINX_PID" ] && kill -0 "$NGINX_PID" 2>/dev/null; then
    kill -TERM "$NGINX_PID" 2>/dev/null || true
    wait "$NGINX_PID" 2>/dev/null || true
  fi
  if [ -n "$BACKEND_PID" ] && kill -0 "$BACKEND_PID" 2>/dev/null; then
    kill -TERM "$BACKEND_PID" 2>/dev/null || true
    wait "$BACKEND_PID" 2>/dev/null || true
  fi
  exit 0
}

trap shutdown INT TERM

# Start Flask telemetry, ML diagnostics & RBAC backend
python -u /app/backend/app.py &
BACKEND_PID=$!

# Wait briefly for Flask to bind before opening Nginx traffic
i=0
while [ "$i" -lt 30 ]; do
  if curl -fsS http://127.0.0.1:5000/api/health >/dev/null 2>&1; then
    break
  fi
  i=$((i + 1))
  sleep 0.5
done

nginx -g "daemon off;" &
NGINX_PID=$!

# Supervise both processes so container exits cleanly if either dies
while kill -0 "$BACKEND_PID" 2>/dev/null && kill -0 "$NGINX_PID" 2>/dev/null; do
  sleep 2
done

shutdown
exit 1
