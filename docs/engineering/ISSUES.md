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
| ML-1 | Sample paths have extreme right tails (mean of cover demand above its 95th percentile for some SKUs), distorting fill-rate estimates and order sizes | High | engine/calibration | manual UI inspection of demo run (SKU 22952) | confirmed |
| ML-2 | Coverage validation partly in sample (pool origins overlap test weeks) | Medium | engine/calibration | engine review | confirmed |
| ML-3 | Zero ties counted as quantile hits in coverage | Low | engine/calibration | engine review | confirmed |
| ML-4 | Online Retail backtests used returns made after the origin (netting looks ahead) | Medium | research | data review | confirmed |
| PROD-1 | "Risk with this order" is the same 5% for every SKU (orders are sized to the target), so urgency ranking carries no information; risk without an order is the useful signal | Medium | engine/inventory, insights, UI | manual UI inspection | verified |
| UI-1 | Server email validation messages are raw library text | Low | api | manual UI inspection | verified |
| UI-2 | Check-email page puts the address in the URL query string (browser history) | Low | frontend | manual UI inspection | verified |
| UI-3 | Verify-email success page keeps the heading "Confirm your email" | Low | frontend | manual UI inspection | fixed |
| UI-4 | Negative confidence intervals render as "(-38.8–-2.36)" | Low | frontend | manual UI inspection | fixed |
| UI-5 | Pluralization: "1 weeks", "In those 1 week" | Low | frontend | manual UI inspection | fixed |
| PERF-1 | Replenishment table took about 4 s to appear on the demo (150 SKUs) under machine load | Low | api/insights | manual UI inspection | not reproduced (p50 4-16 ms in the benchmark); the overview, the slowest endpoint, was sped up |
| UI-6 | Forecast pages said "sales through" the Monday of the last whole week instead of its Sunday | Low | frontend | e2e review | verified |
