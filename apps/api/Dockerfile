# syntax=docker/dockerfile:1.7
# CampusConnect API / worker image (build context: repository root)
FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONPATH=/app/apps/api \
    PORT=4000

WORKDIR /app

COPY apps/api/requirements.lock.txt /app/apps/api/requirements.lock.txt
RUN pip install -r /app/apps/api/requirements.lock.txt

COPY apps/api/app /app/apps/api/app
COPY supabase /app/supabase

# Run as an unprivileged user; local uploads (dev only) go to a writable dir.
RUN useradd --create-home --uid 10001 appuser \
 && mkdir -p /app/.data/uploads && chown -R appuser:appuser /app/.data
USER appuser

EXPOSE 4000
HEALTHCHECK --interval=20s --timeout=5s --start-period=30s --retries=3 \
  CMD python -c "import os,urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\",\"4000\")}/api/v1/health/ready', timeout=4)" || exit 1

# Hosting platforms (Render, Railway, Fly) inject $PORT. --proxy-headers trusts the platform proxy.
CMD ["sh", "-c", "exec uvicorn app.main:app --app-dir /app/apps/api --host 0.0.0.0 --port ${PORT:-4000} --proxy-headers --forwarded-allow-ips='*' --timeout-keep-alive 75"]
