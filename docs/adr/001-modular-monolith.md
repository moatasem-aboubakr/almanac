# ADR 001: Modular monolith with API and worker processes

## Context
The product has two workloads: short HTTP requests and CPU-heavy forecast runs lasting seconds to
minutes. One engineer builds and operates it.

## Decision
One Python codebase with enforced package boundaries (`engine` has no I/O; `api` calls `services`; only
`services` and `jobs` touch the database). It runs as two process types from one image: `almanac-api`
and `almanac-worker`.

## Alternatives
- Microservices (ingestion, forecasting, API): independent scaling, but network contracts, distributed
  transactions and several deployables for one team. Rejected.
- Forecasting inside the API process: no queue to run, but one heavy run would starve request handling.
  Rejected.

## Consequences
API and worker scale independently by process count. The forecasting engine is importable by the
research benchmark, so the published evaluation runs the same code as production.
