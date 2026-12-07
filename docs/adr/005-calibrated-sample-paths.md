# ADR 005: Uncertainty from backtest residual sample paths

## Context
Replenishment needs the distribution of demand summed over lead time plus review period. Per-week
quantiles cannot be added up, and model-native intervals differ in quality across model families
(intermittent-demand methods have none).

## Decision
For every point model, rolling-origin backtests produce scaled error vectors spanning the whole horizon.
Vectors are pooled by demand class; production sample paths are the point forecast plus a scaled error
vector drawn from the pool, clipped at zero. Weekly quantiles and lead-time sums both come from the same
paths. (Amended for engine 1.1.0, below: the published lower quantiles are no longer read at their nominal
levels.)

## Alternatives
- Model-native intervals: unavailable for Croston-type methods; inconsistent across models.
- Parametric distributions (negative binomial) per week assuming independence: understates the
  uncertainty of sums when errors are correlated across weeks.
- Separate quantile models per level and horizon: many models, crossing quantiles, still no sums.

## Consequences
Coverage is a measured property, reported per run and in the research report, for single weeks and for
multi-week sums. Pooling gives marginal (not per-SKU) coverage guarantees; the report states this.

## Amendment 1 (engine 1.1.0)
Since engine 1.1.0 the published weekly quantiles below the median (q0.05, q0.1 and q0.25 by default) are
read from the paths at recalibrated levels (`calibration.QuantileMap`, ENGINE_SPEC.md "calibration", step 5),
because the paths' lower tail was badly under-covered (q0.05 was hit 14.8% of the time on the VN1
development folds). The sample paths themselves are not recalibrated, and every inventory decision
(`inventory.recommend`: lead-time sums, `cover_demand_*`, stockout probability) still reads them at
nominal levels. So the weekly quantiles and the lead-time sums are no longer fully consistent: a published
q0.05 is not the 5th percentile of the paths that size the order. The median and upper quantiles are still
read at their nominal levels from the same paths, so the part of the distribution that service-level
decisions use (levels above 0.5) is unchanged and consistent; only the lower tail of the weekly fan chart
comes from different levels.

Why the paths are not recalibrated: their upper quantiles are already within about a point of nominal; a
per-value transform of the paths would change the week-to-week dependence that lead-time sums rely on; and
mapping every level made SQL reliably worse on development data (research/results/calibration/SUMMARY.md,
"Frozen configuration"). Known effect: the paths' lower tail stays too high, so lost-sales simulation
slightly understates the stock left at arrival.
