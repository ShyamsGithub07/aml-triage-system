# AML Transaction Monitoring & Alert Triage System

A financial crime detection system built on synthetic AML data.
Combines rule-based BSA detection, ML anomaly scoring, graph-based
ring detection, and LLM-generated analyst narratives.

## Stack
- **Database**: PostgreSQL 16
- **Language**: Python 3.14
- **ML**: Scikit-learn (Isolation Forest) + NetworkX (graph)
- **LLM**: Ollama + Llama 3 (local, offline, GDPR-safe)
- **API**: FastAPI
- **Dashboard**: Power BI
- **DevOps**: Docker + Azure Container Apps + GitHub Actions

## Project Structure
```
aml-triage-system/
├── data/           # raw and processed datasets
├── sql/            # schema, queries, indexes
├── privacy/        # pseudonymization module + GDPR docs
├── ml/             # detection engine (rules + ML + graph + LLM)
├── api/            # FastAPI application
├── dashboard/      # Power BI exports and connection config
├── devops/         # Dockerfile, docker-compose, Azure pipeline
├── docs/           # GDPR policy, data flow, architecture docs
└── tests/          # pytest test suite
```

## Setup
See docs/setup.md (created in Phase 0)
