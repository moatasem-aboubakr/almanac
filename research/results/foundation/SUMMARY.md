# Zero-shot foundation models on VN1 (development folds, hypothesis H3)

Written by `research/experiments/foundation.py` (stages `forecast` per model, then `report`).
Development data only: the four VN1 development folds (origins 2023-01-02, 2023-04-03, 2023-07-03
inside phase 0, and phase 1 forecast from phase 0), 13-week horizon, on the fixed class-stratified
subsample of 2,500 series (`research.common.vn1_subsample`, seed 0).
Phase 2 was not loaded. Both Chronos models ran on all four folds, zero-shot (no training, no
tuning), on CPU with 2 torch threads, batches of 256 series; the context is each
series' full history up to the origin. Quantiles are clipped at zero; `mean` is the
probability-weighted average of the model's quantiles, `median` its 0.5 quantile
(`research/forecasters/chronos.py`). Reference models
are the forecasts `vn1_dev.py` cached for the same series and folds; the recipe is rebuilt from its
cached members. Intervals: 95% bootstrap over series (1,000 resamples); differences: paired
bootstrap over series. Classes are taken at each origin. Scaled bias is the mean over series of
bias / MASE scale; relative bias is Σ(forecast - actual) / Σ actual. Positive bias = over-forecast.

## All models (sorted by RMSSE)

| Model | RMSSE | MASE | VN1 score | Bias (units) | Scaled bias | Relative bias | Fallbacks |
|---|---|---|---|---|---|---|---|
| Chronos-2 (median) | 1.022 [0.917, 1.161] | 1.416 [1.209, 1.677] | 0.494 [0.409, 0.600] | -0.98 | -0.737 [-1.000, -0.530] | -0.046 [-0.095, -0.005] | 0 |
| recipe | 1.023 [0.917, 1.163] | 1.493 [1.280, 1.759] | 0.501 [0.431, 0.592] | +0.49 | -0.556 [-0.816, -0.348] | 0.025 [-0.016, 0.065] | - |
| Chronos-Bolt Small (median) | 1.034 [0.928, 1.170] | 1.483 [1.273, 1.749] | 0.508 [0.420, 0.616] | -1.04 | -0.689 [-0.955, -0.481] | -0.048 [-0.095, -0.011] | 0 |
| imapa | 1.041 [0.936, 1.178] | 1.538 [1.325, 1.805] | 0.529 [0.451, 0.630] | +0.79 | -0.522 [-0.778, -0.311] | 0.029 [-0.008, 0.069] | 0 |
| ma13 | 1.055 [0.950, 1.192] | 1.568 [1.356, 1.834] | 0.553 [0.471, 0.660] | +0.73 | -0.510 [-0.765, -0.304] | 0.032 [0.005, 0.068] | 0 |
| auto_ets | 1.070 [0.964, 1.207] | 1.611 [1.399, 1.879] | 0.584 [0.493, 0.686] | +1.54 | -0.384 [-0.634, -0.181] | 0.073 [0.024, 0.123] | 399 |
| naive | 1.080 [0.976, 1.220] | 1.545 [1.340, 1.816] | 0.487 [0.431, 0.606] | -0.18 | -0.516 [-0.770, -0.306] | -0.006 [-0.066, 0.049] | 0 |
| lgb_tweedie_nocal | 1.096 [0.990, 1.233] | 1.721 [1.511, 1.990] | 0.498 [0.454, 0.603] | +0.29 | -0.250 [-0.513, -0.044] | -0.004 [-0.041, 0.045] | 0 |
| Chronos-Bolt Small (mean) | 1.105 [0.999, 1.238] | 1.746 [1.524, 2.015] | 0.554 [0.474, 0.659] | +1.57 | -0.228 [-0.492, -0.018] | 0.052 [0.017, 0.091] | 0 |
| tsb | 1.111 [1.002, 1.248] | 1.750 [1.536, 2.019] | 0.563 [0.475, 0.685] | +0.62 | -0.317 [-0.575, -0.110] | 0.027 [-0.009, 0.077] | 0 |
| zero | 1.314 [1.194, 1.466] | 1.812 [1.577, 2.084] | 2.000 [2.000, 2.000] | -19.61 | -1.812 [-2.084, -1.577] | -1.000 [-1.000, -1.000] | 0 |
| Chronos-2 (mean) | 1.552 [1.343, 1.796] | 2.347 [2.072, 2.679] | 0.743 [0.614, 0.923] | +5.25 | 0.570 [0.264, 0.870] | 0.177 [0.126, 0.246] | 0 |

## RMSSE by demand class (class at the origin)

| Class | Chronos-Bolt Small (mean) | Chronos-Bolt Small (median) | Chronos-2 (mean) | Chronos-2 (median) | lgb_tweedie_nocal | imapa | recipe |
|---|---|---|---|---|---|---|---|
| smooth (n=577) | 1.349 | 1.331 | 1.380 | 1.325 | 1.311 | 1.303 | 1.303 |
| erratic (n=437) | 0.947 | 0.911 | 0.976 | 0.899 | 0.911 | 0.953 | 0.904 |
| intermittent (n=1032) | 0.979 | 0.939 | 1.067 | 0.932 | 0.969 | 0.922 | 0.922 |
| lumpy (n=575) | 0.769 | 0.747 | 0.847 | 0.749 | 0.755 | 0.764 | 0.764 |
| short (n=611) | 2.529 | 2.267 | 5.535 | 2.247 | 2.566 | 2.290 | 2.247 |

## Scaled bias by demand class (class at the origin)

| Model | smooth | erratic | intermittent | lumpy | short |
|---|---|---|---|---|---|
| Chronos-Bolt Small (mean) | 0.012 [-0.095, 0.103] | 0.033 [-0.078, 0.135] | -0.558 [-1.041, -0.174] | -0.205 [-0.353, -0.070] | -1.071 [-2.563, 0.094] |
| Chronos-Bolt Small (median) | -0.171 [-0.278, -0.080] | -0.252 [-0.363, -0.148] | -0.968 [-1.446, -0.591] | -0.612 [-0.772, -0.463] | -2.144 [-3.623, -0.988] |
| Chronos-2 (mean) | 0.283 [0.168, 0.375] | 0.280 [0.172, 0.384] | 0.003 [-0.523, 0.439] | 0.209 [0.038, 0.380] | 2.658 [0.766, 4.533] |
| Chronos-2 (median) | -0.107 [-0.215, -0.013] | -0.238 [-0.347, -0.133] | -0.987 [-1.475, -0.630] | -0.660 [-0.854, -0.490] | -2.342 [-3.833, -1.204] |
| lgb_tweedie_nocal | 0.013 [-0.083, 0.100] | 0.019 [-0.089, 0.110] | -0.510 [-0.997, -0.135] | -0.250 [-0.429, -0.104] | -1.142 [-2.591, 0.003] |
| imapa | -0.020 [-0.110, 0.066] | 0.043 [-0.057, 0.138] | -0.746 [-1.233, -0.385] | -0.371 [-0.580, -0.206] | -2.173 [-3.623, -1.019] |
| recipe | -0.020 [-0.110, 0.066] | 0.052 [-0.046, 0.145] | -0.746 [-1.233, -0.385] | -0.371 [-0.580, -0.206] | -2.363 [-3.851, -1.212] |

## Relative bias by demand class (class at the origin)

| Model | smooth | erratic | intermittent | lumpy | short |
|---|---|---|---|---|---|
| Chronos-Bolt Small (mean) | 0.033 [-0.002, 0.066] | 0.035 [-0.039, 0.111] | -0.006 [-0.212, 0.223] | 0.023 [-0.125, 0.122] | 0.893 [0.379, 1.618] |
| Chronos-Bolt Small (median) | 0.003 [-0.034, 0.033] | -0.098 [-0.215, -0.015] | -0.126 [-0.354, 0.093] | -0.212 [-0.418, -0.077] | -0.070 [-0.243, 0.115] |
| Chronos-2 (mean) | 0.068 [0.035, 0.114] | 0.173 [0.125, 0.255] | 0.087 [-0.067, 0.284] | 0.268 [0.154, 0.444] | 2.778 [1.680, 4.295] |
| Chronos-2 (median) | 0.002 [-0.028, 0.032] | -0.078 [-0.205, 0.013] | -0.160 [-0.362, 0.013] | -0.234 [-0.413, -0.116] | -0.068 [-0.238, 0.122] |
| lgb_tweedie_nocal | -0.005 [-0.047, 0.056] | -0.015 [-0.077, 0.099] | 0.066 [-0.197, 0.423] | -0.151 [-0.215, -0.050] | 0.394 [0.068, 0.859] |
| imapa | 0.027 [-0.004, 0.071] | 0.049 [-0.034, 0.146] | -0.015 [-0.247, 0.287] | -0.065 [-0.140, 0.016] | 0.147 [-0.195, 0.658] |
| recipe | 0.027 [-0.004, 0.071] | 0.047 [-0.054, 0.129] | -0.015 [-0.247, 0.287] | -0.065 [-0.140, 0.016] | -0.013 [-0.213, 0.209] |

## Paired differences, Chronos minus reference (negative favours Chronos for RMSSE and MASE)

| Comparison | RMSSE | MASE | Scaled bias | Series |
|---|---|---|---|---|
| chronos_bolt_small_mean_minus_lgb_tweedie_nocal | +0.0095 [-0.0048, +0.0240] | +0.0253 [-0.0378, +0.0946] | +0.0224 [-0.0460, +0.1032] | 2500 |
| chronos_bolt_small_mean_minus_imapa | +0.0643 [+0.0520, +0.0761] | +0.2083 [+0.1488, +0.2840] | +0.2947 [+0.2276, +0.3753] | 2500 |
| chronos_bolt_small_mean_minus_recipe | +0.0826 [+0.0698, +0.0957] | +0.2538 [+0.1929, +0.3336] | +0.3286 [+0.2596, +0.4078] | 2500 |
| chronos_bolt_small_median_minus_lgb_tweedie_nocal | -0.0619 [-0.0754, -0.0494] | -0.2383 [-0.2780, -0.1954] | -0.4389 [-0.4877, -0.3907] | 2500 |
| chronos_bolt_small_median_minus_imapa | -0.0072 [-0.0148, +0.0003] | -0.0553 [-0.0827, -0.0196] | -0.1665 [-0.2009, -0.1247] | 2500 |
| chronos_bolt_small_median_minus_recipe | +0.0112 [+0.0036, +0.0192] | -0.0098 [-0.0377, +0.0255] | -0.1326 [-0.1693, -0.0926] | 2500 |
| chronos_2_mean_minus_lgb_tweedie_nocal | +0.4563 [+0.2796, +0.6604] | +0.6257 [+0.4503, +0.8420] | +0.8202 [+0.6421, +1.0383] | 2500 |
| chronos_2_mean_minus_imapa | +0.5110 [+0.3327, +0.7193] | +0.8086 [+0.6304, +1.0207] | +1.0925 [+0.9172, +1.3056] | 2500 |
| chronos_2_mean_minus_recipe | +0.5294 [+0.3501, +0.7385] | +0.8542 [+0.6766, +1.0671] | +1.1265 [+0.9486, +1.3385] | 2500 |
| chronos_2_median_minus_lgb_tweedie_nocal | -0.0737 [-0.0874, -0.0610] | -0.3048 [-0.3396, -0.2705] | -0.4874 [-0.5289, -0.4467] | 2500 |
| chronos_2_median_minus_imapa | -0.0189 [-0.0274, -0.0114] | -0.1218 [-0.1389, -0.1055] | -0.2150 [-0.2402, -0.1889] | 2500 |
| chronos_2_median_minus_recipe | -0.0005 [-0.0075, +0.0066] | -0.0763 [-0.0922, -0.0607] | -0.1811 [-0.2045, -0.1554] | 2500 |
| chronos_bolt_small_median_minus_chronos_bolt_small_mean | -0.0714 [-0.0803, -0.0625] | -0.2636 [-0.3114, -0.2233] | -0.4613 [-0.5103, -0.4212] | 2500 |
| chronos_2_median_minus_chronos_2_mean | -0.5299 [-0.7424, -0.3530] | -0.9305 [-1.1477, -0.7575] | -1.3075 [-1.5249, -1.1289] | 2500 |

RMSSE difference against `lgb_tweedie_nocal` by class:

| Variant | smooth | erratic | intermittent | lumpy | short |
|---|---|---|---|---|---|
| Chronos-Bolt Small (mean) | +0.0382 [+0.0204, +0.0573] | +0.0359 [+0.0126, +0.0597] | +0.0108 [-0.0054, +0.0310] | +0.0142 [-0.0218, +0.0429] | -0.0370 [-0.1402, +0.0495] |
| Chronos-Bolt Small (median) | +0.0199 [-0.0002, +0.0404] | -0.0001 [-0.0236, +0.0229] | -0.0292 [-0.0421, -0.0153] | -0.0080 [-0.0423, +0.0184] | -0.2987 [-0.3962, -0.2123] |
| Chronos-2 (mean) | +0.0687 [+0.0485, +0.0887] | +0.0649 [+0.0402, +0.0899] | +0.0985 [+0.0738, +0.1263] | +0.0914 [+0.0671, +0.1149] | +2.9688 [+1.5856, +4.5265] |
| Chronos-2 (median) | +0.0139 [-0.0086, +0.0366] | -0.0118 [-0.0359, +0.0136] | -0.0364 [-0.0502, -0.0227] | -0.0061 [-0.0274, +0.0173] | -0.3192 [-0.4194, -0.2332] |

Scaled bias difference against `lgb_tweedie_nocal` by class:

| Variant | smooth | erratic | intermittent | lumpy | short |
|---|---|---|---|---|---|
| Chronos-Bolt Small (mean) | -0.0004 [-0.0434, +0.0459] | +0.0141 [-0.0395, +0.0687] | -0.0486 [-0.1364, +0.0700] | +0.0448 [-0.0680, +0.1951] | +0.0706 [-0.1897, +0.3319] |
| Chronos-Bolt Small (median) | -0.1835 [-0.2268, -0.1376] | -0.2706 [-0.3233, -0.2151] | -0.4583 [-0.5220, -0.3820] | -0.3618 [-0.4715, -0.2184] | -1.0022 [-1.1819, -0.8188] |
| Chronos-2 (mean) | +0.2706 [+0.2171, +0.3261] | +0.2615 [+0.2109, +0.3168] | +0.5126 [+0.3630, +0.7156] | +0.4595 [+0.3648, +0.5889] | +3.8000 [+2.3823, +5.3934] |
| Chronos-2 (median) | -0.1199 [-0.1739, -0.0596] | -0.2570 [-0.3070, -0.2013] | -0.4772 [-0.5410, -0.4140] | -0.4093 [-0.5233, -0.3013] | -1.2005 [-1.3537, -1.0657] |

## Chronos' own quantiles (uncalibrated; information only, no reference model scored here)

| Model | Scope | Coverage of 10-90% interval (nominal 0.80) | Winkler score 80% | Scaled quantile loss |
|---|---|---|---|---|
| Chronos-Bolt Small | overall | 0.854 [0.849, 0.860] | 58.17 [45.86, 73.14] | 0.613 [0.513, 0.743] |
| Chronos-Bolt Small | erratic | 0.800 [0.785, 0.817] | 137.15 [88.07, 204.76] | 0.399 [0.369, 0.434] |
| Chronos-Bolt Small | intermittent | 0.896 [0.889, 0.902] | 10.97 [7.47, 15.32] | 0.612 [0.433, 0.858] |
| Chronos-Bolt Small | lumpy | 0.871 [0.861, 0.882] | 26.80 [19.49, 36.19] | 0.441 [0.387, 0.509] |
| Chronos-Bolt Small | short | 0.826 [0.803, 0.848] | 63.36 [44.40, 93.63] | 1.591 [1.038, 2.328] |
| Chronos-Bolt Small | smooth | 0.796 [0.781, 0.809] | 125.79 [98.80, 156.37] | 0.501 [0.474, 0.531] |
| Chronos-2 | overall | 0.845 [0.839, 0.851] | 55.30 [43.72, 69.86] | 0.580 [0.477, 0.711] |
| Chronos-2 | erratic | 0.777 [0.761, 0.793] | 130.61 [83.14, 198.51] | 0.389 [0.357, 0.424] |
| Chronos-2 | intermittent | 0.872 [0.862, 0.880] | 11.24 [7.48, 15.84] | 0.599 [0.422, 0.836] |
| Chronos-2 | lumpy | 0.835 [0.821, 0.848] | 25.61 [18.53, 34.62] | 0.439 [0.382, 0.512] |
| Chronos-2 | short | 0.877 [0.858, 0.895] | 54.11 [39.44, 76.55] | 1.483 [0.925, 2.217] |
| Chronos-2 | smooth | 0.774 [0.758, 0.788] | 125.63 [98.31, 156.70] | 0.502 [0.475, 0.531] |

## Cost (CPU, 2 torch threads, nice 15, shared laptop)

| Model | Load s | Inference s per fold (mean) | Inference s per 1,000 series | Peak RSS MB (after data load) | Load average before |
|---|---|---|---|---|---|
| Chronos-Bolt Small | 3.0 | 2.7 | 1.26 | 744 (574) | 14.9 |
| Chronos-2 | 3.4 | 11.1 | 5.09 | 1076 (601) | 15.1 |

Backtest seconds per fold (fit and predict, 2,500 series) recorded by `vn1_dev.py`, for scale:

* `lgb_tweedie_nocal`: 33.0 s per fold (mean of 4 folds)
* `imapa`: 2.1 s per fold (mean of 4 folds)
* `auto_ets`: 189.1 s per fold (mean of 4 folds)
* `tsb`: 1.1 s per fold (mean of 4 folds)

CPU against MPS (Apple GPU):

* Chronos-Bolt Small (phase1): inference phase1: CPU 3.0s, MPS 1.7s; largest absolute difference of the mean forecast 5.70e-04 units (mean 2.15e-06); peak RSS CPU 744 MB, MPS 1165 MB (unified memory: GPU allocations are not all counted in RSS).
* Chronos-2 (phase1): inference phase1: CPU 13.0s, MPS 4.5s; largest absolute difference of the mean forecast 6.15e-03 units (mean 4.04e-06); peak RSS CPU 1076 MB, MPS 1438 MB (unified memory: GPU allocations are not all counted in RSS).

## H3 on development data

Rule, fixed before any Chronos forecast was scored. For each Chronos variant (model and point forecast): 1. It *matches or beats* LightGBM if the 95% interval of its paired RMSSE difference against LightGBM (variant minus LightGBM, over series) has a lower end at or below zero; it *beats* it if the upper end is below zero. 2. It *under-forecasts intermittent demand* if the 95% interval of its scaled bias (mean over series of bias divided by the series' MASE scale) on intermittent series lies entirely below zero. 3. H3 is refuted if any variant matches or beats LightGBM without under-forecasting intermittent demand.

| Variant | RMSSE minus `lgb_tweedie_nocal` | Matches or beats | Scaled bias, intermittent | Under-forecasts intermittent | Scaled bias, lumpy | Refutes H3 |
|---|---|---|---|---|---|---|
| Chronos-Bolt Small (mean) | +0.0095 [-0.0048, +0.0240] | True | -0.558 [-1.041, -0.174] | True | -0.205 [-0.353, -0.070] | False |
| Chronos-Bolt Small (median) | -0.0619 [-0.0754, -0.0494] | True | -0.968 [-1.446, -0.591] | True | -0.612 [-0.772, -0.463] | False |
| Chronos-2 (mean) | +0.4563 [+0.2796, +0.6604] | False | 0.003 [-0.523, 0.439] | False | 0.209 [0.038, 0.380] | False |
| Chronos-2 (median) | -0.0737 [-0.0874, -0.0610] | True | -0.987 [-1.475, -0.630] | True | -0.660 [-0.854, -0.490] | False |

**H3 is not refuted on development data** by this rule.

Sensitivity, added after the results were seen (not part of the rule): with the pooled relative
bias on intermittent series in place of the scaled bias,

| Variant | Relative bias, intermittent | Under-forecasts | Relative bias, lumpy | Refutes H3 |
|---|---|---|---|---|
| Chronos-Bolt Small (mean) | -0.006 [-0.212, 0.223] | False | 0.023 [-0.125, 0.122] | True |
| Chronos-Bolt Small (median) | -0.126 [-0.354, 0.093] | False | -0.212 [-0.418, -0.077] | True |
| Chronos-2 (mean) | 0.087 [-0.067, 0.284] | False | 0.268 [0.154, 0.444] | False |
| Chronos-2 (median) | -0.160 [-0.362, 0.013] | False | -0.234 [-0.413, -0.116] | True |

With that measure H3 would be refuted. Variants whose RMSSE is reliably below LightGBM's (which
contradicts H3's first clause, 'do not beat a tuned LightGBM', on its own): Chronos-Bolt Small (median), Chronos-2 (median).

Figures: `foundation_rmsse.png` (RMSSE of every model), `foundation_bias_by_class.png` (scaled
bias by class).
