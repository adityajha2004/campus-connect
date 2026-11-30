FROM python:3.11-slim

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/apps/api

COPY apps/api/requirements.lock.txt /app/apps/api/requirements.lock.txt
RUN pip install --no-cache-dir -r /app/apps/api/requirements.lock.txt

COPY apps/api /app/apps/api
COPY supabase /app/supabase

EXPOSE 4000
HEALTHCHECK --interval=15s --timeout=5s --start-period=15s \
  CMD python3 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:4000/api/v1/health/ready')" || exit 1

CMD ["uvicorn", "app.main:app", "--app-dir", "/app/apps/api", "--host", "0.0.0.0", "--port", "4000"]
