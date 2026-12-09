# ==============================================================================
# Stage 1: Build React + Vite Frontend Bundle
# ==============================================================================
FROM node:22-alpine AS frontend-builder

WORKDIR /app

ENV PUPPETEER_SKIP_DOWNLOAD=true

COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund

ARG VITE_SUPABASE_URL=""
ARG VITE_SUPABASE_PUBLISHABLE_KEY=""
ARG VITE_BACKEND_URL="same-origin"
ARG VITE_DEFAULT_FEED_MODE="fault"

ENV VITE_SUPABASE_URL=${VITE_SUPABASE_URL} \
    VITE_SUPABASE_PUBLISHABLE_KEY=${VITE_SUPABASE_PUBLISHABLE_KEY} \
    VITE_BACKEND_URL=${VITE_BACKEND_URL} \
    VITE_DEFAULT_FEED_MODE=${VITE_DEFAULT_FEED_MODE}

COPY index.html vite.config.ts tsconfig.json components.json ./
COPY public ./public
COPY src ./src

RUN npm run build

# ==============================================================================
# Stage 2: Standalone Backend Target (for Docker Compose)
# ==============================================================================
FROM python:3.12-slim AS backend

WORKDIR /app/backend

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    AEGIS_DB_PATH=/app/data/aegis.db \
    AEGIS_LOG_DIR=/app/data/logs

RUN apt-get update \
    && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*

COPY backend/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY backend/ ./

RUN mkdir -p /app/data/logs

VOLUME ["/app/data"]
EXPOSE 5000

HEALTHCHECK --interval=15s --timeout=5s --start-period=10s --retries=3 \
    CMD curl -fsS http://127.0.0.1:5000/api/health || exit 1

CMD ["python", "-u", "app.py"]

# ==============================================================================
# Stage 3: Standalone Frontend Target (for Docker Compose)
# ==============================================================================
FROM nginx:1.27-alpine AS frontend

COPY --from=frontend-builder /app/dist /usr/share/nginx/html
COPY docker/nginx.conf.template /etc/nginx/templates/default.conf.template

ENV AEGIS_BACKEND_URL=http://backend:5000

EXPOSE 8080

HEALTHCHECK --interval=15s --timeout=5s --start-period=5s --retries=3 \
    CMD wget -qO- http://127.0.0.1:8080/nginx-health >/dev/null 2>&1 || exit 1

# ==============================================================================
# Stage 4 (Default): Single All-in-One Portable Image (Frontend + Backend)
# ==============================================================================
FROM python:3.12-slim AS all-in-one

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    AEGIS_DB_PATH=/app/data/aegis.db \
    AEGIS_LOG_DIR=/app/data/logs \
    AEGIS_BACKEND_URL=http://127.0.0.1:5000

RUN apt-get update \
    && apt-get install -y --no-install-recommends nginx gettext-base curl \
    && rm -rf /var/lib/apt/lists/* \
    && rm -f /etc/nginx/sites-enabled/default

COPY backend/requirements.txt /app/backend/requirements.txt
RUN pip install --no-cache-dir -r /app/backend/requirements.txt

COPY backend/ /app/backend/
COPY --from=frontend-builder /app/dist /usr/share/nginx/html
COPY docker/nginx.conf.template /etc/nginx/templates/default.conf.template
COPY docker/docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh

RUN sed -i 's/\r$//' /usr/local/bin/docker-entrypoint.sh /etc/nginx/templates/default.conf.template \
    && chmod +x /usr/local/bin/docker-entrypoint.sh \
    && mkdir -p /app/data/logs

VOLUME ["/app/data"]
EXPOSE 8080 5000

HEALTHCHECK --interval=15s --timeout=5s --start-period=15s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8080/api/health || exit 1

ENTRYPOINT ["/usr/local/bin/docker-entrypoint.sh"]
