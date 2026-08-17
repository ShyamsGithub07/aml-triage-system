"""
Phase 4 — Layer 2A: Isolation Forest Anomaly Detector
=======================================================
Trains an Isolation Forest on transaction features and
returns an anomaly score (0.0 → 1.0) per transaction.

Why Isolation Forest?
    We don't have labelled training data in a real AML system —
    we can't train a supervised classifier on "definitely fraud"
    because most fraud is unknown. Isolation Forest is an
    UNSUPERVISED anomaly detector: it learns what "normal" looks
    like and scores transactions by how different they are.

How Isolation Forest works:
    1. Randomly select a feature and a split value
    2. Keep splitting until each transaction is isolated
    3. Transactions that get isolated quickly (few splits needed)
       are anomalies — they're far from the crowd
    4. Anomaly score = how few splits were needed (higher = more anomalous)

contamination=0.001:
    We tell the model "roughly 0.1% of transactions are anomalies"
    — this matches our actual fraud rate from Phase 1 (0.102%).

Features used:
    - amount_paid          (raw transaction amount)
    - amount_received      (received amount — diff from paid = fee/exchange)
    - amount_delta         (difference between paid and received)
    - hour_of_day          (time-based pattern — 3am transfers are unusual)
    - day_of_week          (weekend high-volume is suspicious)
    - is_cash              (cash = harder to trace)
    - is_cross_currency    (currency mismatch = layering signal)
    - is_high_risk_ccy     (privacy coin = high risk)

Functions:
    AMLModel.build_features()   — engineers feature matrix from df
    AMLModel.train()            — fits Isolation Forest
    AMLModel.score()            — returns anomaly scores for all rows
    AMLModel.save_model()       — persists model to disk
    AMLModel.load_model()       — loads model from disk
    run_ml_scoring()            — end-to-end: load → train → score → save
"""

import pandas as pd
import numpy as np
import joblib
from pathlib import Path
from sklearn.ensemble import IsolationForest
from sklearn.preprocessing import LabelEncoder

# ── Paths ───────────────────────────────────────────────────────────
BASE_DIR    = Path(__file__).parent.parent
DATA_FILE   = BASE_DIR / "data" / "processed" / "transactions_sample.parquet"
MODEL_DIR   = BASE_DIR / "ml" / "models"
MODEL_DIR.mkdir(parents=True, exist_ok=True)
MODEL_FILE  = MODEL_DIR / "isolation_forest.joblib"
SCORES_FILE = BASE_DIR / "data" / "processed" / "ml_scores.parquet"

# Mirrors the high-risk sets from rule_engine.py
HIGH_RISK_CURRENCIES = {"Bitcoin", "Ethereum", "Monero", "Zcash"}
CASH_FORMATS         = {"Cash", "Bitcoin"}


class AMLModel:
    """
    Wraps the Isolation Forest model with AML-specific feature
    engineering and scoring logic.

    Usage:
        model = AMLModel()
        model.train()
        scores_df = model.score()
    """

    def __init__(self, data_path: Path = DATA_FILE):
        """
        Loads the pseudonymized transaction parquet.
        """
        print("[AMLModel] Loading transaction data ...")
        self.df = pd.read_parquet(data_path)
        self.model = None
        print(f"[AMLModel] Loaded {len(self.df):,} transactions")
        # Normalise column name
        if "Timestamp" in self.df.columns and "txn_timestamp" not in self.df.columns:
            self.df = self.df.rename(columns={"Timestamp": "txn_timestamp"})


    def build_features(self) -> pd.DataFrame:
        """
        Engineers the feature matrix for Isolation Forest.

        Why we engineer features rather than use raw data:
            Isolation Forest works on numeric data only.
            Raw columns like 'payment_format' (string) need
            encoding. Time needs decomposition.

        Features:
            amount_paid         — raw amount (float)
            amount_received     — received amount (float)
            amount_delta        — paid - received (exchange fee signal)
            log_amount          — log(amount_paid+1) — compresses outliers
            hour_of_day         — 0-23 (night transactions are suspicious)
            day_of_week         — 0-6  (weekend patterns)
            is_cash             — 1 if Cash or Bitcoin format
            is_cross_currency   — 1 if payment != receiving currency
            is_high_risk_ccy    — 1 if privacy coin / crypto

        Returns:
            DataFrame with only numeric feature columns,
            index aligned with self.df.
        """
        print("[AMLModel] Engineering features ...")
        feat = pd.DataFrame(index=self.df.index)

        # ── Amount features ───────────────────────────────────────
        feat["amount_paid"]      = self.df["amount_paid"]
        feat["amount_received"]  = self.df["amount_received"]
        feat["amount_delta"]     = (
            self.df["amount_paid"] - self.df["amount_received"]
        ).abs()
        # Log transform — reduces the influence of extreme outliers
        # without removing them. log(1,000,000) = 13.8, log(100) = 4.6
        feat["log_amount"]       = np.log1p(self.df["amount_paid"])

        # ── Time features ─────────────────────────────────────────
        # Transactions at 2-4am are statistically anomalous
        feat["hour_of_day"]  = self.df["txn_timestamp"].dt.hour
        feat["day_of_week"]  = self.df["txn_timestamp"].dt.dayofweek

        # ── Binary flags ──────────────────────────────────────────
        feat["is_cash"] = (
            self.df["payment_format"].isin(CASH_FORMATS)
        ).astype(int)

        feat["is_cross_currency"] = (
            self.df["payment_currency"] != self.df["receiving_currency"]
        ).astype(int)

        feat["is_high_risk_ccy"] = (
            self.df["payment_currency"].isin(HIGH_RISK_CURRENCIES)
        ).astype(int)

        print(f"[AMLModel] Feature matrix: {feat.shape[0]:,} rows × "
              f"{feat.shape[1]} features")
        print(f"  Features: {list(feat.columns)}")

        return feat


    def train(self, sample_size: int = 500_000) -> None:
        """
        Fits the Isolation Forest on a sample of the data.

        Why sample?
            Training on 19M rows would take ~30 minutes and uses
            excessive RAM. Isolation Forest generalises well from
            a representative sample. 500k rows is enough to learn
            "normal" transaction behaviour.

        contamination=0.001:
            Tells the model to treat the bottom 0.1% of scores
            as anomalies — matching our known fraud rate.

        n_estimators=200:
            200 isolation trees. More trees = more stable scores
            but slower. 200 is the production-quality sweet spot.

        random_state=42:
            Fixed seed for reproducibility — model retraining
            in CI/CD produces identical results.
        """
        print(f"\n[AMLModel] Training Isolation Forest ...")
        print(f"  Sample size: {sample_size:,} rows")

        features = self.build_features()

        # Sample for training
        if len(features) > sample_size:
            train_sample = features.sample(
                n=sample_size, random_state=42
            )
        else:
            train_sample = features

        self.model = IsolationForest(
            n_estimators=200,
            contamination=0.001,   # 0.1% fraud rate
            max_samples="auto",
            random_state=42,
            n_jobs=-1              # use all CPU cores
        )

        self.model.fit(train_sample)
        print("[AMLModel] Training complete")


    def score(self) -> pd.DataFrame:
        """
        Scores ALL 19M transactions using the trained model.

        IsolationForest.decision_function():
            Returns raw scores where MORE NEGATIVE = more anomalous.
            We invert and normalise to 0.0→1.0 where
            1.0 = most anomalous (highest risk).

        Normalisation formula:
            raw scores range roughly -0.5 to +0.5
            anomaly_score = 1 - (raw_score - min) / (max - min)
            → 1.0 for the most anomalous, 0.0 for the most normal

        Returns:
            DataFrame with columns:
                txn_timestamp, from_account, to_account,
                amount_paid, is_laundering,
                anomaly_score (0.0→1.0, higher = more suspicious)
        """
        if self.model is None:
            raise RuntimeError("Model not trained. Call train() first.")

        print("\n[AMLModel] Scoring all transactions ...")
        print("  This may take 2-3 minutes for 19M rows ...")

        features = self.build_features()

        # Score in batches to manage memory
        SCORE_BATCH = 500_000
        raw_scores  = np.zeros(len(features))

        for start in range(0, len(features), SCORE_BATCH):
            end = min(start + SCORE_BATCH, len(features))
            batch = features.iloc[start:end]
            raw_scores[start:end] = self.model.decision_function(batch)
            pct = (end / len(features)) * 100
            print(f"  scored {end:>12,} / {len(features):,}  ({pct:.1f}%)")

        # Normalise: invert so high score = high risk
        min_s = raw_scores.min()
        max_s = raw_scores.max()
        anomaly_scores = 1 - (raw_scores - min_s) / (max_s - min_s)

        # Build output DataFrame
        scores_df = self.df[[
            "txn_timestamp", "from_account", "to_account",
            "amount_paid", "is_laundering"
        ]].copy()
        scores_df["anomaly_score"] = anomaly_scores

        # Summary stats
        high_risk = (anomaly_scores > 0.7).sum()
        print(f"\n[AMLModel] Scoring complete:")
        print(f"  Score range:     {anomaly_scores.min():.4f} → "
              f"{anomaly_scores.max():.4f}")
        print(f"  Mean score:      {anomaly_scores.mean():.4f}")
        print(f"  High risk (>0.7): {high_risk:,}  "
              f"({high_risk/len(scores_df)*100:.3f}%)")

        return scores_df


    def save_model(self) -> None:
        """
        Persists the trained model to disk using joblib.
        joblib is the standard for sklearn models — handles
        numpy arrays more efficiently than pickle.
        """
        if self.model is None:
            raise RuntimeError("No model to save. Call train() first.")
        joblib.dump(self.model, MODEL_FILE)
        print(f"[AMLModel] Model saved → {MODEL_FILE}")


    def load_model(self) -> None:
        """
        Loads a previously trained model from disk.
        Used by the FastAPI scoring endpoint (Phase 6) so the
        model doesn't retrain on every API call.
        """
        if not MODEL_FILE.exists():
            raise FileNotFoundError(
                f"[ERROR] No trained model at {MODEL_FILE}\n"
                "Run run_ml_scoring() first."
            )
        self.model = joblib.load(MODEL_FILE)
        print(f"[AMLModel] Model loaded from {MODEL_FILE}")


def run_ml_scoring() -> pd.DataFrame:
    """
    End-to-end ML pipeline:
        1. Load data
        2. Train Isolation Forest on 500k sample
        3. Score all 19M transactions
        4. Save model to disk
        5. Save scores to parquet for downstream use

    Returns the scores DataFrame.
    """
    print("=" * 60)
    print("  AML TRIAGE — PHASE 4 LAYER 2A: ML SCORING")
    print("=" * 60)

    model = AMLModel()
    model.train(sample_size=500_000)
    scores_df = model.score()
    model.save_model()

    # Save scores to parquet for graph engine + orchestrator
    import pyarrow as pa
    import pyarrow.parquet as pq
    table = pa.Table.from_pandas(scores_df, preserve_index=False)
    pq.write_table(table, SCORES_FILE, compression="snappy")
    size_mb = SCORES_FILE.stat().st_size / (1024 * 1024)
    print(f"[AMLModel] Scores saved → {SCORES_FILE.name} ({size_mb:.1f} MB)")

    print("=" * 60)
    print("  ML SCORING COMPLETE")
    print("=" * 60)

    return scores_df


if __name__ == "__main__":
    run_ml_scoring()
