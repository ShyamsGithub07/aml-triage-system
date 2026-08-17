"""
Phase 8 — API Tests
====================
Tests for the FastAPI endpoints.
Run by CI pipeline on every push.

Uses TestClient — runs the API in-process without
needing a real server. Fast and reliable for CI.
"""

import pytest
from fastapi.testclient import TestClient
from unittest.mock import patch, MagicMock
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))


# ── Mock DB pool so tests don't need a real PostgreSQL ─────────────
@pytest.fixture(autouse=True)
def mock_db(monkeypatch):
    """Patches DB connection so tests run without PostgreSQL."""
    mock_conn = MagicMock()
    mock_cursor = MagicMock()
    mock_cursor.fetchone.return_value = (4559,)
    mock_cursor.fetchall.return_value = []
    mock_conn.cursor.return_value = mock_cursor
    mock_conn.__enter__ = lambda s: s
    mock_conn.__exit__ = MagicMock(return_value=False)

    monkeypatch.setattr("api.database._pool", MagicMock(
        getconn=MagicMock(return_value=mock_conn),
        putconn=MagicMock(),
    ))
    return mock_conn


@pytest.fixture
def client():
    from api.main import app
    return TestClient(app)


# ── Health check ───────────────────────────────────────────────────

def test_health_check(client):
    """Health endpoint returns 200 and correct shape."""
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ok"
    assert "version" in data
    assert "database" in data


def test_root_redirects(client):
    """Root URL redirects to /docs."""
    response = client.get("/", follow_redirects=False)
    assert response.status_code in (302, 307)


# ── Alert endpoints ────────────────────────────────────────────────

def test_alerts_list_returns_200(client):
    """GET /alerts returns 200 even with empty result set."""
    response = client.get("/api/v1/alerts")
    assert response.status_code == 200
    data = response.json()
    assert "total" in data
    assert "alerts" in data
    assert isinstance(data["alerts"], list)


def test_alerts_pagination_params(client):
    """Pagination parameters are accepted."""
    response = client.get("/api/v1/alerts?page=1&size=10")
    assert response.status_code == 200


def test_alert_not_found(client, mock_db):
    """Non-existent alert ID returns 404."""
    # Make fetchone return None to simulate not found
    mock_db.cursor.return_value.fetchone.return_value = None
    response = client.get("/api/v1/alerts/00000000-0000-0000-0000-000000000000")
    assert response.status_code == 404


# ── Scoring endpoint ───────────────────────────────────────────────

def test_score_valid_transaction(client):
    """POST /score with valid data returns score response."""
    payload = {
        "from_bank":          "804c806cba4c556e",
        "from_account":       "5c010a2a0a4f0ac4",
        "to_bank":            "b19eb34070eb931e",
        "to_account":         "ef3a60a3232fe67d",
        "amount_received":    9500.00,
        "receiving_currency": "US Dollar",
        "amount_paid":        9500.00,
        "payment_currency":   "US Dollar",
        "payment_format":     "Cash",
    }
    with patch("api.routes.scoring._get_ml_model") as mock_model:
        mock_ml = MagicMock()
        mock_ml.model.decision_function.return_value = [-0.1]
        mock_model.return_value = mock_ml

        response = client.post("/api/v1/score", json=payload)

    assert response.status_code == 200
    data = response.json()
    assert "risk_score"    in data
    assert "risk_level"    in data
    assert "rule_flags"    in data
    assert "anomaly_score" in data
    assert "narrative"     in data
    assert data["risk_level"] in ("LOW", "MEDIUM", "HIGH")


def test_score_invalid_amount(client):
    """Negative amount returns 422 validation error."""
    payload = {
        "from_bank": "abc", "from_account": "abc",
        "to_bank": "abc",   "to_account": "abc",
        "amount_received": -100,   # invalid
        "receiving_currency": "USD",
        "amount_paid": -100,       # invalid
        "payment_currency": "USD",
        "payment_format": "Wire",
    }
    response = client.post("/api/v1/score", json=payload)
    assert response.status_code == 422


def test_score_cash_flags_structuring(client):
    """Cash transaction below $3k flags R01_STRUCTURING."""
    payload = {
        "from_bank": "aaa", "from_account": "bbb",
        "to_bank":   "ccc", "to_account":   "ddd",
        "amount_received": 2400.0,
        "receiving_currency": "US Dollar",
        "amount_paid":     2400.0,
        "payment_currency": "US Dollar",
        "payment_format":  "Cash",
    }
    with patch("api.routes.scoring._get_ml_model") as mock_model:
        mock_ml = MagicMock()
        mock_ml.model.decision_function.return_value = [0.1]
        mock_model.return_value = mock_ml
        response = client.post("/api/v1/score", json=payload)

    assert response.status_code == 200
    data = response.json()
    assert "R01_STRUCTURING" in data["rule_flags"]


# ── Pseudonymization unit tests ────────────────────────────────────

def test_pseudonymize_deterministic():
    """Same input + same salt always produces same token."""
    from privacy.pseudonymizer import pseudonymize_id
    salt = b"test_salt_32_chars_exactly_padded"
    assert pseudonymize_id("ACC123", salt) == pseudonymize_id("ACC123", salt)


def test_pseudonymize_different_ids():
    """Different IDs produce different tokens."""
    from privacy.pseudonymizer import pseudonymize_id
    salt = b"test_salt_32_chars_exactly_padded"
    assert pseudonymize_id("ACC123", salt) != pseudonymize_id("ACC456", salt)


def test_pseudonymize_token_length():
    """Token is exactly 16 hex characters."""
    from privacy.pseudonymizer import pseudonymize_id
    salt = b"test_salt_32_chars_exactly_padded"
    token = pseudonymize_id("ACC123", salt)
    assert len(token) == 16
    assert all(c in "0123456789abcdef" for c in token)


def test_pseudonymize_normalises_numeric():
    """Int 20 and float 20.0 produce the same token."""
    from privacy.pseudonymizer import pseudonymize_id
    salt = b"test_salt_32_chars_exactly_padded"
    assert pseudonymize_id(20, salt) == pseudonymize_id(20.0, salt)
