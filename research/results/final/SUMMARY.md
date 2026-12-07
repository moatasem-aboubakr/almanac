# Final tests

Written by `research/experiments/vn1_final.py` (stages `frozen`, `candidates`, `chronos`, `report`) and
`research/experiments/vn1_final_report.py`; VN2 robustness check by `research/experiments/vn2_engine110.py`.
Configuration: engine 1.1.0 frozen at git tag `frozen-1.1.0` (`research/results/FROZEN_CONFIG.json`);
the stage checked version, `ForecastConfig` defaults, recipe, registry LightGBM and that `backend/src`
equals the tag before forecasting. VN1 final test: forecast the 13 weeks of phase 2 (2024-01-08 to
2024-04-01) from phases 0 and 1 (origin 2024-01-01), scored once per scope. Intervals: 95% bootstrap over
series (1,000 resamples); differences paired over series. Coverage uses the randomized-PIT convention.

## VN1 phase 2, frozen configuration

### (a) Fixed 2,500-series subsample (`research/results/final/vn1_frozen_subsample.json`)

Classes at the origin: {'erratic': 363, 'intermittent': 1014, 'lumpy': 566, 'short': 149, 'smooth': 408}; models used: {'1*lightgbm+1*auto_theta': 363, 'imapa': 1988, 'naive': 149}; fallbacks: 0.
Forecast wall time 27.14 s (load 5.3), peak RSS 1147.0 MB.

| Scope | n | RMSSE | MASE | VN1 score | Bias (units) | Scaled bias | Relative bias |
|---|---|---|---|---|---|---|---|
| all classes | 2500 | 0.648 [0.612, 0.687] | 0.949 [0.893, 1.012] | 0.556 [0.481, 0.704] | 0.27 [-1.10, 1.49] | -0.005 [-0.068, 0.055] | 0.016 [-0.062, 0.103] |
| smooth | 408 | 1.071 [0.993, 1.162] | 1.263 [1.173, 1.366] | 0.423 [0.339, 0.595] | 0.51 [-6.59, 6.46] | 0.148 [0.021, 0.278] | 0.008 [-0.084, 0.112] |
| erratic | 363 | 0.675 [0.617, 0.736] | 0.904 [0.833, 0.980] | 0.779 [0.649, 0.874] | -3.43 [-6.98, -0.18] | 0.017 [-0.075, 0.110] | -0.114 [-0.188, -0.007] |
| intermittent | 1014 | 0.576 [0.508, 0.667] | 0.870 [0.771, 0.994] | 0.626 [0.467, 0.948] | -0.03 [-0.20, 0.16] | -0.142 [-0.272, -0.035] | -0.018 [-0.112, 0.108] |
| lumpy | 566 | 0.575 [0.509, 0.646] | 1.036 [0.904, 1.182] | 2.709 [1.906, 4.105] | 3.07 [0.97, 5.90] | 0.221 [0.091, 0.351] | 1.039 [0.451, 1.671] |
| short | 149 | 0.191 [0.101, 0.296] | 0.410 [0.208, 0.665] | 2.000 [2.000, 2.000] | -0.01 [-0.02, -0.01] | -0.410 [-0.665, -0.208] | -1.000 [-1.000, -1.000] |

| Target | 50% | 80% | 90% | Winkler 80% | SQL |
|---|---|---|---|---|---|
| weeks | 57.1 [56.0, 58.1] | 83.0 [82.2, 83.8] | 91.7 [91.1, 92.3] | 6.05 [5.59, 6.58] | 0.332 [0.307, 0.358] |
| sum4 | 54.5 [52.8, 56.1] | 81.8 [80.5, 83.1] | 91.5 [90.6, 92.4] | 4.44 [3.97, 4.96] | 0.239 [0.215, 0.267] |
| sum8 | 54.9 [53.3, 56.6] | 82.3 [80.9, 83.5] | 91.6 [90.7, 92.5] | 4.29 [3.91, 4.72] | 0.236 [0.216, 0.258] |
| sum13 | 55.0 [53.3, 56.7] | 82.6 [81.3, 83.9] | 90.9 [90.1, 91.9] | 4.73 [4.29, 5.22] | 0.256 [0.234, 0.280] |

Mean / max absolute coverage error (50/80/90%, four targets): 3.1 / 7.1 points. H4 (80% and 90% within 5 points for weeks and all sums): holds.

Per class (PIT coverage, 80% / 90%):

| Class | n | weeks | sum4 | sum8 | sum13 |
|---|---|---|---|---|---|
| smooth | 408 | 82.2 / 91.8 | 77.4 / 91.2 | 78.5 / 91.5 | 80.3 / 91.8 |
| erratic | 363 | 82.4 / 90.9 | 79.9 / 88.3 | 82.0 / 88.9 | 84.2 / 90.0 |
| intermittent | 1014 | 81.5 / 90.7 | 81.9 / 91.7 | 81.6 / 91.4 | 81.0 / 89.9 |
| lumpy | 566 | 84.6 / 92.8 | 84.3 / 92.9 | 85.1 / 93.1 | 85.1 / 91.9 |
| short | 149 | 91.5 / 95.4 | 88.1 / 93.4 | 87.5 / 94.2 | 86.9 / 94.1 |

Quantile hit rates (PIT, single weeks / 13-week sum; calibrated = the level):

| q0.05 | q0.1 | q0.25 | q0.5 | q0.75 | q0.9 | q0.95 |
|---|---|---|---|---|---|---|
| 4.5 / 5.1 | 9.5 / 10.7 | 25.5 / 27.3 | 66.7 / 66.8 | 82.6 / 82.3 | 92.6 / 93.3 | 96.2 / 96.0 |

### (b) All 15,053 series (`research/results/final/vn1_frozen_full.json`)

Forecast wall time 154.38 s (load 6.0), peak RSS 3037.2 MB; models used: {'1*lightgbm+1*auto_theta': 2204, 'imapa': 11928, 'naive': 921}; fallbacks: 0.

**Official score** (`vn1_score.py`, submission `research/results/final/vn1_phase2_submission.csv`): **58.72%** (MAE% 52.21%, Bias% +6.51%); 95% bootstrap interval over series [53.67%, 64.45%].

| Published forecast | Published score | Recomputed (MAE%, Bias%) | Almanac minus it, paired bootstrap [95% CI] |
|---|---|---|---|
| 1st: Jakub Figura and Philip Stubbs | 46.37% | 46.37% (45.25%, +1.12%) | +12.35 [+7.83, +16.26] points |
| 2nd: Justin Furlotte | 46.57% | 46.57% (46.26%, -0.31%) | +12.15 [+5.99, +15.23] points |
| 3rd: Arsa Nikzad | 47.58% | 47.58% (46.00%, +1.58%) | +11.14 [+7.45, +14.59] points |
| 4th: Antoine Schwartz | 47.74% | 47.74% (47.54%, -0.20%) | +10.98 [+4.64, +14.17] points |
| 5th: An Hoang | 48.08% | 48.08% (44.99%, +3.09%) | +10.64 [+7.37, +14.02] points |
| Naive forecast (benchmark) | 50.70% | 50.70% (50.13%, -0.56%) | +8.03 [+1.57, +11.68] points |
| 12-week moving average (benchmark) | 80.46% | 80.46% (60.97%, +19.49%) | -21.74 [-27.78, -16.99] points |

Placement: better than 12-week moving average (benchmark); behind 1st: Jakub Figura and Philip Stubbs, 2nd: Justin Furlotte, 3rd: Arsa Nikzad, 4th: Antoine Schwartz, 5th: An Hoang, Naive forecast (benchmark).

| Scope | n | RMSSE | MASE | VN1 score | Bias (units) | Scaled bias | Relative bias |
|---|---|---|---|---|---|---|---|
| all classes | 15053 | 0.672 [0.650, 0.696] | 1.030 [0.964, 1.130] | 0.587 [0.538, 0.643] | 1.08 [0.61, 1.53] | -0.021 [-0.120, 0.043] | 0.065 [0.036, 0.095] |
| smooth | 2446 | 1.059 [1.024, 1.096] | 1.269 [1.231, 1.309] | 0.453 [0.402, 0.507] | 2.59 [0.42, 4.41] | 0.122 [0.069, 0.173] | 0.040 [0.007, 0.073] |
| erratic | 2204 | 0.794 [0.748, 0.842] | 1.066 [1.008, 1.130] | 0.635 [0.559, 0.734] | 0.80 [-0.83, 2.36] | 0.095 [0.026, 0.153] | 0.028 [-0.028, 0.087] |
| intermittent | 6011 | 0.556 [0.531, 0.584] | 0.836 [0.799, 0.875] | 0.578 [0.494, 0.739] | 0.02 [-0.10, 0.15] | -0.070 [-0.108, -0.032] | 0.010 [-0.050, 0.082] |
| lumpy | 3471 | 0.607 [0.575, 0.644] | 1.105 [1.041, 1.183] | 1.608 [1.165, 2.132] | 2.33 [1.39, 3.26] | 0.227 [0.151, 0.304] | 0.455 [0.217, 0.737] |
| short | 921 | 0.356 [0.187, 0.633] | 1.293 [0.440, 2.794] | 2.000 [2.000, 2.000] | -0.03 [-0.05, -0.01] | -1.293 [-2.794, -0.440] | -1.000 [-1.000, -1.000] |

| Target | 50% | 80% | 90% | Winkler 80% | SQL |
|---|---|---|---|---|---|
| weeks | 56.4 [56.0, 56.9] | 83.2 [82.8, 83.5] | 91.9 [91.7, 92.1] | 6.74 [6.13, 7.72] | 0.368 [0.337, 0.417] |
| sum4 | 52.6 [51.8, 53.3] | 81.1 [80.6, 81.6] | 91.2 [90.8, 91.6] | 5.04 [4.57, 5.71] | 0.269 [0.246, 0.303] |
| sum8 | 52.2 [51.6, 52.9] | 81.9 [81.4, 82.4] | 91.4 [91.0, 91.7] | 4.82 [4.54, 5.19] | 0.265 [0.250, 0.284] |
| sum13 | 52.6 [51.9, 53.3] | 81.8 [81.3, 82.3] | 91.2 [90.8, 91.5] | 5.46 [4.89, 6.40] | 0.295 [0.266, 0.343] |

Mean / max absolute coverage error (50/80/90%, four targets): 2.3 / 6.4 points. H4 (80% and 90% within 5 points for weeks and all sums): holds.

Per class (PIT coverage, 80% / 90%):

| Class | n | weeks | sum4 | sum8 | sum13 |
|---|---|---|---|---|---|
| smooth | 2446 | 80.9 / 90.7 | 75.7 / 89.1 | 77.2 / 88.7 | 77.6 / 88.8 |
| erratic | 2204 | 82.4 / 91.1 | 78.7 / 89.2 | 80.1 / 90.1 | 81.5 / 91.3 |
| intermittent | 6011 | 82.4 / 91.7 | 81.8 / 91.7 | 82.3 / 91.8 | 81.5 / 91.0 |
| lumpy | 3471 | 84.1 / 92.5 | 83.0 / 92.0 | 83.7 / 92.2 | 83.7 / 92.0 |
| short | 921 | 92.4 / 95.9 | 89.8 / 95.1 | 89.9 / 95.7 | 88.9 / 95.1 |

Quantile hit rates (PIT, single weeks / 13-week sum; calibrated = the level):

| q0.05 | q0.1 | q0.25 | q0.5 | q0.75 | q0.9 | q0.95 |
|---|---|---|---|---|---|---|
| 4.8 / 5.8 | 9.8 / 12.0 | 25.9 / 30.8 | 66.3 / 67.0 | 82.3 / 83.4 | 92.9 / 93.8 | 96.7 / 97.0 |

## POST-FREEZE table (VN1 phase 2, subsample; never used for any choice)

Every development candidate at the phase 2 origin on the same 2,500 series, fallback chain applied as in
development; LightGBM in combinations = `lgb_tweedie_nocal`. `recipe_from_members` rebuilds the frozen
recipe from the cached members: largest absolute difference to the pipeline's point forecast 1.80e+02. Differences: candidate minus the frozen
pipeline (negative favours the candidate).

| Model | RMSSE | MASE | VN1 score | Scaled bias | RMSSE minus frozen | VN1 minus frozen |
|---|---|---|---|---|---|---|
| Chronos-2 (median) | 0.613 [0.574, 0.652] | 0.782 [0.726, 0.842] | 0.619 [0.514, 0.739] | -0.316 [-0.375, -0.263] | -0.0354 [-0.0473, -0.0238] | +0.0637 [-0.1187, +0.1302] |
| Chronos-Bolt Small (median) | 0.629 [0.590, 0.669] | 0.867 [0.792, 0.948] | 0.604 [0.501, 0.733] | -0.231 [-0.311, -0.152] | -0.0187 [-0.0337, -0.0049] | +0.0479 [-0.1224, +0.1128] |
| lgb_tweedie_static | 0.634 [0.596, 0.673] | 0.936 [0.875, 1.000] | 0.575 [0.479, 0.724] | 0.003 [-0.060, 0.059] | -0.0144 [-0.0251, -0.0042] | +0.0191 [-0.0910, +0.1351] |
| lgb_tweedie_noprice | 0.648 [0.610, 0.686] | 0.996 [0.935, 1.062] | 0.540 [0.462, 0.657] | 0.043 [-0.022, 0.101] | -0.0004 [-0.0095, +0.0080] | -0.0159 [-0.1445, +0.0407] |
| FROZEN recipe (pipeline) | 0.648 [0.612, 0.687] | 0.949 [0.893, 1.012] | 0.556 [0.481, 0.704] | -0.005 [-0.068, 0.055] | - | - |
| lgb_tweedie | 0.648 [0.611, 0.687] | 0.993 [0.933, 1.059] | 0.546 [0.459, 0.661] | 0.032 [-0.030, 0.091] | +0.0000 [-0.0091, +0.0085] | -0.0094 [-0.1471, +0.0478] |
| recipe_from_members | 0.650 [0.613, 0.689] | 0.955 [0.898, 1.018] | 0.589 [0.496, 0.742] | 0.012 [-0.051, 0.071] | +0.0018 [+0.0005, +0.0033] | +0.0329 [-0.0163, +0.0484] |
| lightgbm+tsb+auto_theta | 0.659 [0.623, 0.698] | 1.044 [0.980, 1.115] | 0.598 [0.501, 0.751] | 0.137 [0.074, 0.198] | +0.0113 [+0.0036, +0.0193] | +0.0427 [-0.0473, +0.0970] |
| lightgbm+auto_theta | 0.662 [0.625, 0.702] | 1.045 [0.979, 1.123] | 0.516 [0.468, 0.642] | 0.125 [0.056, 0.197] | +0.0143 [+0.0051, +0.0241] | -0.0400 [-0.1139, +0.0063] |
| auto_theta | 0.669 [0.629, 0.712] | 0.975 [0.905, 1.052] | 0.542 [0.492, 0.681] | 0.024 [-0.044, 0.094] | +0.0204 [+0.0094, +0.0331] | -0.0141 [-0.0961, +0.0724] |
| Chronos-Bolt Small (mean) | 0.669 [0.630, 0.708] | 1.098 [0.987, 1.218] | 0.547 [0.457, 0.668] | 0.118 [0.002, 0.249] | +0.0206 [+0.0031, +0.0380] | -0.0085 [-0.1635, +0.0501] |
| imapa | 0.672 [0.634, 0.712] | 1.002 [0.942, 1.064] | 0.733 [0.578, 0.947] | 0.065 [-0.001, 0.127] | +0.0235 [+0.0168, +0.0300] | +0.1769 [+0.0303, +0.2847] |
| adida | 0.673 [0.636, 0.714] | 1.003 [0.944, 1.067] | 0.732 [0.577, 0.947] | 0.059 [-0.008, 0.121] | +0.0251 [+0.0181, +0.0321] | +0.1762 [+0.0295, +0.2835] |
| lightgbm+auto_ets | 0.674 [0.635, 0.713] | 1.076 [1.009, 1.157] | 0.551 [0.488, 0.679] | 0.157 [0.087, 0.229] | +0.0254 [+0.0147, +0.0367] | -0.0051 [-0.0788, +0.0516] |
| ma13 | 0.675 [0.639, 0.715] | 1.021 [0.960, 1.085] | 0.845 [0.641, 1.127] | 0.098 [0.032, 0.164] | +0.0268 [+0.0177, +0.0357] | +0.2889 [+0.1072, +0.4586] |
| lightgbm+tsb | 0.676 [0.640, 0.715] | 1.105 [1.040, 1.172] | 0.651 [0.521, 0.847] | 0.194 [0.127, 0.261] | +0.0275 [+0.0182, +0.0376] | +0.0953 [-0.0306, +0.1922] |
| tsb | 0.681 [0.644, 0.720] | 1.076 [1.019, 1.137] | 0.796 [0.617, 1.050] | 0.162 [0.097, 0.224] | +0.0324 [+0.0227, +0.0412] | +0.2403 [+0.0805, +0.3881] |
| lgb_tweedie_nocal | 0.684 [0.645, 0.723] | 1.149 [1.069, 1.234] | 0.522 [0.467, 0.672] | 0.226 [0.149, 0.315] | +0.0353 [+0.0225, +0.0505] | -0.0337 [-0.1064, +0.0264] |
| interim_recipe | 0.684 [0.647, 0.725] | 1.028 [0.968, 1.093] | 0.659 [0.554, 0.815] | 0.077 [0.012, 0.137] | +0.0355 [+0.0264, +0.0458] | +0.1033 [+0.0020, +0.1968] |
| lgb_tweedie_noprice_nocal | 0.685 [0.648, 0.726] | 1.149 [1.072, 1.236] | 0.523 [0.463, 0.661] | 0.228 [0.152, 0.312] | +0.0368 [+0.0242, +0.0507] | -0.0327 [-0.1138, +0.0264] |
| auto_ets | 0.685 [0.646, 0.728] | 1.030 [0.953, 1.117] | 0.603 [0.523, 0.752] | 0.087 [0.013, 0.162] | +0.0371 [+0.0223, +0.0546] | +0.0474 [-0.0490, +0.1537] |
| naive | 0.693 [0.652, 0.737] | 0.968 [0.895, 1.049] | 0.596 [0.483, 0.749] | -0.033 [-0.114, 0.054] | +0.0447 [+0.0281, +0.0623] | +0.0400 [-0.1308, +0.1163] |
| Chronos-2 (mean) | 0.721 [0.683, 0.762] | 1.262 [1.181, 1.379] | 0.572 [0.489, 0.729] | 0.395 [0.311, 0.500] | +0.0726 [+0.0564, +0.0901] | +0.0166 [-0.1010, +0.1226] |
| zero | 0.851 [0.799, 0.904] | 1.115 [1.037, 1.191] | 2.000 [2.000, 2.000] | -1.115 [-1.191, -1.037] | +0.2025 [+0.1745, +0.2315] | +1.4443 [+1.2959, +1.5191] |
| lgb_l2 | 0.871 [0.820, 0.929] | 1.520 [1.402, 1.651] | 0.853 [0.549, 1.438] | 0.579 [0.453, 0.715] | +0.2227 [+0.1854, +0.2647] | +0.2969 [+0.0035, +0.8542] |
| seasonal_naive | 0.921 [0.879, 0.966] | 1.202 [1.134, 1.272] | 0.944 [0.678, 1.300] | 0.040 [-0.038, 0.116] | +0.2730 [+0.2487, +0.2950] | +0.3887 [+0.1076, +0.6994] |
| croston_sba | 1.405 [1.329, 1.485] | 6.041 [5.357, 6.785] | 0.927 [0.731, 1.214] | 5.168 [4.444, 5.926] | +0.7568 [+0.6817, +0.8347] | +0.3712 [+0.1975, +0.5463] |

RMSSE and scaled bias by class at the origin (post-freeze):

| Model | smooth | erratic | intermittent | lumpy | short |
|---|---|---|---|---|---|
| FROZEN recipe (pipeline) | 1.071 / +0.148 | 0.675 / +0.017 | 0.576 / -0.142 | 0.575 / +0.221 | 0.191 / -0.410 |
| lgb_tweedie_nocal | 1.029 / +0.077 | 0.700 / +0.180 | 0.620 / +0.045 | 0.542 / +0.150 | 0.672 / +2.271 |
| imapa | 1.071 / +0.148 | 0.836 / +0.497 | 0.576 / -0.142 | 0.575 / +0.221 | 0.193 / -0.400 |
| tsb | 1.057 / +0.217 | 0.793 / +0.466 | 0.594 / -0.038 | 0.578 / +0.208 | 0.353 / +0.458 |
| interim_recipe | 1.126 / +0.194 | 0.803 / +0.263 | 0.594 / -0.038 | 0.578 / +0.208 | 0.191 / -0.410 |
| Chronos-Bolt Small (median) | 1.044 / -0.034 | 0.689 / -0.107 | 0.566 / -0.429 | 0.504 / -0.241 | 0.257 / +0.305 |
| Chronos-2 (median) | 1.036 / -0.007 | 0.667 / -0.112 | 0.559 / -0.487 | 0.480 / -0.344 | 0.193 / -0.394 |
| Chronos-Bolt Small (mean) | 1.060 / +0.113 | 0.718 / +0.118 | 0.606 / -0.076 | 0.544 / +0.068 | 0.382 / +1.647 |
| Chronos-2 (mean) | 1.072 / +0.281 | 0.737 / +0.320 | 0.680 / +0.307 | 0.579 / +0.323 | 0.540 / +1.771 |

Hypotheses re-read on the final test (post-freeze; the verdicts of record are the development ones):

* H1: `lgb_tweedie_nocal` minus IMAPA RMSSE +0.0118 [-0.0020, +0.0274]; best statistical model on the final test `auto_theta` (difference +0.0149 [-0.0029, +0.0315]).
* H2: relative RMSSE gain of LightGBM over IMAPA, smooth+erratic +0.101, intermittent+lumpy -0.008 (per class smooth +0.040, erratic +0.163, intermittent -0.075, lumpy +0.059, short -2.481).
* H3, Chronos-Bolt Small (mean): RMSSE minus LightGBM -0.0148 [-0.0341, +0.0053]; scaled bias on intermittent -0.076 [-0.252, 0.108]; refutes H3: True.
* H3, Chronos-Bolt Small (median): RMSSE minus LightGBM -0.0541 [-0.0720, -0.0377]; scaled bias on intermittent -0.429 [-0.561, -0.319]; refutes H3: False.
* H3, Chronos-2 (mean): RMSSE minus LightGBM +0.0373 [+0.0212, +0.0542]; scaled bias on intermittent 0.307 [0.115, 0.565]; refutes H3: False.
* H3, Chronos-2 (median): RMSSE minus LightGBM -0.0707 [-0.0865, -0.0570]; scaled bias on intermittent -0.487 [-0.624, -0.380]; refutes H3: False.

Calibration on the final test (subsample, post-freeze comparison): PIT coverage 80% / 90%.

| Configuration | weeks | sum4 | sum8 | sum13 | Coverage error mean / max | SQL weeks |
|---|---|---|---|---|---|---|
| frozen (cap99 + lower-tail recalibration) | 83.0 / 91.7 | 81.8 / 91.5 | 82.3 / 91.6 | 82.6 / 90.9 | 3.1 / 7.1 | 0.332 [0.307, 0.358] |
| cap99, no recalibration | 69.0 / 81.7 | 69.1 / 82.1 | 68.3 / 82.1 | 68.9 / 81.5 | 11.1 / 15.0 | 0.335 [0.311, 0.361] |
| engine 1.0.0 calibration | 69.0 / 81.7 | 69.1 / 82.1 | 68.4 / 82.1 | 69.0 / 81.7 | 11.0 / 15.0 | 0.335 [0.311, 0.361] |

## Failure cases (all series, frozen forecast)

The top 1% of series by absolute error carry 36.6% of the total absolute error, the top 10 series 8.3%; 323 series make half of it. 5340 series sold nothing in phase 2; the forecast gave them 22,596 units (1.3% of the absolute error).

| Series | Class | Model | Forecast 13 wk | Actual 13 wk | Last 13 wk before origin | Same 13 wk last year | Share of |error| |
|---|---|---|---|---|---|---|---|
| 41-228-2866 | smooth | imapa | 76,270 | 73,009 | 72,722 | 58,893 | 1.09% |
| 38-68-4902 | smooth | imapa | 12,277 | 11,696 | 32,447 | 42,110 | 1.04% |
| 0-3-1154 | erratic | 1*lightgbm+1*auto_theta | 14,205 | 20,870 | 26,042 | 21,719 | 0.90% |
| 38-298-4902 | smooth | imapa | 23,702 | 37,785 | 28,514 | 20,985 | 0.89% |
| 41-206-8986 | smooth | imapa | 44,303 | 54,658 | 38,440 | 61,096 | 0.85% |
| 0-3-6436 | smooth | imapa | 22,284 | 25,440 | 25,838 | 23,627 | 0.81% |
| 38-68-10088 | smooth | imapa | 7,931 | 9,805 | 20,654 | 22,419 | 0.78% |
| 38-68-9805 | erratic | 1*lightgbm+1*auto_theta | 6,042 | 8,976 | 26,053 | 31,306 | 0.68% |

| Class | Σ|e| share | VN1 score of the class |
|---|---|---|
| erratic | 29.6% | 0.635 |
| intermittent | 5.2% | 0.578 |
| lumpy | 15.7% | 1.608 |
| short | 0.0% | 2.000 |
| smooth | 49.5% | 0.453 |

Where the points go, against the official naive benchmark and the winner (each cell: Σ|e| / Σe, as a
percentage of all phase 2 sales; the score is the 'all' Σ|e| plus the absolute 'all' Σe):

| Class | actual units | almanac_frozen | Naive forecast (benchmark) | 1st: Jakub Figura and Philip Stubbs |
|---|---|---|---|---|
| smooth | 2,033,909 | 25.86 / +2.53 | 25.60 / -0.32 | 22.85 / +0.32 |
| erratic | 824,202 | 15.43 / +0.71 | 16.22 / -0.73 | 14.21 / +0.49 |
| intermittent | 153,263 | 2.69 / +0.04 | 2.64 / +0.11 | 2.43 / +0.01 |
| lumpy | 231,016 | 8.22 / +3.24 | 5.67 / +0.39 | 5.76 / +0.32 |
| short | 349 | 0.01 / -0.01 | 0.01 / -0.01 | 0.01 / -0.01 |
| all | 3,242,739 | 52.21 / +6.51 | 50.13 / -0.56 | 45.25 / +1.12 |

Total units: phase 1 (Oct-Dec 2023) 3,905,806; phase 2 3,242,739; the same 13 weeks a year earlier 3,213,544. Lumpy series: 38.5% sold nothing in phase 2; forecast 336,029 units against 231,016 sold (their last 52 weeks / 4: 254,240); the 20 most over-forecast lumpy series carry 57% of the class's net over-forecast.

Largest under- and over-forecasts (13-week totals):

| Series | Class | Model | Forecast | Actual | Last 13 wk before origin | Same 13 wk last year |
|---|---|---|---|---|---|---|
| 38-298-4902 | smooth | imapa | 23,702 | 37,785 | 28,514 | 20,985 |
| 41-206-8986 | smooth | imapa | 44,303 | 54,658 | 38,440 | 61,096 |
| 32-217-2605 | lumpy | imapa | 20,574 | 29,326 | 18,470 | 17,650 |
| 41-2-1222 | smooth | imapa | 11,424 | 20,045 | 19,765 | 18,809 |
| 0-3-1154 | erratic | 1*lightgbm+1*auto_theta | 14,205 | 20,870 | 26,042 | 21,719 |
| 41-2-9410 | smooth | imapa | 18,760 | 8,603 | 21,939 | 31,420 |
| 22-265-2184 | erratic | 1*lightgbm+1*auto_theta | 16,816 | 7,427 | 15,049 | 3,226 |
| 2-251-2723 | lumpy | imapa | 16,493 | 7,736 | 15,524 | 7,747 |
| 32-193-7056 | lumpy | imapa | 15,019 | 7,060 | 13,268 | 6,237 |
| 22-265-6181 | erratic | 1*lightgbm+1*auto_theta | 22,090 | 15,006 | 34,791 | 19,743 |

## VN2: post-hoc robustness check on engine 1.1.0 (`research/results/vn2/engine_1_1_0_recheck.json`)

Pre-registered result (engine 1.0.0, frozen policy `interim-sales-pooled-cost`): **4,056.4 EUR**; it stays the H5 result. Same policy on engine 1.1.0: 4,057.6 EUR (fill rate 0.903); minus benchmark -276.4 [-420.0, -155.0]; minus engine 1.0.0 +1.2 [-7.2, +10.8] EUR (paired over series). Stored 1.0.0 orders replay to 4,056.4 EUR; benchmark 4,334.0 EUR. Series whose order changed, per round: [4, 17, 15, 5, 3, 16].

## Online Retail II

Scored once before (`research/results/online_retail/final.json`, `research/results/online_retail/SUMMARY.md`);
not re-scored.

Figures: `final_model_comparison.png`, `final_coverage.png`, `final_coverage_by_class.png`,
`final_vn1_leaderboard.png`, `final_failure_cases.png`.
