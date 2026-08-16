-- ============================================================
-- Phase 3 — AML Detection Queries
-- ============================================================
-- Three CTEs detecting three money laundering typologies:
--   1. Structuring       — sub-threshold splitting
--   2. Rapid in-out      — layering / pass-through accounts
--   3. Circular chains   — funds returning to origin account
-- ============================================================

SET search_path TO aml;

-- ────────────────────────────────────────────────────────────
-- CTE 1: STRUCTURING DETECTION
-- Written by: Harish (corrected syntax)
--
-- Detects accounts splitting large amounts into multiple
-- sub-$3,000 transfers within a 24-hour window to stay
-- below BSA reporting thresholds.
--
-- Fixes applied:
--   1. PARTITION BY account      → from_account
--   2. ORDER BY event_time       → txn_timestamp
--   3. SUM()                     → SUM(amount_paid)
--   4. Missing AND CURRENT ROW   → added
--   5. SELECT DISTRICT           → SELECT DISTINCT
-- ────────────────────────────────────────────────────────────

WITH sub_threshold AS (
    SELECT
        from_account,
        txn_timestamp,
        amount_paid
    FROM aml.transactions
    WHERE amount_paid < 3000
),

windowed AS (
    SELECT
        from_account,
        txn_timestamp,
        amount_paid,
        COUNT(*) OVER (
            PARTITION BY from_account
            ORDER BY txn_timestamp
            RANGE BETWEEN INTERVAL '24 hours' PRECEDING
            AND CURRENT ROW
        ) AS transfers_in_window,
        SUM(amount_paid) OVER (
            PARTITION BY from_account
            ORDER BY txn_timestamp
            RANGE BETWEEN INTERVAL '24 hours' PRECEDING
            AND CURRENT ROW
        ) AS total_in_window
    FROM sub_threshold
)

SELECT DISTINCT
    from_account,
    COUNT(*) AS structuring_alerts
FROM windowed
WHERE transfers_in_window >= 3
  AND total_in_window      > 10000
GROUP BY from_account
ORDER BY structuring_alerts DESC;


-- ────────────────────────────────────────────────────────────
-- CTE 2: RAPID IN-OUT (LAYERING)
-- Written by: Harish (corrected syntax)
--
-- Detects pass-through accounts that receive funds and send
-- 90%+ back out within 2 hours — classic layering behaviour.
--
-- Fixes applied:
--   1. i.account = i.account     → i.account = o.account
--   2. BETWEEN AND + INTERVAL    → BETWEEN i.in_time AND i.in_time + INTERVAL '2 hours'
--   3. 90/100 (integer = 0)      → 0.90
-- ────────────────────────────────────────────────────────────

WITH inbound AS (
    SELECT
        to_account      AS account,
        txn_timestamp   AS in_time,
        amount_received AS in_amount
    FROM aml.transactions
),

outbound AS (
    SELECT
        from_account    AS account,
        txn_timestamp   AS out_time,
        amount_paid     AS out_amount
    FROM aml.transactions
),

rapid_movement AS (
    SELECT
        i.account,
        i.in_time,
        o.out_time,
        i.in_amount,
        o.out_amount,
        ROUND(
            (i.in_amount - o.out_amount) / NULLIF(i.in_amount, 0) * 100
        , 2) AS pct_retained
    FROM inbound  i
    JOIN outbound o ON i.account = o.account
    WHERE o.out_time BETWEEN i.in_time
                         AND i.in_time + INTERVAL '2 hours'
      AND o.out_amount >= i.in_amount * 0.90
)

SELECT
    account,
    COUNT(*)          AS rapid_inout_count,
    AVG(pct_retained) AS avg_pct_retained
FROM rapid_movement
GROUP BY account
HAVING COUNT(*) >= 2
ORDER BY rapid_inout_count DESC;


-- ────────────────────────────────────────────────────────────
-- CTE 3: CIRCULAR CHAIN DETECTION
-- Written by: Harish (corrected syntax)
--
-- Uses a recursive CTE to follow money hop-by-hop up to 5 hops.
-- Flags accounts where funds eventually return to the origin —
-- a strong indicator of circular layering / integration.
--
-- Fixes applied:
--   1. t.current_hop              → t.to_account (real column name)
--   2. ON origin = c.current_hop  → ON t.from_account = c.current_hop
--   3. WHERE c.hop_count <        → WHERE c.hop_count < 5
-- ────────────────────────────────────────────────────────────

WITH RECURSIVE circular AS (

    -- Base case: every account is a potential origin
    SELECT
        from_account    AS origin,
        to_account      AS current_hop,
        1               AS hop_count
    FROM aml.transactions
    WHERE from_account != to_account

    UNION ALL

    -- Recursive case: follow the money one more hop
    SELECT
        c.origin,
        t.to_account,
        c.hop_count + 1
    FROM aml.transactions t
    JOIN circular c ON t.from_account = c.current_hop
    WHERE c.hop_count < 5
      AND t.to_account != c.origin
)

SELECT
    origin          AS circular_account,
    COUNT(*)        AS circle_count,
    MAX(hop_count)  AS max_hops
FROM circular
WHERE current_hop = origin
  AND hop_count   > 1
GROUP BY origin
HAVING COUNT(*) >= 1
ORDER BY circle_count DESC
LIMIT 1000;
