-- ============================================================
-- Phase 3 — Index Strategy
-- ============================================================
-- Indexes are built AFTER bulk data load (COPY command).
-- Building indexes on an empty table and then loading is slower
-- than loading first, then indexing.
-- ============================================================

SET search_path TO aml;

-- ── transactions table ───────────────────────────────────────

-- Primary access pattern: filter by account + time window
-- Used by all 3 detection CTEs
CREATE INDEX idx_txn_from_account_time
    ON aml.transactions (from_account, txn_timestamp DESC);

CREATE INDEX idx_txn_to_account_time
    ON aml.transactions (to_account, txn_timestamp DESC);

-- Filter by time range (dashboard date filters, retention jobs)
CREATE INDEX idx_txn_timestamp
    ON aml.transactions (txn_timestamp DESC);

-- Filter by laundering label (ML training queries)
CREATE INDEX idx_txn_is_laundering
    ON aml.transactions (is_laundering)
    WHERE is_laundering = 1;   -- partial index — only 0.1% of rows

-- Filter by payment format (rule engine: cash structuring)
CREATE INDEX idx_txn_payment_format
    ON aml.transactions (payment_format);

-- Filter by currency (cross-border layering rules)
CREATE INDEX idx_txn_currencies
    ON aml.transactions (payment_currency, receiving_currency);

-- ── alerts table ─────────────────────────────────────────────

-- Primary query: open alerts sorted by score (investigator queue)
CREATE INDEX idx_alerts_status_score
    ON aml.alerts (status, combined_score DESC);

-- Join back to transactions
CREATE INDEX idx_alerts_txn_id
    ON aml.alerts (txn_id);

-- Dashboard: alerts over time
CREATE INDEX idx_alerts_created_at
    ON aml.alerts (created_at DESC);

-- Graph cluster queries
CREATE INDEX idx_alerts_cluster_id
    ON aml.alerts (cluster_id)
    WHERE cluster_id IS NOT NULL;

-- ── audit_log table ──────────────────────────────────────────

-- Most recent events first (security review)
CREATE INDEX idx_audit_event_time
    ON aml.audit_log (event_time DESC);

-- Filter by actor (who accessed what)
CREATE INDEX idx_audit_actor
    ON aml.audit_log (actor, event_time DESC);

-- ── Analyse tables after indexing ────────────────────────────
-- Updates query planner statistics so EXPLAIN ANALYZE is accurate
ANALYZE aml.transactions;
ANALYZE aml.alerts;
ANALYZE aml.audit_log;
