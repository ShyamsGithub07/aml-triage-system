# Data Retention & Privacy Policy
## AML Transaction Monitoring & Alert Triage System

**Version:** 1.0  
**Effective Date:** August 2026  
**Review Date:** August 2027  
**Owner:** Data Engineering / Compliance Team  

---

## 1. Purpose

This document defines the data retention, privacy, and pseudonymization
policy for the AML Transaction Monitoring & Alert Triage System.

The system ingests synthetic financial transaction data to detect
suspicious activity patterns consistent with money laundering typologies
(structuring, layering, fan-in/fan-out, circular chains). It produces
risk-scored alerts with plain-English narratives for investigator review.

This policy exists to:
- Demonstrate compliance with the UK GDPR and EU GDPR principles
- Define how long each category of data is retained and why
- Document the pseudonymization approach used to protect identity data
- Establish the process for data deletion when retention periods expire
- Provide a reference for auditors, regulators, and data protection officers

This policy applies to all data processed, stored, or transmitted by the
system — including raw inputs, processed outputs, alert records, audit
logs, and the token mapping table.

---

## 2. Data Classification

The system handles the following data categories:

| Data Category | Description | Personal Data? | Sensitivity |
|---|---|---|---|
| Raw transaction data | IBM AML synthetic CSV — account IDs, amounts, timestamps, currencies | No — fully synthetic | Low |
| Pseudonymized transaction data | Same as above with account/bank IDs replaced by HMAC tokens | No — tokens are non-reversible without the salt | Low |
| Token map | Mapping of HMAC token → original synthetic ID | No — synthetic IDs only | High (access-controlled) |
| Alert records | Risk scores, rule flags, ML scores, LLM narratives per flagged transaction | No — references tokens only, not real individuals | Medium |
| Audit logs | Record of who accessed what data and when | Yes — contains analyst usernames and access timestamps | High |
| Model artefacts | Trained Isolation Forest model weights, graph snapshots | No | Low |

**Important note on synthetic data:**  
The IBM AML dataset contains no real customer, account, or bank data.
All identifiers are synthetically generated. No real data subject is
represented in this system. Pseudonymization is applied as a
demonstration of production-grade compliance practice, and to ensure
the system architecture is safe to adapt for real data in future.

---

## 3. Retention Periods

Retention periods follow the principle of storage limitation (UK GDPR
Article 5(1)(e)) — data is kept no longer than necessary for its purpose.

| Data Category | Retention Period | Justification |
|---|---|---|
| Raw transaction CSV (source files) | 90 days from ingestion | Source audit trail; deleted after processed parquet is verified |
| Processed/pseudonymized parquet | 12 months | Required for model retraining cycle and backtesting |
| Token map | 12 months (aligned with parquet) | Required to support law enforcement de-pseudonymization requests in a real deployment |
| Alert records (open) | Until case is closed + 6 years | Aligns with UK financial crime record-keeping requirements (POCA 2002, MLR 2017) |
| Alert records (closed / SAR filed) | 6 years from closure | Regulatory requirement for SAR retention |
| Audit logs | 12 months rolling | Security monitoring and access review |
| Model artefacts | Duration of model version + 6 months | Required for model governance and explainability audits |

**Regulatory basis for 6-year alert retention:**  
The Proceeds of Crime Act 2002 (POCA) and Money Laundering Regulations
2017 (MLR 2017) require financial institutions to retain records related
to suspicious activity reports (SARs) and customer due diligence for a
minimum of 5 years. We retain for 6 years to provide a one-year buffer.

---

## 4. Pseudonymization Approach

### What is pseudonymized

The following fields are tokenized before any data reaches the dashboard,
API responses, or ML pipeline outputs:

- `from_account` — sending account identifier
- `to_account` — receiving account identifier
- `from_bank` — sending bank identifier
- `to_bank` — receiving bank identifier

Amounts, timestamps, currencies, payment formats, and laundering labels
are NOT pseudonymized — they contain no identifying information.

### How tokenization works

Each ID is tokenized using **HMAC-SHA256**:

```
token = HMAC-SHA256(key = PSEUDO_SALT, message = raw_id)[:16]
```

Properties of this approach:
- **Deterministic** — the same raw ID always produces the same token,
  allowing joins to work correctly across tables without exposing IDs
- **One-way** — the token cannot be reversed to the original ID without
  knowing the secret salt
- **Collision-resistant** — SHA-256 makes accidental token collisions
  computationally infeasible
- **Keyed** — unlike plain SHA-256, HMAC requires the secret salt,
  preventing dictionary attacks on known ID formats

### Secret salt management

- The salt is a randomly generated 32-character string
- Stored in the `.env` file on the deployment server only
- Never committed to version control (`.gitignore` excludes `.env`)
- Rotated annually or upon suspected compromise
- In Azure deployment: stored as an Azure Key Vault secret,
  injected as an environment variable at container startup

### Token map storage and access

The `token_map` table in PostgreSQL stores the token → original_id
mapping. Access controls:

- Read access: DBA role only
- No API endpoint exposes the token map
- No dashboard page connects to the token map
- Queried only under a formal law enforcement or regulatory request
- All access to the token map is recorded in the audit log

---

## 5. Data Subject Rights

### Current system (synthetic data)

The IBM AML dataset is fully synthetic. No real individuals are
represented. Therefore, no data subject rights under UK GDPR Article 15-22
apply to the current dataset.

This is explicitly documented to prevent any misunderstanding during
audit or regulatory review.

### In a real production deployment

If this system were adapted to process real customer transaction data,
the following rights would apply and must be supported:

| Right | Article | System obligation |
|---|---|---|
| Right of access | Art. 15 | Provide all data held on a subject within 30 days |
| Right to rectification | Art. 16 | Correct inaccurate personal data on request |
| Right to erasure | Art. 17 | Delete all data on a subject; requires de-pseudonymization via token map |
| Right to restriction | Art. 18 | Halt processing of a subject's data on request |
| Right to data portability | Art. 20 | Export subject's data in machine-readable format |
| Right to object | Art. 21 | Stop processing where legitimate interest is the legal basis |

**Note on erasure and AML obligations:**  
In a real AML system, the right to erasure may be overridden by
legal obligations under MLR 2017 and POCA 2002 where records are
required for regulatory compliance or ongoing investigations.

---

## 6. Data Deletion Process

When a retention period expires, data is deleted as follows:

### Automated deletion (scheduled)
A monthly scheduled job (Azure DevOps pipeline) runs a deletion script
that:
1. Identifies records past their retention date
2. Logs the deletion action to the audit log (record count, table, timestamp)
3. Executes `DELETE` or `DROP PARTITION` on the relevant PostgreSQL table
4. Verifies row count post-deletion
5. Sends a confirmation to the compliance team

### Manual deletion on request
For law enforcement or data subject requests:
1. Request is logged and assigned a case reference
2. DBA locates records using the token map
3. Records are exported for the requesting authority if required
4. Records are then deleted per the erasure request
5. Deletion is recorded in the audit log with the case reference

### Secure deletion
- Database: `DELETE` with `VACUUM` to reclaim storage and prevent
  recovery from free space
- Files: Parquet files are deleted with OS-level deletion; in Azure
  Blob Storage, soft-delete is disabled for data subject erasure requests
- Logs: Audit logs are archived to cold storage after 3 months,
  then permanently deleted at the 12-month mark

---

## 7. Review Date

This policy is reviewed annually or upon any of the following triggers:

- Change in applicable legislation (UK GDPR, MLR, POCA)
- New data category introduced to the system
- Security incident affecting pseudonymization integrity
- Change in cloud provider or infrastructure

**Next scheduled review:** August 2027  
**Policy owner:** Data Engineering / Compliance Team  
**Approved by:** [Data Protection Officer — to be assigned in production]

---

*This document was produced as part of a portfolio AML analytics project
using synthetic data. It is intended to demonstrate production-grade
compliance documentation practice for Financial Crime / AML roles.*
