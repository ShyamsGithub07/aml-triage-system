"""
Phase 6 — Alert Routes
========================
Endpoints for querying and triaging alerts.

GET  /api/v1/alerts              — paginated alert list with filters
GET  /api/v1/alerts/{alert_id}   — full alert detail + transaction
PATCH /api/v1/alerts/{alert_id}/status — analyst status update

Why these three endpoints?
    This mirrors a real AML investigator workflow:
    1. Analyst opens the queue (GET /alerts) — sorted by risk score
    2. Clicks an alert to investigate (GET /alerts/{id})
    3. Makes a decision and updates status (PATCH /alerts/{id}/status)
    Every status change is audit-logged per GDPR requirements.
"""

from fastapi import APIRouter, HTTPException, Query
from typing import Optional
import uuid

from api.database import get_conn, release_conn
from api.models   import (
    AlertSummary, AlertDetail, AlertStatusUpdate,
    AlertListResponse, AlertStatus
)

router = APIRouter(prefix="/api/v1/alerts", tags=["Alerts"])


@router.get("", response_model=AlertListResponse)
def list_alerts(
    status:    Optional[str]   = Query(None,  description="Filter by status"),
    min_score: Optional[float] = Query(None,  description="Minimum combined_score"),
    page:      int             = Query(1,     ge=1, description="Page number"),
    size:      int             = Query(50,    ge=1, le=500, description="Page size"),
):
    """
    Returns a paginated list of alerts, optionally filtered by
    status and minimum combined risk score.

    Sorted by combined_score DESC — highest risk alerts first,
    which is the standard investigator queue ordering.

    Why pagination?
        With 4,559 alerts, returning all at once is wasteful.
        The dashboard and investigator UI request one page at a time.
    """
    conn = get_conn()
    try:
        cur = conn.cursor()

        # Build dynamic WHERE clause based on filters
        conditions = []
        params     = []

        if status:
            conditions.append("a.status = %s")
            params.append(status)
        if min_score is not None:
            conditions.append("a.combined_score >= %s")
            params.append(min_score)

        where = ("WHERE " + " AND ".join(conditions)) if conditions else ""

        # Total count for pagination metadata
        cur.execute(
            f"SELECT COUNT(*) FROM aml.alerts a {where}",
            params
        )
        total = cur.fetchone()[0]

        # Paginated results
        offset = (page - 1) * size
        cur.execute(f"""
            SELECT
                a.alert_id::text,
                a.combined_score,
                a.rule_flags,
                a.anomaly_score,
                a.graph_score,
                a.status::text,
                a.created_at
            FROM aml.alerts a
            {where}
            ORDER BY a.combined_score DESC
            LIMIT %s OFFSET %s
        """, params + [size, offset])

        rows = cur.fetchall()
        cur.close()

        alerts = [
            AlertSummary(
                alert_id       = row[0],
                combined_score = float(row[1]),
                rule_flags     = list(row[2]) if row[2] else [],
                anomaly_score  = float(row[3]) if row[3] else 0.0,
                graph_score    = float(row[4]) if row[4] else 0.0,
                status         = AlertStatus(row[5]),
                created_at     = row[6],
            )
            for row in rows
        ]

        return AlertListResponse(
            total  = total,
            page   = page,
            size   = size,
            alerts = alerts,
        )

    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        release_conn(conn)


@router.get("/{alert_id}", response_model=AlertDetail)
def get_alert(alert_id: str):
    """
    Returns full alert detail for a single alert, including:
    - All detection scores (rule, ML, graph, combined)
    - LLM-generated analyst narrative
    - Transaction context (joined from aml.transactions)
    - Current status and analyst notes
    """
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute("""
            SELECT
                a.alert_id::text,
                a.txn_id,
                a.combined_score,
                a.rule_flags,
                a.anomaly_score,
                a.graph_score,
                a.llm_narrative,
                a.cluster_id,
                a.status::text,
                a.analyst_notes,
                a.created_at,
                a.updated_at,
                t.txn_timestamp,
                t.from_account,
                t.to_account,
                t.amount_paid,
                t.payment_format,
                t.payment_currency
            FROM aml.alerts a
            LEFT JOIN aml.transactions t ON a.txn_id = t.txn_id
            WHERE a.alert_id = %s
        """, (alert_id,))

        row = cur.fetchone()
        cur.close()

        if not row:
            raise HTTPException(
                status_code=404,
                detail=f"Alert {alert_id} not found"
            )

        # Log this access to audit_log (GDPR requirement)
        _log_audit(conn, "system", "READ_ALERT", "aml.alerts", alert_id)

        return AlertDetail(
            alert_id        = row[0],
            txn_id          = row[1],
            combined_score  = float(row[2]),
            rule_flags      = list(row[3]) if row[3] else [],
            anomaly_score   = float(row[4]) if row[4] else 0.0,
            graph_score     = float(row[5]) if row[5] else 0.0,
            llm_narrative   = row[6],
            cluster_id      = row[7],
            in_cycle        = None,
            status          = AlertStatus(row[8]),
            analyst_notes   = row[9],
            created_at      = row[10],
            updated_at      = row[11],
            txn_timestamp   = row[12],
            from_account    = row[13],
            to_account      = row[14],
            amount_paid     = float(row[15]) if row[15] else None,
            payment_format  = row[16],
            payment_currency= row[17],
        )

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        release_conn(conn)


@router.patch("/{alert_id}/status", response_model=AlertDetail)
def update_alert_status(alert_id: str, update: AlertStatusUpdate):
    """
    Updates an alert's lifecycle status and optionally adds
    analyst notes.

    Valid transitions:
        open → reviewing → sar_filed
        open → reviewing → closed_false_positive
        open → reviewing → closed_no_action

    Every status change is written to aml.audit_log.
    This creates an auditable trail of analyst decisions —
    required for regulatory review and GDPR accountability.
    """
    conn = get_conn()
    try:
        cur = conn.cursor()

        # Verify alert exists
        cur.execute(
            "SELECT alert_id FROM aml.alerts WHERE alert_id = %s",
            (alert_id,)
        )
        if not cur.fetchone():
            raise HTTPException(
                status_code=404,
                detail=f"Alert {alert_id} not found"
            )

        # Update status + notes + updated_at
        cur.execute("""
            UPDATE aml.alerts
            SET status        = %s,
                analyst_notes = COALESCE(%s, analyst_notes),
                updated_at    = NOW()
            WHERE alert_id = %s
        """, (update.status.value, update.analyst_notes, alert_id))
        conn.commit()
        cur.close()

        # Audit log entry
        _log_audit(
            conn, "analyst", "UPDATE_STATUS",
            "aml.alerts", alert_id,
            details=f"Status → {update.status.value}"
        )

        # Return updated record
        return get_alert(alert_id)

    except HTTPException:
        raise
    except Exception as e:
        conn.rollback()
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        release_conn(conn)


def _log_audit(
    conn, actor: str, action: str,
    table_name: str, record_id: str,
    details: str = None
) -> None:
    """
    Internal helper — writes one row to aml.audit_log.
    Called on every READ and UPDATE operation.
    GDPR Article 5(2) accountability principle.
    """
    try:
        cur = conn.cursor()
        cur.execute("""
            INSERT INTO aml.audit_log
                (actor, action, table_name, record_id, details)
            VALUES (%s, %s, %s, %s, %s)
        """, (actor, action, table_name, record_id, details))
        conn.commit()
        cur.close()
    except Exception:
        pass  # Audit log failure must never break the main request
