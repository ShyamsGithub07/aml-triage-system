"""
Phase 6 — Pydantic Request/Response Models
============================================
Defines the data shapes for all API inputs and outputs.

Why Pydantic models?
    FastAPI uses Pydantic to:
    1. Validate incoming request data (wrong types → 422 error)
    2. Serialise outgoing response data (Python → JSON)
    3. Auto-generate OpenAPI docs at /docs

Every endpoint has a request model (what comes IN)
and a response model (what goes OUT). This makes the
API contract explicit and prevents data leakage.
"""

from pydantic import BaseModel, Field, UUID4
from typing import List, Optional
from datetime import datetime
from enum import Enum


# ── Enums ──────────────────────────────────────────────────────────

class AlertStatus(str, Enum):
    """
    Valid alert lifecycle states.
    Matches the PostgreSQL ENUM type in the schema.
    """
    open                  = "open"
    reviewing             = "reviewing"
    sar_filed             = "sar_filed"
    closed_false_positive = "closed_false_positive"
    closed_no_action      = "closed_no_action"


# ── Transaction Scoring ────────────────────────────────────────────

class TransactionIn(BaseModel):
    """
    Request body for POST /api/v1/score.
    Represents a single transaction to be scored.
    All account/bank IDs must already be pseudonymized tokens
    before reaching this endpoint.
    """
    from_bank:          str   = Field(..., example="804c806cba4c556e")
    from_account:       str   = Field(..., example="5c010a2a0a4f0ac4")
    to_bank:            str   = Field(..., example="804c806cba4c556e")
    to_account:         str   = Field(..., example="ef3a60a3232fe67d")
    amount_received:    float = Field(..., gt=0, example=7739.29)
    receiving_currency: str   = Field(..., example="US Dollar")
    amount_paid:        float = Field(..., gt=0, example=7739.29)
    payment_currency:   str   = Field(..., example="US Dollar")
    payment_format:     str   = Field(..., example="Wire")
    txn_timestamp:      Optional[datetime] = Field(
        default=None,
        description="Transaction time. Defaults to now if not provided."
    )

    class Config:
        json_schema_extra = {
            "example": {
                "from_bank":          "804c806cba4c556e",
                "from_account":       "5c010a2a0a4f0ac4",
                "to_bank":            "b19eb34070eb931e",
                "to_account":         "ef3a60a3232fe67d",
                "amount_received":    2400.00,
                "receiving_currency": "US Dollar",
                "amount_paid":        2400.00,
                "payment_currency":   "US Dollar",
                "payment_format":     "Cash",
            }
        }


class ScoreResponse(BaseModel):
    """
    Response for POST /api/v1/score.
    Returns the risk assessment for the transaction.
    """
    risk_score:     float       = Field(..., description="Combined risk score 0.0→1.0")
    risk_level:     str         = Field(..., description="LOW / MEDIUM / HIGH")
    rule_flags:     List[str]   = Field(..., description="BSA rule codes that fired")
    anomaly_score:  float       = Field(..., description="ML anomaly score 0.0→1.0")
    alert_created:  bool        = Field(..., description="True if alert was written to DB")
    alert_id:       Optional[str] = Field(None, description="UUID of created alert")
    narrative:      str         = Field(..., description="Plain-English risk summary")


# ── Alert Models ───────────────────────────────────────────────────

class AlertSummary(BaseModel):
    """
    Compact alert representation for GET /api/v1/alerts list view.
    """
    alert_id:       str
    combined_score: float
    rule_flags:     List[str]
    anomaly_score:  float
    graph_score:    float
    status:         AlertStatus
    created_at:     datetime

    class Config:
        from_attributes = True


class AlertDetail(BaseModel):
    """
    Full alert detail for GET /api/v1/alerts/{id}.
    Includes LLM narrative and transaction context.
    """
    alert_id:       str
    txn_id:         int
    combined_score: float
    rule_flags:     List[str]
    anomaly_score:  float
    graph_score:    float
    llm_narrative:  Optional[str]
    cluster_id:     Optional[int]
    in_cycle:       Optional[bool]
    status:         AlertStatus
    analyst_notes:  Optional[str]
    created_at:     datetime
    updated_at:     datetime
    # Transaction fields (joined)
    txn_timestamp:  Optional[datetime]
    from_account:   Optional[str]
    to_account:     Optional[str]
    amount_paid:    Optional[float]
    payment_format: Optional[str]
    payment_currency: Optional[str]

    class Config:
        from_attributes = True


class AlertStatusUpdate(BaseModel):
    """
    Request body for PATCH /api/v1/alerts/{id}/status.
    Analyst updates the alert lifecycle state.
    """
    status:        AlertStatus
    analyst_notes: Optional[str] = Field(
        None,
        description="Analyst notes to attach to the status change",
        example="Reviewed account history — confirmed structuring pattern. Filing SAR."
    )


class AlertListResponse(BaseModel):
    """
    Paginated alert list response.
    """
    total:   int
    page:    int
    size:    int
    alerts:  List[AlertSummary]


# ── Graph Models ───────────────────────────────────────────────────

class GraphNode(BaseModel):
    """Represents one account node in the network graph."""
    account:       str
    pagerank:      float
    in_cycle:      bool
    community_id:  int
    graph_score:   float


class GraphEdge(BaseModel):
    """Represents one transaction flow between accounts."""
    source:       str
    target:       str
    total_amount: float
    txn_count:    int


class GraphResponse(BaseModel):
    """
    Response for GET /api/v1/graph/{account}.
    Returns nodes and edges for the account's transaction cluster.
    Used by the dashboard network visualisation.
    """
    account:      str
    community_id: int
    nodes:        List[GraphNode]
    edges:        List[GraphEdge]
    node_count:   int
    edge_count:   int


# ── Health Check ───────────────────────────────────────────────────

class HealthResponse(BaseModel):
    """Response for GET /api/v1/health — used by CI/CD pipeline."""
    status:   str
    database: str
    version:  str
