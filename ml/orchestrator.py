"""
Phase 4 — Detection Engine Orchestrator
=========================================
Combines all 4 layers into a single pipeline that produces
a final alert DataFrame ready for the database (Phase 5).

Combined score formula:
    combined_score = (
        0.35 × rule_score      +   # rules are auditable, high weight
        0.35 × anomaly_score   +   # ML catches what rules miss
        0.30 × graph_score         # graph confirms systemic patterns
    )

Alert threshold:
    combined_score >= 0.4 → create alert record

Functions:
    run_detection_pipeline()  — full pipeline
    _combine_scores()         — merges all scores per transaction
    _apply_threshold()        — filters to alerts only
    _save_alerts()            — writes alert parquet for Phase 5
"""

import pandas as pd
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
from pathlib import Path

from ml.rule_engine  import RuleEngine
from ml.ml_model     import AMLModel
from ml.graph_engine import GraphEngine
from ml.llm_narrator import LLMNarrator

# ── Paths ────────────────────────────────────────────────────────────
BASE_DIR      = Path(__file__).parent.parent
DATA_FILE     = BASE_DIR / "data" / "processed" / "transactions_sample.parquet"
ALERTS_FILE   = BASE_DIR / "data" / "processed" / "alerts.parquet"

# ── Scoring weights ───────────────────────────────────────────────────
WEIGHT_RULE   = 0.35
WEIGHT_ML     = 0.35
WEIGHT_GRAPH  = 0.30
ALERT_THRESHOLD = 0.40   # minimum combined score to create an alert


def _combine_scores(
    df: pd.DataFrame,
    rule_df: pd.DataFrame,
    ml_scores: pd.DataFrame,
    graph_scores: pd.DataFrame
) -> pd.DataFrame:
    """
    Joins rule flags, ML scores, and graph scores onto the
    full transaction DataFrame.

    Missing scores (transactions not flagged by rules, or accounts
    not in graph) are filled with 0.0.

    Returns DataFrame with all scores merged.
    """
    # Start with full transaction df
    combined = df.copy()

    # ── Merge rule scores ────────────────────────────────────────
    # rule_df contains only flagged transactions
    rule_cols = ["rule_flags", "rule_score"]
    rule_subset = rule_df[rule_cols].copy() if not rule_df.empty else pd.DataFrame()

    if not rule_subset.empty:
        combined = combined.join(rule_subset, how="left")
        combined["rule_flags"]  = combined["rule_flags"].apply(
            lambda x: x if isinstance(x, list) else []
        )
        combined["rule_score"]  = combined["rule_score"].fillna(0.0)
    else:
        combined["rule_flags"] = [[] for _ in range(len(combined))]
        combined["rule_score"] = 0.0

    # ── Merge ML scores ──────────────────────────────────────────
    # ml_scores has an anomaly_score per transaction (all rows)
    if not ml_scores.empty and "anomaly_score" in ml_scores.columns:
        combined["anomaly_score"] = ml_scores["anomaly_score"].values
    else:
        combined["anomaly_score"] = 0.0

    # ── Merge graph scores ────────────────────────────────────────
    # graph_scores is per ACCOUNT — join on from_account
    if not graph_scores.empty:
        graph_subset = graph_scores[[
            "account", "graph_score", "community_id", "in_cycle"
        ]].rename(columns={"account": "from_account"})

        combined = combined.merge(
            graph_subset,
            on="from_account",
            how="left"
        )
        combined["graph_score"]   = combined["graph_score"].fillna(0.0)
        combined["community_id"]  = combined["community_id"].fillna(-1).astype(int)
        combined["in_cycle"]      = combined["in_cycle"].fillna(0).astype(int)
    else:
        combined["graph_score"]  = 0.0
        combined["community_id"] = -1
        combined["in_cycle"]     = 0

    # ── Combined score ────────────────────────────────────────────
    combined["combined_score"] = (
        WEIGHT_RULE  * combined["rule_score"]   +
        WEIGHT_ML    * combined["anomaly_score"] +
        WEIGHT_GRAPH * combined["graph_score"]
    ).round(4)

    return combined


def _apply_threshold(combined: pd.DataFrame) -> pd.DataFrame:
    """
    Filters to transactions where combined_score >= ALERT_THRESHOLD.
    These become alert records in the database.
    """
    alerts = combined[
        combined["combined_score"] >= ALERT_THRESHOLD
    ].copy()

    print(f"\n[Orchestrator] Alert threshold: {ALERT_THRESHOLD}")
    print(f"  Total transactions:  {len(combined):,}")
    print(f"  Alerts generated:    {len(alerts):,}  "
          f"({len(alerts)/len(combined)*100:.3f}%)")

    # Score distribution of alerts
    bins = [0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0]
    labels = ["0.4-0.5", "0.5-0.6", "0.6-0.7",
              "0.7-0.8", "0.8-0.9", "0.9-1.0"]
    alerts["score_band"] = pd.cut(
        alerts["combined_score"], bins=bins, labels=labels
    )
    print("\n  Alert score distribution:")
    for band, count in alerts["score_band"].value_counts().sort_index().items():
        print(f"    {band}  →  {count:>8,}")

    alerts = alerts.drop(columns=["score_band"])
    return alerts


def _save_alerts(alerts: pd.DataFrame) -> Path:
    """
    Saves the alert DataFrame to parquet for Phase 5 DB load.
    """
    table = pa.Table.from_pandas(alerts, preserve_index=False)
    pq.write_table(table, ALERTS_FILE, compression="snappy")
    size_mb = ALERTS_FILE.stat().st_size / (1024 * 1024)
    print(f"\n[Orchestrator] Alerts saved → {ALERTS_FILE.name} ({size_mb:.2f} MB)")
    return ALERTS_FILE


def run_detection_pipeline(generate_narratives: bool = True) -> pd.DataFrame:
    """
    Full Phase 4 detection pipeline:

    Step 1: Load transactions
    Step 2: Run Rule Engine          → rule_flags, rule_score
    Step 3: Run Isolation Forest     → anomaly_score
    Step 4: Run Graph Engine         → graph_score, community_id
    Step 5: Combine scores           → combined_score
    Step 6: Apply threshold          → alerts only
    Step 7: Generate LLM narratives  → llm_narrative
    Step 8: Save alerts to parquet   → alerts.parquet

    Args:
        generate_narratives: if True, runs LLM narrative generation.
                             Set False for faster testing.

    Returns:
        DataFrame of alert records ready for database load.
    """
    print("=" * 60)
    print("  AML TRIAGE — PHASE 4: DETECTION ENGINE")
    print("=" * 60)

    # Step 1 — Load base data
    print("\n[Orchestrator] Loading transactions ...")
    df = pd.read_parquet(DATA_FILE)
    print(f"[Orchestrator] {len(df):,} transactions loaded")

    # Step 2 — Rule Engine
    rule_engine = RuleEngine()
    rule_df = rule_engine.run_all_rules()

    # Step 3 — ML Scoring
    ml_model = AMLModel()
    if (BASE_DIR / "ml" / "models" / "isolation_forest.joblib").exists():
        ml_model.load_model()
        # Score features on full dataset
        features = ml_model.build_features()
        import numpy as np
        raw = ml_model.model.decision_function(features)
        ml_scores = df[["txn_timestamp", "from_account"]].copy()
        min_s, max_s = raw.min(), raw.max()
        ml_scores["anomaly_score"] = 1 - (raw - min_s) / (max_s - min_s)
    else:
        print("[Orchestrator] No saved model — training now ...")
        ml_model.train()
        ml_scores = ml_model.score()
        ml_model.save_model()

    # Step 4 — Graph Engine
    graph_engine = GraphEngine()
    graph_engine.build_graph()
    graph_scores = graph_engine.score_accounts()

    # Step 5 — Combine
    print("\n[Orchestrator] Combining scores ...")
    combined = _combine_scores(df, rule_df, ml_scores, graph_scores)

    # Step 6 — Apply threshold
    alerts = _apply_threshold(combined)

    # Step 7 — Narratives (fallback only in non-LLM mode)
    if generate_narratives:
        narrator = LLMNarrator()
        alerts = narrator.batch_generate(alerts, max_alerts=500)
    else:
        # Use simple template fallback without instantiating LLM
        def _fallback(row):
            rules = row.get("rule_flags", [])
            if not isinstance(rules, list):
                rules = []
            rule_text = ", ".join(rules) if rules else "anomalous pattern"
            return (
                f"Transaction flagged for: {rule_text}. "
                f"Risk scores — anomaly: {row.get('anomaly_score', 0):.3f}, "
                f"graph: {row.get('graph_score', 0):.3f}, "
                f"combined: {row.get('combined_score', 0):.3f}. "
                f"Recommend investigator review."
            )
        alerts["llm_narrative"] = alerts.apply(_fallback, axis=1)

    # Step 8 — Save
    _save_alerts(alerts)

    print("\n" + "=" * 60)
    print("  PHASE 4 DETECTION ENGINE COMPLETE")
    print(f"  {len(alerts):,} alerts ready for database load (Phase 5)")
    print("=" * 60)

    return alerts


if __name__ == "__main__":
    # Set generate_narratives=False for a fast test run
    alerts = run_detection_pipeline(generate_narratives=False)
