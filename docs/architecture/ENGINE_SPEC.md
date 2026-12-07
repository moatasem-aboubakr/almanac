# Forecasting engine specification

`almanac.engine` is a pure library: data frames in, data frames out, no database, network or file I/O
(except where a function explicitly takes a path). The worker and the offline benchmark call the same
functions. Data contracts are in `backend/src/almanac/engine/types.py`.

## Modules

| Module | Responsibility |
|---|---|
| `calendar.py` | Week alignment (weeks start on Monday), daily-to-weekly aggregation, partial-week trimming, `regularize()` |
| `cleaning.py` | Order-line cleaning into daily demand, with a `CleaningReport` |
| `censoring.py` | Demand estimates for out-of-stock (censored) weeks before forecasting |
| `seasonality.py` | Yearly seasonal factors pooled over all series; deseasonalize a panel, reseasonalize forecasts |
| `classify.py` | Syntetos-Boylan-Croston classification and history statistics |
| `metrics.py` | Point, probabilistic and business metrics |
| `backtest.py` | Rolling-origin splits and the backtest runner |
| `models/` | `base.py` (protocol), `baselines.py`, `statistical.py`, `gbm.py`, `ensemble.py` |
| `calibration.py` | Scaled-residual sample paths and conformal quantiles |
| `inventory.py` | Order quantities from sample paths, for backorder and lost-sales settings; policy replay |
| `pipeline.py` | The production recipe: `forecast(panel, config) -> ForecastOutput` |

## Rules that hold everywhere

1. **No leakage.** A forecast made at origin `t` (the last week included in training) uses rows with
   `period <= t` only, for features, scaling, classification, model fitting, calibration residuals and
   model selection. Backtest code asserts this.
2. **Determinism.** Same input and `ForecastConfig.seed` give byte-identical output. LightGBM runs with
   `deterministic=True`, `force_row_wise=True` and a fixed `num_threads`; numpy randomness goes through a
   `numpy.random.Generator` seeded from the config.
3. **Non-negative output.** Means, quantiles and sample paths are clipped at zero.
4. **Graceful degradation per series.** If a model fails or returns non-finite values for a series, that
   series falls back along `selected -> AutoETS -> moving average (13) -> zero`, and the reason is recorded in
   `series_report.fallback`. One bad series never fails a run.
5. **Typed and tested.** `mypy --strict` and `ruff` pass; every public function has tests, including
   property-based tests (hypothesis) for metrics and inventory invariants.

## Component behaviour

### calendar

- `week_start(ts)`: Monday 00:00 of the week containing `ts`.
- `daily_to_weekly(daily, *, data_start, data_end)`: `daily` has `series_id`, `date`, `quantity`,
  optional `revenue`; returns weekly rows with `y` and `price = revenue / quantity`. A week is kept only if
  the dataset covers all seven of its days (`data_start <= Monday` and `Sunday <= data_end`); partial first
  and last weeks are dropped and counted.
- `regularize(rows, *, end)`: each series runs from its first week with `y > 0` to `end`, missing weeks
  filled with `y = 0`, `price = NaN`, `in_stock = True`. Series with no positive demand are dropped.

### cleaning (order lines to daily demand)

Input columns: `sku`, `timestamp`, `quantity`, optional `order_id`, `unit_price`, `customer_ref`,
`is_cancellation`. Rules, applied in this order and each counted in the report:

1. Drop rows missing `sku`, `timestamp` or `quantity`.
2. Drop exact duplicate lines.
3. Drop non-product codes matching a configurable list of patterns (postage, fees, adjustments, tests,
   gift vouchers); the default list is documented next to the code.
4. Net negative lines (cancellations and returns) against the most recent earlier positive line of the
   same SKU (and the same customer when known) within 60 days whose quantity covers it; the original line
   is reduced on its own date, so a cancelled spike disappears where it happened. Negative lines with no
   match are dropped and counted.
5. Drop lines with a non-positive unit price when prices are present.
6. Flag (not drop) lines whose quantity exceeds 20 times the SKU's 95th-percentile line quantity.

Output: daily demand (`series_id`, `date`, `quantity`, `revenue`) and a `CleaningReport`.

### censoring

`impute_censored(panel, *, half_width=6)`: for each week with `in_stock = False`, `y` becomes the larger of
its sales and the mean of the same series' in-stock weeks within `half_width` weeks on either side (only
rows of the given panel, so a panel cut at an origin uses nothing after it). Weeks with no in-stock
neighbour keep their sales; flags are kept. On the VN2 development replay it is compared with using sales
as demand (research/results/vn2/SUMMARY.md).

### seasonality

`pooled_seasonal_factors(panel, *, window=52, min_periods=26, floor=0.1)`: one multiplicative factor per
ISO week (1..53). Each week's level is the mean `y` of the series active that week (out-of-stock weeks
left out); the factor is the mean over years of level / centred 52-week moving average, normalised to
average 1 over weeks 1..52, floored at `floor`; week 53 borrows week 52 when unobserved.
`deseasonalize(panel, factors)` divides `y` by its week's factor; `seasonal_multipliers(last_period,
horizon, factors)` gives the factors of the forecast weeks, to multiply point forecasts, quantiles or
sample paths of a deseasonalized forecast. Not part of `forecast()` itself; on VN2 it is applied around
it (research/results/vn2/SUMMARY.md).

### classify

`classify(panel, *, min_history)` returns `series_id`, `demand_class`, `adi`, `cv2`, `history_weeks`,
`nonzero_weeks`. ADI is weeks since first sale divided by weeks with sales; CV² is the squared coefficient
of variation of non-zero sizes. Thresholds 1.32 and 0.49. Series shorter than `min_history` weeks or with
fewer than two non-zero weeks are `short`.

### metrics

- Scales: `naive_scale(history, power)` is the mean of `|y_t - y_{t-1}|^power` over the series' history from
  its first sale (power 1 for MASE, 2 for RMSSE). A zero scale falls back to the mean of `|y|^power`, then 1.
- Point: `rmsse`, `mase`, `mae`, `bias`, `vn1_score` (`(Σ|e| + |Σe|) / Σy`).
- Probabilistic: `pinball`, `scaled_quantile_loss` (pinball divided by the MASE scale, averaged over
  quantiles), `wql` (`2 Σ pinball / Σ|y|`, averaged over quantiles), `coverage`, `interval_score`
  (Winkler).
- `evaluate(...)` returns per-series metrics and an aggregate summary, with bootstrap confidence intervals
  over series for the mean of each metric (`n_boot` resamples, seeded).

### backtest

- `rolling_origins(last_period, *, horizon, windows, step)`: the last origin is `last_period - horizon`
  weeks; earlier origins step back by `step` weeks.
- `run_backtest(panel, models, *, origins, horizon)`: for each origin and model, fit on `period <= origin`,
  predict `horizon` steps, align with actuals. Series that start after an origin are skipped for that
  origin. Returns a long frame `origin, model, series_id, step, period, y, mean` plus the training scale of
  each series at each origin.

### models

```python
class Forecaster(Protocol):
    name: str
    def fit(self, train: pd.DataFrame) -> "Forecaster": ...   # regular panel, period <= origin
    def predict(self, horizon: int) -> pd.DataFrame: ...       # series_id, step, mean
```

- Baselines: `Naive`, `SeasonalNaive(52)` (falls back to naive without a full season), `MovingAverage(k)`,
  `Zero`.
- Statistical (statsforecast, one call per model over all series, `n_jobs` configurable): `AutoETS`
  (seasonal only with at least two seasons of history), `AutoTheta`, `CrostonSBA`, `TSB`, `ADIDA`, `IMAPA`.
- `gbm.py`: one global LightGBM model trained on all series, direct multi-horizon (horizon is a feature),
  on targets scaled by each series' recent level. Features are computed at the origin only: lags,
  rolling means and standard deviations, zero share, weeks since last sale, ADI and CV², history length,
  week of year of the target week, same week last year, price relative to its recent average when prices
  exist, and optional static categoricals (`static_*` columns). Training examples come from many past
  origins whose target weeks end at or before the fit origin. Objective, features and hyperparameters are
  chosen in the research phase and fixed in the production recipe.
- `ensemble.py`: weighted mean of member forecasts.

### calibration

Uncertainty is added the same way to every point model, from that model's own backtest errors:

1. For each backtest origin `o` and series `i`, the scaled error vector
   `e = (y[o+1..o+H] - yhat[o+1..o+H]) / s_i(o)` keeps the joint behaviour across horizons. `s_i(o)` is the
   series' level at the origin (research chooses the exact scale).
2. Vectors are pooled by demand class (with a pooled fallback when a class has too few).
3. Sample paths for a production forecast: `max(0, yhat + s_i * e)` for `n_sample_paths` vectors drawn with
   replacement from the series' pool.
4. Per-step quantiles and lead-time sums are read from the paths.

Calibration must be validated out of sample: residual pools from earlier origins, coverage measured on a
later origin, for single steps and for multi-week sums. A target over the first `k` weeks after the test
origin `t` only draws from the first `k` steps of vectors whose origin `o` satisfies `o + k <= t`, so no
pooled actual falls in the scored weeks; targets without such an origin are not scored (with origins 4
weeks apart, weeks 13 and the 13-week sum are not). Coverage uses the randomized PIT (`pit_hits`), so ties
at a quantile (zero demand at a zero quantile) count in proportion; the closed (`y <= q`) and open
(`y < q`) conventions are reported next to it.

### inventory

`recommend(sample_paths, series_index, positions)` returns one row per SKU: `order_qty`, `target_quantile`,
`inventory_position`, `projected_on_hand_at_arrival` (mean), `cover_demand_mean`, `cover_demand_target`,
`stockout_probability`, `expected_fill_rate`, `expected_end_inventory`, plus the inputs used.

- Backorders: order up to `S = quantile_tau(sum of the first lead_time + review_period weeks)` from the
  inventory position (on hand plus on order).
- Lost sales: simulate each path week by week from on hand and scheduled arrivals; demand that finds no
  stock is lost. The new order arrives at the start of week `lead_time + 1` and covers weeks
  `lead_time + 1 .. lead_time + review_period`. With a service level, the order is the `tau` quantile of
  `(cover demand - projected stock at arrival)^+`; with costs, the order minimizes mean simulated holding
  plus shortage cost over a grid of candidate quantities.
- Rounding: up to the pack size; raised to the MOQ when the order is positive.
- `replay(...)` runs a policy over history with given lead time and costs and reports cost, fill rate and
  average inventory, for research.

### pipeline

`forecast(panel, config, *, progress=None) -> ForecastOutput`

1. Validate the panel (schema, regular weeks, non-negative values).
2. Classify series at the last week.
3. Backtest the production recipe and the baselines on `config.backtest_windows` origins.
4. Fit on all data and predict `config.horizon` weeks.
5. Build sample paths from the backtest residuals; derive quantiles.
6. Return forecasts, paths, the series report and a JSON report.

`progress(stage, fraction)` is called between stages; it may raise to cancel the run.

Performance target: 5,000 series with two years of weekly history, 13-week horizon and four backtest
windows in under 10 minutes on 4 vCPUs.
