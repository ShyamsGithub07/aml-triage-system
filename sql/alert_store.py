"""
Phase 5 — Alert Store
======================
Creates the PostgreSQL database, runs the schema, bulk-loads
pseudonymized transactions + token map, then loads alert records
from the detection engine output (Phase 4).

Why a dedicated alert store?
    The detection engine outputs a parquet file. For the API
    (Phase 6) and dashboard (Phase 7) to query alerts efficiently,
    they need to live in a relational database with proper indexes,
    not a flat file. PostgreSQL gives us:
        - Fast filtered queries (status, score, date range)
        - ACID transactions (safe concurrent analyst updates)
        - Audit log writes on every status change
        - Foreign key integrity (alert → transaction)

What this file does:
    Step 1: create_db_and_schema()    — create aml_db + all tables
    Step 2: load_transactions()       — bulk load 500k transactions
    Step 3: load_token_map()          — load 2.1M token mappings
    Step 4: create_indexes()          — build all indexes post-load
    Step 5: load_alerts()             — insert 4,559 alert records
    Step 6: verify_all()              — row count + sample checks
    Step 7: log_detection_run()       — write to detection_runs table

Functions:
    get_conn()               — psycopg2 connection from .env
    create_db_and_schema()   — create database + run schema SQL
    load_transactions()      — bulk insert transactions
    load_token_map()         — bulk insert token map
    create_indexes()         — run index SQL post-load
    load_alerts()            — insert alert records with UUID keys
    verify_all()             — row count checks on all tables
    log_detection_run()      — audit entry in detection_runs table
    run_alert_store()        — orchestrates all steps
"""

import os
import uuid
import json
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

TRANS_FILE    = BASE_DIR / "data" / "processed" / "transactions_sample.parquet"
TOKEN_FILE    = BASE_DIR / "data" / "processed" / "token_map.parquet"
ALERTS_FILE   = BASE_DIR / "data" / "processed" / "alerts.parquet"

BATCH_SIZE    = 50_000


def get_conn(dbname: str = None):
    """
    Opens a psycopg2 connection using .env credentials.
    If dbname is None, connects to 'postgres' (used for DB creation).
    """
    load_dotenv(ENV_FILE)
    return psycopg2.connect(
        host    = os.getenv("DB_HOST",     "localhost"),
        port    = int(os.getenv("DB_PORT", "5432")),
        dbname  = dbname or "postgres",
        user    = os.getenv("DB_USER",     os.getenv("USER", "harish")),
        password= os.getenv("DB_PASSWORD", ""),
    )


def create_db_and_schema() -> None:
    """
    Creates aml_db if it doesn't exist, then runs the schema SQL.

    Why connect to 'postgres' first?
        PostgreSQL won't let you CREATE DATABASE while connected
        to the target database. We connect to the default 'postgres'
        DB, create aml_db, then reconnect to run the schema.
    """
    load_dotenv(ENV_FILE)
    db_name = os.getenv("DB_NAME", "aml_db")

    # Step 1 — Create database
    conn = get_conn(dbname="postgres")
    conn.autocommit = True
    cur = conn.cursor()
    cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (db_name,))
    if not cur.fetchone():
        cur.execute(
            sql.SQL("CREATE DATABASE {}").format(sql.Identifier(db_name))
        )
        print(f"[AlertStore] Database '{db_name}' created")
    else:
        print(f"[AlertStore] Database '{db_name}' already exists")
    cur.close()
    conn.close()

    # Step 2 — Run schema SQL
    conn = get_conn(dbname=db_name)
    with open(SCHEMA_FILE, "r") as f:
        schema_sql = f.read()
    cur = conn.cursor()
    cur.execute(schema_sql)
    conn.commit()
    cur.close()
    conn.close()
    print(f"[AlertStore] Schema created (tables, types, constraints)")


def load_transactions(conn) -> int:
    """
    Bulk-loads pseudonymized transactions into aml.transactions.

    Uses execute_values() for fast multi-row INSERT — much faster
    than individual INSERT statements. ON CONFLICT DO NOTHING
    makes reruns safe (idempotent).

    Returns total rows inserted.
    """
    print(f"\n[AlertStore] Loading transactions ...")
    df = pd.read_parquet(TRANS_FILE)

    # Normalise column name
    if "Timestamp" in df.columns:
        df = df.rename(columns={"Timestamp": "txn_timestamp"})

    total = len(df)
    print(f"  {total:,} rows to insert")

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
        batch = df.iloc[start: start + BATCH_SIZE]
        rows = [
            (
                row["txn_timestamp"],
                str(row["from_bank"]),
                str(row["from_account"]),
                str(row["to_bank"]),
                str(row["to_account"]),
                float(row["amount_received"]),
                str(row["receiving_currency"]),
                float(row["amount_paid"]),
                str(row["payment_currency"]),
                str(row["payment_format"]),
                int(row["is_laundering"]),
            )
            for _, row in batch.iterrows()
        ]
        execute_values(cur, insert_sql, rows)
        conn.commit()
        inserted += len(rows)
        pct = (inserted / total) * 100
        print(f"  {inserted:>10,} / {total:,}  ({pct:.1f}%)")

    cur.close()
    print(f"[AlertStore] Transactions loaded: {inserted:,}")
    return inserted


def load_token_map(conn) -> int:
    """
    Loads the token map into aml.token_map.
    DBA-access-only table — never queried by API or dashboard.
    ON CONFLICT DO NOTHING for idempotent reruns.
    """
    print(f"\n[AlertStore] Loading token map ...")
    df = pd.read_parquet(TOKEN_FILE)
    total = len(df)

    insert_sql = """
        INSERT INTO aml.token_map (token, original_id, column_name)
        VALUES %s
        ON CONFLICT DO NOTHING
    """

    cur = conn.cursor()
    rows = [
        (str(row["token"]), str(row["original_id"]), str(row["column_name"]))
        for _, row in df.iterrows()
    ]
    # Load in one batch — token map is small enough
    execute_values(cur, insert_sql, rows, page_size=10_000)
    conn.commit()
    cur.close()
    print(f"[AlertStore] Token map loaded: {total:,} tokens")
    return total


def create_indexes(conn) -> None:
    """
    Runs the index SQL file after data is loaded.

    Why indexes after load, not before?
        PostgreSQL builds indexes much faster on a populated table
        than maintaining them row-by-row during INSERT.
        COPY / execute_values + post-load ANALYZE is the
        production-standard bulk loading pattern.
    """
    print(f"\n[AlertStore] Creating indexes ...")
    with open(INDEX_FILE, "r") as f:
        index_sql = f.read()
    cur = conn.cursor()
    cur.execute(index_sql)
    conn.commit()
    cur.close()
    print(f"[AlertStore] Indexes created and ANALYZE complete")


def load_alerts(conn) -> int:
    """
    Loads alert records from Phase 4 output into aml.alerts.

    Key steps:
        1. Map each alert's transaction data back to its txn_id
           (the BIGSERIAL primary key assigned during load)
        2. Convert rule_flags list → PostgreSQL TEXT array
        3. Generate a UUID alert_id for each record
        4. Insert with ON CONFLICT DO NOTHING for idempotency

    Why join back to get txn_id?
        The alerts parquet was created from the detection engine
        before the DB load, so it doesn't have txn_ids.
        We match on (txn_timestamp, from_account, amount_paid)
        to get the FK reference.
    """
    print(f"\n[AlertStore] Loading alerts ...")
    alerts_df = pd.read_parquet(ALERTS_FILE)

    # Normalise timestamp column
    if "txn_timestamp" not in alerts_df.columns and "Timestamp" in alerts_df.columns:
        alerts_df = alerts_df.rename(columns={"Timestamp": "txn_timestamp"})

    total = len(alerts_df)
    print(f"  {total:,} alert records to insert")

    # ── Build a lookup: (txn_timestamp_naive, from_account, amount_paid) → txn_id
    cur = conn.cursor()
    cur.execute("""
        SELECT txn_id,
               txn_timestamp::timestamp AS ts_naive,
               from_account,
               amount_paid
        FROM aml.transactions
    """)
    rows = cur.fetchall()
    # Use naive timestamp string (no timezone conversion)
    txn_lookup = {
        (str(r[1])[:19], str(r[2]), round(float(r[3]), 2)): r[0]
        for r in rows
    }
    print(f"  Transaction lookup built: {len(txn_lookup):,} entries")

    insert_sql = """
        INSERT INTO aml.alerts (
            alert_id, txn_id, rule_flags,
            anomaly_score, graph_score, combined_score,
            llm_narrative, cluster_id, status
        ) VALUES %s
        ON CONFLICT DO NOTHING
    """

    records = []
    skipped = 0

    for _, row in alerts_df.iterrows():
        # Look up txn_id
        key = (
            str(row["txn_timestamp"])[:19],
            str(row["from_account"]),
            round(float(row["amount_paid"]), 2)
        )
        txn_id = txn_lookup.get(key)
        if txn_id is None:
            skipped += 1
            continue

        # Convert rule_flags list to Python list (already is, but be safe)
        flags = row["rule_flags"]
        if not isinstance(flags, list):
            flags = []

        records.append((
            str(uuid.uuid4()),           # alert_id UUID
            txn_id,                      # FK → aml.transactions
            flags,                       # TEXT[] array
            float(row.get("anomaly_score",  0.0)),
            float(row.get("graph_score",    0.0)),
            float(row.get("combined_score", 0.0)),
            str(row.get("llm_narrative",    "")),
            int(row.get("community_id",     -1)),
            "open",                      # default status
        ))

    if skipped > 0:
        print(f"  [WARN] {skipped} alerts skipped (txn_id not found)")

    execute_values(cur, insert_sql, records)
    conn.commit()
    cur.close()

    inserted = len(records)
    print(f"[AlertStore] Alerts loaded: {inserted:,}")
    return inserted


def log_detection_run(conn, rows_processed: int, alerts_created: int) -> None:
    """
    Writes a record to aml.detection_runs for model governance.
    Captures when the pipeline ran, how many rows it processed,
    and how many alerts were created. Used for tracking model
    drift over time.
    """
    cur = conn.cursor()
    cur.execute("""
        INSERT INTO aml.detection_runs
            (rows_processed, alerts_created, model_version, run_notes)
        VALUES (%s, %s, %s, %s)
    """, (
        rows_processed,
        alerts_created,
        "1.0.0",
        "Phase 4 detection: IsolationForest v1 + NetworkX graph + 7 BSA rules"
    ))
    conn.commit()
    cur.close()
    print(f"[AlertStore] Detection run logged")


def verify_all(conn) -> None:
    """
    Runs row count and sample checks on all tables after load.
    Prints a summary table for confirmation.
    Also runs a sample query — top 5 alerts by combined score —
    to confirm the alert data looks correct end-to-end.
    """
    cur = conn.cursor()

    print("\n[AlertStore] ── Verification ──────────────────────────")

    # Row counts
    tables = [
        "aml.transactions",
        "aml.token_map",
        "aml.alerts",
        "aml.audit_log",
        "aml.detection_runs",
    ]
    for table in tables:
        cur.execute(f"SELECT COUNT(*) FROM {table}")
        count = cur.fetchone()[0]
        print(f"  {table:<30} {count:>12,} rows")

    # Laundering label distribution in transactions
    cur.execute("""
        SELECT is_laundering, COUNT(*) as cnt
        FROM aml.transactions
        GROUP BY is_laundering ORDER BY is_laundering
    """)
    print("\n  Laundering label distribution:")
    for row in cur.fetchall():
        label = "clean (0)" if row[0] == 0 else "laundering (1)"
        print(f"    {label:<20} {row[1]:>12,}")

    # Alert status distribution
    cur.execute("""
        SELECT status, COUNT(*) as cnt
        FROM aml.alerts
        GROUP BY status ORDER BY cnt DESC
    """)
    print("\n  Alert status distribution:")
    for row in cur.fetchall():
        print(f"    {row[0]:<25} {row[1]:>8,}")

    # Top 5 alerts by combined score
    cur.execute("""
        SELECT a.alert_id, a.combined_score,
               a.rule_flags, a.anomaly_score,
               a.graph_score, a.status
        FROM aml.alerts a
        ORDER BY a.combined_score DESC
        LIMIT 5
    """)
    print("\n  Top 5 alerts by combined score:")
    print(f"  {'alert_id':<36}  {'score':>6}  {'anomaly':>7}  "
          f"{'graph':>6}  {'rules'}")
    print("  " + "-" * 80)
    for row in cur.fetchall():
        print(f"  {row[0]}  {row[1]:>6.4f}  {row[3]:>7.4f}  "
              f"{row[4]:>6.4f}  {row[2]}")

    print("[AlertStore] ────────────────────────────────────────────")
    cur.close()


def run_alert_store() -> None:
    """
    Master orchestrator for Phase 5:

    Step 1: create_db_and_schema()  — DB + tables
    Step 2: load_transactions()     — 500k transactions
    Step 3: load_token_map()        — 2.1M tokens
    Step 4: create_indexes()        — 12 indexes
    Step 5: load_alerts()           — 4,559 alerts
    Step 6: log_detection_run()     — governance record
    Step 7: verify_all()            — confirmation checks
    """
    load_dotenv(ENV_FILE)
    db_name = os.getenv("DB_NAME", "aml_db")

    print("=" * 60)
    print("  AML TRIAGE — PHASE 5: ALERT STORE")
    print("=" * 60)

    # Step 1 — DB + schema
    create_db_and_schema()

    # Steps 2-7 — connect to aml_db
    conn = get_conn(dbname=db_name)
    try:
        # Step 2 — Transactions
        txn_count = load_transactions(conn)

        # Step 3 — Token map
        load_token_map(conn)

        # Step 4 — Indexes (post-load for speed)
        create_indexes(conn)

        # Step 5 — Alerts
        alert_count = load_alerts(conn)

        # Step 6 — Governance log
        log_detection_run(conn, txn_count, alert_count)

        # Step 7 — Verify
        verify_all(conn)

    finally:
        conn.close()

    print("\n" + "=" * 60)
    print("  PHASE 5 ALERT STORE COMPLETE")
    print("=" * 60)


if __name__ == "__main__":
    import sys
    try:
        run_alert_store()
    except Exception as e:
        import traceback
        traceback.print_exc()
        sys.exit(1)
