# ADR 005: Uncertainty from backtest residual sample paths

## Context
Replenishment needs the distribution of demand summed over lead time plus review period. Per-week
quantiles cannot be added up, and model-native intervals differ in quality across model families
(intermittent-demand methods have none).

## Decision
For every point model, rolling-origin backtests produce scaled error vectors spanning the whole horizon.
Vectors are pooled by demand class; production sample paths are the point forecast plus a scaled error
vector drawn from the pool, clipped at zero. Weekly quantiles and lead-time sums both come from the same
paths, so they are consistent.

## Alternatives
- Model-native intervals: unavailable for Croston-type methods; inconsistent across models.
- Parametric distributions (negative binomial) per week assuming independence: understates the
  uncertainty of sums when errors are correlated across weeks.
- Separate quantile models per level and horizon: many models, crossing quantiles, still no sums.

## Consequences
Coverage is a measured property, reported per run and in the research report, for single weeks and for
multi-week sums. Pooling gives marginal (not per-SKU) coverage guarantees; the report states this.
