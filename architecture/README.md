# Duplicate Audit Tool — Application Architecture

![Functional and deployment architecture](duplicate_audit_architecture.svg)

## Data flow

| Stage | Technical role |
| --- | --- |
| ERP source | Supplies historical transactions and the current transaction batch as CSV or Excel exports. |
| Data intake | The auditor loads both extracts and selects the shared fields used for matching. |
| Audit processing | Standardizes identifiers, vendor details, amounts, and dates; finds likely candidate pairs; applies exact and fuzzy matching rules. |
| Local storage | SQLite retains a reusable history cache. Current batch and candidate working data are refreshed for each audit. |
| Review and output | Shows exact matches, potential duplicates, and new entries with a score, explanation, and linked history record. Exports Excel audit reports and an optional updated history file. |

**Integration boundary:** The current tool uses file exports from the ERP. It does not connect directly to the ERP or write results back automatically.

Share the [PDF](duplicate_audit_architecture.pdf), [PNG](duplicate_audit_architecture.png), or [SVG](duplicate_audit_architecture.svg) version of the diagram.
