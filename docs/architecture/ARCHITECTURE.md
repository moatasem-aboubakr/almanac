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
| `almanac.engine` | Forecasting and inventory mathematics: order-line cleaning, weekly calendar, demand classification, models, backtesting, calibration, metrics, order sizing. Pure functions over data frames; no I/O, no database, no web. | numpy, pandas, statsforecast, lightgbm |
| `almanac.db` | SQLAlchemy models, engine and session handling, tenant context (`SET LOCAL app.org_id`) | |
| `almanac.services` | Business logic and transactions: accounts (including TOTP), organizations, access and plan limits, uploads and CSV parsing (`services/ingest.py`, which calls the engine's cleaning), demo data, runs and forecasting, insights, exports, billing, audit | db, engine, storage, mail, jobs (enqueue) |
| `almanac.api` | HTTP layer: routing, request and response schemas, authentication and CSRF dependencies, error mapping, security headers and request metrics (`api/app.py`), the SPA fallback | services |
| `almanac.jobs` | Postgres-backed queue (claim, lease, heartbeat, retry, dead) and the worker with its handlers by job kind | services |
| `almanac.security` | Password hashing (Argon2), opaque tokens, secret encryption and CSRF tokens (`crypto.py`); rate limiting in PostgreSQL (`ratelimit.py`) | |
| `almanac.storage` | Blob store for uploads and run snapshots. One backend, `LocalBlobStore` (a directory; across hosts, a shared filesystem) | |
| `almanac.mail` | Outgoing email over SMTP, or the console backend in development and tests | |
| `almanac.cli`, `almanac.config` | The `almanac-api`, `almanac-worker` and `almanac-migrate` commands; settings from `ALMANAC_*` variables, refused in production when unsafe | |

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
  A->>P: INSERT upload + INSERT job(process_upload) in one transaction
  W->>P: claim job (FOR UPDATE SKIP LOCKED, lease 5 min)
  W->>S: read file
  W->>W: parse, validate, clean (engine cleaning rules), build quality report
  W->>P: create SKUs, COPY daily demand into a staging table and replace the file's date range, mark upload completed (one transaction)
  A->>P: INSERT forecast_run + job(forecast_run)
  W->>P: claim job; load demand and catalogue for the org (one REPEATABLE READ snapshot)
  W->>S: write input snapshot (Parquet) and record its SHA-256
  W->>W: engine: classify, backtest, fit the recipe, calibrate sample paths, size orders
  W->>P: write forecast_values, run_series, recommendations, run report; mark run succeeded and active (one transaction)
```

The worker runs seven job kinds: `process_upload` and `forecast_run` above, `auth_email` and
`invitation_email` (each mints its single-use token when it sends, ADR 008), `cancel_subscription` (the
Stripe subscription of a deleted organization), `purge_org_files` (the blobs of a deleted organization) and
`maintenance` (expired sessions, tokens, counters and old succeeded jobs; scheduled every 15 minutes).

Jobs are at-least-once. Handlers are idempotent: a forecast run that is retried after a crash deletes any
partial output for that run inside the same transaction that writes the new output. A worker renews its
lease while it works; a crashed worker's lease expires and another worker picks the job up. Failures are
retried with exponential backoff up to the kind's attempt limit; then the job is marked `dead` and kept,
and for `process_upload` and `forecast_run` the worker also fails the upload or the run, so neither stays
in progress. On SIGTERM a worker hands its job back without using up an attempt.

## 5. Forecasting engine

The specification is [ENGINE_SPEC.md](ENGINE_SPEC.md). Cleaning happens once, when an upload is processed:
the order-line rules (drop missing and non-product lines, remove exact duplicates, merge letter-case
variants of a code, net cancellations and returns against the sales they reverse, and flag, not drop,
outlier quantities) turn the file into daily demand per SKU. A run then works on weekly buckets (Monday to
Sunday), with partial first and last weeks trimmed:

1. **Classify** each SKU at the last week by average inter-demand interval and squared coefficient of
   variation (Syntetos-Boylan: smooth, erratic, intermittent, lumpy), or `short` with under 8 weeks of
   history or fewer than two weeks with sales.
2. **Backtest** the production recipe on rolling origins (4 by default, 4 weeks apart), and for
   comparison the baselines (naive, seasonal naive, 13-week moving average, zero). The backtests are
   reported and feed calibration; they do not choose models.
3. **Forecast** with a fixed recipe that routes each demand class to its models, chosen offline on the
   research development folds and frozen (`PRODUCTION_RECIPE` in `engine/pipeline.py`): IMAPA for
   smooth, intermittent and lumpy demand, the equal-weight mean of LightGBM and AutoTheta for erratic
   demand, the naive forecast for short series. A series whose forecast is not finite falls back along
   AutoETS, then the moving average, then zero, and the run report records it.
4. **Calibrate** by sampling paths: each SKU's paths add whole scaled error vectors from the recipe's
   backtests, pooled by demand class, to its forecast. Scaled errors are capped at the pool's 99th
   percentile, so a series with a tiny scale cannot throw others' paths far out. Published quantiles are
   then recalibrated per class in the lower tail only (levels below the median): each nominal level is read
   at the path level whose out-of-sample hit rate on earlier backtest origins matched it. The paths
   themselves are not changed. Coverage of the 80% and 90% intervals is validated on held-out origins and
   reported with each run.
5. **Decide** from the paths: the order raises the inventory position (on hand plus on order) to the
   service-level quantile of demand over lead time plus review period, or, for lost sales, covers the
   simulated cover-window shortfall; it is rounded up to the pack size and minimum order quantity.

There is no separate seasonality or stock-out step in production: shared yearly factors and imputation of
out-of-stock weeks were studied as research options (`research/lib/seasonality.py`, `research/lib/censoring.py`)
and are not part of the engine. Seasonal terms come only from inside the models (AutoTheta on series with two years of history,
LightGBM's lag features).

The research report in [`research/REPORT.md`](../../research/REPORT.md) documents how the recipe was
chosen, with the measured evidence.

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
  forecast_runs ||--o{ forecast_values : produces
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
    api1 --> vol[(blob volume)]
    w1 --> vol
  end
```

- One image, two commands: `almanac-api` (uvicorn) and `almanac-worker`. Migrations run as a one-off
  `almanac-migrate` container before a release starts serving.
- API instances keep no state of their own (sessions, rate limits and the queue are in PostgreSQL); blobs
  are on a local volume, so instances on several hosts need one shared filesystem mounted at `/data`.
  Workers scale by count because claiming uses `SKIP LOCKED`.
- The process refuses to start in production with development settings (debug logging, insecure cookies,
  published or non-random secrets, console mail, wildcard hosts or proxy addresses, no metrics token).

## 8. Failure handling

| Failure | Behaviour |
|---|---|
| Database unavailable | Readiness probe answers 503; requests fail with 500 `internal_error` and a request ID (no handler maps database errors to 503); a forecast run hit by a database error goes back to `queued` and its job retries with backoff |
| Schema older than the release | Readiness probe answers 503 until `almanac-migrate` has run |
| Worker crash mid-run | Lease expires; job retried; partial output replaced atomically. After the last attempt the job is dead and the run or upload is failed |
| Malformed upload | Upload marked `failed` with a row-level report; nothing written to demand tables |
| Duplicate upload | Detected by content hash per organization; returns the existing upload |
| Model failure on a SKU | That SKU falls back to the next model in its class chain; the fallback is recorded in the run report |
| Duplicate Stripe event | Ignored by event ID uniqueness |
| SMTP failure | Email job retried with backoff; user-facing action still succeeds |
| Stripe failure | Checkout and portal requests answer 503; cancelling a deleted organization's subscription is a job retried with backoff |
