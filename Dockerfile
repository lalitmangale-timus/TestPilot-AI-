# syntax=docker/dockerfile:1
# --- frontend build ---
FROM node:22-bookworm-slim AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# --- runtime ---
FROM python:3.12-slim-bookworm
ARG BROWSERS="chromium firefox webkit"
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PLAYWRIGHT_BROWSERS_PATH=/ms-playwright \
    TESTPILOT_ENV=production TESTPILOT_HOST=0.0.0.0 TESTPILOT_STORAGE_DIR=/data
WORKDIR /app
COPY requirements.txt ./
RUN apt-get update && apt-get install -y --no-install-recommends libatomic1 \
 && pip install --no-cache-dir -r requirements.txt \
 && python -m playwright install --with-deps ${BROWSERS} \
 && rm -rf /var/lib/apt/lists/*
COPY app ./app
COPY migrations ./migrations
COPY alembic.ini ./
COPY fixtures ./fixtures
COPY --from=web /web/dist ./frontend/dist
RUN useradd --create-home --uid 10001 testpilot && mkdir -p /data && chown -R testpilot /data /ms-playwright
USER testpilot
VOLUME ["/data"]
EXPOSE 8090
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8090/ready', timeout=4).status == 200 else 1)"
CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8090", "--proxy-headers"]
