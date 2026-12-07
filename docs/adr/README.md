# Architecture decision records

| ADR | Decision | Status |
|---|---|---|
| [001](001-modular-monolith.md) | One codebase, two process types (API, worker) | Accepted |
| [002](002-postgres-only.md) | PostgreSQL is the only stateful dependency, including the job queue | Accepted |
| [003](003-row-level-security.md) | Tenant isolation enforced by PostgreSQL row-level security | Accepted |
| [004](004-server-side-sessions.md) | Opaque server-side sessions instead of JWTs | Accepted |
| [005](005-calibrated-sample-paths.md) | Uncertainty from backtest residual sample paths, per demand class | Accepted; amended for engine 1.1.0 (recalibrated lower quantiles) |
| [006](006-decisions-from-paths.md) | Order quantities computed from sample paths, lost-sales aware | Accepted |
| [007](007-same-origin-spa.md) | React SPA served from the API origin | Accepted |
| [008](008-tokens-at-send-time.md) | Email tokens are created by the job that sends them | Accepted |
