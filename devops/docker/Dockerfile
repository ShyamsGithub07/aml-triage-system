# ── Stage 1: Base Python image ────────────────────────────────────
# Using python:3.12-slim — minimal footprint, no unnecessary packages
FROM python:3.12-slim

# ── Metadata ──────────────────────────────────────────────────────
LABEL maintainer="AML Triage System"
LABEL description="AML Transaction Monitoring API + Dashboard"
LABEL version="1.0.0"

# ── System dependencies ───────────────────────────────────────────
# libpq-dev: PostgreSQL client libraries (needed by psycopg2)
# gcc: C compiler (needed to build some Python packages)
# clean up apt cache to reduce image size
RUN apt-get update && apt-get install -y \
    libpq-dev \
    gcc \
    && rm -rf /var/lib/apt/lists/*

# ── Working directory ─────────────────────────────────────────────
WORKDIR /app

# ── Install Python dependencies ───────────────────────────────────
# Copy requirements first — Docker caches this layer
# Only reinstalls if requirements.txt changes (not on every code change)
COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir -r requirements.txt

# ── Copy application code ─────────────────────────────────────────
COPY api/          ./api/
COPY ml/           ./ml/
COPY sql/          ./sql/
COPY privacy/      ./privacy/
COPY dashboard/    ./dashboard/
COPY data/processed/transactions_sample.parquet  ./data/processed/
COPY data/processed/alerts.parquet               ./data/processed/
COPY data/processed/ml_scores.parquet            ./data/processed/
COPY data/processed/graph_scores.parquet         ./data/processed/
COPY ml/models/isolation_forest.joblib           ./ml/models/

# ── Environment variables ─────────────────────────────────────────
# These are defaults — overridden by Azure Key Vault / .env in production
ENV DB_HOST=postgres
ENV DB_PORT=5432
ENV DB_NAME=aml_db
ENV DB_USER=aml_user
ENV DB_PASSWORD=changeme
ENV API_HOST=0.0.0.0
ENV API_PORT=8000
ENV OLLAMA_HOST=http://ollama:11434
ENV OLLAMA_MODEL=llama3

# ── Expose ports ──────────────────────────────────────────────────
EXPOSE 8000   
# FastAPI
EXPOSE 8050   
# Dash dashboard

# ── Health check ──────────────────────────────────────────────────
# Docker checks this every 30s — restarts container if it fails
HEALTHCHECK --interval=30s --timeout=10s --start-period=15s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/api/v1/health')" \
    || exit 1

# ── Start command ─────────────────────────────────────────────────
# Runs the FastAPI app via uvicorn
# --workers 2: two worker processes for concurrency
# --host 0.0.0.0: listen on all interfaces (needed inside Docker)
CMD ["uvicorn", "api.main:app", \
     "--host", "0.0.0.0", \
     "--port", "8000", \
     "--workers", "2"]
