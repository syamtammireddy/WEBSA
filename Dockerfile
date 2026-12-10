FROM node:24-alpine AS dashboard

WORKDIR /dashboard
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ .
RUN npm run build

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app
COPY backend/requirements.txt .
ARG PLAYWRIGHT_BROWSERS="chromium firefox webkit"
RUN apt-get update && apt-get install -y --no-install-recommends libatomic1 \
    && pip install --no-cache-dir -r requirements.txt \
    && playwright install --with-deps ${PLAYWRIGHT_BROWSERS} \
    && rm -rf /var/lib/apt/lists/*

COPY backend/app ./app
COPY --from=dashboard /dashboard/dist ./dashboard
ENV ENV=production \
    DASHBOARD_DIR=/app/dashboard

EXPOSE 8000
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
