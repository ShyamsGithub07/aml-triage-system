"""
Phase 3 — Database Setup & Data Loader
========================================
Creates the PostgreSQL database, runs schema + index SQL,
then bulk-loads the pseudonymized parquet into aml.transactions
and the token map into aml.token_map.

Functions:
    get_connection()       — connects to PostgreSQL using .env creds
    create_database()      — creates aml_db if it doesn't exist
    run_sql_file()         — executes a .sql file against the DB
    load_transactions()    — bulk loads pseudonymized parquet → DB
    load_token_map()       — loads token_map parquet → DB
    verify_load()          — row count checks after load
    run_setup()            — orchestrates all steps
"""

import os
import pandas as pd
import psycopg2
from psycopg2 import sql
from psycopg2.extras import execute_values
from pathlib import Path
from dotenv import load_dotenv

# ── Paths ──────────────────────────────────────────────────────────
BASE_DIR      = Path(__file__).parent.parent
ENV_FILE      = BASE_DIR / ".env"
SCHEMA_FILE   = BASE_DIR / "sql" / "schema"  / "001_create_schema.sql"
INDEX_FILE    = BASE_DIR / "sql" / "indexes" / "002_create_indexes.sql"
PSEUDO_FILE   = BASE_DIR / "data" / "processed" / "transactions_pseudonymized.parquet"
TOKEN_FILE    = BASE_DIR / "data" / "processed" / "token_map.parquet"

# Batch size for INSERT — balances memory and speed
BATCH_SIZE = 50_000


def get_connection(dbname: str = None):
    """
    Opens a psycopg2 connection using credentials from .env.
    If dbname is None, connects to the default 'postgres' DB
    (used when creating aml_db itself).
    """
    load_dotenv(ENV_FILE)
    return psycopg2.connect(
        host=os.getenv("DB_HOST", "localhost"),
        port=int(os.getenv("DB_PORT", 5432)),
        dbname=dbname or "postgres",
        user=os.getenv("DB_USER", "aml_user"),
        password=os.getenv("DB_PASSWORD", "changeme"),
    )


def create_database() -> None:
    """
    Creates the aml_db database if it doesn't already exist.
    Must connect to 'postgres' first (can't CREATE DATABASE
    while connected to the target DB).
    """
    db_name = os.getenv("DB_NAME", "aml_db")
    conn = get_connection(dbname="postgres")
    conn.autocommit = True
    cur = conn.cursor()

    cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (db_name,))
    exists = cur.fetchone()

    if not exists:
        cur.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(db_name)))
        print(f"[INFO] Database '{db_name}' created")
    else:
        print(f"[INFO] Database '{db_name}' already exists — skipping create")

    cur.close()
    conn.close()


def run_sql_file(filepath: Path, conn) -> None:
    """
    Reads a .sql file and executes it against the given connection.
    Used to run schema creation and index creation scripts.
    """
    print(f"[INFO] Running {filepath.name} ...")
    with open(filepath, "r") as f:
        sql_text = f.read()
    cur = conn.cursor()
    cur.execute(sql_text)
    conn.commit()
    cur.close()
    print(f"[INFO] {filepath.name} — done")


def load_transactions(conn) -> int:
    """
    Bulk-loads pseudonymized transactions from parquet into
    aml.transactions in batches of BATCH_SIZE rows.

    Uses execute_values() for fast multi-row INSERT.
    Returns total rows inserted.
    """
    print(f"[INFO] Loading {PSEUDO_FILE.name} into aml.transactions ...")
    df = pd.read_parquet(PSEUDO_FILE)
    total = len(df)
    print(f"[INFO] {total:,} rows to load — batching at {BATCH_SIZE:,}")

    insert_sql = """
        INSERT INTO aml.transactions (
            txn_timestamp, from_bank, from_account,
            to_bank, to_account,
            amount_received, receiving_currency,
            amount_paid, payment_currency,
            payment_format, is_laundering
        ) VALUES %s
        ON CONFLICT DO NOTHING
    """

    cur = conn.cursor()
    inserted = 0

    for start in range(0, total, BATCH_SIZE):
        batch = df.iloc[start : start + BATCH_SIZE]
        rows = [
            (
                row["Timestamp"],
                row["from_bank"],
                row["from_account"],
                row["to_bank"],
                row["to_account"],
                float(row["amount_received"]),
                row["receiving_currency"],
                float(row["amount_paid"]),
                row["payment_currency"],
                row["payment_format"],
                int(row["is_laundering"]),
            )
            for _, row in batch.iterrows()
        ]
        execute_values(cur, insert_sql, rows)
        conn.commit()
        inserted += len(rows)
        pct = (inserted / total) * 100
        print(f"  inserted {inserted:>12,} / {total:,}  ({pct:>5.1f}%)")

    cur.close()
    print(f"[INFO] Transactions load complete — {inserted:,} rows")
    return inserted


def load_token_map(conn) -> int:
    """
    Loads the token_map parquet into aml.token_map.
    Uses execute_values() for bulk insert.
    Returns total rows inserted.
    """
    print(f"[INFO] Loading {TOKEN_FILE.name} into aml.token_map ...")
    df = pd.read_parquet(TOKEN_FILE)
    total = len(df)

    insert_sql = """
        INSERT INTO aml.token_map (token, original_id, column_name)
        VALUES %s
        ON CONFLICT DO NOTHING
    """

    cur = conn.cursor()
    rows = [
        (row["token"], row["original_id"], row["column_name"])
        for _, row in df.iterrows()
    ]
    execute_values(cur, insert_sql, rows, page_size=10_000)
    conn.commit()
    cur.close()
    print(f"[INFO] Token map load complete — {total:,} rows")
    return total


def verify_load(conn) -> None:
    """
    Runs row count checks on all loaded tables.
    Prints counts so you can confirm data landed correctly.
    """
    cur = conn.cursor()
    tables = [
        "aml.transactions",
        "aml.token_map",
        "aml.alerts",
        "aml.audit_log",
    ]
    print("\n[INFO] Row counts after load:")
    for table in tables:
        cur.execute(f"SELECT COUNT(*) FROM {table}")
        count = cur.fetchone()[0]
        print(f"  {table:<30} {count:>15,}")

    # Check laundering label distribution
    cur.execute("""
        SELECT is_laundering, COUNT(*) as cnt
        FROM aml.transactions
        GROUP BY is_laundering
        ORDER BY is_laundering
    """)
    print("\n[INFO] Laundering label distribution in DB:")
    for row in cur.fetchall():
        label = "clean" if row[0] == 0 else "laundering"
        print(f"  {label:<15} {row[1]:>15,}")

    cur.close()


def run_setup() -> None:
    """
    Master orchestrator for Phase 3 DB setup:

    Step 1: create_database()     — create aml_db
    Step 2: run_sql_file()        — create schema (tables, types)
    Step 3: load_transactions()   — bulk load 19M rows
    Step 4: load_token_map()      — load 2.1M token mappings
    Step 5: run_sql_file()        — create indexes (post-load)
    Step 6: verify_load()         — row count checks
    """
    load_dotenv(ENV_FILE)
    db_name = os.getenv("DB_NAME", "aml_db")

    print("=" * 60)
    print("  AML TRIAGE — PHASE 3: DATABASE SETUP")
    print("=" * 60)

    # Step 1 — Create database
    create_database()

    # Steps 2-6 — Connect to aml_db
    conn = get_connection(dbname=db_name)

    try:
        # Step 2 — Schema
        run_sql_file(SCHEMA_FILE, conn)

        # Step 3 — Load transactions
        load_transactions(conn)

        # Step 4 — Load token map
        load_token_map(conn)

        # Step 5 — Indexes (built after load for speed)
        run_sql_file(INDEX_FILE, conn)

        # Step 6 — Verify
        verify_load(conn)

    finally:
        conn.close()

    print("\n" + "=" * 60)
    print("  PHASE 3 DATABASE SETUP COMPLETE")
    print("=" * 60)


if __name__ == "__main__":
    import sys
    try:
        run_setup()
    except Exception as e:
        print(f"[ERROR] {e}")
        sys.exit(1)
