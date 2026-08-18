# AML Transaction Monitoring & Alert Triage System

![CI](https://github.com/YOUR_GITHUB_USERNAME/aml-triage-system/actions/workflows/ci.yml/badge.svg)
![Python](https://img.shields.io/badge/Python-3.12-blue)
![FastAPI](https://img.shields.io/badge/FastAPI-0.139-green)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-16-blue)
![License](https://img.shields.io/badge/License-MIT-yellow)

An end-to-end financial crime detection system built on the **IBM AML synthetic dataset** (19M transactions). Combines BSA rule-based detection, ML anomaly scoring, graph-based ring detection, and LLM-generated analyst narratives — all containerised and deployed via CI/CD.

---

## What It Does

| Layer | Technology | Output |
|---|---|---|
| Data Ingestion | Python + PyArrow | 19M rows, chunked, validated |
| GDPR Compliance | HMAC-SHA256 pseudonymisation | Tokenised IDs, retention policy |
| SQL Detection | PostgreSQL CTEs + Window Functions | Structuring, layering, circular chains |
| Rule Engine | Python (BSA rules) | 7 rule flags per transaction |
| ML Anomaly | Isolation Forest (scikit-learn) | Anomaly score 0→1 |
| Graph Analysis | NetworkX (Louvain + PageRank) | Ring detection, hub accounts |
| LLM Narratives | Ollama + Llama 3 (local, GDPR-safe) | SAR-ready analyst text |
| Alert Store | PostgreSQL | 4,559 alerts with full audit log |
| REST API | FastAPI + uvicorn | 6 endpoints, Swagger UI |
| Dashboard | Plotly Dash | 4-page interactive dashboard |
| DevOps | Docker + GitHub Actions + Azure | CI/CD pipeline |

---

## Dashboard Pages

| Page | What it shows |
|---|---|
| Executive Overview | KPI cards, alert volume, transaction trends |
| Alert Triage Queue | Sortable alert table, typology breakdown, LLM narrative viewer |
| Network Graph | Account risk scatter, top 100 high-risk accounts |
| Model Performance | Score distribution, detection method breakdown, FP rate gauge |

---

## Tech Stack

```
Python 3.12         pandas · pyarrow · scikit-learn · networkx · ollama
PostgreSQL 16       psycopg2 · SQLAlchemy
FastAPI             pydantic · uvicorn · httpx
Plotly Dash         dash-bootstrap-components
Docker              docker-compose
GitHub Actions      CI (pytest) + CD (Azure Container Apps)
```

---

## Project Structure

```
aml-triage-system/
├── data/               # ingestion script + processed parquet files
├── privacy/            # HMAC pseudonymisation module
├── sql/                # schema, CTEs, indexes, alert store loader
├── ml/                 # rule engine, Isolation Forest, graph, LLM, orchestrator
├── api/                # FastAPI app (main, models, routes)
├── dashboard/          # Plotly Dash app + CSV exports
├── devops/             # Dockerfile, docker-compose, Azure config
├── .github/workflows/  # CI (pytest) + CD (Azure deploy)
├── tests/              # 12 pytest tests
└── docs/               # GDPR data retention policy
```

---

## Quick Start

```bash
# 1. Clone
git clone https://github.com/YOUR_GITHUB_USERNAME/aml-triage-system
cd aml-triage-system

# 2. Create virtual environment
python3.12 -m venv .venv && source .venv/bin/activate

# 3. Install dependencies
pip install -r requirements.txt

# 4. Copy and configure environment
cp .env.example .env
# Edit .env — set DB credentials and PSEUDO_SALT

# 5. Run ingestion pipeline
python data/ingest.py

# 6. Run pseudonymisation
python privacy/pseudonymizer.py

# 7. Set up database + load data
python sql/alert_store.py

# 8. Run detection engine
python -m ml.orchestrator

# 9. Start API
uvicorn api.main:app --reload --port 8000

# 10. Start dashboard
python dashboard/app.py
```

API docs: http://localhost:8000/docs  
Dashboard: http://localhost:8050

---

## Run with Docker

```bash
docker-compose -f devops/docker/docker-compose.yml up --build
```

---

## Run Tests

```bash
pytest tests/ -v
```

---

## GDPR Compliance

- All account and bank IDs are pseudonymised using HMAC-SHA256 before reaching any dashboard, API response, or ML pipeline
- Secret salt stored in `.env` only — never committed to version control
- Token map stored in access-controlled PostgreSQL table — never exposed via API
- Full data retention policy documented in `docs/gdpr_data_retention_policy.md`
- Audit log records every data access event

---

## Dataset

**IBM Transactions for Anti-Money Laundering (AML)**  
[Kaggle — ealtman2019](https://www.kaggle.com/datasets/ealtman2019/ibm-transactions-for-anti-money-laundering-aml)  
Fully synthetic — no real individuals represented.

---

## CI/CD Pipeline

```
Push to GitHub
    → GitHub Actions CI runs pytest (12 tests)
        → On merge to main: build Docker image
            → Push to Azure Container Registry
                → Deploy to Azure Container Apps
```
