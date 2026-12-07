# Almanac

Probabilistic demand forecasting and replenishment planning for independent online retailers.

Almanac turns a seller's order history into weekly demand forecasts with calibrated ranges, then into
order quantities sized for a chosen service level. Every forecast run ships with its own backtest against
simple baselines, so the seller can see how far to trust it.

![Replenishment: what to order now, ranked by the risk of running out without an order](docs/screenshots/replenishment-desktop.png)

## Why

Small sellers plan reorders in spreadsheets or with tools that size safety stock as "days of cover", which
ignores how uncertain each product's demand is. Tools that plan to a service level or with probabilistic
forecasts exist but start at around $900 a month, and none of the vendors reviewed publishes a backtest
protocol or interval coverage. Amazon Forecast closed to new customers in 2024 and, according to community
and reseller sources, Shopify's free Stocky app ended in 2026. The evidence is in [docs/research/PROJECT_SELECTION.md](docs/research/PROJECT_SELECTION.md).

## What it does

- **Data intake**: CSV uploads of order lines or daily/weekly totals and a product catalogue, with strict
  validation, a quality report, and cleaning that nets returns and cancellations against the sales they
  reverse.
- **Forecasting**: weekly forecasts per SKU from a per-demand-pattern recipe (IMAPA for smooth,
  intermittent and lumpy demand; LightGBM averaged with Theta for erratic demand; naive for short
  histories or fewer than two weeks with sales), with sample paths built from each run's own backtest errors.
- **Replenishment**: order quantities from simulated demand over lead time plus review period, with
  lost sales, stock on order, pack sizes and minimum orders; ranked by the risk of running out if nothing
  is ordered, with the arithmetic behind each number.
- **Model card per run**: backtest accuracy against naive, seasonal-naive, moving-average and zero
  forecasts with confidence intervals, interval calibration, per-pattern breakdown, data fingerprint.
- **Monitoring**: accuracy and interval coverage of the active forecast on weeks that arrive after it,
  with alerts for SKUs whose sales leave the 90% range in two or more weeks; rollback to any earlier
  successful run.
- **SaaS**: organizations with roles, invitations, API keys, plans with server-side limits, Stripe
  subscriptions, an audit log the app cannot edit or delete, full data export and account deletion.

## Results

All numbers come from files under [`research/results`](research/results); the full write-up, including
what did not work, is [research/REPORT.md](research/REPORT.md). The evaluation protocol was committed
before any model was evaluated ([research/PROTOCOL.md](research/PROTOCOL.md)). The production
configuration was frozen (git tag `frozen-1.1.0`) before the VN1 final test was scored once; the VN2 and
Online Retail II final tests ran earlier, on engine 1.0.0, so the shipped configuration was checked on VN2
only post hoc.

| Test | Result |
|---|---|
| VN1 forecasting competition, phase 2, all 15,053 series, official score (lower is better) | **58.72%**: better than the 12-week moving average (80.46%) but **8.03 points behind the naive benchmark (50.70%)** and behind the winners (46.37%). The recipe was selected on RMSSE and carried the fourth-quarter sales level into the first quarter |
| VN1 phase 2, scaled error (RMSSE, 2,500-series subsample) | 0.648 [0.612, 0.687], better than naive by 0.045 [0.028, 0.062] |
| Calibration on unseen data (VN1 phase 2) | Published 80% and 90% intervals contained 83.2% and 91.9% of actual weekly sales (all series), after recalibrating the lower quantiles; the raw sample paths used for orders still cover only 69% at 80% (2,500-series subsample), because their lower tail is too high |
| VN2 inventory competition, official simulator (lower cost is better) | A VN2-specific research policy (cost-minimising orders, pooled seasonality) scored 4,056.4 EUR against the benchmark's 4,334.0 EUR. **The configuration Almanac ships scored 4,765.2 EUR, about 10% worse than the benchmark** (post hoc): it holds more stock than the costs justify |
| Zero-shot foundation models (Chronos-2, Chronos-Bolt Small), post-freeze | Best RMSSE on the VN1 phase 2 subsample (Chronos-2 median 0.613 vs 0.648 for the shipped recipe), but their medians under-forecast intermittent demand (scaled bias −0.49 and −0.43) |
| Cleaning (UCI Online Retail II) | Netting returns and cancellations instead of dropping them lowered RMSSE for moving-average and TSB models on the final 13 weeks; inconclusive for AutoETS and LightGBM. The scoring target is itself netted, which favours netting |

These are not flattering numbers, and they are reported as measured. The evaluation found real weaknesses:
a recipe chosen on one metric losing on the competition's metric, and a shipped ordering policy that holds
more stock than VN2's costs justify.

Datasets: [VN1](https://github.com/SupChains/VN1) and [VN2](https://github.com/SupChains/VN2) (Nicolas
Vandeput, SupChains; VN1 data provided by Flieber; CC BY 4.0) and
[UCI Online Retail II](https://archive.ics.uci.edu/dataset/502/online+retail+ii) (Chen, 2012; CC BY 4.0).
Experiments ran on a shared laptop (Apple M5, CPU only), so development used a fixed, class-stratified
2,500-series subsample of VN1; the VN1 final test was scored on that subsample and on all series.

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
  stateful service, including the job queue (`FOR UPDATE SKIP LOCKED` with leases); uploaded files and run
  snapshots go to a file-based blob store.
- Tenant isolation is enforced by PostgreSQL row-level security with a non-owner application role, so a
  missing filter in application code returns nothing rather than another tenant's rows.
- The forecasting engine is a pure library used by both the worker and the research benchmark, so the
  research measures the engine code that runs in production (the VN1 final test used the frozen
  production configuration; the VN2 and Online Retail II final tests used engine 1.0.0).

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
regression tests and four low or informational findings are documented as accepted risks
([docs/security/SECURITY_REVIEW.md](docs/security/SECURITY_REVIEW.md)). A second, independent review of the
whole project confirmed 78 further issues (3 high), from permanently stuck forecast runs to documentation
drift; 77 were fixed (behavioural fixes with regression tests, documentation findings by correcting the
documents) and 1 low-severity item was accepted, as listed in
[docs/engineering/ISSUES.md](docs/engineering/ISSUES.md). Controls include argon2id
passwords, email verification that also requires the account's password (which closes account pre-hijacking),
optional TOTP with replay protection, server-side sessions with CSRF tokens, PostgreSQL-backed rate
limits, row-level security, an audit log the app cannot edit, and signature-verified billing webhooks.

## Running it

Requirements: Python 3.12 with [uv](https://docs.astral.sh/uv/) and Node.js 24. The local PostgreSQL comes
from the `pgserver` package that the dev dependencies install; Docker is only needed for the container
stack. On macOS, LightGBM needs `brew install libomp`.

```bash
make setup      # backend and frontend dependencies
make dev-db     # local PostgreSQL with migrations; writes var/dev.env, which make api/worker load
make api        # http://localhost:8000
make worker     # background jobs
make web        # http://localhost:5173
```

The whole stack with containers: `cp .env.example .env` and `cp deploy/.env.example deploy/.env`, fill in
the secrets as the files explain, then `docker compose -f deploy/docker-compose.yml up`. Production deployment, backups and incident steps:
[docs/operations](docs/operations).

To reproduce the research, see [research/README.md](research/README.md).

## Tests

```bash
make lint typecheck test   # backend (pytest on PostgreSQL) and frontend (Vitest)
make e2e                   # Playwright journeys, accessibility and responsive checks
```

Backend tests run against a real PostgreSQL with the production migrations and the restricted
application role, so row-level security applies in every database test. Current suite: 458 backend tests
(API, engine, migrations, security regressions), 28 research tests, 110 frontend unit tests and 20
Playwright tests (five journeys, including axe accessibility scans and phone and tablet layouts). CI also runs dependency audits,
secret scanning, migration up/down checks and a container smoke test.

## Limitations

- On the VN1 competition metric the production recipe is worse than a naive forecast; selecting the
  recipe on a business-aligned metric and handling seasonal level shifts are the next steps.
- On VN2 the shipped service-level policy costs about 10% more than the competition benchmark. The
  research policy that beat the benchmark (cost-minimising orders, pooled seasonality, chosen by replaying
  development weeks) is not in the product; cost-minimising orders alone on the shipped forecasts were not
  reliably better than the benchmark.
- Development experiments used a 2,500-series subsample because of compute limits; LightGBM was tried in
  six variants without a hyperparameter search.
- Stock-out flags are stored, but only LightGBM training (used for erratic series) skips stock-out weeks;
  the other models treat them as observed demand, so forecasts for SKUs that ran out are biased low.
- There is no live Shopify or ERP connector; data arrives by CSV or the REST API.
- Billing needs Stripe keys and has been tested with signed test events only. Nothing here has been
  deployed to production.

## License

MIT. Datasets are used under their CC BY 4.0 licences; see [research/data/LICENSES.md](research/data/LICENSES.md).
