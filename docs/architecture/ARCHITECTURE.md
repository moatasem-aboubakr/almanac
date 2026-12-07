# Architecture

Almanac is a modular monolith: one Python codebase that runs as two process types (API and worker), one
PostgreSQL database that holds all state including the job queue, a blob store for uploaded files and run
snapshots, and a React single-page application served from the same origin as the API.

The design choices behind this shape are recorded as ADRs in [docs/adr](../adr/).

## 1. Context

```mermaid
flowchart LR
  user([Seller / analyst]) -->|HTTPS, cookie session| web[Web app<br/>React SPA]
  client([Customer script]) -->|HTTPS, API key| api
  web -->|same-origin JSON| api[API process<br/>FastAPI]
  api --> pg[(PostgreSQL 16<br/>data, RLS, job queue)]
  worker[Worker process<br/>forecast engine] --> pg
  api --> blob[(Blob store<br/>uploads, snapshots)]
  worker --> blob
  api -->|SMTP| mail[Mail server]
  worker -->|SMTP| mail
  stripe[Stripe] -->|signed webhooks| api
  api -->|Checkout / Portal sessions| stripe
```

## 2. Components and boundaries

| Package | Responsibility | May import |
|---|---|---|
| `almanac.engine` | Forecasting and inventory mathematics: cleaning, aggregation, demand classification, models, backtesting, calibration, metrics, reorder policy. Pure functions over data frames; no I/O, no database, no web. | numpy, pandas, scipy, statsforecast, lightgbm |
| `almanac.ingest` | Parsing and validating customer CSV files into canonical records with a data-quality report | engine (cleaning rules) |
| `almanac.db` | SQLAlchemy models, engine and session handling, tenant context (`SET LOCAL app.org_id`) | |
| `almanac.services` | Business logic and transactions: accounts, organizations, uploads, runs, recommendations, billing, audit | db, engine, ingest, storage, mail |
| `almanac.api` | HTTP layer: routing, request and response schemas, authentication dependencies, error mapping | services |
| `almanac.jobs` | Postgres-backed queue (claim, lease, heartbeat, retry) and job handlers | services |
| `almanac.security` | Password hashing, tokens, TOTP, CSRF, rate limiting, security headers | |
| `almanac.storage` | Blob store interface with local-filesystem and S3-compatible backends | |

The engine is the same code in production and in the offline benchmark under [`research/`](../../research/),
so the published evaluation measures exactly what the product runs.

## 3. Request path and tenancy

```mermaid
sequenceDiagram
  participant B as Browser
  participant A as API
  participant P as PostgreSQL
  B->>A: GET /api/v1/orgs/acme/recommendations (cookie + X-CSRF-Token on writes)
  A->>P: look up session by SHA-256(token); load membership for org "acme"
  A->>A: check role allows action and plan entitlement
  A->>P: BEGIN; SET LOCAL app.org_id = <acme id>; SET LOCAL app.user_id = <user id>
  A->>P: SELECT ... FROM recommendations (RLS filters to acme)
  A->>P: COMMIT
  A-->>B: 200 JSON
```

Tenant isolation has two independent layers:

1. The service layer always filters by the organization resolved from the URL and the caller's membership.
2. Every tenant table has `org_id` and a row-level security policy `org_id = current_setting('app.org_id')`,
   with `FORCE ROW LEVEL SECURITY`. The application connects as `almanac_app`, which owns no tables and is
   not a superuser, so the policies always apply. A missing filter in application code returns no rows
   instead of another tenant's rows.

Tables that exist before an organization is known (users, sessions, single-use email tokens, the job queue,
Stripe event log, rate-limit counters) have no tenant column and are reachable only through the services
that own them.

## 4. Upload and forecast pipeline

```mermaid
sequenceDiagram
  participant A as API
  participant S as Blob store
  participant P as PostgreSQL
  participant W as Worker
  A->>S: stream upload to disk while hashing (size limit enforced)
  A->>P: INSERT upload + INSERT job(validate_upload) in one transaction
  W->>P: claim job (FOR UPDATE SKIP LOCKED, lease 5 min)
  W->>S: read file
  W->>W: parse, validate, net cancellations, build quality report
  W->>P: upsert SKUs and daily demand (COPY into staging, merge) + mark upload valid, one transaction
  A->>P: INSERT forecast_run + job(forecast_run)
  W->>P: claim job; load demand and catalogue for the org
  W->>S: write input snapshot (Parquet) and record its SHA-256
  W->>W: engine: aggregate weekly, classify, backtest, select, fit, calibrate, size orders
  W->>P: write forecasts, recommendations, run report; mark run succeeded (one transaction)
```

Jobs are at-least-once. Handlers are idempotent: a forecast run that is retried after a crash deletes any
partial output for that run inside the same transaction that writes the new output. A worker renews its
lease while it works; a crashed worker's lease expires and another worker picks the job up, up to a retry
limit with exponential backoff.

## 5. Forecasting engine

The engine works on weekly buckets (Monday to Sunday). Steps, all executed per forecast origin during
backtests and once at the latest origin for production forecasts:

1. **Clean**: drop non-product codes, net cancellations against the orders they reverse, remove exact
   duplicate lines, cap isolated extreme spikes, trim partial first and last weeks.
2. **Classify** each SKU by average inter-demand interval and squared coefficient of variation
   (Syntetos-Boylan: smooth, erratic, intermittent, lumpy) and by history length.
3. **Forecast** with the candidate models (statistical baselines, intermittent-demand methods, a global
   gradient-boosted model, and an optional pretrained time-series model), selected per demand class on
   rolling-origin backtests that end before the evaluation period.
4. **Calibrate** prediction intervals with conformal residual quantiles computed on those backtests,
   scaled per SKU, for each horizon and for lead-time sums.
5. **Decide**: the reorder point is the service-level quantile of demand over lead time plus review period;
   the suggested order raises the inventory position (on hand + on order) to that level, rounded up to the
   pack size and minimum order quantity.

The research report in [`research/REPORT.md`](../../research/REPORT.md) documents which models are
selected and why, with the measured evidence.

## 6. Data model (summary)

```mermaid
erDiagram
  users ||--o{ sessions : has
  users ||--o{ memberships : has
  organizations ||--o{ memberships : has
  organizations ||--o{ invitations : issues
  organizations ||--o{ api_keys : owns
  organizations ||--o{ uploads : receives
  organizations ||--o{ skus : catalogues
  skus ||--o{ demand_daily : records
  organizations ||--o{ forecast_runs : runs
  forecast_runs ||--o{ forecasts : produces
  forecast_runs ||--o{ recommendations : produces
  forecast_runs ||--o{ run_series : evaluates
  organizations ||--o{ audit_events : logs
```

The full schema, with constraints and indexes, lives in the Alembic migrations under
`backend/migrations/` and is described in [DATA_MODEL.md](DATA_MODEL.md).

## 7. Deployment

```mermaid
flowchart TB
  subgraph host [Container host]
    proxy[Reverse proxy, TLS] --> api1[api]
    api1 --> db[(postgres:16)]
    w1[worker] --> db
    api1 --> vol[(blob volume or S3)]
    w1 --> vol
  end
```

- One image, two commands: `almanac-api` (uvicorn) and `almanac-worker`. Migrations run as a one-off
  `almanac-migrate` container before a release starts serving.
- API instances are stateless and scale horizontally; workers scale by count because claiming uses
  `SKIP LOCKED`.
- The process refuses to start in production with development settings (debug, insecure cookies, default
  secrets, console mail).

## 8. Failure handling

| Failure | Behaviour |
|---|---|
| Database unavailable | Readiness probe fails; requests return 503 with a request ID; workers back off and retry |
| Worker crash mid-run | Lease expires; job retried; partial output replaced atomically |
| Malformed upload | Upload marked invalid with a row-level report; nothing written to demand tables |
| Duplicate upload | Detected by content hash per organization; returns the existing upload |
| Model failure on a SKU | That SKU falls back to the next model in its class chain; the fallback is recorded in the run report |
| Duplicate Stripe event | Ignored by event ID uniqueness |
| SMTP failure | Email job retried with backoff; user-facing action still succeeds |
