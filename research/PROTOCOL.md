# Evaluation protocol

Written on 2026-12-07, before any model was evaluated on the datasets below. It fixes the hypotheses,
splits, metrics and selection rules in advance so the reported results cannot be the product of choosing
among test-set outcomes. Deviations, if any, are listed in [REPORT.md](REPORT.md) with their reason.

## Datasets and splits

| Dataset | Development (all selection happens here) | Final test (scored once, configuration frozen) |
|---|---|---|
| VN1 (15,053 weekly series) | Rolling origins inside phase 0 with a 13-week horizon, plus the official phase 1 (forecast phase 1 from phase 0) | Official phase 2: forecast the 13 weeks of phase 2 from phases 0 and 1 |
| VN2 (599 store-product series) | Simulated replenishment over the weeks before 2024-04-08, using the in-stock flags | The six official rounds, played with `vn2_simulate.py` |
| UCI Online Retail II | Rolling origins ending before 2011-06 | The last 13 complete weeks (September to December 2011, the peak season) |

Rules:

1. Every forecast uses only data up to its origin, for features, scaling, classification, model fitting,
   calibration and selection.
2. Model choice, features, hyperparameters, ensemble weights, calibration settings and policy parameters
   are chosen on development data only.
3. The production configuration is frozen and committed before any final-test score is computed.
4. After freezing, every candidate is also scored on the final test and reported in a separate,
   clearly labelled table. Those numbers are never used to change the configuration.

## Hypotheses

| ID | Hypothesis | Evidence that would refute it |
|---|---|---|
| H1 | A global LightGBM model beats the best statistical method and the naive baselines on RMSSE and on the VN1 score | Its development RMSSE confidence interval overlaps or exceeds the best statistical model's |
| H2 | The advantage of LightGBM over intermittent-demand methods is smaller on intermittent and lumpy series than on smooth and erratic ones | Equal or larger relative gain on intermittent and lumpy series |
| H3 | Zero-shot pretrained models (Chronos-Bolt, Chronos-2) do not beat a tuned LightGBM on this data and under-forecast intermittent demand | They match or beat LightGBM on RMSSE with no negative bias on intermittent series |
| H4 | Backtest-residual sample paths reach empirical coverage within 5 percentage points of nominal for 80% and 90% intervals, for single weeks and multi-week sums | Out-of-sample coverage off by more than 5 points |
| H5 | Orders sized from these sample paths with lost-sales simulation beat the VN2 competition benchmark | A VN2 score at or above 4,334.0 EUR |
| H6 | Netting cancellations against the orders they reverse lowers forecast error compared with dropping cancellation rows | No reduction, or an increase, on the test weeks |

## Models

- Baselines: naive, seasonal naive (52 weeks), 13-week moving average, zero.
- Statistical (statsforecast): AutoETS, AutoTheta, Croston-SBA, TSB, ADIDA, IMAPA.
- Global gradient boosting (LightGBM): one model over all series, direct multi-horizon.
- Pretrained zero-shot (research only, not shipped unless H3 is refuted): Chronos-Bolt Small and
  Chronos-2, weights from the ModelScope mirror with pinned SHA-256 digests.
- Combinations: equal-weight and per-demand-class recipes chosen on development folds.

## Metrics

- Point: RMSSE (primary), MASE, MAE, bias, and the VN1 score `(Σ|e| + |Σe|) / Σy` where VN1 is concerned.
- Probabilistic: scaled quantile loss, weighted quantile loss, empirical coverage and Winkler score for
  50%, 80% and 90% intervals, for single weeks and for 4- and 8-week sums.
- Decisions: VN2 cost (holding plus lost sales), fill rate and average stock in simulation.
- Cost: wall-clock time and peak memory for fitting and forecasting, with the machine load at the time.
- Uncertainty of every mean metric: 95% bootstrap confidence intervals over series (1,000 resamples).
  Differences between two models use a paired bootstrap over series.

## Reporting

`research/REPORT.md` reports every model evaluated (not only the winners), the development and final-test
results in separate tables, failure cases with examples, the hardware and software versions, random
seeds, and the exact commands that reproduce each table.
