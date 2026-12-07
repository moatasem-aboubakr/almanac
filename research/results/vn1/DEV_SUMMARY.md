# VN1 development results

Written by `research/experiments/vn1_dev.py` (stages `forecast`, `select`, `confirm`).
Development data only: the four VN1 development folds (origins 2023-01-02, 2023-04-03 and
2023-07-03 inside phase 0, and phase 1 forecast from phase 0), 13-week horizon, on the fixed
class-stratified subsample of 2,500 series (`research.common.vn1_subsample`, seed 0). Phase 2 was not loaded.
Intervals are 95% bootstrap intervals over series (1,000 resamples); differences are paired
bootstraps over series (`research.common.paired_difference`). Non-finite forecasts fall back along
AutoETS, MA(13), zero for every model, as in the pipeline. Classes are taken at each origin.

## All models (sorted by RMSSE)

| Model | RMSSE | MASE | VN1 score | Bias | Fallbacks | Seconds per fold (mean) |
|---|---|---|---|---|---|---|
| chosen recipe (pipeline run) | 1.021 [0.916, 1.162] | 1.489 [1.277, 1.755] | 0.504 [0.432, 0.590] | 0.50 | - | - |
| imapa | 1.041 [0.936, 1.178] | 1.538 [1.325, 1.805] | 0.529 [0.451, 0.630] | 0.79 | 0 | 2.1 |
| adida | 1.045 [0.940, 1.184] | 1.548 [1.334, 1.816] | 0.527 [0.449, 0.630] | 0.75 | 0 | 1.6 |
| ma13 | 1.055 [0.950, 1.192] | 1.568 [1.356, 1.834] | 0.553 [0.471, 0.660] | 0.73 | 0 | 0.6 |
| lightgbm+tsb+auto_theta | 1.061 [0.956, 1.196] | 1.637 [1.427, 1.903] | 0.516 [0.439, 0.618] | 0.95 | - | - |
| lightgbm+auto_theta | 1.063 [0.958, 1.199] | 1.612 [1.406, 1.882] | 0.511 [0.435, 0.606] | 1.11 | - | - |
| lightgbm+auto_ets | 1.068 [0.961, 1.204] | 1.646 [1.431, 1.916] | 0.520 [0.439, 0.624] | 0.92 | - | - |
| auto_ets | 1.070 [0.964, 1.207] | 1.611 [1.399, 1.879] | 0.584 [0.493, 0.686] | 1.54 | 399 | 189.1 |
| interim_recipe | 1.076 [0.969, 1.215] | 1.632 [1.418, 1.894] | 0.594 [0.501, 0.703] | 1.48 | - | - |
| naive | 1.080 [0.976, 1.220] | 1.545 [1.340, 1.816] | 0.487 [0.431, 0.606] | -0.18 | 0 | 0.6 |
| auto_theta | 1.081 [0.977, 1.220] | 1.567 [1.358, 1.830] | 0.586 [0.501, 0.678] | 1.92 | 158 | 33.4 |
| lgb_tweedie_static | 1.084 [0.976, 1.229] | 1.674 [1.455, 1.945] | 0.645 [0.519, 0.777] | 2.68 | 0 | 14.7 |
| lightgbm+tsb | 1.091 [0.985, 1.227] | 1.723 [1.508, 1.992] | 0.519 [0.450, 0.635] | 0.46 | - | - |
| lgb_tweedie_nocal | 1.096 [0.990, 1.233] | 1.721 [1.511, 1.990] | 0.498 [0.454, 0.603] | 0.29 | 0 | 33.0 |
| lgb_tweedie_noprice_nocal | 1.105 [0.998, 1.243] | 1.744 [1.533, 2.010] | 0.501 [0.443, 0.611] | 0.43 | 0 | 13.6 |
| tsb | 1.111 [1.002, 1.248] | 1.750 [1.536, 2.019] | 0.563 [0.475, 0.685] | 0.62 | 0 | 1.1 |
| lgb_tweedie | 1.139 [1.026, 1.276] | 1.739 [1.521, 2.006] | 0.499 [0.446, 0.616] | 0.84 | 0 | 44.6 |
| lgb_tweedie_noprice | 1.164 [1.051, 1.302] | 1.795 [1.583, 2.077] | 0.503 [0.441, 0.622] | 1.02 | 0 | 29.6 |
| seasonal_naive | 1.292 [1.184, 1.434] | 1.837 [1.622, 2.106] | 0.703 [0.668, 0.951] | -0.06 | 0 | 0.7 |
| zero | 1.314 [1.194, 1.466] | 1.812 [1.577, 2.084] | 2.000 [2.000, 2.000] | -19.61 | 0 | 0.6 |
| lgb_l2 | 1.672 [1.544, 1.816] | 2.736 [2.480, 3.016] | 0.754 [0.597, 0.937] | 3.38 | 0 | 16.5 |
| croston_sba | 1.689 [1.573, 1.848] | 5.385 [4.777, 6.021] | 0.618 [0.520, 0.783] | 0.71 | 0 | 1.2 |

## RMSSE by demand class (class at the origin)

| Class | lgb_tweedie_nocal | imapa | tsb | auto_ets | ma13 | zero | chosen recipe (pipeline run) |
|---|---|---|---|---|---|---|---|
| smooth (n=577) | 1.311 | 1.303 | 1.352 | 1.360 | 1.345 | 2.236 | 1.303 |
| erratic (n=437) | 0.911 | 0.953 | 0.980 | 1.000 | 0.987 | 1.287 | 0.898 |
| intermittent (n=1032) | 0.969 | 0.922 | 0.976 | 0.951 | 0.941 | 1.020 | 0.922 |
| lumpy (n=575) | 0.755 | 0.764 | 0.797 | 0.820 | 0.769 | 0.861 | 0.764 |
| short (n=611) | 2.566 | 2.290 | 2.501 | 2.294 | 2.282 | 2.489 | 2.247 |

## LightGBM variants (RMSSE difference against the chosen variant, paired)

Chosen variant: `lgb_tweedie_nocal` (lowest mean development RMSSE among variants the pipeline can run (no static_*)).

| Variant | RMSSE difference vs chosen |
|---|---|
| lgb_tweedie | +0.0438 [+0.0240, +0.0640] |
| lgb_l2 | +0.5761 [+0.5145, +0.6442] |
| lgb_tweedie_noprice | +0.0678 [+0.0402, +0.1038] |
| lgb_tweedie_noprice_nocal | +0.0092 [+0.0025, +0.0183] |
| lgb_tweedie_static | -0.0116 [-0.0352, +0.0153] |

Seed variance of `lgb_tweedie_nocal` (seeds [0, 1, 2]): RMSSE 1.0954 ± 0.0003 (sd), VN1 score 0.4975 ± 0.0009.

## Key paired RMSSE differences (negative favours the first)

| Comparison | Mean difference [95% CI] | Series |
|---|---|---|
| lgb_tweedie_nocal_minus_imapa | +0.0547 [+0.0431, +0.0666] | 2500 |
| lgb_tweedie_nocal_minus_ma13 | +0.0409 [+0.0285, +0.0527] | 2500 |
| chosen_recipe_minus_imapa | -0.0184 [-0.0238, -0.0132] | 2500 |
| chosen_recipe_minus_interim_recipe | -0.0530 [-0.0606, -0.0458] | 2500 |
| lightgbm+tsb_minus_lgb_tweedie_nocal | -0.0045 [-0.0115, +0.0023] | 2500 |
| lightgbm+auto_ets_minus_lgb_tweedie_nocal | -0.0281 [-0.0354, -0.0206] | 2500 |
| lightgbm+auto_theta_minus_lgb_tweedie_nocal | -0.0330 [-0.0420, -0.0240] | 2500 |
| lightgbm+tsb+auto_theta_minus_lgb_tweedie_nocal | -0.0344 [-0.0421, -0.0264] | 2500 |
| interim_recipe_minus_lgb_tweedie_nocal | -0.0201 [-0.0331, -0.0066] | 2500 |
| chosen_recipe_minus_lgb_tweedie_nocal | -0.0731 [-0.0855, -0.0612] | 2500 |

## LightGBM gain by class (H2 evidence)

| Class | relative_gain_vs_imapa | lgb_tweedie_nocal_minus_imapa |
|---|---|---|
| smooth | -0.006 | +0.0074 [-0.0036, +0.0187] |
| erratic | +0.045 | -0.0426 [-0.0604, -0.0246] |
| intermittent | -0.050 | +0.0464 [+0.0380, +0.0557] |
| lumpy | +0.011 | -0.0084 [-0.0273, +0.0086] |
| short | -0.120 | +0.2759 [+0.1922, +0.3785] |

## Hypotheses on development data

* H1: `lgb_tweedie_nocal` RMSSE 1.096 [0.990, 1.233] against the best statistical model `imapa` 1.041 [0.936, 1.178]; intervals overlap: True; paired difference +0.0547 [+0.0431, +0.0666]. VN1 score 0.498 against 0.529. By the protocol's criterion (an overlapping or higher RMSSE interval) H1 is refuted on development data.
* H2: mean relative RMSSE gain of `lgb_tweedie_nocal` over `imapa` is +0.019 on smooth and erratic series and -0.020 on intermittent and lumpy series (per class in the table above); H2 predicts the second to be smaller: consistent.

## Recipe

Recipe rules, written before any development metric was computed: 1. The global route is the candidate (single model or equal-weight combination, applied to every class) with the lowest mean development RMSSE. 2. In each class, the candidate with the lowest RMSSE in that class replaces the global route there only if its paired RMSSE difference against the global route has a 95% interval entirely below 0. 3. Routing is kept only if a leave-one-fold-out run of rules 1 and 2 (choose on three folds, score on the fourth) has a lower RMSSE than the leave-one-fold-out global choice; otherwise rule 1's route serves every class.

* Best global route: `imapa`.
* Per-class candidate routes: {'smooth': 'imapa', 'erratic': 'lightgbm+auto_theta', 'intermittent': 'imapa', 'lumpy': 'imapa', 'short': 'naive'}.
* Leave-one-fold-out RMSSE, routed 1.0230 vs global 1.0410 (routed minus global -0.0179 [-0.0233, -0.0129]); routing adopted: True.
* Final recipe: `{"smooth": [["imapa", 1.0]], "erratic": [["lightgbm", 1.0], ["auto_theta", 1.0]], "intermittent": [["imapa", 1.0]], "lumpy": [["imapa", 1.0]], "short": [["naive", 1.0]]}`, LightGBM = `lgb_tweedie_nocal`.
* Pipeline run of the recipe: RMSSE 1.021 [0.916, 1.162], VN1 score 0.504 [0.432, 0.590].

Figures: `dev_rmsse.png` (all models), `dev_rmsse_by_class.png` (by class).

## Frozen configuration (engine 1.1.0)

Written by `research/experiments/final_config.py` (stages `seasonality` and `confirm`; rules
fixed in its docstring before each run). Development data only; phase 2 was not loaded. Full record:
`research/results/FROZEN_CONFIG.json`.

Pooled seasonality (`engine.seasonality`, factors from the training weeks of each fold) around the
chosen recipe:

| Forecast | RMSSE | VN1 score | Bias |
|---|---|---|---|
| recipe | 1.021 [0.916, 1.162] | 0.504 [0.432, 0.590] | 0.50 |
| recipe + pooled seasonality | 1.037 [0.930, 1.175] | 0.572 [0.500, 0.650] | 1.36 |

Paired RMSSE seasonal minus plain +0.0151 [+0.0096, +0.0200]; VN1 score +0.0678 [+0.0031, +0.0898].
By class: smooth +0.0460 [+0.0267, +0.0654]; erratic +0.0369 [+0.0193, +0.0555]; intermittent +0.0050 [+0.0006, +0.0099]; lumpy -0.0037 [-0.0107, +0.0036]; short +0.0017 [-0.0132, +0.0158]. By fold: p0-2023-01-02 -0.0107 [-0.0172, -0.0044]; p0-2023-04-03 -0.0048 [-0.0099, +0.0002]; p0-2023-07-03 +0.0211 [+0.0171, +0.0255]; phase1 +0.0382 [+0.0284, +0.0478].
Rule: adopt pooled seasonality only if the paired RMSSE difference (seasonal minus plain) has a 95% interval entirely below 0. Decision: not adopted
(the decisive VN2 effect does not carry over: the yearly factors forecast a November peak in
phase 1 that VN1 did not have).

Confirmation: `engine.pipeline.forecast(train, ForecastConfig())` with the frozen defaults on each
fold: RMSSE 1.021 [0.916, 1.162], VN1 score 0.504 [0.432, 0.590], MASE 1.489 [1.277, 1.755],
bias 0.50; the point forecasts equal the recipe backtest above (largest
absolute difference 0).
Out-of-sample PIT coverage of the published 80% / 90% intervals (mean over the 13 single weeks): 79.2% / 89.5% (engine 1.0.0: 66.1% / 80.2%); details in
`research/results/calibration/SUMMARY.md`.
