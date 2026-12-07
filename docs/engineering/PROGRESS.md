# Engineering log

How the project was built, in order, with the evidence for each step. Dates are 2026-12-07.

| Step | Outcome | Evidence |
|---|---|---|
| Portfolio and market research; project selection among 12 candidates | Almanac chosen (weighted score 8.85 of 10) | docs/research/PROJECT_SELECTION.md, docs/research/notes/ |
| Product requirements, architecture, data model, engine specification, API contract, design system, ADRs, threat model | Written before implementation | docs/product, docs/architecture, docs/adr, docs/security |
| Evaluation protocol | Committed before any model was evaluated | research/PROTOCOL.md (commit history) |
| Platform core: schema with row-level security, accounts, organizations, job queue | API tests on real PostgreSQL from the first commit | backend/tests/api |
| Forecasting engine and data layer; reviewed independently, 5 bugs fixed | Engine tests | backend/tests/engine, docs/engineering/ISSUES.md |
| Product features: uploads, runs, planning views, billing, export, web app, deployment, CI | Unit, API and browser tests | backend/tests, frontend/src, frontend/e2e |
| Security review (6 dimensions, adversarial verification): 35 findings | All high and medium fixed with regression tests | docs/security/SECURITY_REVIEW.md |
| Development research on VN1, VN2 and Online Retail; calibration study | Recipe selected by pre-written rules | research/results/*/SUMMARY.md |
| Configuration frozen (engine 1.1.0, git tag `frozen-1.1.0`) | Before any final-test data was loaded | research/results/FROZEN_CONFIG.json |
| Final tests scored once | VN1 58.72% (behind naive), calibrated intervals, VN2 results | research/REPORT.md, research/results/final |
| Independent review of the whole project: 78 findings | Fixed with tests; register updated | docs/engineering/ISSUES.md |
| Performance benchmark | API latency percentiles, forecast timings | docs/performance/BENCHMARKS.md |

## Constraints that shaped the work

- Experiments ran on a shared laptop (Apple M5, 16 GB, CPU only) at low priority, at the owner's request;
  VN1 development therefore used a fixed, class-stratified 2,500-series subsample. Timings in this
  repository record the machine load they were measured under.
- huggingface.co was unreachable from the build network; pretrained Chronos weights came from the
  ModelScope mirror with pinned SHA-256 digests (model cards declare Apache-2.0).
