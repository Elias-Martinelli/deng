# Architecture Decision Records

We record only decisions that shape the architecture and that we must be able to
defend orally. Small implementation choices live in code comments and the README.

Format per ADR: Context → Decision → Alternatives Considered → Advantages →
Disadvantages → Consequences. Status is one of **PROPOSED**, **ACCEPTED**,
**SUPERSEDED** (with a link to the superseding ADR).

| ADR | Title | Status | Date |
|---|---|---|---|
| [ADR-001](ADR-001-football-data-source.md) | Football and weather data sources | ACCEPTED | 2026-09-20 |
| [ADR-002](ADR-002-workflow-orchestrator.md) | Workflow orchestrator | ACCEPTED (Dagster) | 2026-09-21 |
| [ADR-003](ADR-003-raw-data-storage.md) | Raw data storage strategy | ACCEPTED | 2026-09-20 |
| [ADR-004](ADR-004-champions-league-scope.md) | Scope: Champions League matches only, free tier only | ACCEPTED | 2026-09-21 |
| [ADR-005](ADR-005-bookmaker-odds-source.md) | Bookmaker odds: The Odds API, fetched by the pipeline under a credit budget | ACCEPTED | 2026-09-22 |
| [ADR-006](ADR-006-multi-league-training-product.md) | Multi-league training product (supersedes ADR-004's CL-only scope) | ACCEPTED | 2026-10-03 |
| [ADR-007](ADR-007-cloud-lake-and-warehouse.md) | The cloud target: Cloud Storage lake, BigQuery warehouse, Terraform - incl. transformation approach (SQL files, no dbt), warehouse model and grain, partitioning and clustering | ACCEPTED | 2026-12-02 |
| [ADR-008](ADR-008-training-seasons.md) | How many past seasons the model gets: 2023-2025, every season the free tier serves, measured with a learning curve | ACCEPTED | 2026-12-02 |

Still open, deliberately: where the orchestrator itself runs in the cloud (it
runs wherever Docker runs and writes to Google Cloud; a Cloud Run job or a VM
would be the next step - see the README's known limitations).
