"""
Phase 7 — AML Triage Dashboard (Plotly Dash)
=============================================
4-page dashboard styled like a professional BI tool.
Dark navy sidebar, KPI cards, interactive charts.

Run:
    cd aml-triage-system
    source .venv/bin/activate
    python dashboard/app.py

Then open: http://localhost:8050
"""

import dash
from dash import dcc, html, dash_table, Input, Output, callback
import dash_bootstrap_components as dbc
import plotly.express as px
import plotly.graph_objects as go
import pandas as pd
from pathlib import Path

# ── Load data ─────────────────────────────────────────────────────
DATA_DIR = Path(__file__).parent / "data"

alerts      = pd.read_csv(DATA_DIR / "alerts_dashboard.csv")
typology    = pd.read_csv(DATA_DIR / "alert_typology.csv")
daily       = pd.read_csv(DATA_DIR / "daily_alert_volume.csv")
scores      = pd.read_csv(DATA_DIR / "score_distribution.csv")
top_acc     = pd.read_csv(DATA_DIR / "top_accounts.csv")
sar         = pd.read_csv(DATA_DIR / "sar_metrics.csv")
txn_summary = pd.read_csv(DATA_DIR / "transactions_summary.csv")

# ── Detection method column ────────────────────────────────────────
def detection_method(row):
    if row["rule_count"] == 0:       return "ML Only"
    if row["anomaly_score"] < 0.3:   return "Rule Only"
    return "Combined"

alerts["detection_method"] = alerts.apply(detection_method, axis=1)

# ── Colour palette ─────────────────────────────────────────────────
NAVY    = "#0D1B2A"
BLUE1   = "#1B4F72"
BLUE2   = "#2980B9"
CYAN    = "#1ABC9C"
RED     = "#E74C3C"
AMBER   = "#F39C12"
GREEN   = "#27AE60"
WHITE   = "#FFFFFF"
LIGHT   = "#ECF0F1"
CARD_BG = "#162130"
SIDEBAR = "#0A1628"

# ── KPI helper ────────────────────────────────────────────────────
def kpi_card(title, value, color, icon="📊"):
    return dbc.Col(
        html.Div([
            html.Div(icon, style={
                "fontSize": "28px", "marginBottom": "4px"
            }),
            html.Div(str(value), style={
                "fontSize": "32px", "fontWeight": "bold",
                "color": color, "lineHeight": "1"
            }),
            html.Div(title, style={
                "fontSize": "11px", "color": "#95A5A6",
                "marginTop": "4px", "textTransform": "uppercase",
                "letterSpacing": "1px"
            }),
        ], style={
            "background": CARD_BG,
            "borderRadius": "10px",
            "padding": "20px 16px",
            "textAlign": "center",
            "borderTop": f"3px solid {color}",
            "height": "110px",
        }),
        width=True
    )

# ── Sidebar ────────────────────────────────────────────────────────
def sidebar_btn(label, page_id, active=False):
    return html.Div(
        label,
        id={"type": "nav-btn", "index": page_id},
        n_clicks=0,
        style={
            "padding": "14px 20px",
            "cursor": "pointer",
            "color": WHITE if active else "#95A5A6",
            "background": BLUE1 if active else "transparent",
            "borderLeft": f"4px solid {CYAN}" if active else "4px solid transparent",
            "fontSize": "13px",
            "fontWeight": "600" if active else "400",
            "transition": "all 0.2s",
            "marginBottom": "4px",
            "borderRadius": "0 6px 6px 0",
        }
    )

SIDEBAR_LAYOUT = html.Div([
    # Logo / title
    html.Div([
        html.Div("🛡️", style={"fontSize": "36px", "textAlign": "center"}),
        html.Div("AML TRIAGE", style={
            "color": WHITE, "fontWeight": "800",
            "fontSize": "15px", "textAlign": "center",
            "letterSpacing": "2px", "marginTop": "6px"
        }),
        html.Div("MONITORING SYSTEM", style={
            "color": "#5D6D7E", "fontSize": "9px",
            "textAlign": "center", "letterSpacing": "1px"
        }),
    ], style={"padding": "24px 16px 20px", "borderBottom": "1px solid #1B2A3A"}),

    # Nav items
    html.Div([
        html.Div("NAVIGATION", style={
            "color": "#5D6D7E", "fontSize": "10px",
            "padding": "16px 20px 8px", "letterSpacing": "2px"
        }),
        sidebar_btn("📊  Executive Overview",  "overview",    active=True),
        sidebar_btn("🔍  Alert Triage Queue",   "triage"),
        sidebar_btn("🕸️  Network Graph",        "network"),
        sidebar_btn("🤖  Model Performance",    "model"),
    ], id="nav-container"),

    # Footer
    html.Div([
        html.Div("GDPR Compliant", style={
            "color": GREEN, "fontSize": "10px",
            "textAlign": "center", "marginBottom": "4px"
        }),
        html.Div("Pseudonymized Data", style={
            "color": "#5D6D7E", "fontSize": "10px",
            "textAlign": "center"
        }),
    ], style={
        "position": "absolute", "bottom": "20px",
        "width": "100%", "borderTop": "1px solid #1B2A3A",
        "paddingTop": "16px"
    })
], style={
    "width": "200px", "minHeight": "100vh",
    "background": SIDEBAR, "position": "fixed",
    "top": 0, "left": 0, "zIndex": 1000,
    "display": "flex", "flexDirection": "column"
})

# ── PAGE 1 — Executive Overview ────────────────────────────────────
total_alerts    = len(alerts)
avg_score       = round(alerts["combined_score"].mean(), 3)
confirmed_laund = int(alerts["is_laundering"].sum()) if "is_laundering" in alerts.columns else 0
medium_risk     = len(alerts[alerts["risk_level"] == "MEDIUM"])
ring_accounts   = len(top_acc[top_acc["max_graph_score"] >= 0.4])

# Daily volume chart
fig_daily = go.Figure()
for level, color in [("MEDIUM", AMBER), ("HIGH", RED), ("LOW", GREEN)]:
    sub = daily[daily["risk_level"] == level] if "risk_level" in daily.columns else pd.DataFrame()
    if not sub.empty:
        fig_daily.add_trace(go.Scatter(
            x=sub["alert_date"], y=sub["alert_count"],
            name=level, line=dict(color=color, width=2),
            fill="tonexty", mode="lines+markers"
        ))
fig_daily.update_layout(
    paper_bgcolor=CARD_BG, plot_bgcolor=CARD_BG,
    font=dict(color=LIGHT), margin=dict(l=40, r=20, t=30, b=40),
    legend=dict(bgcolor=CARD_BG),
    xaxis=dict(gridcolor="#1B2A3A", color=LIGHT),
    yaxis=dict(gridcolor="#1B2A3A", color=LIGHT),
    title=dict(text="Alert Volume Over Time", font=dict(color=WHITE, size=14))
)

# SAR donut
fig_donut = go.Figure(go.Pie(
    labels=sar["status"], values=sar["count"],
    hole=0.6,
    marker=dict(colors=[BLUE2, CYAN, GREEN, AMBER, RED]),
))
fig_donut.update_layout(
    paper_bgcolor=CARD_BG, plot_bgcolor=CARD_BG,
    font=dict(color=LIGHT), margin=dict(l=10, r=10, t=30, b=10),
    legend=dict(bgcolor=CARD_BG, font=dict(color=LIGHT)),
    title=dict(text="Alert Status Distribution", font=dict(color=WHITE, size=14))
)

# Transaction volume bar
txn_by_format = txn_summary.groupby("payment_format")["total_volume"].sum().reset_index()
fig_txn = px.bar(
    txn_by_format, x="payment_format", y="total_volume",
    color="payment_format",
    color_discrete_sequence=[BLUE2, CYAN, AMBER, GREEN, RED, "#8E44AD", "#E67E22"],
)
fig_txn.update_layout(
    paper_bgcolor=CARD_BG, plot_bgcolor=CARD_BG,
    font=dict(color=LIGHT), margin=dict(l=40, r=20, t=30, b=60),
    showlegend=False,
    xaxis=dict(gridcolor="#1B2A3A", color=LIGHT),
    yaxis=dict(gridcolor="#1B2A3A", color=LIGHT),
    title=dict(text="Transaction Volume by Payment Format", font=dict(color=WHITE, size=14))
)

PAGE_OVERVIEW = html.Div([
    html.Div("Executive Overview", style={
        "fontSize": "22px", "fontWeight": "800",
        "color": WHITE, "marginBottom": "20px"
    }),

    # Filter row
    dbc.Row([
        dbc.Col([
            html.Label("Risk Level", style={"color": "#95A5A6", "fontSize": "11px"}),
            dcc.Dropdown(
                id="filter-risk",
                options=[{"label": "All", "value": "All"},
                         {"label": "HIGH", "value": "HIGH"},
                         {"label": "MEDIUM", "value": "MEDIUM"},
                         {"label": "LOW", "value": "LOW"}],
                value="All",
                style={"background": CARD_BG, "color": NAVY, "fontSize": "13px"},
                className="dark-dropdown"
            )
        ], width=2),
        dbc.Col([
            html.Label("Payment Format", style={"color": "#95A5A6", "fontSize": "11px"}),
            dcc.Dropdown(
                id="filter-format",
                options=[{"label": "All", "value": "All"}] + [
                    {"label": f, "value": f}
                    for f in sorted(alerts["payment_format"].dropna().unique())
                ],
                value="All",
                style={"background": CARD_BG, "color": NAVY, "fontSize": "13px"},
            )
        ], width=2),
    ], style={"marginBottom": "20px"}),

    # KPI cards
    dbc.Row([
        kpi_card("Total Alerts",          f"{total_alerts:,}",   BLUE2,  "🚨"),
        kpi_card("Medium Risk",           f"{medium_risk:,}",    AMBER,  "⚠️"),
        kpi_card("Avg Risk Score",        f"{avg_score}",        CYAN,   "📈"),
        kpi_card("Confirmed Laundering",  f"{confirmed_laund}",  RED,    "🔴"),
        kpi_card("Ring Accounts",         f"{ring_accounts}",    GREEN,  "🕸️"),
    ], className="g-3", style={"marginBottom": "24px"}),

    # Charts row 1
    dbc.Row([
        dbc.Col(
            dbc.Card(dcc.Graph(figure=fig_daily, config={"displayModeBar": False}),
                     style={"background": CARD_BG, "border": "none", "borderRadius": "10px"}),
            width=8
        ),
        dbc.Col(
            dbc.Card(dcc.Graph(figure=fig_donut, config={"displayModeBar": False}),
                     style={"background": CARD_BG, "border": "none", "borderRadius": "10px"}),
            width=4
        ),
    ], className="g-3", style={"marginBottom": "20px"}),

    # Charts row 2
    dbc.Row([
        dbc.Col(
            dbc.Card(dcc.Graph(figure=fig_txn, config={"displayModeBar": False}),
                     style={"background": CARD_BG, "border": "none", "borderRadius": "10px"}),
            width=12
        ),
    ], className="g-3"),
])

# ── PAGE 2 — Alert Triage Queue ────────────────────────────────────
fig_typology = px.bar(
    typology.head(7), x="alert_count", y="rule_name",
    orientation="h",
    color="alert_count",
    color_continuous_scale=[[0, BLUE2], [1, RED]],
)
fig_typology.update_layout(
    paper_bgcolor=CARD_BG, plot_bgcolor=CARD_BG,
    font=dict(color=LIGHT), margin=dict(l=10, r=20, t=30, b=20),
    coloraxis_showscale=False,
    xaxis=dict(gridcolor="#1B2A3A", color=LIGHT),
    yaxis=dict(gridcolor="#1B2A3A", color=LIGHT, autorange="reversed"),
    title=dict(text="Alerts by Typology (BSA Rule)", font=dict(color=WHITE, size=14))
)

PAGE_TRIAGE = html.Div([
    html.Div("Alert Triage Queue", style={
        "fontSize": "22px", "fontWeight": "800",
        "color": WHITE, "marginBottom": "20px"
    }),

    # Status filter
    dbc.Row([
        dbc.Col([
            html.Label("Filter by Status", style={"color": "#95A5A6", "fontSize": "11px"}),
            dcc.Dropdown(
                id="triage-status-filter",
                options=[{"label": "All", "value": "All"},
                         {"label": "Open", "value": "open"},
                         {"label": "Reviewing", "value": "reviewing"},
                         {"label": "SAR Filed", "value": "sar_filed"}],
                value="All",
                style={"color": NAVY, "fontSize": "13px"}
            )
        ], width=3),
        dbc.Col([
            html.Label("Min Risk Score", style={"color": "#95A5A6", "fontSize": "11px"}),
            dcc.Slider(0.4, 1.0, 0.05,
                       value=0.4, id="triage-score-slider",
                       marks={i/10: {"label": str(i/10), "style": {"color": LIGHT}}
                              for i in range(4, 11)},
                       tooltip={"placement": "bottom"})
        ], width=5),
    ], style={"marginBottom": "20px"}),

    dbc.Row([
        # Alert table
        dbc.Col([
            dbc.Card([
                html.Div("Alert Queue — sorted by Risk Score", style={
                    "padding": "12px 16px", "color": WHITE,
                    "fontWeight": "600", "fontSize": "13px",
                    "borderBottom": "1px solid #1B2A3A"
                }),
                dash_table.DataTable(
                    id="alert-table",
                    columns=[
                        {"name": "Alert ID",       "id": "alert_id",       "type": "text"},
                        {"name": "Score",          "id": "combined_score", "type": "numeric",
                         "format": {"specifier": ".3f"}},
                        {"name": "Risk",           "id": "risk_level",     "type": "text"},
                        {"name": "Rules",          "id": "rule_flags_str", "type": "text"},
                        {"name": "Anomaly",        "id": "anomaly_score",  "type": "numeric",
                         "format": {"specifier": ".3f"}},
                        {"name": "Graph",          "id": "graph_score",    "type": "numeric",
                         "format": {"specifier": ".3f"}},
                        {"name": "Status",         "id": "status",         "type": "text"},
                        {"name": "Amount",         "id": "amount_paid",    "type": "numeric",
                         "format": {"specifier": ",.0f"}},
                    ],
                    data=alerts.sort_values("combined_score", ascending=False)[[
                        "alert_id", "combined_score", "risk_level",
                        "rule_flags_str", "anomaly_score", "graph_score",
                        "status", "amount_paid"
                    ]].head(100).to_dict("records"),
                    page_size=15,
                    sort_action="native",
                    filter_action="native",
                    row_selectable="single",
                    style_table={"overflowX": "auto"},
                    style_header={
                        "backgroundColor": BLUE1,
                        "color": WHITE, "fontWeight": "600",
                        "fontSize": "11px", "border": "none",
                        "textTransform": "uppercase", "letterSpacing": "1px"
                    },
                    style_cell={
                        "backgroundColor": CARD_BG, "color": LIGHT,
                        "border": "1px solid #1B2A3A",
                        "fontSize": "12px", "padding": "8px",
                        "maxWidth": "160px", "overflow": "hidden",
                        "textOverflow": "ellipsis"
                    },
                    style_data_conditional=[
                        {"if": {"filter_query": '{risk_level} = "HIGH"',
                                "column_id": "risk_level"},
                         "color": RED, "fontWeight": "bold"},
                        {"if": {"filter_query": '{risk_level} = "MEDIUM"',
                                "column_id": "risk_level"},
                         "color": AMBER, "fontWeight": "bold"},
                        {"if": {"state": "selected"},
                         "backgroundColor": BLUE1, "border": f"1px solid {CYAN}"},
                    ],
                )
            ], style={"background": CARD_BG, "border": "none", "borderRadius": "10px"}),
        ], width=8),

        # Typology chart
        dbc.Col([
            dbc.Card(
                dcc.Graph(figure=fig_typology, config={"displayModeBar": False},
                          style={"height": "380px"}),
                style={"background": CARD_BG, "border": "none", "borderRadius": "10px"}
            ),
            # Narrative card
            dbc.Card([
                html.Div("📋 Alert Narrative", style={
                    "padding": "10px 14px", "color": WHITE,
                    "fontWeight": "600", "fontSize": "12px",
                    "borderBottom": "1px solid #1B2A3A"
                }),
                html.Div(id="narrative-box", style={
                    "padding": "12px", "color": "#BDC3C7",
                    "fontSize": "12px", "lineHeight": "1.6",
                    "minHeight": "80px"
                }, children="Select a row in the table to see the AI-generated narrative.")
            ], style={
                "background": CARD_BG, "border": "none",
                "borderRadius": "10px", "marginTop": "12px"
            })
        ], width=4),
    ], className="g-3"),
])

# ── PAGE 3 — Network Graph ─────────────────────────────────────────
fig_scatter = px.scatter(
    top_acc, x="unique_counterparties", y="max_score",
    size="total_volume", color="max_graph_score",
    hover_data=["from_account", "alert_count", "cluster_id"],
    color_continuous_scale=[[0, BLUE2], [0.5, AMBER], [1, RED]],
    size_max=40,
    labels={
        "unique_counterparties": "Unique Counterparties",
        "max_score": "Max Risk Score",
        "max_graph_score": "Graph Score"
    }
)
fig_scatter.update_layout(
    paper_bgcolor=CARD_BG, plot_bgcolor=CARD_BG,
    font=dict(color=LIGHT), margin=dict(l=40, r=20, t=30, b=40),
    xaxis=dict(gridcolor="#1B2A3A", color=LIGHT),
    yaxis=dict(gridcolor="#1B2A3A", color=LIGHT),
    coloraxis_colorbar=dict(tickfont=dict(color=LIGHT), title=dict(text="Graph Score", font=dict(color=LIGHT))),
    title=dict(text="Account Risk vs Network Connectivity", font=dict(color=WHITE, size=14))
)

fig_top_bar = px.bar(
    top_acc.head(10), x="alert_count", y="from_account",
    orientation="h", color="max_score",
    color_continuous_scale=[[0, BLUE2], [1, RED]],
)
fig_top_bar.update_layout(
    paper_bgcolor=CARD_BG, plot_bgcolor=CARD_BG,
    font=dict(color=LIGHT), margin=dict(l=10, r=20, t=30, b=20),
    coloraxis_showscale=False,
    xaxis=dict(gridcolor="#1B2A3A", color=LIGHT),
    yaxis=dict(gridcolor="#1B2A3A", color=LIGHT, autorange="reversed"),
    title=dict(text="Top 10 Accounts by Alert Count", font=dict(color=WHITE, size=14))
)

PAGE_NETWORK = html.Div([
    html.Div("Network Graph View", style={
        "fontSize": "22px", "fontWeight": "800",
        "color": WHITE, "marginBottom": "20px"
    }),

    # KPI row
    dbc.Row([
        kpi_card("Total Accounts",    f"{len(top_acc):,}",          BLUE2, "👤"),
        kpi_card("Ring Accounts",     f"{ring_accounts}",            RED,   "🔄"),
        kpi_card("Max Graph Score",   f"{top_acc['max_graph_score'].max():.3f}", AMBER, "📊"),
        kpi_card("Avg Counterparties",f"{top_acc['unique_counterparties'].mean():.1f}", CYAN, "🔗"),
    ], className="g-3", style={"marginBottom": "24px"}),

    dbc.Row([
        dbc.Col(
            dbc.Card(dcc.Graph(figure=fig_scatter, config={"displayModeBar": False}),
                     style={"background": CARD_BG, "border": "none", "borderRadius": "10px"}),
            width=8
        ),
        dbc.Col(
            dbc.Card(dcc.Graph(figure=fig_top_bar, config={"displayModeBar": False}),
                     style={"background": CARD_BG, "border": "none", "borderRadius": "10px"}),
            width=4
        ),
    ], className="g-3", style={"marginBottom": "20px"}),

    # Top accounts table
    dbc.Row([
        dbc.Col([
            dbc.Card([
                html.Div("Top 100 High-Risk Accounts", style={
                    "padding": "12px 16px", "color": WHITE,
                    "fontWeight": "600", "fontSize": "13px",
                    "borderBottom": "1px solid #1B2A3A"
                }),
                dash_table.DataTable(
                    columns=[
                        {"name": "Account",           "id": "from_account"},
                        {"name": "Alerts",            "id": "alert_count",           "type": "numeric"},
                        {"name": "Max Score",         "id": "max_score",             "type": "numeric",
                         "format": {"specifier": ".3f"}},
                        {"name": "Graph Score",       "id": "max_graph_score",       "type": "numeric",
                         "format": {"specifier": ".3f"}},
                        {"name": "Volume ($)",        "id": "total_volume",          "type": "numeric",
                         "format": {"specifier": ",.0f"}},
                        {"name": "Counterparties",    "id": "unique_counterparties", "type": "numeric"},
                        {"name": "Cluster ID",        "id": "cluster_id"},
                    ],
                    data=top_acc.to_dict("records"),
                    page_size=10,
                    sort_action="native",
                    style_table={"overflowX": "auto"},
                    style_header={
                        "backgroundColor": BLUE1, "color": WHITE,
                        "fontWeight": "600", "fontSize": "11px",
                        "border": "none", "textTransform": "uppercase"
                    },
                    style_cell={
                        "backgroundColor": CARD_BG, "color": LIGHT,
                        "border": "1px solid #1B2A3A",
                        "fontSize": "12px", "padding": "8px"
                    },
                    style_data_conditional=[
                        {"if": {"filter_query": "{max_score} >= 0.6",
                                "column_id": "max_score"},
                         "color": RED, "fontWeight": "bold"},
                    ],
                )
            ], style={"background": CARD_BG, "border": "none", "borderRadius": "10px"})
        ], width=12),
    ], className="g-3"),
])

# ── PAGE 4 — Model Performance ─────────────────────────────────────
# Score distribution
fig_scores = go.Figure()
fig_scores.add_trace(go.Bar(
    x=scores["score_band"], y=scores["alert_count"],
    name="Total Alerts", marker_color=BLUE2
))
if "confirmed_laundering" in scores.columns:
    fig_scores.add_trace(go.Bar(
        x=scores["score_band"], y=scores["confirmed_laundering"],
        name="Confirmed Laundering", marker_color=RED
    ))
fig_scores.update_layout(
    barmode="overlay", paper_bgcolor=CARD_BG, plot_bgcolor=CARD_BG,
    font=dict(color=LIGHT), margin=dict(l=40, r=20, t=30, b=40),
    xaxis=dict(gridcolor="#1B2A3A", color=LIGHT, title="Score Band"),
    yaxis=dict(gridcolor="#1B2A3A", color=LIGHT, title="Count"),
    legend=dict(bgcolor=CARD_BG, font=dict(color=LIGHT)),
    title=dict(text="Alert Score Distribution", font=dict(color=WHITE, size=14))
)

# Detection method breakdown
method_counts = alerts["detection_method"].value_counts().reset_index()
method_counts.columns = ["method", "count"]
fig_method = px.pie(
    method_counts, values="count", names="method",
    hole=0.5,
    color_discrete_sequence=[BLUE2, CYAN, AMBER]
)
fig_method.update_layout(
    paper_bgcolor=CARD_BG, plot_bgcolor=CARD_BG,
    font=dict(color=LIGHT), margin=dict(l=10, r=10, t=30, b=10),
    legend=dict(bgcolor=CARD_BG, font=dict(color=LIGHT)),
    title=dict(text="Detection Method Breakdown", font=dict(color=WHITE, size=14))
)

# FP rate gauge
fp_pct = 0.0  # 0% — no alerts closed as FP yet
fig_gauge = go.Figure(go.Indicator(
    mode="gauge+number+delta",
    value=fp_pct,
    delta={"reference": 15, "increasing": {"color": RED}, "decreasing": {"color": GREEN}},
    title={"text": "False Positive Rate %", "font": {"color": WHITE, "size": 13}},
    number={"suffix": "%", "font": {"color": WHITE, "size": 28}},
    gauge={
        "axis":  {"range": [0, 100], "tickcolor": LIGHT},
        "bar":   {"color": CYAN},
        "bgcolor": CARD_BG,
        "bordercolor": "#1B2A3A",
        "steps": [
            {"range": [0,  15], "color": "#0E2030"},
            {"range": [15, 30], "color": "#1A0E0E"},
            {"range": [30,100], "color": "#2A0808"},
        ],
        "threshold": {
            "line": {"color": AMBER, "width": 3},
            "thickness": 0.75, "value": 15
        }
    }
))
fig_gauge.update_layout(
    paper_bgcolor=CARD_BG,
    font=dict(color=LIGHT),
    margin=dict(l=20, r=20, t=50, b=20),
    height=260
)

# Anomaly score distribution
fig_anomaly = px.histogram(
    alerts, x="anomaly_score", nbins=30,
    color_discrete_sequence=[CYAN],
)
fig_anomaly.update_layout(
    paper_bgcolor=CARD_BG, plot_bgcolor=CARD_BG,
    font=dict(color=LIGHT), margin=dict(l=40, r=20, t=30, b=40),
    xaxis=dict(gridcolor="#1B2A3A", color=LIGHT, title="Anomaly Score"),
    yaxis=dict(gridcolor="#1B2A3A", color=LIGHT, title="Count"),
    title=dict(text="ML Anomaly Score Distribution", font=dict(color=WHITE, size=14))
)

PAGE_MODEL = html.Div([
    html.Div("Model Performance", style={
        "fontSize": "22px", "fontWeight": "800",
        "color": WHITE, "marginBottom": "20px"
    }),

    # KPI row
    dbc.Row([
        kpi_card("Total Alerts",    f"{total_alerts:,}",                       BLUE2, "📊"),
        kpi_card("Avg Score",       f"{avg_score}",                            CYAN,  "🎯"),
        kpi_card("ML High Risk",    f"{(alerts['anomaly_score']>0.7).sum():,}", RED,   "🤖"),
        kpi_card("FP Rate",         "0.0%",                                    GREEN, "✅"),
    ], className="g-3", style={"marginBottom": "24px"}),

    dbc.Row([
        dbc.Col(
            dbc.Card(dcc.Graph(figure=fig_scores, config={"displayModeBar": False}),
                     style={"background": CARD_BG, "border": "none", "borderRadius": "10px"}),
            width=6
        ),
        dbc.Col(
            dbc.Card(dcc.Graph(figure=fig_anomaly, config={"displayModeBar": False}),
                     style={"background": CARD_BG, "border": "none", "borderRadius": "10px"}),
            width=6
        ),
    ], className="g-3", style={"marginBottom": "20px"}),

    dbc.Row([
        dbc.Col(
            dbc.Card(dcc.Graph(figure=fig_method, config={"displayModeBar": False},
                               style={"height": "280px"}),
                     style={"background": CARD_BG, "border": "none", "borderRadius": "10px"}),
            width=5
        ),
        dbc.Col(
            dbc.Card(dcc.Graph(figure=fig_gauge, config={"displayModeBar": False},
                               style={"height": "280px"}),
                     style={"background": CARD_BG, "border": "none", "borderRadius": "10px"}),
            width=4
        ),
        dbc.Col([
            dbc.Card([
                html.Div("Score Band Breakdown", style={
                    "padding": "10px 14px", "color": WHITE,
                    "fontWeight": "600", "fontSize": "12px",
                    "borderBottom": "1px solid #1B2A3A"
                }),
                dash_table.DataTable(
                    columns=[
                        {"name": "Score Band",    "id": "score_band"},
                        {"name": "Alerts",        "id": "alert_count",         "type": "numeric"},
                        {"name": "Confirmed",     "id": "confirmed_laundering", "type": "numeric"},
                    ],
                    data=scores.to_dict("records"),
                    style_table={"overflowX": "auto"},
                    style_header={
                        "backgroundColor": BLUE1, "color": WHITE,
                        "fontWeight": "600", "fontSize": "11px",
                        "border": "none"
                    },
                    style_cell={
                        "backgroundColor": CARD_BG, "color": LIGHT,
                        "border": "1px solid #1B2A3A",
                        "fontSize": "12px", "padding": "8px",
                        "textAlign": "center"
                    },
                )
            ], style={"background": CARD_BG, "border": "none",
                      "borderRadius": "10px", "height": "280px",
                      "overflowY": "auto"})
        ], width=3),
    ], className="g-3"),
])

# ── App layout ─────────────────────────────────────────────────────
app = dash.Dash(
    __name__,
    external_stylesheets=[dbc.themes.CYBORG],
    suppress_callback_exceptions=True
)
app.title = "AML Triage System"

app.layout = html.Div([
    dcc.Store(id="current-page", data="overview"),
    SIDEBAR_LAYOUT,

    # Main content area
    html.Div([
        # Header bar
        html.Div([
            html.Div([
                html.Span("AML Transaction Monitoring & Alert Triage System",
                          style={"color": WHITE, "fontWeight": "700",
                                 "fontSize": "16px"}),
            ]),
            html.Div([
                html.Span("🔴 LIVE", style={"color": RED, "fontSize": "12px",
                                              "marginRight": "16px"}),
                html.Span("Last run: Phase 4 Detection Engine",
                          style={"color": "#5D6D7E", "fontSize": "11px"}),
            ])
        ], style={
            "display": "flex", "justifyContent": "space-between",
            "alignItems": "center", "padding": "14px 24px",
            "background": CARD_BG, "borderBottom": "1px solid #1B2A3A",
            "marginBottom": "24px"
        }),

        # Page content
        html.Div(id="page-content", style={"padding": "0 24px 24px"}),

    ], style={
        "marginLeft": "200px",
        "minHeight": "100vh",
        "background": NAVY,
    })
], style={"background": NAVY, "fontFamily": "'Segoe UI', sans-serif"})


# ── Callbacks ──────────────────────────────────────────────────────

@app.callback(
    Output("page-content", "children"),
    Output("current-page", "data"),
    Input({"type": "nav-btn", "index": "overview"}, "n_clicks"),
    Input({"type": "nav-btn", "index": "triage"},   "n_clicks"),
    Input({"type": "nav-btn", "index": "network"},  "n_clicks"),
    Input({"type": "nav-btn", "index": "model"},    "n_clicks"),
    prevent_initial_call=False
)
def navigate(n1, n2, n3, n4):
    ctx = dash.callback_context
    if not ctx.triggered:
        return PAGE_OVERVIEW, "overview"
    btn_id = ctx.triggered[0]["prop_id"]
    if "triage"  in btn_id: return PAGE_TRIAGE,  "triage"
    if "network" in btn_id: return PAGE_NETWORK, "network"
    if "model"   in btn_id: return PAGE_MODEL,   "model"
    return PAGE_OVERVIEW, "overview"


@app.callback(
    Output("narrative-box", "children"),
    Input("alert-table", "selected_rows"),
    prevent_initial_call=True
)
def show_narrative(selected_rows):
    if not selected_rows:
        return "Select a row in the table to see the AI-generated narrative."
    idx = selected_rows[0]
    row = alerts.sort_values("combined_score", ascending=False).iloc[idx]
    narrative = row.get("llm_narrative", "No narrative available.")
    return html.Div([
        html.Div(f"Alert: {str(row['alert_id'])[:18]}...",
                 style={"color": CYAN, "fontWeight": "600",
                        "marginBottom": "6px", "fontSize": "11px"}),
        html.Div(narrative, style={"color": LIGHT, "lineHeight": "1.6"})
    ])


if __name__ == "__main__":
    print("\n  AML Triage Dashboard starting...")
    print("  Open: http://localhost:8050\n")
    app.run(debug=False, port=8050)
