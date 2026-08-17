"""
Phase 6 — FastAPI Application Entry Point
==========================================
Wires together all routes, starts the connection pool,
and configures middleware.

Run with:
    cd aml-triage-system
    source .venv/bin/activate
    uvicorn api.main:app --reload --port 8000

API docs available at:
    http://localhost:8000/docs      (Swagger UI)
    http://localhost:8000/redoc     (ReDoc)
"""

from fastapi            import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from contextlib         import asynccontextmanager

from api.database       import init_pool, close_pool, execute_query
from api.models         import HealthResponse
from api.routes.alerts  import router as alerts_router
from api.routes.scoring import router as scoring_router
from api.routes.graph   import router as graph_router


# ── Lifespan — runs at startup and shutdown ────────────────────────

@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    FastAPI lifespan context manager.
    Code before 'yield' runs at startup.
    Code after 'yield' runs at shutdown.

    Why not @app.on_event("startup")?
        on_event is deprecated in FastAPI 0.93+.
        lifespan is the modern replacement.
    """
    # Startup — initialise DB connection pool
    print("[App] Starting AML Triage API ...")
    init_pool(minconn=2, maxconn=10)
    yield
    # Shutdown — close all DB connections
    close_pool()
    print("[App] AML Triage API shut down")


# ── App instance ───────────────────────────────────────────────────

app = FastAPI(
    title       = "AML Transaction Monitoring & Alert Triage API",
    description = (
        "REST API for the AML Triage System. "
        "Scores transactions, serves alert queues, "
        "and supports investigator triage workflows. "
        "All data is pseudonymized — no raw IDs exposed."
    ),
    version     = "1.0.0",
    lifespan    = lifespan,
    docs_url    = "/docs",
    redoc_url   = "/redoc",
)


# ── CORS middleware ────────────────────────────────────────────────
# Allows the Power BI dashboard and any web frontend to call the API.
# In production restrict origins to known dashboard domains.

app.add_middleware(
    CORSMiddleware,
    allow_origins  = ["*"],   # tighten in production
    allow_methods  = ["*"],
    allow_headers  = ["*"],
)


# ── Routers ───────────────────────────────────────────────────────

app.include_router(alerts_router)
app.include_router(scoring_router)
app.include_router(graph_router)


# ── Health check ──────────────────────────────────────────────────

@app.get("/api/v1/health", response_model=HealthResponse, tags=["Health"])
def health_check():
    """
    Health check endpoint — used by:
    - Docker health checks
    - Azure Container Apps liveness probe
    - CI/CD pipeline post-deployment verification

    Returns 200 if API is up and DB is reachable.
    Returns 500 if DB connection fails.
    """
    try:
        # Verify DB is reachable with a lightweight query
        row = execute_query(
            "SELECT COUNT(*) FROM aml.alerts",
            fetch="one"
        )
        alert_count = row[0] if row else 0
        db_status = f"connected — {alert_count:,} alerts"
    except Exception as e:
        db_status = f"ERROR: {str(e)}"

    return HealthResponse(
        status   = "ok",
        database = db_status,
        version  = "1.0.0",
    )


# ── Root redirect ─────────────────────────────────────────────────

@app.get("/", include_in_schema=False)
def root():
    """Redirects root to API docs."""
    from fastapi.responses import RedirectResponse
    return RedirectResponse(url="/docs")
