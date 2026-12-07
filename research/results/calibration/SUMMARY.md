# Calibration study (H4)

Written by `research/experiments/calibration.py`. Development data only: VN1 development folds
on the fixed class-stratified subsample of 2,500 series
(`research.common.vn1_subsample`, seed 0). Test origins 2023-04-03, 2023-07-03 and phase 1
(2023-10-02), each calibrated from the folds before it; the folds are a full 13-week horizon apart,
so every pool vector ends by its test origin. Phase 2 was not loaded.
1000 sample paths per series, seed 0. Coverage in percent; brackets are 95% bootstrap
intervals over series (1,000 resamples), paired for differences. `weeks` is the mean over the 13
single steps; `sumK` the sum of the first K weeks. Conventions: `pit` = randomized PIT (ties at a
quantile, mostly zero demand at a zero quantile, counted in proportion; now the engine's figure),
`closed` = y in [lo, hi] (the engine's figure before this study), `open` = y in (lo, hi).
Forecaster: the chosen recipe `{"smooth": [["imapa", 1.0]], "erratic": [["lightgbm", 1.0], ["auto_theta", 1.0]], "intermittent": [["imapa", 1.0]], "lumpy": [["imapa", 1.0]], "short": [["naive", 1.0]]}` run through
`RecipeForecaster`.

## H4 verdict: refuted on development data

Configuration: chosen recipe, scale `level_floor0.1`, PIT convention. H4 requires 80% and
90% coverage within 5 points of nominal for single weeks and multi-week sums.

| Check | Observed (PIT) | Gap (points) | Within 5 points | Previous figure (closed) |
|---|---|---|---|---|
| weeks_80 | 65.5% | -14.5 | False | 78.4% |
| weeks_90 | 79.6% | -10.4 | False | 88.6% |
| sum4_80 | 67.5% | -12.5 | False | 77.6% |
| sum4_90 | 81.3% | -8.7 | False | 88.6% |
| sum8_80 | 67.1% | -12.9 | False | 76.3% |
| sum8_90 | 80.7% | -9.3 | False | 87.2% |
| sum13_80 | 67.1% | -12.9 | False | 75.5% |
| sum13_90 | 80.8% | -9.2 | False | 86.8% |

## Chosen recipe: coverage, all series

| Target | pit 50% | closed 50% | open 50% | pit 80% | closed 80% | open 80% | pit 90% | closed 90% | open 90% |
|---|---|---|---|---|---|---|---|---|---|
| weeks | 35.9 [35.0, 36.9] | 55.4 [54.1, 56.6] | 16.2 [15.3, 17.1] | 65.5 [64.6, 66.5] | 78.4 [77.5, 79.2] | 30.6 [29.2, 31.9] | 79.6 [78.9, 80.3] | 88.6 [88.0, 89.3] | 37.0 [35.5, 38.4] |
| sum4 | 34.8 [33.6, 35.9] | 48.5 [47.0, 50.0] | 21.8 [20.7, 23.0] | 67.5 [66.4, 68.6] | 77.6 [76.5, 78.7] | 43.2 [41.5, 44.7] | 81.3 [80.4, 82.2] | 88.6 [87.7, 89.4] | 50.9 [49.3, 52.5] |
| sum8 | 32.7 [31.6, 33.9] | 44.6 [43.2, 46.0] | 23.6 [22.3, 24.9] | 67.1 [66.0, 68.2] | 76.3 [75.1, 77.4] | 48.3 [46.6, 49.7] | 80.7 [79.7, 81.6] | 87.2 [86.3, 88.1] | 56.6 [54.9, 58.1] |
| sum13 | 34.3 [33.1, 35.5] | 44.6 [43.2, 45.9] | 27.8 [26.6, 29.1] | 67.1 [65.9, 68.3] | 75.5 [74.2, 76.6] | 51.7 [50.2, 53.2] | 80.8 [79.8, 81.7] | 86.8 [85.9, 87.7] | 60.3 [58.7, 61.8] |

Quantile hit rates, PIT convention (closed `y <= q` in parentheses); a calibrated forecast has
hit rate equal to q:

| Target | q0.05 | q0.1 | q0.25 | q0.5 | q0.75 | q0.9 | q0.95 |
|---|---|---|---|---|---|---|---|
| weeks | 14.8 (57.2) | 23.3 (58.1) | 41.8 (62.4) | 63.0 (70.6) | 78.2 (79.3) | 89.3 (89.2) | 94.5 (94.5) |
| sum4 | 13.9 (44.2) | 22.0 (46.1) | 40.3 (52.9) | 62.3 (65.2) | 75.7 (75.7) | 89.8 (89.7) | 95.2 (95.2) |
| sum8 | 13.9 (38.0) | 21.9 (40.5) | 40.0 (48.7) | 59.2 (60.7) | 73.4 (73.3) | 89.2 (89.2) | 94.7 (94.7) |
| sum13 | 14.1 (34.7) | 22.3 (37.6) | 40.6 (46.8) | 59.4 (60.2) | 75.3 (75.3) | 89.6 (89.5) | 95.0 (94.9) |

Winkler score (divided by the MASE scale, times K for sums) and scaled quantile loss:

| Target | Winkler 50% | Winkler 80% | Winkler 90% | SQL |
|---|---|---|---|---|
| weeks | 5.281 [4.339, 6.494] | 10.935 [8.619, 13.830] | 19.012 [14.361, 24.663] | 0.583 [0.466, 0.728] |
| sum4 | 2.769 [2.552, 3.021] | 5.004 [4.567, 5.535] | 7.348 [6.558, 8.346] | 0.276 [0.254, 0.304] |
| sum8 | 3.551 [3.012, 4.235] | 6.734 [5.477, 8.404] | 10.748 [8.372, 13.984] | 0.368 [0.304, 0.451] |
| sum13 | 4.384 [3.449, 5.563] | 8.791 [6.472, 11.660] | 15.103 [10.477, 20.671] | 0.474 [0.358, 0.616] |

Coverage (PIT) of 80% / 90% intervals per demand class at the test origin:

| Class | n | weeks 80% / 90% | sum4 80% / 90% | sum8 80% / 90% | sum13 80% / 90% |
|---|---|---|---|---|---|
| smooth | 543 | 75.3 / 85.1 | 74.4 / 86.1 | 72.8 / 84.2 | 73.9 / 84.1 |
| erratic | 407 | 68.8 / 80.5 | 69.9 / 81.9 | 68.9 / 79.8 | 67.8 / 79.7 |
| intermittent | 1015 | 59.8 / 76.4 | 63.2 / 78.6 | 61.3 / 77.5 | 61.4 / 77.1 |
| lumpy | 552 | 58.9 / 75.0 | 61.6 / 75.8 | 62.2 / 76.5 | 62.8 / 78.1 |
| short | 511 | 66.0 / 81.3 | 66.9 / 83.8 | 69.9 / 85.1 | 70.3 / 86.5 |

## Before and after the fixes (chosen recipe)

Before: closed intervals, every earlier origin pooled, scale `level_floor0.1`. After: PIT
convention, strict pools, scale `level_floor0.1`. On these folds the two pool rules
coincide (origins a horizon apart); the pipeline-like check below isolates the pool rule.

| Target | 50% before | 50% after | 80% before | 80% after | 90% before | 90% after |
|---|---|---|---|---|---|---|
| weeks | 55.4 | 35.9 | 78.4 | 65.5 | 88.6 | 79.6 |
| sum4 | 48.5 | 34.8 | 77.6 | 67.5 | 88.6 | 81.3 |
| sum8 | 44.6 | 32.7 | 76.3 | 67.1 | 87.2 | 80.7 |
| sum13 | 44.6 | 34.3 | 75.5 | 67.1 | 86.8 | 80.8 |

## Pool rule in the pipeline's configuration (review issue a)

Recipe backtested at 2023-07-10, 2023-08-07, 2023-09-04 and phase 1 (4 weeks apart, as with the
default `backtest_step` = 4); coverage at phase 1 only (one origin, so wider intervals). The strict
rule can score only targets whose weeks precede the test origin in some pool vector:
weeks, sum4, sum8, with single weeks 1-12 (no week 13, no 13-week sum). The
previous rule, shown on the same targets, also pooled the later steps of vectors that cover the
scored weeks.

| Target | strict 80% | previous 80% | strict 90% | previous 90% |
|---|---|---|---|---|
| weeks | 64.8 [63.6, 65.9] | 64.8 [63.6, 65.9] | 78.9 [78.0, 79.9] | 78.9 [78.0, 79.9] |
| sum4 | 67.1 [65.5, 68.6] | 67.1 [65.5, 68.6] | 81.6 [80.3, 82.7] | 81.6 [80.3, 82.7] |
| sum8 | 64.8 [63.1, 66.4] | 65.0 [63.4, 66.6] | 78.9 [77.5, 80.2] | 78.7 [77.3, 80.0] |

## Scale study (review issue c)

Chosen recipe, PIT convention. SQL differences are paired against `level_floor0.1` (negative is
better). Coverage error: mean and max of |coverage - nominal| over the 50/80/90% intervals of
single weeks and the three sums, in points.

| Scale | Coverage error mean / max | weeks 80% | sum13 80% | SQL weeks | SQL weeks diff | SQL sum13 diff |
|---|---|---|---|---|---|---|
| level_floor0.1 | 12.7 / 17.3 | 65.5 [64.6, 66.5] | 67.1 [65.9, 68.3] | 0.583 [0.466, 0.728] | - | - |
| level_floor1 | 13.6 / 17.3 | 65.9 [65.0, 66.8] | 65.6 [64.4, 66.8] | 0.646 [0.532, 0.789] | +0.0629 [+0.0497, +0.0759] | +0.0862 [+0.0654, +0.106] |
| level_rel0.5 | 13.2 / 17.8 | 66.6 [65.7, 67.5] | 65.7 [64.6, 66.9] | 0.620 [0.503, 0.764] | +0.0371 [+0.029, +0.0456] | +0.0468 [+0.036, +0.0569] |
| naive_mae | 11.8 / 16.3 | 67.3 [66.4, 68.3] | 67.2 [66.1, 68.3] | 0.580 [0.462, 0.730] | -0.00259 [-0.0075, +0.00203] | -0.00499 [-0.0117, +0.00185] |
| level_floor0.1_cap99 | 12.8 / 17.3 | 65.5 [64.6, 66.5] | 66.9 [65.7, 68.0] | 0.583 [0.466, 0.728] | -5.04e-06 [-1.3e-05, -3.87e-07] | -0.00374 [-0.00457, -0.00293] |
| forecast_mean | 9.4 / 15.8 | 72.0 [71.3, 72.7] | 69.2 [68.1, 70.4] | 0.593 [0.476, 0.737] | +0.00962 [+0.00522, +0.0138] | +0.0259 [+0.0181, +0.0333] |

Rule (fixed before running): adopt a pre-registered variant only if its paired single-week SQL difference vs level_floor0.1 has a 95% interval below 0 and its mean absolute coverage error is not larger; lowest SQL among those.
Eligible: none. Decision: `level_floor0.1`; engine
default changed: False.

## Other forecasters (scale `level_floor0.1`, same test origins)

### interim_recipe

| Target | pit 50% | closed 50% | pit 80% | closed 80% | pit 90% | closed 90% |
|---|---|---|---|---|---|---|
| weeks | 34.5 [33.5, 35.3] | 55.9 [54.7, 57.1] | 64.8 [63.8, 65.7] | 79.2 [78.3, 80.1] | 79.5 [78.7, 80.2] | 89.3 [88.6, 89.9] |
| sum4 | 35.3 [34.1, 36.5] | 47.7 [46.3, 49.1] | 67.4 [66.2, 68.4] | 79.4 [78.3, 80.4] | 81.4 [80.5, 82.2] | 89.6 [88.7, 90.4] |
| sum8 | 34.2 [32.9, 35.4] | 44.1 [42.6, 45.6] | 66.4 [65.1, 67.6] | 76.7 [75.5, 77.9] | 80.7 [79.7, 81.7] | 88.2 [87.2, 89.1] |
| sum13 | 34.7 [33.4, 35.9] | 43.3 [41.8, 44.7] | 67.4 [66.1, 68.5] | 76.9 [75.6, 78.1] | 81.0 [80.0, 82.0] | 88.0 [87.1, 88.9] |

### lightgbm

| Target | pit 50% | closed 50% | pit 80% | closed 80% | pit 90% | closed 90% |
|---|---|---|---|---|---|---|
| weeks | 33.4 [32.5, 34.3] | 51.4 [50.3, 52.6] | 62.1 [61.2, 63.0] | 77.2 [76.3, 78.0] | 77.4 [76.6, 78.2] | 88.3 [87.7, 88.9] |
| sum4 | 31.9 [30.6, 33.0] | 43.8 [42.2, 45.2] | 62.7 [61.5, 63.9] | 74.2 [73.0, 75.4] | 78.2 [77.2, 79.1] | 87.0 [86.1, 87.9] |
| sum8 | 31.0 [29.7, 32.1] | 40.2 [38.8, 41.6] | 61.8 [60.5, 63.1] | 71.0 [69.7, 72.2] | 76.1 [75.0, 77.2] | 84.3 [83.3, 85.3] |
| sum13 | 31.6 [30.2, 32.8] | 38.5 [37.1, 39.9] | 61.5 [60.2, 62.8] | 69.5 [68.1, 70.8] | 75.8 [74.6, 76.9] | 83.3 [82.3, 84.3] |

Figures: `coverage_dev.png` (coverage against nominal, before and after), `scale_study.png`
(scale variants).
