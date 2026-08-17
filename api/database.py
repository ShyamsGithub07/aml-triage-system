"""
Phase 6 — Database Connection Pool
=====================================
Manages a psycopg2 connection pool for the FastAPI app.

Why a connection pool?
    FastAPI handles many concurrent requests. Opening a new
    PostgreSQL connection per request is slow (~50ms each).
    A pool keeps N connections open and reuses them — requests
    borrow a connection, use it, return it.

    We use psycopg2's ThreadedConnectionPool which is safe for
    FastAPI's threaded request handling.

Functions:
    init_pool()      — creates the pool at app startup
    get_conn()       — borrows a connection from pool
    release_conn()   — returns connection to pool
    close_pool()     — closes all connections at shutdown
    execute_query()  — safe query runner with auto-release
"""

import os
import psycopg2
from psycopg2 import pool
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).parent.parent
load_dotenv(BASE_DIR / ".env")

# Global connection pool — initialised at startup
_pool: pool.ThreadedConnectionPool = None


def init_pool(minconn: int = 2, maxconn: int = 10) -> None:
    """
    Creates the ThreadedConnectionPool at FastAPI startup.
    minconn = connections always kept open.
    maxconn = maximum connections (additional requests queue).
    """
    global _pool
    _pool = pool.ThreadedConnectionPool(
        minconn=minconn,
        maxconn=maxconn,
        host    = os.getenv("DB_HOST",     "localhost"),
        port    = int(os.getenv("DB_PORT", "5432")),
        dbname  = os.getenv("DB_NAME",     "aml_db"),
        user    = os.getenv("DB_USER",     "aml_user"),
        password= os.getenv("DB_PASSWORD", "changeme"),
    )
    print(f"[DB] Connection pool initialised "
          f"(min={minconn}, max={maxconn})")


def get_conn():
    """Borrows a connection from the pool."""
    if _pool is None:
        raise RuntimeError("Connection pool not initialised")
    return _pool.getconn()


def release_conn(conn) -> None:
    """Returns a connection to the pool."""
    if _pool and conn:
        _pool.putconn(conn)


def close_pool() -> None:
    """Closes all connections — called at app shutdown."""
    if _pool:
        _pool.closeall()
        print("[DB] Connection pool closed")


def execute_query(sql: str, params=None, fetch: str = "all"):
    """
    Convenience wrapper — borrows connection, runs query,
    releases connection, returns results.

    fetch: 'all' → fetchall(), 'one' → fetchone(), 'none' → no fetch
    """
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute(sql, params)
        if fetch == "all":
            result = cur.fetchall()
        elif fetch == "one":
            result = cur.fetchone()
        else:
            conn.commit()
            result = None
        cur.close()
        return result
    except Exception:
        conn.rollback()
        raise
    finally:
        release_conn(conn)
