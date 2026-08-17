"""
Phase 6 — Transaction Scoring Route
======================================
POST /api/v1/score

Accepts a transaction JSON, runs it through the rule engine
and ML model, and returns a risk score + narrative.

This simulates how a real AML monitoring engine integrates
with a core banking system — the bank POSTs each new
transaction and gets back a real-time risk assessment.

Why real-time scoring matters:
    Batch detection (what we did in Phase 4) runs overnight.
    Real-time scoring catches high-risk transactions before
    they clear — enabling holds and escalation in seconds.
"""

from fastapi   import APIRouter, HTTPException
from datetime  import datetime
from pathlib   import Path
import uuid
import sys

from api.database import get_conn, release_conn
from api.models   import TransactionIn, ScoreResponse

router = APIRouter(prefix="/api/v1", tags=["Scoring"])

# ── Lazy-load the ML model at first request (not at import) ────────
_ml_model = None

def _get_ml_model():
    """
    Loads the trained Isolation Forest model on first call.
    Lazy loading means the model is only read from disk once,
    then cached in memory for subsequent requests.
    """
    global _ml_model
    if _ml_model is None:
        sys.path.insert(0, str(Path(__file__).parent.parent.parent))
        from ml.ml_model import AMLModel
        _ml_model = AMLModel()
        _ml_model.load_model()
    return _ml_model


# ── BSA rule checks (lightweight, no DB needed) ────────────────────

HIGH_RISK_CURRENCIES = {"Bitcoin", "Ethereum", "Monero", "Zcash"}
CASH_FORMATS         = {"Cash", "Bitcoin"}
CTR_THRESHOLD        = 10_000
STRUCTURING_LIMIT    = 3_000

def _apply_rules(txn: TransactionIn) -> list:
    """
    Applies stateless BSA rules to a single transaction.
    Returns a list of rule codes that fired.

    These are the same rules as the batch engine (rule_engine.py)
    but applied to one transaction without needing the full DataFrame.
    Time-window rules (structuring, velocity) require DB history
    and are approximated here for real-time use.
    """
    flags = []

    # R02 — Large cash
    if txn.payment_format in CASH_FORMATS and txn.amount_paid >= CTR_THRESHOLD:
        flags.append("R02_LARGE_CASH")

    # R04 — Round numbers
    if txn.amount_paid > 1_000 and txn.amount_paid % 1_000 == 0:
        flags.append("R04_ROUND_NUMBERS")

    # R05 — Cross-currency
    if txn.payment_currency != txn.receiving_currency:
        flags.append("R05_CROSS_CURRENCY")

    # R07 — High-risk currency
    if txn.payment_currency in HIGH_RISK_CURRENCIES:
        flags.append("R07_HIGH_RISK_CCY")

    # R01 — Structuring (approximation: flag sub-threshold cash)
    if txn.payment_format in CASH_FORMATS and txn.amount_paid < STRUCTURING_LIMIT:
        flags.append("R01_STRUCTURING")

    return flags


def _risk_level(score: float) -> str:
    """Maps combined score to human-readable risk level."""
    if score >= 0.7:   return "HIGH"
    if score >= 0.4:   return "MEDIUM"
    return "LOW"


def _build_narrative(txn: TransactionIn, flags: list,
                     anomaly: float, combined: float) -> str:
    """
    Generates a simple template narrative for the scoring response.
    In the batch pipeline this is done by Llama3 — here we use
    a template for low-latency real-time response.
    """
    rule_descriptions = {
        "R01_STRUCTURING":    "sub-threshold cash transfer (structuring risk)",
        "R02_LARGE_CASH":     "large cash transaction above CTR threshold",
        "R04_ROUND_NUMBERS":  "suspiciously round transaction amount",
        "R05_CROSS_CURRENCY": "cross-currency payment (layering risk)",
        "R07_HIGH_RISK_CCY":  "high-risk/privacy currency used",
    }
    if not flags:
        return (f"No BSA rules triggered. ML anomaly score: "
                f"{anomaly:.3f}. Combined risk: {combined:.3f}.")

    flag_text = "; ".join(rule_descriptions.get(f, f) for f in flags)
    return (
        f"Transaction flagged for: {flag_text}. "
        f"Amount: ${txn.amount_paid:,.2f} via {txn.payment_format}. "
        f"ML anomaly score: {anomaly:.3f}. "
        f"Combined risk score: {combined:.3f} ({_risk_level(combined)} risk). "
        f"Recommend {'SAR review' if combined >= 0.7 else 'investigator review'}."
    )


@router.post("/score", response_model=ScoreResponse)
def score_transaction(txn: TransactionIn):
    """
    Scores a single transaction and returns a risk assessment.

    Pipeline:
        1. Apply stateless BSA rules     → rule_flags, rule_score
        2. ML model anomaly score        → anomaly_score
        3. Combined score                → weighted average
        4. If combined >= 0.4 → write alert to DB
        5. Generate narrative
        6. Return ScoreResponse
    """
    try:
        # Step 1 — Rules
        rule_flags  = _apply_rules(txn)
        rule_score  = len(rule_flags) / 7.0   # 7 total rules

        # Step 2 — ML scoring
        import pandas as pd
        import numpy as np

        model = _get_ml_model()
        feat_row = pd.DataFrame([{
            "amount_paid":       txn.amount_paid,
            "amount_received":   txn.amount_received,
            "amount_delta":      abs(txn.amount_paid - txn.amount_received),
            "log_amount":        np.log1p(txn.amount_paid),
            "hour_of_day":       (txn.txn_timestamp or datetime.now()).hour,
            "day_of_week":       (txn.txn_timestamp or datetime.now()).weekday(),
            "is_cash":           int(txn.payment_format in CASH_FORMATS),
            "is_cross_currency": int(txn.payment_currency != txn.receiving_currency),
            "is_high_risk_ccy":  int(txn.payment_currency in HIGH_RISK_CURRENCIES),
        }])

        raw_score    = model.model.decision_function(feat_row)[0]
        # Normalise: more negative raw = more anomalous = higher score
        # Using fixed range from training (-0.5 to +0.5 approx)
        anomaly_score = max(0.0, min(1.0, (0.5 - raw_score)))

        # Step 3 — Combined score (no graph score for real-time)
        combined_score = round(
            0.40 * rule_score + 0.60 * anomaly_score, 4
        )

        # Step 4 — Create alert if above threshold
        alert_id      = None
        alert_created = False

        if combined_score >= 0.4:
            alert_id      = str(uuid.uuid4())
            alert_created = _write_alert(
                alert_id, txn, rule_flags,
                anomaly_score, combined_score
            )

        # Step 5 — Narrative
        narrative = _build_narrative(
            txn, rule_flags, anomaly_score, combined_score
        )

        return ScoreResponse(
            risk_score    = combined_score,
            risk_level    = _risk_level(combined_score),
            rule_flags    = rule_flags,
            anomaly_score = anomaly_score,
            alert_created = alert_created,
            alert_id      = alert_id if alert_created else None,
            narrative     = narrative,
        )

    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


def _write_alert(
    alert_id: str,
    txn: TransactionIn,
    rule_flags: list,
    anomaly_score: float,
    combined_score: float
) -> bool:
    """
    Writes a new alert record to aml.alerts.
    First inserts the transaction into aml.transactions,
    then creates the alert with the FK reference.
    Returns True if written successfully.
    """
    conn = get_conn()
    try:
        cur = conn.cursor()

        # Insert transaction
        cur.execute("""
            INSERT INTO aml.transactions (
                txn_timestamp, from_bank, from_account,
                to_bank, to_account,
                amount_received, receiving_currency,
                amount_paid, payment_currency,
                payment_format, is_laundering
            ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            RETURNING txn_id
        """, (
            txn.txn_timestamp or datetime.now(),
            txn.from_bank, txn.from_account,
            txn.to_bank,   txn.to_account,
            txn.amount_received, txn.receiving_currency,
            txn.amount_paid,     txn.payment_currency,
            txn.payment_format,  0
        ))
        txn_id = cur.fetchone()[0]

        # Insert alert
        narrative = _build_narrative(
            txn, rule_flags, anomaly_score, combined_score
        )
        cur.execute("""
            INSERT INTO aml.alerts (
                alert_id, txn_id, rule_flags,
                anomaly_score, graph_score, combined_score,
                llm_narrative, status
            ) VALUES (%s,%s,%s,%s,%s,%s,%s,'open')
        """, (
            alert_id, txn_id, rule_flags,
            anomaly_score, 0.0, combined_score, narrative
        ))

        conn.commit()
        cur.close()
        return True

    except Exception:
        conn.rollback()
        return False
    finally:
        release_conn(conn)
