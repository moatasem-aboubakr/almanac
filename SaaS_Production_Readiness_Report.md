# Almanac: production readiness report

Date: 2026-12-07. Repository: https://github.com/moatasem-aboubakr/almanac. Version assessed: `main` at the
time of publication (engine 1.1.0, frozen at tag `frozen-1.1.0`).

Every number in this report comes from a file in the repository, cited next to it. Where something was not
tested, the report says so.

## 1. Executive summary

Almanac is a multi-tenant SaaS that turns an online seller's order history into weekly probabilistic demand
forecasts and replenishment orders. It was built, reviewed and evaluated on a shared laptop; every commit is
dated 2026-12-07.

What is strong:

- **Platform**: tenant isolation enforced by PostgreSQL row-level security with a restricted application
  role, server-side sessions, TOTP, an audit log the application role cannot update or delete, a PostgreSQL
  job queue with leases and dead-job handling, Stripe billing driven only by verified webhooks, full data
  export and deletion.
- **Assurance**: two adversarially verified reviews (security: 35 findings; whole project: 78 findings),
  every high and medium finding fixed, and each behavioural fix from these reviews has a regression test
  shown to fail before the fix; 458 backend, 28 research, 110 frontend unit and 20 end-to-end tests pass.
- **Evaluation discipline**: a protocol committed before any model was evaluated, a configuration frozen
  and tagged before the VN1 final test (the VN2 research policy was frozen before its rounds were scored),
  and every candidate's VN1 final-test result reported separately as post-freeze.

What is weak, and decides the recommendation:

- On the VN1 competition metric the shipped recipe scored **58.72%**, worse than the competition's naive
  benchmark (50.70%).
- On the VN2 inventory competition the shipped ordering policy cost **4,765.2 EUR**, about 10% more than
  the benchmark (4,334.0 EUR). A research policy (cost-minimising orders with pooled seasonality) beat
  the benchmark at 4,056.4 EUR but is not in the product.
- Nothing has been deployed; Stripe and SMTP were exercised with test doubles and signed test events only.

**Recommendation: CONDITIONAL GO for a private beta** with design partners who see the model cards,
under the conditions in section 36; **NO-GO for paid general availability** until the forecasting and
ordering policy beat the simple benchmarks on held-out data.

## 2. Portfolio assessment

The project was chosen to fill gaps in an existing portfolio that already showed deep-learning
classification, a retrieval-augmented chatbot, data collection and cleaning, a dashboard, a team-built
Flask application and competitive machine learning. Missing were: a model running inside a product with
its lifecycle, a rigorous written evaluation, forecasting and uncertainty quantification, decisions
measured in money, and a hardened multi-tenant system. Almanac covers all five. Private details of the
author's CV are deliberately not reproduced here.

## 3. Project selection research

Five research questions covered datasets and licences, forecasting state of the art (2024-2026), the
commercial market, alternative domains and hiring signals; an independent review checked the most
decision-relevant claims against their sources. Raw notes with sources: `docs/research/notes/`.

Key evidence: Amazon Forecast closed to new customers on 29 July 2024; Shopify's free Stocky app ended in
2026 (secondary sources only); low-priced SMB tools size safety stock as days of cover; service-level and
probabilistic tools start around 900 USD a month (a third-party reading of Netstock's pricing); no vendor
reviewed publishes a backtest protocol or interval coverage.

## 4. Candidate evaluation

Twelve candidates were scored on the prescribed weighted matrix (`docs/research/PROJECT_SELECTION.md`):

| Candidate | Weighted score |
|---|---|
| Probabilistic demand forecasting and replenishment SaaS (selected) | 8.85 |
| ML observability with label-free performance estimation | 7.90 |
| Entity resolution SaaS | 7.40 |
| Dataset audit for ML benchmarks | 7.15 |
| Uplift modelling; energy forecasting; price elasticity | 6.95 each |
| Hybrid search with reranking | 6.85 |
| LLM evaluation platform | 6.75 |
| Predictive maintenance; document intelligence | 6.30 each |
| Card fraud scoring | 5.85 |

## 5. Selected product and differentiation

Calibrated, transparent replenishment planning for sellers with 50 to 25,000 SKUs: forecasts whose
intervals are checked on held-out history and shown per run, orders sized from simulated demand over lead
time plus review period, explicit handling of intermittent demand, and a model card per run comparing the
forecast with naive baselines.

## 6. Product requirements

`docs/product/PRD.md`: 20 functional requirements (accounts and MFA, organizations and roles, API keys,
uploads and validation, forecast runs, backtest reports, recommendations, monitoring, rollback, exports,
plans and billing, audit log, deletion, OpenAPI) and 8 non-functional requirements (security, leakage-free
evaluation, performance, reliability, reproducibility, WCAG 2.2 AA, operability, privacy).

## 7. Architecture overview

A modular monolith (`docs/architecture/ARCHITECTURE.md`): one Python codebase run as an API process and a
worker process; PostgreSQL 16 holds all state including the job queue and rate-limit counters; a blob store
holds uploads and run input snapshots; a React SPA is served from the API's origin.

```mermaid
flowchart LR
  user([Seller]) --> web[React app] --> api[API]
  script([API client]) --> api
  api --> pg[(PostgreSQL: data, RLS, jobs)]
  worker[Worker: engine] --> pg
  api --> blob[(Blob store)]
  worker --> blob
  stripe[Stripe] -->|signed webhooks| api
```

Eight ADRs record the consequential decisions (`docs/adr/`).

## 8. Technology selection

| Choice | Reason |
|---|---|
| FastAPI, SQLAlchemy 2, PostgreSQL 16 | Typed contracts, mature ORM, row-level security in the database |
| PostgreSQL job queue (no Redis/Celery) | Job creation commits atomically with the row that needs it; one stateful dependency |
| Server-side sessions (no JWT) | Exact revocation, no tokens in JavaScript-readable storage |
| statsforecast, LightGBM | Intermittent-demand and statistical methods at scale on CPU; LightGBM won the M5 accuracy and uncertainty competitions (`docs/research/notes/forecasting-state-of-the-art.md`) |
| React, TypeScript, hand-built SVG charts (d3 for scales and paths) | Rich interaction, small bundle (122.4 KB gzipped entry, `docs/performance/BENCHMARKS.md`), full control of accessibility |
| Docker Compose, GitHub Actions | Simple single-host deployment; CI with audits, secret scanning and a container smoke test |

Rejected: microservices, Kubernetes, message brokers, vector databases (no requirement justified them).

## 9. Data engineering

Order-line cleaning (`backend/src/almanac/engine/cleaning.py`): drops incomplete and duplicate lines and
non-product codes, nets cancellations and returns against the most recent matching sale within 60 days on
that sale's date, drops invalid prices, flags extreme lines. On UCI Online Retail II it netted 13,972 return
and cancellation lines (423,478 units) and removed 11,814 duplicate lines
(`research/results/eda/summary.json`, `research/notes/EDA.md`). Uploads are validated strictly (types,
ambiguous dates, numeric ranges matching database columns, hidden Unicode in codes) with a row-level report;
customer identifiers are never stored.

## 10. Machine-learning methodology

A per-demand-class recipe chosen on development folds by rules written before any development metric was
computed: IMAPA for smooth, intermittent and lumpy series; the mean of LightGBM and AutoTheta for erratic
series; naive for very short histories. Uncertainty comes from each run's own backtest errors as joint sample
paths (residual vectors pooled by class, capped at the 99th percentile), so lead-time sums keep the
week-to-week dependence of the errors; the published quantiles below the median are read at levels
recalibrated out of sample, so they are no longer the paths' own percentiles
(`docs/adr/005-calibrated-sample-paths.md`, amendment 1). Orders are sized by simulating each path week by
week with lost sales and scheduled arrivals, then rounded up to the pack size and raised to the minimum order
(`docs/architecture/ENGINE_SPEC.md`).

## 11. Datasets and provenance

| Dataset | Licence | Use |
|---|---|---|
| VN1 Forecasting Accuracy Challenge (15,053 weekly series, 46 e-commerce vendors) | CC BY 4.0 | Forecast accuracy against a public leaderboard |
| VN2 Inventory Planning Challenge (599 store-product series, official simulator) | CC BY 4.0 | Ordering decisions against a public leaderboard |
| UCI Online Retail II (1,067,371 raw order lines; 1,044,848 after removing the overlap of its two sheets) | CC BY 4.0 | Cleaning study and the product demo |

Downloads are pinned (commit SHAs, SHA-256 digests) in `research/data/download.py`; citations in
`research/data/LICENSES.md`. Pretrained Chronos weights (Apache-2.0 per their model cards) came from the
ModelScope mirror with pinned digests because huggingface.co was unreachable.

## 12. Baselines and experimental method

Pre-registered protocol (`research/PROTOCOL.md`): development on four VN1 rolling origins (including the
official phase 1), run on a fixed, class-stratified 2,500-series subsample (a documented deviation for
compute, `research/REPORT.md` section 3); the final test is VN1 phase 2, scored once after the freeze.
Baselines: naive, seasonal naive, 13-week moving average, zero. Metrics: RMSSE (primary), MASE, bias, the VN1
score, scaled quantile loss, randomized-PIT coverage, Winkler score. Uncertainty: 95% bootstrap intervals
over series with paired differences.

## 13. Model evaluation results

Development (`research/results/vn1/DEV_SUMMARY.md`):

| Model | RMSSE |
|---|---|
| Selected recipe | 1.021 [0.916, 1.162] |
| IMAPA | 1.041 [0.936, 1.178] |
| 13-week moving average | 1.055 |
| LightGBM (selected variant) | 1.096 [0.990, 1.233] |
| Naive | 1.080 |

Final test (`research/REPORT.md` section 10, `research/results/final/`):

| Measure | Result |
|---|---|
| RMSSE, 2,500-series subsample | 0.648 [0.612, 0.687]; better than naive by 0.045 [0.028, 0.062] |
| Official VN1 score, all 15,053 series | 58.72% (MAE% 52.21, bias% +6.51); naive 50.70%, winner 46.37% |
| Published 80% / 90% interval coverage, single weeks, all series | 83.2% / 91.9% |
| VN2 cost, research policy (pre-registered) | 4,056.4 EUR vs benchmark 4,334.0 |
| VN2 cost, shipped configuration (post hoc) | 4,765.2 EUR, +431.2 [+245.0, +636.2] vs benchmark |

## 14. Ablations

Recorded in `research/results`: LightGBM objective (Tweedie vs L2: L2 worse by +0.576 RMSSE), calendar
features (worse by +0.044), price features (better by 0.009), static identifiers (not significant); per-class
routing vs a single route for every class (routing better by 0.018 in leave-one-fold-out); residual scale
variants; residual cap; quantile recalibration variants; pooled seasonality on VN1 (worse by +0.015 RMSSE)
and on VN2 (decisive); censored-demand imputation on VN2 (no reliable effect with seasonality); cleaning
variants on Online Retail.

## 15. Limitations and failure cases

- The recipe was selected on RMSSE and over-forecast after the fourth-quarter peak; on the VN1 metric that
  bias costs about 6 of the 8 points by which it trails naive (`research/REPORT.md` section 11).
- On VN2 the shipped ordering policy holds more stock than the benchmark (average end stock 3,351 vs 2,713
  units); the extra holding cost outweighs the lost sales it avoids.
- The raw sample paths used for orders cover only 69.0% at nominal 80% because their lower tail sits too
  high; their upper quantiles, which drive orders, are slightly conservative (q0.9 hit 92.6%).
- Zero-shot Chronos medians had the best final-test RMSSE (post-freeze, subsample) but under-forecast
  intermittent series.
- Development used a 2,500-series subsample; LightGBM was lightly tuned; VN1 lacks stock-out flags; VN2
  has one development window (24 scored weeks) and six official rounds; the recalibration variant was chosen
  after seeing a development breakdown.

## 16. Software engineering decisions

Strict typing (`mypy --strict` on the backend, TypeScript strict), ruff with security rules, thin routes and
explicit transactions, services that own their tables, an engine with no I/O shared by product and research,
explicit per-request database context for row-level security, and job handlers that are idempotent and
replace partial output atomically.

## 17. Testing methodology and scope

Backend tests run against a real PostgreSQL 16 with the production migrations and the restricted application
role. They cover authentication, sessions, CSRF, rate limits, MFA, organizations and roles, plan limits under
concurrency, tenant isolation on every RLS table, uploads and parsing, forecast runs end to end including
dead jobs and lost leases, billing webhooks, exports, migrations up and down, and the engine (leakage checks,
determinism, property-based inventory invariants). Frontend unit tests cover the API client, forms, charts
and pages; Playwright covers three journeys (sign-up to first forecast, inviting a viewer, two-factor
sign-in) plus axe scans and phone and tablet layouts.

## 18. Bugs and vulnerabilities found

| Source | Findings | High | Status |
|---|---|---|---|
| Engine and data reviews | 8 | 2 | Verified with regression tests |
| Manual UI inspection | 8 | 1 | 7 fixed (4 verified with regression tests); 1 not reproduced |
| Self-review, test failure, end-to-end review | 3 | 1 | Verified with regression tests |
| Security review | 35 | 3 | All high and medium fixed; 4 accepted (3 low, 1 informational) |
| Independent project review | 78 | 3 | 77 fixed, 1 low accepted |

Registers: `docs/engineering/ISSUES.md`, `docs/security/SECURITY_REVIEW.md`.

## 19. Severity classification

In the two reviews, severity (Critical, High, Medium, Low, Informational) was assigned by an independent
verifier for each finding after an attempt to refute it. No Critical finding was confirmed.

## 20. Root causes

Three root causes recur among the high-severity issues:

1. **Implicit context assumptions**: account deletion counted members under row-level security without the
   organization's context, so it saw only the caller.
2. **Trusting a single factor**: email verification proved mailbox control but not knowledge of the
   password that would become active (account pre-hijacking).
3. **Unowned terminal states**: a job that ran out of attempts left its forecast run "running", blocking
   the organization; Stripe return URLs pointed at a route that did not exist.

## 21. Security testing findings

Six attack surfaces (authentication, authorization and tenancy, input handling, business logic and billing,
configuration and deployment, web client), with proof-of-concept tests against local instances. The highest
findings: account pre-hijacking, second-factor brute force across sessions, and the deletion of shared
organizations. Exploit details are kept out of this report; fixes and tests are in the repository.

## 22. Implemented fixes (selected)

| Issue | Fix |
|---|---|
| Account pre-hijacking | Verification requires the current password |
| MFA brute force | Per-user limit across sessions; 10-minute pending sessions; locked replay check |
| Shared organizations deleted | Counts in each organization's context with rows locked |
| Plan-limit races | Transaction-scoped advisory lock per organization |
| Stuck runs and uploads | Dead-job hooks fail the run or upload; cancel handles orphaned runs |
| Extreme sample paths | 99th-percentile residual cap |
| Narrow intervals | Out-of-sample lower-tail recalibration |
| Uninformative urgency | Ranking by stock-out risk without an order |

## 23. Important modified files

`backend/src/almanac/services/{accounts,orgs,forecasting,runs,uploads,insights,billing}.py`,
`backend/src/almanac/jobs/{worker,queue}.py`, `backend/src/almanac/engine/{calibration,inventory,pipeline}.py`,
`backend/migrations/versions/*`, `frontend/src/pages/**`, `docs/**`.

## 24. Performance benchmarks

`docs/performance/BENCHMARKS.md` (Apple M5, shared machine at niceness 15, demo dataset of 150 SKUs):

| Endpoint | p50 / p95 ms at 1 client | p50 / p95 ms at 20 clients |
|---|---|---|
| Overview | 19.8 / 28.7 | 60.4 / 112.8 |
| Recommendations | 7.5 / 10.1 | 34.6 / 100.7 |
| SKU detail | 6.9 / 8.2 | 33.6 / 198.9 |

No errors in 5,400 requests. A forecast run of the demo (150 series, 13 weeks) took 13.2 s; the full VN1
final forecast (15,053 series) took 154 s at low priority (`research/REPORT.md` section 10). Before and after
the overview fix, its p50 at 20 clients fell from 88-120 ms to 49-60 ms in interleaved runs. These are
single-host, small-data measurements; no claim is made about capacity at scale.

## 25. Automated test results

| Suite | Result |
|---|---|
| Backend (pytest on PostgreSQL 16) | 458 passed |
| Research | 28 passed |
| Frontend unit (Vitest) | 110 passed |
| End-to-end (Playwright, Chromium) | 20 passed, including axe scans and phone and tablet layouts |
| Static checks | ruff, ruff format, mypy --strict, ESLint, Prettier, TypeScript: clean |
| Dependency audit | pip-audit: no known vulnerabilities (2026-12-07) |

## 26. Test coverage

Line-coverage percentages were not used as a target. Behavioural coverage is described in section 17; in the
two reviews every behavioural fix has a regression test that was shown to fail without it, and documentation
findings were fixed by correcting the documents. CI collects backend coverage on pushes to `main` and on pull
requests.

## 27. Security regression testing

Each fixed security finding is encoded by a regression test in `backend/tests` or `frontend/src`, except
S-30, which is guarded by a CI check (`docs/security/SECURITY_REVIEW.md`). The full backend suite, including
all security regressions, passes after the final changes.

## 28. UI/UX improvements

A restrained design system (`docs/design/DESIGN_SYSTEM.md`): one accent colour used for meaning, tabular
numbers, forecasts always drawn with ranges, plain-language risk ("12% chance of running out"), explanations
of every order. Manual and automated review led to fixes for rounding of unit costs, misleading labels,
readable model names and broken `aria-controls` on SKU rows (`docs/engineering/ISSUES.md` R-61, R-67, R-69,
R-78); the app shows stale-forecast and demo-data notices. Screenshots: `docs/screenshots/`.

![Replenishment](docs/screenshots/replenishment-desktop.png)

## 29. Database improvements

Row-level security forced on every tenant table; check constraints on enumerated values and ranges; partial
unique indexes (one active run, one open invitation per address); advisory locks for limit checks;
repeatable-read snapshots for forecast inputs; expand-then-contract migrations with up/down tests; widened
monetary columns after an overflow finding.

## 30. Infrastructure and deployment

Multi-stage Docker image (non-root, pinned base images), Compose stack with read-only root filesystems and a
one-off migration container, health and readiness probes (readiness checks the migration head), Prometheus
metrics aggregated across API processes, structured JSON logs, a runbook for backups, restore drills,
rollback and secret rotation. CI runs lint, types, tests, audits, secret scanning, end-to-end tests,
migration checks and a container smoke test. CI status at publication: all five jobs (backend, frontend,
security, end-to-end, image and compose smoke test) passed on commit `aa3e158`, GitHub Actions run
47772737901. The stack has never been deployed to real infrastructure.

## 31. Production readiness scorecard

| Category | Weight | Score | Evidence and what prevents a higher score |
|---|---|---|---|
| AI/ML engineering | 12% | 70 | Solid engine, calibrated published intervals, simulation-based orders; but the shipped recipe trails naive on the VN1 metric and the shipped ordering policy trails the VN2 benchmark |
| Data science and evaluation rigour | 10% | 88 | Pre-registration, freeze tag, paired bootstrap, post-freeze tables, honest negative results; subsample and one post-hoc amendment |
| Security | 12% | 85 | Two adversarial reviews, RLS, all high and medium fixed; no external penetration test, no deployed environment |
| Functionality | 8% | 82 | Complete workflows; no live Shopify/ERP connector, no SSO |
| Code quality | 7% | 84 | Strict typing and linting; some large modules (ingestion) |
| Architecture | 7% | 86 | Simple, justified, documented with ADRs |
| Performance | 7% | 75 | Fast at small scale; not load-tested at production scale |
| Scalability | 4% | 60 | Stateless API and worker scale-out; local-filesystem blob store limits multi-host deployment |
| Reliability | 5% | 78 | Leases, dead-job handling, atomic writes tested; no failure testing in a deployed environment |
| Database integrity | 4% | 85 | Constraints, locks, migration tests |
| Testing quality | 6% | 88 | Real database, regression tests proven to fail first, end-to-end with accessibility |
| UI/UX | 4% | 80 | Coherent and explanatory; no usability study with real sellers |
| Accessibility | 2% | 80 | axe scans clean, keyboard paths; no manual screen-reader audit |
| SaaS business functionality | 3% | 75 | Plans, limits, billing, export, deletion; Stripe tested with signed events only |
| Privacy | 2% | 75 | Data minimization, export and deletion; no privacy policy or terms written |
| Deployment readiness | 3% | 70 | Image builds and the Compose stack passes its smoke test in CI; never deployed, no infrastructure-as-code, TLS or backups exercised |
| Maintainability | 4% | 85 | Clear boundaries, docs match code after review |

**Weighted overall score: 80.1 / 100** (sum of weight × score; weights total 100%). The score describes a
well-engineered platform whose forecasting and ordering do not yet beat simple benchmarks; the AI/ML
category, not the platform categories, limits it.

## 32. Remaining risks and unresolved issues

- Forecast quality versus simple baselines on the business metric (VN1) and ordering cost (VN2).
- Raw sample paths under-cover the lower tail.
- Accepted security residuals: per-account throttling can be used to lock a user out briefly; two system
  tables without row-level security; stale plan from out-of-order Stripe events within one period; two
  checkout sessions opened before either completes.
- No production deployment, external penetration test, legal review, or real-customer usability testing.

## 33. Required manual actions and external dependencies

- Infrastructure: a host or cloud account, a domain with TLS, a managed PostgreSQL 16, shared blob storage
  (or a single host), backups.
- Secrets: `ALMANAC_SECRET_KEY`, `ALMANAC_ENCRYPTION_KEY`, database passwords, metrics token.
- Stripe: account, products and prices, webhook endpoint and secret; a live-mode test purchase.
- Email: an SMTP relay with TLS and a sending domain with SPF/DKIM.
- Legal: privacy policy, terms of service and a data processing agreement reviewed by counsel.

## 34. Recommended future improvements

1. Offer cost-based ordering (holding and shortage costs) and tune each tenant's policy by simulation on
   its own history; a research policy selected by simulation on VN2 development data, with cost-minimising
   orders and pooled seasonality, beat the VN2 benchmark, while cost-based orders on the shipped paths alone
   did not (+172.8 [−10.0, +369.5] EUR).
2. Select the recipe on a business-aligned metric (VN1 score or cost) and add level-shift handling after
   seasonal peaks; evaluate Chronos-2 as a recipe member with bias correction for intermittent series.
3. Recalibrate the sample paths' lower tail without breaking their weekly dependence.
4. S3-compatible blob storage for multi-host deployments; a Shopify connector; SSO.
5. External penetration test and a manual accessibility audit.

## 35. Production deployment checklist

- [ ] CI green on `main`, including the container smoke test
- [ ] Secrets generated and stored in a secret manager; `.env` never committed
- [ ] Managed PostgreSQL with automated backups; restore drill performed on an isolated copy
- [ ] `almanac-migrate` run before the release; `/readyz` reports the expected head
- [ ] TLS reverse proxy; `ALMANAC_ALLOWED_HOSTS` and `ALMANAC_FORWARDED_ALLOW_IPS` set to real values
- [ ] SMTP relay with TLS verified; Stripe webhook secret configured and a live test purchase made
- [ ] Metrics scraped with the metrics token; alerts on dead jobs and queue age
- [ ] Privacy policy and terms published
- [ ] Private-beta customers informed that forecasts are compared with baselines on every run

## 36. Final release recommendation

**CONDITIONAL GO for a private beta; NO-GO for paid general availability.**

The release gates are met for the platform: no open Critical or High issue, critical journeys and the
automated suites pass, authentication, authorization and tenant isolation are enforced and tested, results
are reproducible, and limitations are documented. They are not met for the product's core promise: the
shipped forecasting recipe and ordering policy did not beat simple competition benchmarks on held-out data.
A private beta is defensible because every run shows its comparison with naive baselines, so users can see
when to trust it. Conditions: CI green including the container smoke test, the items in section 33, and
improvements 1 and 2 of section 34 validated on held-out data before charging customers.
