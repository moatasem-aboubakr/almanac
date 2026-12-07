# Forecasting engine specification

`almanac.engine` is a pure library: data frames in, data frames out, no database, network or file I/O
(except where a function explicitly takes a path). The worker and the offline benchmark call the same
functions. Data contracts are in `backend/src/almanac/engine/types.py`.

Engine version 1.1.0 (`almanac.engine.ENGINE_VERSION`): the production configuration frozen on development
data in `research/results/FROZEN_CONFIG.json`. The defaults of `pipeline.forecast` and `ForecastConfig` are
that configuration. Changes from 1.0.0: the chosen recipe is the default, scaled residuals are capped at the
99th percentile of their pool, and published quantiles below the median are read at recalibrated path levels.

## Modules

| Module | Responsibility |
|---|---|
| `calendar.py` | Week alignment (weeks start on Monday), daily-to-weekly aggregation, partial-week trimming, `regularize()` |
| `cleaning.py` | Order-line cleaning into daily demand, with a `CleaningReport` |
| `classify.py` | Syntetos-Boylan-Croston classification and history statistics |
| `metrics.py` | Point, probabilistic and business metrics |
| `backtest.py` | Rolling-origin splits and the backtest runner |
| `models/` | `base.py` (protocol), `baselines.py`, `statistical.py`, `gbm.py`, `ensemble.py` (`weighted_mean`) |
| `calibration.py` | Scaled-residual sample paths, residual cap, out-of-sample coverage and quantile-level recalibration |
| `inventory.py` | Order quantities from sample paths, for backorder and lost-sales settings; policy replay |
| `pipeline.py` | The production recipe: `forecast(panel, config) -> ForecastOutput` |

Research-only helpers that `forecast()` never uses live outside the engine package, in `research/lib/`:
`censoring.py` (imputing the demand of out-of-stock weeks), `seasonality.py` (yearly factors pooled over all
series) and `ensemble.py` (the `Ensemble` forecaster class). They moved there, unchanged, after engine 1.1.0;
nothing in production imports them.

## Rules that hold everywhere

1. **No leakage.** A forecast made at origin `t` (the last week included in training) uses rows with
   `period <= t` only, for features, scaling, classification, model fitting, calibration residuals and
   model selection. `run_backtest` passes each model `panel[period <= origin]`, and `scaled_errors` takes
   scales and classes from the same cut. Tests check it on the frames actually passed:
   `test_backtest` (each fit gets exactly the rows up to its origin), `test_pipeline`
   (`test_forecast_fits_every_model_on_rows_up_to_its_origin_only`: inside `forecast()`, every fit of a
   recipe member, fallback or baseline gets exactly its series' rows up to a backtest origin or the last
   week; `test_backtest_at_an_origin_ignores_every_value_after_it`: changing demand, prices and stockout
   flags after an origin leaves the production recipe's backtest forecasts and the scales and classes of
   its scaled errors at that origin unchanged), `test_gbm` (LightGBM features) and `test_calibration`
   (pools and quantile maps use only actuals known at the test origin). There is no runtime assertion.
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

### Stockout flags

The panel's optional `in_stock` column (`False` for a week with a stockout; the service sets it from the
uploaded stockout days) has one use in `forecast()`: LightGBM does not train on out-of-stock target weeks
(`gbm.py`: a target week with `in_stock = False` gives no training example). Its lag and rolling features
still read those weeks' sales, and in the production recipe LightGBM forecasts only the erratic series (half
of their point forecast, with AutoTheta). Everywhere else the sales of an out-of-stock week are taken as
observed demand: IMAPA, AutoTheta, naive and the fallback models, the classification, the scales `s_i(o)`
and the backtest errors of the residual pools. Forecasts and orders of SKUs that ran out of stock are
therefore biased low, except partly for erratic SKUs. Production does not impute censored demand. The
imputation compared on the VN2 development replay is `research/lib/censoring.py` (research only; with
engine 1.0.0 it reduced cost only without pooled seasonality, research/results/vn2/SUMMARY.md).

Pooled yearly seasonality (`research/lib/seasonality.py`) is not part of `forecast()` either: on VN2 it
was applied around it (research/results/vn2/SUMMARY.md). On the VN1 development folds it made the recipe
worse (paired RMSSE seasonal minus plain +0.015 [+0.010, +0.020], research/results/vn1/seasonality.json),
so the frozen production configuration does not use it.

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
- `gbm.py`: one LightGBM model fitted jointly on all the series it is given (global across them), direct
  multi-horizon (horizon is a feature), on targets scaled by each series' recent level. In the pipeline
  every recipe member is fitted only on the series routed to it (`RecipeForecaster`), so in the production
  recipe LightGBM is trained on the erratic series alone (437 of the 2,500 VN1 development series; in a
  small catalogue possibly only a handful, with the same hyperparameters, e.g. `min_data_in_leaf` 100 and
  400 trees). The variant was selected in development with LightGBM trained on all series
  (`research/experiments/vn1_dev.py` backtests each model on the whole panel); the recipe rebuilt from
  those all-series members scored erratic RMSSE 0.904 (research/results/foundation/SUMMARY.md), the
  pipeline run with erratic-only training 0.898 (research/results/vn1/DEV_SUMMARY.md). Behaviour on
  catalogues with very few erratic series is untested. Features are computed at the origin only: lags,
  rolling means and standard deviations, zero share, weeks since last sale, ADI and CV², history length,
  week of year of the target week, same week last year, price relative to its recent average when prices
  exist, and optional static categoricals (`static_*` columns). Training examples come from many past
  origins whose target weeks end at or before the fit origin. Objective, features and hyperparameters are
  chosen in the research phase and fixed in the production recipe.
- `ensemble.py`: `weighted_mean` of member forecasts, used by `RecipeForecaster` for combined routes.

### calibration

Uncertainty is added the same way to every point model, from that model's own backtest errors:

1. For each backtest origin `o` and series `i`, the scaled error vector
   `e = (y[o+1..o+H] - yhat[o+1..o+H]) / s_i(o)` keeps the joint behaviour across horizons. `s_i(o)` is
   `level_scale`: the mean demand of the last 13 weeks to the origin, at least 0.1 unit.
2. Vectors are pooled by demand class (with a pooled fallback when a class has fewer than 50).
3. Residual cap (`ForecastConfig.residual_cap_quantile`, default 0.99): every scaled error is clipped to
   `[-c, c]`, where `c` is the 99th percentile of the absolute errors of all vectors in the pool (all classes
   and steps). This deliberately deviates from the plain scale rule. A series whose scale was tiny at its
   origin (it had not sold lately) can produce an error of hundreds or thousands of scales. Reused for a
   normal series, such a vector gave SKUs whose mean cover demand exceeded their 95th percentile (product bug
   ML-1). Measured at phase 1 of the VN1 study (2,500 series, research/results/calibration/recalibration.json,
   `product_bug_phase1_sum13` and `comparisons.cap99_vs_baseline`): the count of SKUs whose mean 13-week path
   sum exceeds its 95th percentile falls from 1 to 0, so ML-1 as defined is fixed, but it concerned 1 SKU in
   2,500. Large ratios remain: the largest ratio of a SKU's mean 13-week path sum to its point-forecast sum
   falls from 581 to 225 (99th percentile from 15.0 to 6.1). Interval coverage moves by at most 0.7 points.
   Paired SQL (cap minus no cap) is reliably better for the 8- and 13-week sums (-0.0011 [-0.0013, -0.0008]
   and -0.0037 [-0.0046, -0.0029]), unchanged for the 4-week sum (-0.000009 [-0.000026, +0.000009]) and
   negligibly better for single weeks (-0.000005 [-0.000013, -0.0000004]).
4. Sample paths for a production forecast: `max(0, yhat + s_i * e)` for `n_sample_paths` vectors drawn with
   replacement from the series' pool. Lead-time sums, and so every inventory decision, are read from these
   paths. Paths are never recalibrated.
5. Published per-step quantiles come from the paths read at recalibrated levels (`QuantileMap`):
   - `holdout_pits` takes each backtest origin `t` that has an earlier origin and builds the
     `holdout_forecasts` paths at `t` (strict pools, below). It records each actual's `F(y-)` and `F(y)`
     under those paths.
   - `fit_quantile_map(pits, before=T)` keeps only rows whose scored weeks all precede `T`
     (`t + k weeks <= T`). It estimates the hit-rate curve `H(l) = mean pit_hits(F(y-), F(y), l)` on a grid
     of 1,001 path levels. `H` is non-decreasing. Single weeks and multi-week sums get separate curves.
   - A class gets its own curve if it has at least `recalibration_min_rows` (500) rows. Otherwise it uses the
     pooled curve; with fewer than 500 pooled rows the map is the identity.
   - A nominal level `tau` is read at `H^-1(tau)`, the path level whose out-of-sample hit rate was `tau`.
   - Only nominal levels below `recalibrate_below` (0.5) are mapped, and never above it: q0.05, q0.1 and
     q0.25 by default. The median and upper quantiles are read at their nominal level. Below and above the
     cut the map is monotone, so quantiles stay ordered.
   - Why the cap at 0.5 (amendment 1 in `research/experiments/final_config.py`; numbers in
     research/results/calibration/recalibration_diagnostic.json and research/results/vn1/frozen_confirm.json):
     the paths' lower tail is badly under-covered (q0.05 hit 14.8% of the time for single weeks,
     research/results/calibration/SUMMARY.md), while the upper quantiles are within about a point of
     nominal. On the four VN1 development folds the two-sided per-class map raised
     single-week scaled quantile loss against nominal levels by +0.0065 [+0.0034, +0.0100]. It read the
     median at path levels 0.30 to 0.36 at every fold. At fold 2023-01-02, whose map was fitted on
     October-December 2022 backtest targets, it read q0.95 at path level 0.971 (pooled curve), and the
     q0.9 and q0.95 losses rose by +0.17 and +0.23. q0.05, q0.1 and q0.25 improved at every fold, and the
     lower-tail map lowered the loss by -0.0051 [-0.0061, -0.0042]. In the pipeline the two-sided map made
     SQL reliably worse for weeks and all sums; the lower-tail map did not, with a mean absolute coverage
     error of 0.9 points. The lower-tail variant was defined after the per-quantile tables had been seen,
     so these development figures are in-sample to its selection; the VN1 final test is its first
     out-of-sample check (research/REPORT.md).
   - The report records the mapped levels per class and aggregation.

Calibration must be validated out of sample: residual pools from earlier origins, coverage measured on a
later origin, for single steps and for multi-week sums. A target over the first `k` weeks after the test
origin `t` only draws from the first `k` steps of vectors whose origin `o` satisfies `o + k <= t`, so no
pooled actual falls in the scored weeks; targets without such an origin are not scored (with origins 4
weeks apart, weeks 13 and the 13-week sum are not). Coverage uses the randomized PIT (`pit_hits`), so ties
at a quantile (zero demand at a zero quantile) count in proportion; the closed (`y <= q`) and open
(`y < q`) conventions are reported next to it. With recalibration, the pipeline's coverage check at the last
backtest origin uses a map estimated only from rows whose weeks end by that origin, with the structure of
the published map (`fit_quantile_map(..., like=production_map)`): the same class curves and pooled
fallbacks, each estimated from however many rows end by the origin, so the check validates the map
configuration that is published even when a class (or a small catalogue) has enough rows for the published
map but not for the check (with the defaults about a third as many single-week rows end by the last
origin). Those curves rest on fewer rows than the published ones, so the check is noisier. A published
curve with no rows by the last origin falls back to the pooled curve or the identity; the report's
`coverage_map_matches_production` says whether the structures agree. A quantile read at level `l` counts
`pit_hits(F(y-), F(y), l)`.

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

`forecast(panel, config, *, progress=None, recipe=PRODUCTION_RECIPE, scale=level_scale) -> ForecastOutput`

`PRODUCTION_RECIPE` (research/results/vn1/recipe.json):
- IMAPA for smooth, intermittent and lumpy demand;
- the equal-weight mean of LightGBM and AutoTheta for erratic demand;
- naive for series too short to classify.

The registry's `lightgbm` uses the Tweedie objective with price features and no calendar features.
`INTERIM_RECIPE`, the 1.0.0 default, is kept for comparison.

1. Validate the panel (schema, regular weeks, non-negative values).
2. Classify series at the last week.
3. Backtest the production recipe and the baselines on `config.backtest_windows` origins.
4. Fit on all data and predict `config.horizon` weeks.
5. Build sample paths from the capped backtest residuals. Derive per-step quantiles at the recalibrated
   levels (`config.recalibrate`, per class when `config.recalibration_by_class`). Check coverage out of
   sample at the last backtest origin.
6. Return forecasts, paths, the series report and a JSON report. Under `calibration` the report also holds
   `residual_cap_quantile`, `residual_cap`, `recalibration` (mapped levels per aggregation and class, rows
   per curve, `mapped_below`), `coverage_recalibration` (the same for the map the coverage check used) and
   `coverage_map_matches_production`.

`progress(stage, fraction)` is called between stages; it may raise to cancel the run.

Performance target: 5,000 series with two years of weekly history, 13-week horizon and four backtest
windows in under 10 minutes on 4 vCPUs.
