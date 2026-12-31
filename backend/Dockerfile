# ==============================================================================
# ECG-CTMT Platform — Backend Multi-Stage Dockerfile
# Satisfies: GAP-03 (Hardened, non-root, multi-stage production image)
# Target 'production' is default; 'dev' is available for local hot-reload
# ==============================================================================

# --- Stage 1: Base Runtime Environment ---
FROM python:3.11-slim AS base

WORKDIR /app

# Install minimal runtime system libraries (no build toolchains)
RUN apt-get update && apt-get install -y --no-install-recommends \
    tesseract-ocr \
    libpq5 \
    curl \
    && rm -rf /var/lib/apt/lists/*

# --- Stage 2: Build Stage (Compiles wheels & dependencies) ---
FROM base AS builder

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    libpq-dev \
    && rm -rf /var/lib/apt/lists/*

# Create virtual environment for clean dependency isolation
RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

COPY pyproject.toml ./
COPY app ./app
COPY digitization ./digitization
COPY ctmt_extraction ./ctmt_extraction
RUN pip install --no-cache-dir --upgrade pip setuptools wheel && \
    pip install --no-cache-dir .

# --- Stage 3: Development Image (with dev dependencies and root/reload) ---
FROM builder AS dev-builder
RUN pip install --no-cache-dir -e ".[dev]"

FROM base AS dev
COPY --from=dev-builder /opt/venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

COPY . .
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--reload"]

# --- Stage 4: Production Runtime Image ---
FROM base AS production

# Copy isolated virtual environment from builder
COPY --from=builder /opt/venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

# Security: Create unprivileged system group and user
RUN groupadd -g 10001 appgroup && \
    useradd -u 10001 -g appgroup -s /bin/bash -m appuser

# Copy application source code with non-root ownership
COPY --chown=appuser:appgroup alembic ./alembic
COPY --chown=appuser:appgroup alembic.ini pyproject.toml model_registry.json ./
COPY --chown=appuser:appgroup app ./app

# Drop root privileges
USER appuser

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --retries=3 --start-period=10s \
    CMD curl -f http://localhost:8000/healthz || exit 1

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "2"]
