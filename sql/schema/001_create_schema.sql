-- ============================================================
-- Phase 3 — PostgreSQL Schema
-- AML Transaction Monitoring & Alert Triage System
-- ============================================================
-- Run order: this file first, then indexes, then load data
-- ============================================================

-- Drop and recreate schema cleanly (dev only)
DROP SCHEMA IF EXISTS aml CASCADE;
CREATE SCHEMA aml;
SET search_path TO aml;

-- ────────────────────────────────────────────────────────────
-- TABLE: transactions
-- Core fact table — 19M rows from pseudonymized parquet
-- All account/bank IDs are 16-char HMAC tokens (Phase 2)
-- ────────────────────────────────────────────────────────────
CREATE TABLE aml.transactions (
    txn_id              BIGSERIAL       PRIMARY KEY,
    txn_timestamp       TIMESTAMPTZ     NOT NULL,
    from_bank           VARCHAR(16)     NOT NULL,
    from_account        VARCHAR(16)     NOT NULL,
    to_bank             VARCHAR(16)     NOT NULL,
    to_account          VARCHAR(16)     NOT NULL,
    amount_received     NUMERIC(18, 2)  NOT NULL,
    receiving_currency  VARCHAR(30)     NOT NULL,
    amount_paid         NUMERIC(18, 2)  NOT NULL,
    payment_currency    VARCHAR(30)     NOT NULL,
    payment_format      VARCHAR(30)     NOT NULL,
    is_laundering       SMALLINT        NOT NULL DEFAULT 0
                        CHECK (is_laundering IN (0, 1))
);

COMMENT ON TABLE aml.transactions IS
    'Pseudonymized transaction records. All account/bank IDs are '
    'HMAC-SHA256 tokens. Raw IDs never stored here.';

-- ────────────────────────────────────────────────────────────
-- TABLE: token_map
-- Token → original_id mapping. DBA access only.
-- Never exposed via API or dashboard.
-- ────────────────────────────────────────────────────────────
CREATE TABLE aml.token_map (
    token           VARCHAR(16)     NOT NULL,
    original_id     VARCHAR(100)    NOT NULL,
    column_name     VARCHAR(30)     NOT NULL,
    created_at      TIMESTAMPTZ     NOT NULL DEFAULT NOW(),
    PRIMARY KEY (token, column_name)
);

COMMENT ON TABLE aml.token_map IS
    'RESTRICTED: DBA access only. Maps pseudonymization tokens back '
    'to original synthetic IDs. Used only for law enforcement requests.';

-- ────────────────────────────────────────────────────────────
-- TABLE: alerts
-- One row per flagged transaction after detection engine runs
-- ────────────────────────────────────────────────────────────
CREATE TYPE aml.alert_status AS ENUM (
    'open',
    'reviewing',
    'sar_filed',
    'closed_false_positive',
    'closed_no_action'
);

CREATE TABLE aml.alerts (
    alert_id            UUID            PRIMARY KEY DEFAULT gen_random_uuid(),
    txn_id              BIGINT          NOT NULL REFERENCES aml.transactions(txn_id),
    rule_flags          TEXT[]          NOT NULL DEFAULT '{}',
    anomaly_score       NUMERIC(5, 4),
    graph_score         NUMERIC(5, 4),
    combined_score      NUMERIC(5, 4)   NOT NULL,
    llm_narrative       TEXT,
    cluster_id          INTEGER,
    status              aml.alert_status NOT NULL DEFAULT 'open',
    analyst_notes       TEXT,
    created_at          TIMESTAMPTZ     NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ     NOT NULL DEFAULT NOW()
);

COMMENT ON TABLE aml.alerts IS
    'One alert per flagged transaction. Contains rule flags, '
    'ML scores, graph score, LLM narrative, and triage status.';

-- ────────────────────────────────────────────────────────────
-- TABLE: audit_log
-- Every data access event recorded here (GDPR requirement)
-- ────────────────────────────────────────────────────────────
CREATE TABLE aml.audit_log (
    log_id          BIGSERIAL       PRIMARY KEY,
    event_time      TIMESTAMPTZ     NOT NULL DEFAULT NOW(),
    actor           VARCHAR(100)    NOT NULL,
    action          VARCHAR(50)     NOT NULL,
    table_name      VARCHAR(50),
    record_id       TEXT,
    details         TEXT
);

COMMENT ON TABLE aml.audit_log IS
    'GDPR audit trail. Records every access, update, and deletion '
    'event. Retained for 12 months per data retention policy.';

-- ────────────────────────────────────────────────────────────
-- TABLE: detection_runs
-- Tracks each run of the detection engine for model governance
-- ────────────────────────────────────────────────────────────
CREATE TABLE aml.detection_runs (
    run_id          BIGSERIAL       PRIMARY KEY,
    run_timestamp   TIMESTAMPTZ     NOT NULL DEFAULT NOW(),
    rows_processed  BIGINT,
    alerts_created  INTEGER,
    model_version   VARCHAR(20),
    run_notes       TEXT
);

COMMENT ON TABLE aml.detection_runs IS
    'Model governance log. Records every detection engine execution '
    'with row counts, alert counts, and model version.';
