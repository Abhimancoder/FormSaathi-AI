# syntax=docker/dockerfile:1

# --- Builder stage: install pinned production dependencies into an isolated venv ---
FROM python:3.12-slim AS builder

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    && rm -rf /var/lib/apt/lists/*

RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

COPY formsaathi/backend/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir --upgrade pip==24.3.1 \
    && pip install --no-cache-dir -r /tmp/requirements.txt

# --- Runtime stage: minimal image running as unprivileged user ---
FROM python:3.12-slim AS runtime

RUN apt-get update && apt-get install -y --no-install-recommends \
    libgl1 \
    libglib2.0-0 \
    libgomp1 \
    && rm -rf /var/lib/apt/lists/*

# Create dedicated unprivileged user and group
RUN groupadd --system formsaathi \
    && useradd --system --gid formsaathi --home-dir /app --shell /usr/sbin/nologin formsaathi

WORKDIR /app

# Copy pre-built virtual environment from builder
COPY --from=builder /opt/venv /opt/venv

# Copy application source only (secrets/tests/caches excluded by .dockerignore)
COPY formsaathi /app/formsaathi

# Ensure writable directories for runtime EasyOCR model cache and temp processing
RUN mkdir -p /app/formsaathi/backend/easyocr_models/model \
             /app/formsaathi/backend/easyocr_models/user_network \
    && chown -R formsaathi:formsaathi /app

ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONPATH=/app/formsaathi/backend \
    HOME=/app \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8000

EXPOSE 8000

USER formsaathi

HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.getenv(\"PORT\", \"8000\")}/api/health', timeout=3)"

# Single-worker Uvicorn default (configure --workers >= 2 only with shared Redis)
CMD ["sh", "-c", "uvicorn app.main:app --app-dir formsaathi/backend --host 0.0.0.0 --port ${PORT}"]
