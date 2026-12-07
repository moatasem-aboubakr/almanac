# Almanac

Probabilistic demand forecasting and replenishment planning for independent online retailers.

Almanac turns a seller's order history into weekly demand forecasts with calibrated ranges, then into
order quantities that meet a chosen service level. Every forecast run ships with its own backtest against
simple baselines, so the seller can see how far to trust it.

![Replenishment: what to order now, ranked by the risk of running out without an order](docs/screenshots/replenishment-desktop.png)

## Why

Small sellers plan reorders in spreadsheets or with tools that size safety stock as "days of cover", which
ignores how uncertain each product's demand is. Tools that size stock from calibrated uncertainty exist
but are priced for mid-market and enterprise buyers, and none of the vendors reviewed publishes how its
forecasts were tested. Amazon Forecast closed to new customers in 2024 and Shopify's free Stocky app ended
in 2026. The evidence is in [docs/research/PROJECT_SELECTION.md](docs/research/PROJECT_SELECTION.md).

## What it does

- **Data intake**: CSV uploads of order lines or daily/weekly totals and a product catalogue, with strict
  validation, a quality report, and cleaning that nets cancellations against the orders they reverse.
- **Forecasting**: weekly forecasts per SKU from a per-demand-pattern recipe (IMAPA for smooth,
  intermittent and lumpy demand; LightGBM averaged with Theta for erratic demand; naive for very short
  histories), with sample paths built from each run's own backtest errors.
- **Replenishment**: order quantities from simulated demand over lead time plus review period, with
  lost sales, stock on order, pack sizes and minimum orders; ranked by the risk of running out if nothing
  is ordered, with the arithmetic behind each number.
- **Model card per run**: backtest accuracy against naive, seasonal-naive, moving-average and zero
  forecasts with confidence intervals, interval calibration, per-pattern breakdown, data fingerprint.
- **Monitoring**: accuracy and interval coverage of the active forecast on weeks that arrive after it,
  with alerts for SKUs drifting outside their range; rollback to any earlier run.
- **SaaS**: organizations with roles, invitations, API keys, plans with server-side limits, Stripe
  subscriptions, an append-only audit log, full data export and account deletion.

## Results

All numbers come from files under [`research/results`](research/results); the full write-up, including
what did not work, is [research/REPORT.md](research/REPORT.md). The evaluation protocol was committed
before any model was evaluated ([research/PROTOCOL.md](research/PROTOCOL.md)) and the production
configuration was frozen (git tag `frozen-1.1.0`) before the final tests were scored once.

| Test | Result |
|---|---|
| VN1 forecasting competition, phase 2, all 15,053 series, official score (lower is better) | **58.72%**: better than the 12-week moving average (80.46%) but **8.03 points behind the naive benchmark (50.70%)** and behind the winners (46.37%). The recipe was selected on RMSSE and carried the fourth-quarter sales level into the first quarter |
| VN1 phase 2, scaled error (RMSSE, 2,500-series subsample) | 0.648 [0.612, 0.687], better than naive by 0.045 [0.028, 0.062] |
| Calibration on unseen data (VN1 phase 2) | Published 80% and 90% intervals contained 83.2% and 91.9% of actual weekly sales (all series), after recalibrating the lower quantiles; the raw sample paths used for orders still cover only 69% at 80% |
| VN2 inventory competition, official simulator (lower cost is better) | A VN2-specific research policy (cost-minimising orders, pooled seasonality) scored 4,056.4 EUR against the benchmark's 4,334.0 EUR. **The configuration Almanac ships scored 4,765.2 EUR, about 10% worse than the benchmark** (post hoc): it holds more stock than the costs justify |
| Zero-shot foundation models (Chronos-2, Chronos-Bolt), post-freeze | Best RMSSE on VN1 phase 2 (Chronos-2 median 0.613), but strongly under-forecast intermittent demand |
| Cleaning (UCI Online Retail II) | Netting cancellations lowered error for moving-average and TSB models on the final weeks; inconclusive for AutoETS and LightGBM |

These are not flattering numbers, and they are reported as measured. The evaluation found real weaknesses
that a typical demo would hide: a recipe chosen on one metric losing on the competition's metric, and an
ordering policy that over-stocks when shortage is cheap relative to holding.

Datasets: [VN1](https://github.com/SupChains/VN1) and [VN2](https://github.com/SupChains/VN2) (Nicolas
Vandeput, SupChains; data provided by Flieber; CC BY 4.0) and
[UCI Online Retail II](https://archive.ics.uci.edu/dataset/502/online+retail+ii) (Chen, 2012; CC BY 4.0).
Experiments ran on a shared laptop (Apple M5, CPU only), so development used a fixed, class-stratified
2,500-series subsample of VN1; the final VN1 test used all series.

## Architecture

```mermaid
flowchart LR
  user([Seller]) -->|HTTPS, cookie session| web[React app]
  script([API client]) -->|API key| api
  web --> api[API: FastAPI]
  api --> pg[(PostgreSQL 16: data, row-level security, job queue)]
  worker[Worker: forecasting engine] --> pg
  api --> blob[(Uploads and run snapshots)]
  worker --> blob
  stripe[Stripe] -->|signed webhooks| api
```

- A modular monolith: one Python codebase, two process types (API and worker), PostgreSQL as the only
  stateful dependency, including the job queue (`FOR UPDATE SKIP LOCKED` with leases).
- Tenant isolation is enforced by PostgreSQL row-level security with a non-owner application role, so a
  missing filter in application code returns nothing rather than another tenant's rows.
- The forecasting engine is a pure library used by both the worker and the research benchmark, so the
  published evaluation measures the code that runs in production.

Details: [docs/architecture](docs/architecture), decisions: [docs/adr](docs/adr).

| Layer | Technology |
|---|---|
| Forecasting | statsforecast, LightGBM, NumPy, pandas |
| Backend | Python 3.12, FastAPI, SQLAlchemy 2, Alembic, PostgreSQL 16 |
| Frontend | React 19, TypeScript, Vite, TanStack Query, hand-built SVG charts (d3-scale/shape) |
| Quality | pytest with real PostgreSQL, hypothesis, Vitest, Playwright with axe, ruff, mypy --strict, ESLint |
| Operations | Docker, Docker Compose, GitHub Actions, Prometheus metrics, structured JSON logs |

## Security

Threat model: [docs/security/THREAT_MODEL.md](docs/security/THREAT_MODEL.md). An adversarially verified
review found 35 issues, including 3 of high severity; all high and medium findings were fixed with
regression tests and four low-risk items are documented as accepted
([docs/security/SECURITY_REVIEW.md](docs/security/SECURITY_REVIEW.md)). A second, independent review of the
whole project confirmed 78 further issues (3 high), from permanently stuck forecast runs to documentation
drift; they were fixed with tests, and the fixes are listed in
[docs/engineering/ISSUES.md](docs/engineering/ISSUES.md). Controls include argon2id
passwords, email verification that also requires the account's password (which closes account pre-hijacking),
optional TOTP with replay protection, server-side sessions with CSRF tokens, PostgreSQL-backed rate
limits, row-level security, append-only audit logging and signature-verified billing webhooks.

## Running it

Requirements: Python 3.12 with [uv](https://docs.astral.sh/uv/), Node.js 24, and Docker (or the `pgserver`
package that the dev dependencies install). On macOS, LightGBM needs `brew install libomp`.

```bash
make setup      # backend and frontend dependencies
make dev-db     # local PostgreSQL with migrations; prints the environment to export
make api        # http://localhost:8000
make worker     # background jobs
make web        # http://localhost:5173
```

The whole stack with containers: `cp .env.example .env`, fill in the secrets as the file explains, then
`docker compose -f deploy/docker-compose.yml up`. Production deployment, backups and incident steps:
[docs/operations](docs/operations).

To reproduce the research, see [research/README.md](research/README.md).

## Tests

```bash
make lint typecheck test   # backend (pytest on PostgreSQL) and frontend (Vitest)
make e2e                   # Playwright journeys, accessibility and responsive checks
```

Backend tests run against a real PostgreSQL with the production migrations and the restricted
application role, so row-level security is exercised in every test. Current suite: 458 backend tests
(API, engine, migrations, security regressions), 28 research tests, 110 frontend unit tests and 20
Playwright journeys including axe accessibility scans and phone and tablet layouts. CI also runs dependency audits,
secret scanning, migration up/down checks and a container smoke test.

## Limitations

- On the VN1 competition metric the production recipe is worse than a naive forecast; selecting the
  recipe on a business-aligned metric and handling seasonal level shifts are the next steps.
- On VN2 the shipped service-level policy costs about 10% more than the competition benchmark. A
  cost-based ordering mode and per-tenant policy tuning by simulation, which the research shows can beat
  the benchmark, are not yet in the product.
- Development experiments used a 2,500-series subsample because of compute limits; LightGBM was lightly
  tuned.
- Stock-out flags are stored and used by LightGBM training, but the statistical models treat stock-out
  weeks as observed demand.
- There is no live Shopify or ERP connector; data arrives by CSV or the REST API.
- Billing needs Stripe keys and has been tested with signed test events only. Nothing here has been
  deployed to production.

## License

MIT. Datasets are used under their CC BY 4.0 licences; see [research/data/LICENSES.md](research/data/LICENSES.md).
