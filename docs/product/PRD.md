# Almanac: product requirements

Status: accepted, 2026-12-07. Owner: Moatasem Elgharbawy.

## 1. Problem

Independent online retailers and wholesalers decide every week how much of each product to reorder. Most
use spreadsheets or tools that set safety stock as "days of cover", a rule that ignores how uncertain demand
is: a steady seller and an erratic one with the same average get the same buffer. The result is a mix of
stockouts on volatile items and cash tied up in slow ones. Tools that size stock from calibrated
uncertainty exist, but they are priced for mid-market and enterprise buyers or need a data scientist to run
them. None of the tools reviewed publishes how its forecasts were tested, so a buyer cannot check whether
"90% accuracy" means anything. See [project selection](../research/PROJECT_SELECTION.md) for the market
evidence.

## 2. Product

Almanac turns a seller's order history into probabilistic weekly demand forecasts and, from those, into
reorder points and order quantities that meet a chosen service level. Every forecast run carries its own
backtest against simple baselines and a calibration check, so the user can see how much to trust it.

Positioning: calibrated, transparent replenishment planning for sellers with 50 to 25,000 SKUs, at
self-serve prices.

### Target users

| Persona | Needs |
|---|---|
| Owner-operator of a small store | Weekly list of what to reorder and how much, in plain terms |
| Operations or purchasing lead | Per-SKU detail: forecast range, lead-time demand, why a quantity was suggested |
| Analyst at a growing brand | Backtest evidence, calibration, export and API access |

### Differentiators

1. Probabilistic forecasts whose intervals are checked: each run reports empirical coverage of its 80% and
   90% intervals on held-out history (the forecast quantiles run from 5% to 95%).
2. Decisions sized from the forecast distribution over lead time plus review period, at a service level the
   user sets, instead of days of cover.
3. Explicit handling of intermittent and lumpy demand, which is most of a long-tail catalogue.
4. A published backtest protocol and a model card per run, with naive and seasonal-naive baselines.

## 3. Core workflows

1. **Onboard**: register, verify email, create an organization, invite teammates with roles.
2. **Load data**: upload sales history (order lines or daily totals) and a product catalogue with cost, lead
   time and stock position, as CSV or through the API. Almanac validates the files and reports problems
   before anything is used.
3. **Forecast**: start a forecast run. A background worker cleans and aggregates the history, classifies each
   SKU's demand pattern, backtests the candidate models, fits the selected ones, calibrates intervals and
   stores forecasts with a run report.
4. **Decide**: review replenishment recommendations sorted by urgency, inspect a SKU's forecast fan chart and
   the arithmetic behind its order quantity, and export a purchase list.
5. **Monitor**: as new sales arrive, compare them with the active forecast; flag SKUs whose errors or
   interval coverage drift, and keep previous runs available for comparison and rollback.

## 4. Functional requirements

| ID | Requirement |
|---|---|
| FR-01 | Email and password sign-up with email verification; sign-in; sign-out; password reset by emailed link |
| FR-02 | Optional TOTP two-factor authentication with single-use recovery codes |
| FR-03 | Session list with revocation; sessions expire on idle and absolute timeouts |
| FR-04 | Organizations with roles owner, admin, analyst, viewer; invitations by email; role changes; removal |
| FR-05 | Organization-scoped API keys with read or read-write scope, shown once, revocable |
| FR-06 | Upload of sales history CSV (order-line or daily-total layout) with schema detection and validation report |
| FR-07 | Upload of product catalogue CSV (SKU, name, unit cost, lead time, on hand, on order, optional MOQ and pack size) |
| FR-08 | Data quality report: duplicates, returns and cancellations, non-product codes, partial periods, gaps, extreme values |
| FR-09 | Forecast runs executed asynchronously with progress, cancellation, retry on worker failure and a run report |
| FR-10 | Weekly probabilistic forecasts (quantiles) for a configurable horizon of 4 to 26 weeks |
| FR-11 | Per-run backtest report: accuracy against naive baselines, interval coverage, per-demand-class breakdown |
| FR-12 | Replenishment recommendations per SKU from lead-time demand quantiles at a target service level |
| FR-13 | SKU detail with history, forecast fan chart, backtest error and recommendation explanation |
| FR-14 | Accuracy monitoring of the active run against newly uploaded actuals, with drift flags |
| FR-15 | Promote any successful run to active; roll back to a previous run |
| FR-16 | CSV export of forecasts and recommendations; full organization data export |
| FR-17 | Plans with entitlements (SKU limit, runs per month, members), enforced on the server; Stripe subscription billing |
| FR-18 | Audit log of security-relevant and data-changing actions, visible to owners and admins |
| FR-19 | Deletion of an organization and of a user account, with confirmation |
| FR-20 | Versioned REST API documented by OpenAPI |

## 5. Non-functional requirements

| ID | Quality | Requirement |
|---|---|---|
| NFR-01 | Security | OWASP ASVS level 2 controls for authentication, session management, access control and input handling; tenant isolation enforced in the database by row-level security |
| NFR-02 | Correctness | Backtests use only data available at each forecast origin; no test-period information reaches training or calibration |
| NFR-03 | Performance | API reads p95 under 300 ms at 20 concurrent users on one small instance; a 5,000-SKU, two-year weekly forecast run completes in under 10 minutes on 4 vCPUs |
| NFR-04 | Reliability | Jobs survive worker crashes (lease expiry and retry); every multi-step write is atomic; uploads are idempotent by content hash |
| NFR-05 | Reproducibility | Each run stores its input snapshot hash, configuration, engine version and random seeds; the offline benchmark reruns from one command |
| NFR-06 | Accessibility | WCAG 2.2 AA for the application UI |
| NFR-07 | Operability | Health and readiness endpoints, structured JSON logs with request IDs, Prometheus metrics |
| NFR-08 | Privacy | Store only what planning needs; customer identifiers in uploads are dropped at ingestion |

## 6. Success metrics

Machine learning (measured on held-out rolling-origin backtests, see [the evaluation report](../../research/REPORT.md)):

- Point accuracy better than the seasonal-naive and moving-average baselines on scaled error (RMSSE), with a
  confidence interval that excludes zero improvement.
- Empirical coverage of nominal 80% and 90% intervals within 5 percentage points of nominal.
- In an inventory simulation, lower total cost than a days-of-cover policy at equal or higher service level.

Product:

- A new user goes from sign-up to first recommendations with the demo dataset in under 5 minutes.
- Every recommendation can be traced to the run, model, data snapshot and parameters that produced it.

## 7. Scope

In scope for this release: everything in section 4.

Non-goals:

- Live connectors to Shopify, Amazon or ERPs. The CSV and REST API ingestion paths are designed so a
  connector only has to produce the same records.
- Multi-location (per-warehouse) allocation; forecasts are per SKU.
- Pricing, promotion or assortment optimization.
- SSO/SAML. The session layer is designed to accept an external identity provider later.
- Human-in-the-loop forecast overrides.

## 8. Acceptance criteria

- All functional requirements have automated tests at the API level; critical journeys have browser tests.
- A cross-tenant test suite shows that no endpoint and no direct database query under the application role
  can read or change another organization's rows.
- The offline benchmark reproduces the reported metrics from a clean checkout.
- No open Critical or High findings in the security review.
