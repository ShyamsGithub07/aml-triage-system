"""
Phase 7 — Dashboard Data Exporter
=====================================
Exports all data Power BI needs as CSVs into dashboard/data/.

Exports produced:
    alerts_dashboard.csv       — alert records with all scores
    transactions_summary.csv   — aggregated transaction stats
    alert_typology.csv         — rule flag breakdown
    daily_alert_volume.csv     — alerts over time
    score_distribution.csv     — score band histogram
    top_accounts.csv           — highest risk accounts
    sar_metrics.csv            — status / SAR conversion stats
"""

import os
import pandas as pd
from sqlalchemy import create_engine, text
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR   = Path(__file__).parent.parent
OUTPUT_DIR = Path(__file__).parent / "data"
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
load_dotenv(BASE_DIR / ".env")


def get_engine():
    """SQLAlchemy engine — required by pandas read_sql."""
    host = os.getenv("DB_HOST",     "localhost")
    port = os.getenv("DB_PORT",     "5432")
    db   = os.getenv("DB_NAME",     "aml_db")
    user = os.getenv("DB_USER",     "aml_user")
    pwd  = os.getenv("DB_PASSWORD", "changeme")
    return create_engine(
        f"postgresql+psycopg2://{user}:{pwd}@{host}:{port}/{db}"
    )


def _sql(engine, query: str) -> pd.DataFrame:
    """Helper — runs a SQL string via SQLAlchemy engine."""
    with engine.connect() as conn:
        return pd.read_sql(text(query), conn)


# ─────────────────────────────────────────────────────────────────

def export_alerts(engine) -> None:
    """
    Full alert table joined with transaction context.
    Primary table for all 4 dashboard pages.
    """
    df = _sql(engine, """
        SELECT
            a.alert_id,
            a.combined_score,
            a.anomaly_score,
            a.graph_score,
            a.rule_flags,
            a.llm_narrative,
            a.cluster_id,
            a.status,
            a.created_at::date  AS alert_date,
            a.updated_at,
            CASE
                WHEN a.combined_score >= 0.7 THEN 'HIGH'
                WHEN a.combined_score >= 0.4 THEN 'MEDIUM'
                ELSE 'LOW'
            END                 AS risk_level,
            COALESCE(array_length(a.rule_flags, 1), 0)
                                AS rule_count,
            t.txn_timestamp::date AS txn_date,
            t.from_account,
            t.to_account,
            t.amount_paid,
            t.payment_format,
            t.payment_currency,
            t.is_laundering
        FROM aml.alerts a
        LEFT JOIN aml.transactions t ON a.txn_id = t.txn_id
        ORDER BY a.combined_score DESC
    """)

    # Flatten list → pipe-separated string (Power BI can't handle lists)
    df["rule_flags_str"] = df["rule_flags"].apply(
        lambda x: " | ".join(x) if isinstance(x, list) and x else "NONE"
    )
    df = df.drop(columns=["rule_flags"])
    df.to_csv(OUTPUT_DIR / "alerts_dashboard.csv", index=False)
    print(f"  alerts_dashboard.csv         {len(df):>8,} rows")


def export_transactions_summary(engine) -> None:
    """
    Daily transaction aggregates by format and currency.
    Used for volume trend charts on Executive Overview page.
    """
    df = _sql(engine, """
        SELECT
            txn_timestamp::date  AS txn_date,
            payment_format,
            payment_currency,
            COUNT(*)             AS txn_count,
            SUM(amount_paid)     AS total_volume,
            AVG(amount_paid)     AS avg_amount,
            SUM(is_laundering)   AS confirmed_laundering
        FROM aml.transactions
        GROUP BY txn_timestamp::date, payment_format, payment_currency
        ORDER BY txn_date, payment_format
    """)
    df.to_csv(OUTPUT_DIR / "transactions_summary.csv", index=False)
    print(f"  transactions_summary.csv     {len(df):>8,} rows")


def export_typology(engine) -> None:
    """
    Alert count per BSA rule code.
    Reads directly from alerts parquet since rule_flags
    are stored there (DB has empty arrays from merge issue).
    """
    alerts_parquet = BASE_DIR / "data" / "processed" / "alerts.parquet"
    df_raw = pd.read_parquet(alerts_parquet)

    # Normalise numpy arrays and lists → Python lists
    df_raw["rule_flags"] = df_raw["rule_flags"].apply(
        lambda x: list(x) if hasattr(x, '__iter__') and not isinstance(x, str) else []
    )
    exploded = df_raw.explode("rule_flags").dropna(subset=["rule_flags"])
    exploded = exploded[exploded["rule_flags"].astype(str).str.strip() != ""]

    df = (
        exploded.groupby("rule_flags")
        .agg(
            alert_count   = ("combined_score", "count"),
            avg_score     = ("combined_score", "mean")
        )
        .reset_index()
        .rename(columns={"rule_flags": "rule_code"})
        .sort_values("alert_count", ascending=False)
    )

    rule_names = {
        "R01_STRUCTURING":    "Structuring",
        "R02_LARGE_CASH":     "Large Cash",
        "R03_RAPID_INOUT":    "Rapid In-Out",
        "R04_ROUND_NUMBERS":  "Round Numbers",
        "R05_CROSS_CURRENCY": "Cross-Currency",
        "R06_HIGH_VELOCITY":  "High Velocity",
        "R07_HIGH_RISK_CCY":  "High-Risk Currency",
    }
    df["rule_name"] = df["rule_code"].map(rule_names).fillna(df["rule_code"])
    df.to_csv(OUTPUT_DIR / "alert_typology.csv", index=False)
    print(f"  alert_typology.csv           {len(df):>8,} rows")


def export_daily_volume(engine) -> None:
    """
    Daily alert counts split by risk level (HIGH/MEDIUM/LOW).
    Used for the Alert Volume Over Time line chart.
    """
    df = _sql(engine, """
        SELECT
            created_at::date  AS alert_date,
            CASE
                WHEN combined_score >= 0.7 THEN 'HIGH'
                WHEN combined_score >= 0.4 THEN 'MEDIUM'
                ELSE 'LOW'
            END               AS risk_level,
            COUNT(*)          AS alert_count,
            AVG(combined_score) AS avg_score
        FROM aml.alerts
        GROUP BY created_at::date, risk_level
        ORDER BY alert_date, risk_level
    """)
    df.to_csv(OUTPUT_DIR / "daily_alert_volume.csv", index=False)
    print(f"  daily_alert_volume.csv       {len(df):>8,} rows")


def export_score_distribution(engine) -> None:
    """
    Histogram of combined scores in 0.1 bands.
    Used for Model Performance page score distribution chart.
    """
    df = _sql(engine, """
        SELECT
            ROUND(combined_score::numeric, 1) AS score_band,
            COUNT(*)                          AS alert_count,
            SUM(CASE WHEN t.is_laundering = 1 THEN 1 ELSE 0 END)
                                              AS confirmed_laundering
        FROM aml.alerts a
        LEFT JOIN aml.transactions t ON a.txn_id = t.txn_id
        GROUP BY ROUND(combined_score::numeric, 1)
        ORDER BY score_band
    """)
    df.to_csv(OUTPUT_DIR / "score_distribution.csv", index=False)
    print(f"  score_distribution.csv       {len(df):>8,} rows")


def export_top_accounts(engine) -> None:
    """
    Top 100 highest-risk accounts.
    Used for the Network Graph page account selector.
    """
    df = _sql(engine, """
        SELECT
            t.from_account,
            COUNT(DISTINCT a.alert_id)   AS alert_count,
            MAX(a.combined_score)        AS max_score,
            AVG(a.combined_score)        AS avg_score,
            MAX(a.graph_score)           AS max_graph_score,
            MAX(a.cluster_id)            AS cluster_id,
            SUM(t.amount_paid)           AS total_volume,
            COUNT(DISTINCT t.to_account) AS unique_counterparties
        FROM aml.alerts a
        JOIN aml.transactions t ON a.txn_id = t.txn_id
        GROUP BY t.from_account
        ORDER BY max_score DESC
        LIMIT 100
    """)
    df.to_csv(OUTPUT_DIR / "top_accounts.csv", index=False)
    print(f"  top_accounts.csv             {len(df):>8,} rows")


def export_sar_metrics(engine) -> None:
    """
    SAR conversion rate and case aging.
    Used for KPI cards on Executive Overview page.
    """
    df = _sql(engine, """
        SELECT
            status,
            COUNT(*)                            AS count,
            ROUND(COUNT(*) * 100.0
                / SUM(COUNT(*)) OVER (), 2)     AS pct,
            AVG(combined_score)                 AS avg_score,
            AVG(EXTRACT(EPOCH FROM
                (updated_at - created_at)) / 3600)
                                                AS avg_hours_to_resolve
        FROM aml.alerts
        GROUP BY status
        ORDER BY count DESC
    """)
    df.to_csv(OUTPUT_DIR / "sar_metrics.csv", index=False)
    print(f"  sar_metrics.csv              {len(df):>8,} rows")


def run_export() -> None:
    """Orchestrates all 7 exports."""
    print("=" * 60)
    print("  AML TRIAGE — PHASE 7: DASHBOARD DATA EXPORT")
    print("=" * 60)
    print(f"  Output: {OUTPUT_DIR}\n")

    engine = get_engine()
    export_alerts(engine)
    export_transactions_summary(engine)
    export_typology(engine)
    export_daily_volume(engine)
    export_score_distribution(engine)
    export_top_accounts(engine)
    export_sar_metrics(engine)
    engine.dispose()

    print(f"\n  All CSVs saved to dashboard/data/")
    print("=" * 60)


if __name__ == "__main__":
    run_export()
