# Power BI Dashboard Guide
## AML Transaction Monitoring & Alert Triage System

---

## Step 1 — Load the CSV Files

1. Open Power BI Desktop
2. **Home → Get Data → Text/CSV**
3. Load each file from `dashboard/data/`:

| File | Used for |
|---|---|
| `alerts_dashboard.csv` | All 4 pages — primary table |
| `transactions_summary.csv` | Executive Overview — volume charts |
| `alert_typology.csv` | Triage Queue — typology bar chart |
| `daily_alert_volume.csv` | Executive Overview — time series |
| `score_distribution.csv` | Model Performance — histogram |
| `top_accounts.csv` | Network Graph — account table |
| `sar_metrics.csv` | Executive Overview — KPI cards |

---

## Step 2 — Data Types to Set

After loading `alerts_dashboard.csv`, set these column types:

| Column | Type |
|---|---|
| `alert_date` | Date |
| `txn_date` | Date |
| `combined_score` | Decimal Number |
| `anomaly_score` | Decimal Number |
| `graph_score` | Decimal Number |
| `amount_paid` | Decimal Number |
| `rule_count` | Whole Number |
| `is_laundering` | Whole Number |

---

## Step 3 — Build the 4 Dashboard Pages

---

### Page 1 — Executive Overview

**Purpose:** Senior management summary. One glance shows system health.

**KPI Cards (top row) — from `sar_metrics.csv`:**
- Total Alerts: `COUNT(alert_id)` from alerts_dashboard
- SAR Filed Rate: `% where status = 'sar_filed'`
- False Positive Rate: `% where status = 'closed_false_positive'`
- High Risk Alerts: `COUNTIF combined_score >= 0.7`

**Visuals:**
1. **Line chart** — `daily_alert_volume.csv` → X: alert_date, Y: alert_count, Legend: risk_level
2. **Stacked bar** — `transactions_summary.csv` → X: txn_date, Y: txn_count, Legend: payment_format
3. **Donut chart** — `sar_metrics.csv` → Values: count, Legend: status
4. **Card** — Total transaction volume: `SUM(amount_paid)` from alerts_dashboard

**DAX measure for SAR rate:**
```
SAR Rate % =
DIVIDE(
    CALCULATE(COUNTROWS(alerts_dashboard), alerts_dashboard[status] = "sar_filed"),
    COUNTROWS(alerts_dashboard),
    0
) * 100
```

---

### Page 2 — Alert Triage Queue

**Purpose:** Investigator's working view — list of open alerts sorted by risk.

**Visuals:**
1. **Table** — from `alerts_dashboard.csv`:
   - Columns: alert_id, combined_score, risk_level, rule_flags_str,
     anomaly_score, graph_score, status, alert_date, amount_paid
   - Sort: combined_score DESC
   - Conditional formatting: combined_score → colour scale (green→red)

2. **Bar chart** — `alert_typology.csv` → X: rule_name, Y: alert_count
   Title: "Alerts by Typology"

3. **Slicer** — status field (filter open/reviewing/sar_filed)

4. **Slicer** — risk_level (HIGH / MEDIUM / LOW)

5. **Matrix / heatmap** — Case aging:
   - Rows: alert_date
   - Values: COUNT(alert_id)
   - Colour: by avg combined_score

6. **Text box** — When a row is selected in the table, show `llm_narrative`
   (use a card visual with `SELECTEDVALUE(alerts_dashboard[llm_narrative])`)

---

### Page 3 — Network Graph View

**Purpose:** Show laundering ring clusters visually.

**Visuals:**
1. **Table** — `top_accounts.csv`:
   - Columns: from_account, alert_count, max_score, total_volume,
     unique_counterparties, cluster_id
   - Sort: max_score DESC
   - Conditional format: max_score → red gradient

2. **Scatter plot** — top_accounts:
   - X: unique_counterparties
   - Y: max_score
   - Size: total_volume
   - Tooltip: from_account, cluster_id
   - Title: "Account Risk vs Connectivity"

3. **Bar chart** — top 10 accounts by alert_count

4. **Card** — Accounts in laundering rings:
   ```
   Ring Accounts =
   CALCULATE(
       COUNTROWS(top_accounts),
       top_accounts[max_graph_score] >= 0.4
   )
   ```

5. **Note:** Full interactive network graph (nodes + edges) requires
   Power BI Network Navigator custom visual or export to a web app.
   For portfolio: use the scatter plot as a proxy — it shows the
   same story (high connectivity + high score = ring member).

---

### Page 4 — Model Performance

**Purpose:** Show the detection engine's accuracy and calibration.

**Visuals:**
1. **Clustered bar** — `score_distribution.csv`:
   - X: score_band, Y: alert_count
   - Secondary Y: confirmed_laundering
   - Title: "Alert Score Distribution"

2. **100% stacked bar** — detection method breakdown from alerts_dashboard:
   - Split alerts into: ML-only (rule_count=0), Rule-only (anomaly_score<0.3),
     Combined (both)
   ```
   Detection Method =
   IF(alerts_dashboard[rule_count] = 0, "ML Only",
   IF(alerts_dashboard[anomaly_score] < 0.3, "Rule Only", "Combined"))
   ```

3. **Gauge** — False positive rate target:
   ```
   FP Rate =
   DIVIDE(
       CALCULATE(COUNTROWS(alerts_dashboard),
           alerts_dashboard[status] = "closed_false_positive"),
       COUNTROWS(alerts_dashboard), 0
   ) * 100
   ```
   Target value: 15% (industry benchmark)

4. **Table** — Score band breakdown:
   - score_band, alert_count, confirmed_laundering
   - % confirmed per band (shows model precision improves at higher scores)

---

## Step 4 — Publish to Power BI Service (Optional)

1. **File → Publish → Publish to Power BI**
2. Sign in with your Microsoft account
3. Select your workspace
4. Share the link for interviews/portfolio

---

## Step 5 — Dashboard Colour Theme

Use this professional theme for AML/financial crime context:

| Element | Colour |
|---|---|
| HIGH risk | `#C0392B` (red) |
| MEDIUM risk | `#E67E22` (amber) |
| LOW risk | `#27AE60` (green) |
| Background | `#1A1A2E` (dark navy) or white |
| Accent | `#2980B9` (blue) |
| Text | `#2C3E50` (dark grey) |

---

## Your 4 Tasks (Dashboard Build)

1. Load all 7 CSVs and set data types
2. Build Page 1 — Executive Overview (KPI cards + time series)
3. Build Page 2 — Alert Triage Queue (table + typology chart + slicers)
4. Build Page 3 — Network Graph (scatter + top accounts table)
5. Build Page 4 — Model Performance (score distribution + method breakdown)

Come back when Page 1 is done and I'll review it with you.
