# Issue register

Confirmed issues found by tests, reviews and manual inspection. Status values: identified, confirmed, fixed,
verified (fix covered by a regression test that passes), unresolved, not applicable.

Security findings are tracked in [docs/security/SECURITY_REVIEW.md](../security/SECURITY_REVIEW.md); this
register holds functional, data-science and usability issues.

| ID | Title | Severity | Component | Found by | Status |
|---|---|---|---|---|---|
| ENG-1 | Lost-sales order counted stock arriving late in the cover window as serving earlier weeks | High | engine/inventory | engine review | verified |
| ENG-2 | Float round-off counted as a stockout in fractional stock | Medium | engine/inventory | engine review | verified |
| DATA-1 | Fractional returns left unmatched by round-off in netting | Medium | engine/cleaning | data review | verified |
| DATA-2 | Infinite quantity or price passed through cleaning | Medium | engine/cleaning | data review | verified |
| DATA-3 | EDA "yearly correlation of the total" computed on a subset of series | High (report accuracy) | research/eda | data review | verified |
| API-1 | Read-only requests did not persist session last-seen time, so active users could hit the idle timeout | Medium | api/deps | self-review | verified |
| API-2 | Audit inserts used RETURNING and failed the SELECT policy before a user context existed | High | db/models | test failure | verified |
| ML-1 | Sample paths have extreme right tails (mean of cover demand above its 95th percentile for some SKUs), distorting fill-rate estimates and order sizes | High | engine/calibration | manual UI inspection of demo run (SKU 22952) | verified |
| ML-2 | Coverage validation partly in sample (pool origins overlap test weeks) | Medium | engine/calibration | engine review | verified |
| ML-3 | Zero ties counted as quantile hits in coverage | Low | engine/calibration | engine review | verified |
| ML-4 | Online Retail backtests used returns made after the origin (netting looks ahead) | Medium | research | data review | verified |
| PROD-1 | "Risk with this order" is the same 5% for every SKU (orders are sized to the target), so urgency ranking carries no information; risk without an order is the useful signal | Medium | engine/inventory, insights, UI | manual UI inspection | verified |
| UI-1 | Server email validation messages are raw library text | Low | api | manual UI inspection | verified |
| UI-2 | Check-email page puts the address in the URL query string (browser history) | Low | frontend | manual UI inspection | verified |
| UI-3 | Verify-email success page keeps the heading "Confirm your email" | Low | frontend | manual UI inspection | fixed |
| UI-4 | Negative confidence intervals render as "(-38.8–-2.36)" | Low | frontend | manual UI inspection | fixed |
| UI-5 | Pluralization: "1 weeks", "In those 1 week" | Low | frontend | manual UI inspection | fixed |
| PERF-1 | Replenishment table took about 4 s to appear on the demo (150 SKUs) under machine load | Low | api/insights | manual UI inspection | not reproduced (p50 4-16 ms in the benchmark); the overview, the slowest endpoint, was sped up |
| UI-6 | Forecast pages said "sales through" the Monday of the last whole week instead of its Sunday | Low | frontend | e2e review | verified |


## Independent review (2026-12-07)

A fresh review of the whole project by reviewers who had not built it, across five lenses (correctness,
ML integrity, code quality, documentation and operations, product and UX), with every finding checked by
a separate skeptic. 78 findings were confirmed and 1 was refuted. Behavioural fixes were each shown to fail
before and pass after their regression test (by reverting the fix); documentation findings were fixed by
correcting the documents to match the code. Severity is the verifier's.

| ID | Severity | Lens | Finding | Status |
|---|---|---|---|---|
| R-01 | High | correctness | A forecast run can get stuck for good once its job runs out of attempts, and then no new runs can start | fixed |
| R-02 | Medium | correctness | The forecast starts after the last week with any sale, not after the last week the uploads cover; trailing zero-demand weeks are dropped | fixed |
| R-03 | Medium | correctness | Gaps between sales uploads are treated as weeks of zero demand | fixed |
| R-04 | Medium | correctness | One catalogue SKU with a long lead time raises the horizon for every SKU and can fail the whole run | fixed |
| R-05 | Medium | correctness | An upload whose worker dies on the last attempt stays 'processing' forever and the user cannot retry it | fixed |
| R-06 | Medium | correctness | The worker uses the API's 15 s statement timeout for whole-organization forecast reads and writes | fixed |
| R-07 | Medium | correctness | A lost lease can let a cancelled run be overwritten as succeeded and active | fixed |
| R-08 | Medium | correctness | Case variants of one SKU code become separate SKUs across uploads | fixed |
| R-09 | Medium | correctness | Recommendations use current stock against a forecast origin that may be months old | fixed |
| R-10 | Low | correctness | Assumed arrival week of on-order stock disagrees with its own docstring, and ETAs beyond the horizon are moved into it | fixed |
| R-11 | Low | correctness | A sales upload deletes demand for every SKU in its date range, including SKUs not in the file | fixed |
| R-12 | Low | correctness | The forecast reads its inputs in separate READ COMMITTED statements, so it can see an inconsistent snapshot | fixed |
| R-13 | Low | correctness | Queue failure handling and the forecasting service glue are untested | fixed |
| R-14 | High | ml-integrity | The VN2 decision evidence (H5) was produced by a configuration production does not run, and the method production does use lost to the benchmark on VN2 development | fixed |
| R-15 | Medium | ml-integrity | Monitoring and the run report both label a number '80% range coverage' but compute it under different tie conventions | fixed |
| R-16 | Low | ml-integrity | ADR 005's claim that weekly quantiles and lead-time sums are consistent no longer holds since engine 1.1.0 | fixed |
| R-17 | Medium | ml-integrity | The run's coverage check validates a different quantile map from the one used for the published quantiles, and for small catalogues it validates no recalibration at all | fixed |
| R-18 | Medium | ml-integrity | Stockout flags are ingested and advertised, but production never imputes censored demand; only LightGBM, on erratic series, uses them | fixed |
| R-19 | Medium | ml-integrity | ARCHITECTURE.md describes a forecasting engine that does not exist | fixed |
| R-20 | Low | ml-integrity | The case for amendment 1 rests on numbers that no results file contains | fixed |
| R-21 | Low | ml-integrity | ENGINE_SPEC overstates the effect of the residual cap | fixed |
| R-22 | Low | ml-integrity | The leakage rule claims 'Backtest code asserts this', but the assertion can never fail | fixed |
| R-23 | Low | ml-integrity | ENGINE_SPEC calls LightGBM a global model on all series, but production trains it on erratic series only, unlike the model that was selected | fixed |
| R-24 | Low | ml-integrity | Recommendations cannot be reproduced: their inputs are not snapshotted and the recorded defaults are ignored | fixed |
| R-25 | Low | ml-integrity | The VN2 policy leaks future weeks into the engine's internal backtest and calibration | fixed |
| R-26 | Low | ml-integrity | VN2 file timestamps: the selection record was rewritten after the final test | fixed |
| R-27 | Low | code-quality | Unknown routes and wrong HTTP methods skip the documented error envelope and return no request_id | fixed |
| R-28 | Low | code-quality | Untyped dict[str, Any] responses let the API, the hand-written frontend types and the docs drift apart, and they already have | fixed |
| R-29 | Low | code-quality | Row-level security is tested on one table only; TENANT_TABLES is dead, though the threat model says policies are covered by tests | fixed |
| R-30 | Low | code-quality | Test named 'require write permission' never checks permissions; the WRITE_DATA gate on CSV exports is untested | fixed |
| R-31 | Low | code-quality | CSV exports are GETs that write and commit audit rows, against the project's own rule that audited exports must be POST | fixed |
| R-32 | Low | code-quality | Users are told 'The team has been notified', but no notification exists | fixed |
| R-33 | Low | code-quality | Dead backend code: unused dependency, mailer, constant, setting and test-only helper | fixed |
| R-34 | Low | code-quality | Research-only code ships in the production engine package, and one docstring implies production uses it | fixed |
| R-35 | Low | code-quality | scipy is a declared runtime dependency that nothing imports | fixed |
| R-36 | Low | code-quality | Frontend: unused format helpers, while week/plural wording is copy-pasted at 7+ call sites | fixed |
| R-37 | Low | code-quality | The frontend error-code list is written out twice and can drift | fixed |
| R-38 | Low | code-quality | Weakly typed test fixtures lead to type: ignore comments | accepted (test-only typing; tests type-check with targeted ignores) |
| R-39 | Low | code-quality | Dead CSS rules | fixed |
| R-40 | Low | code-quality | A per-file-ignores comment in pyproject is on the wrong line, and the repo has no root README | fixed |
| R-41 | Low | docs-ops | Migration 0004 contradicts the documented expand-then-contract rule, so the 'application only' rollback in the runbook breaks forecasting | fixed |
| R-42 | Medium | docs-ops | A forecast job buried after lease expiry leaves its run 'running' forever and blocks the organization with 409; the runbook's 'let the user cancel' does not work | fixed |
| R-43 | Medium | docs-ops | /metrics request counters are per uvicorn process, but the default runs 2 processes and no multiprocess registry is set up | fixed |
| R-44 | Medium | docs-ops | The ALMANAC_FORWARDED_ALLOW_IPS placeholder is silently accepted, contrary to the .env.example promise that placeholders fail | fixed |
| R-45 | Low | docs-ops | The security review claims regression tests for S-30 and S-31 that do not exist | fixed |
| R-46 | Low | docs-ops | Restore drill starts a full stack with the production .env: its worker sends real email and calls live Stripe for jobs restored from the dump | fixed |
| R-47 | Medium | docs-ops | After the documented PostgreSQL major upgrade, the 'separate project' restore drill shares the production database volume | fixed |
| R-48 | Low | docs-ops | RUNBOOK dead-jobs table omits the cancel_subscription job kind, so a failed cancellation keeps billing a deleted organization | fixed |
| R-49 | Low | docs-ops | ARCHITECTURE.md describes packages, backends, job names, tables and failure behaviour that do not exist | fixed |
| R-50 | Low | docs-ops | The documented registry-image pull command skips the Almanac image, and no pipeline publishes one | fixed |
| R-51 | Low | docs-ops | First-deployment steps: `docker compose ps` hides the exited migrate container, and readiness is checked through a proxy that is configured only in the next step | fixed |
| R-52 | Low | docs-ops | .env.example says values are literal with no expansion, but compose env_file interpolates unquoted values | fixed |
| R-53 | Low | docs-ops | No root README, though other docs refer to one | fixed |
| R-54 | Low | docs-ops | docs/engineering/PROGRESS.md is stale internal state: in-flight workflows, a machine-local path and files that are not in the repo | fixed |
| R-55 | Low | docs-ops | /readyz reports 'migrated' when any alembic revision exists, not the code's head | fixed |
| R-56 | Low | docs-ops | Migration safety is untested: no downgrade test and no model/migration drift check, though the runbook prescribes `alembic downgrade` | fixed |
| R-57 | Low | docs-ops | The compose smoke test never runs a job in the hardened container | fixed |
| R-58 | Low | docs-ops | Misleading or dead config in pyproject and CONTRIBUTING | fixed |
| R-59 | Low | docs-ops | The threat model calls the audit log append-only, but org deletion cascades it away | fixed |
| R-60 | High | product-ux | Stripe Checkout success/cancel and portal return URLs point to a route the SPA doesn't have, so every paying customer lands on 'Not found' | fixed |
| R-61 | Medium | product-ux | Unit costs (and small order values) are rounded to whole currency units, so most demo SKUs show a cost of £0/$0 | fixed |
| R-62 | Medium | product-ux | Explanation arithmetic and the purchase-list export mix live catalogue stock with the run's snapshot, so the totals don't add up after a catalogue upload | fixed |
| R-63 | Low | product-ux | Paying subscribers see 'Switch to <other plan>' buttons that always fail with 409 | fixed |
| R-64 | Low | product-ux | Unpaid/paused subscriptions: page says 'update the card to keep the current plan' after the plan has already dropped to Free | fixed |
| R-65 | Medium | product-ux | SKUs whose lead time plus review period exceeds 26 weeks silently get no recommendation, while Replenishment says every SKU is covered | fixed |
| R-66 | Low | product-ux | Seat counts exclude pending invitations, but the invite limit includes them | fixed |
| R-67 | Low | product-ux | Erratic-SKU model names render as raw recipe strings like '1*lightgbm+1*auto theta' | fixed |
| R-68 | Low | product-ux | Fallback reason shown to sellers is an internal engine string | fixed |
| R-69 | Low | product-ux | Overview totals chart labels the sum of SKU means as 'Forecast median' | fixed |
| R-70 | Low | product-ux | Monitoring 'sales ran X% above/below forecast' uses actual sales as the denominator | fixed |
| R-71 | Low | product-ux | 'Export purchase list' exports every SKU, including zero-quantity rows | fixed |
| R-72 | Low | product-ux | Running out of plan quota is a dead end: no runs-left warning at zero, no link to upgrade, failed runs silently count | fixed |
| R-73 | Low | product-ux | PRD promises 80% and 95% interval coverage; the product only has 80% and 90% | fixed |
| R-74 | Low | product-ux | 'Since the forecast' note sums weekly medians and calls the result 'a median' | fixed |
| R-75 | Low | product-ux | SKU page labels the service level and lead time as the 'organization default' using current settings, not the ones the run used | fixed |
| R-76 | Low | product-ux | Monitoring empty state overstates what was checked | fixed |
| R-77 | Low | product-ux | Invitation page: signed in as the wrong account, with no way to switch | fixed |
| R-78 | Low | product-ux | Row expansion IDs built from raw SKU codes break aria-controls for codes with spaces | fixed |
