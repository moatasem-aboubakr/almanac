# Online Retail II: netting per origin (H6)

Written by `research/experiments/online_retail.py`. Each origin re-cleans the raw order lines
known at that origin; forecasts of every variant are scored against demand cleaned with full
information (`weekly.parquet`). Variants: `netted` (engine cleaning as of the origin), `dropped`
(same, returns and cancellations removed instead of netted), `naive` (prepare.py's naive rule as
of the origin), `netted_lookahead` (full-information panel cut at the origin: the look-ahead
backtest). The target is itself netted, which favours netted demand by construction. RMSSE and
MASE share one normalizer across variants. Brackets: 95% bootstrap intervals over series (1,000
resamples); differences are paired over series. Models: ma13, tsb, auto_ets, lightgbm.

## Development folds (origins 2011-03-07, 2011-04-04, 2011-05-02, 2011-05-30)

| Variant | Model | RMSSE | MASE | VN1 score | Bias |
|---|---|---|---|---|---|
| netted | ma13 | 0.660 [0.598, 0.736] | 0.809 [0.743, 0.894] | 0.850 [0.828, 0.902] | +0.270 |
| dropped | ma13 | 0.661 [0.599, 0.738] | 0.812 [0.745, 0.897] | 0.858 [0.829, 0.914] | +0.417 |
| naive | ma13 | 0.706 [0.631, 0.804] | 0.953 [0.790, 1.233] | 0.893 [0.839, 0.955] | +0.832 |
| netted_lookahead | ma13 | 0.659 [0.598, 0.736] | 0.809 [0.741, 0.893] | 0.852 [0.828, 0.898] | +0.175 |
| netted | tsb | 0.678 [0.617, 0.754] | 0.876 [0.807, 0.959] | 1.061 [0.994, 1.125] | +2.918 |
| dropped | tsb | 0.737 [0.636, 0.888] | 0.951 [0.830, 1.122] | 1.239 [1.040, 1.592] | +8.717 |
| naive | tsb | 0.809 [0.691, 0.968] | 1.095 [0.939, 1.306] | 1.397 [1.163, 1.774] | +10.340 |
| netted_lookahead | tsb | 0.677 [0.617, 0.754] | 0.876 [0.806, 0.958] | 1.057 [0.992, 1.122] | +2.860 |
| netted | auto_ets | 0.685 [0.625, 0.762] | 0.896 [0.828, 0.979] | 1.153 [1.077, 1.235] | +3.683 |
| dropped | auto_ets | 0.696 [0.634, 0.776] | 0.916 [0.845, 1.001] | 1.232 [1.144, 1.333] | +5.129 |
| naive | auto_ets | 0.733 [0.667, 0.816] | 1.018 [0.914, 1.156] | 1.271 [1.176, 1.381] | +5.542 |
| netted_lookahead | auto_ets | 0.684 [0.624, 0.761] | 0.894 [0.827, 0.976] | 1.145 [1.069, 1.227] | +3.537 |
| netted | lightgbm | 0.671 [0.608, 0.748] | 0.853 [0.775, 0.941] | 0.890 [0.857, 0.922] | -1.856 |
| dropped | lightgbm | 0.676 [0.613, 0.754] | 0.866 [0.788, 0.950] | 0.884 [0.850, 0.918] | -1.611 |
| naive | lightgbm | 0.681 [0.619, 0.757] | 0.875 [0.802, 0.957] | 0.872 [0.839, 0.906] | -1.345 |
| netted_lookahead | lightgbm | 0.671 [0.607, 0.747] | 0.852 [0.774, 0.939] | 0.900 [0.867, 0.932] | -2.130 |

Paired RMSSE differences over series (negative favours the first variant):

| Model | netted - dropped | netted - naive | dropped - naive | netted_lookahead - netted |
|---|---|---|---|---|
| ma13 | -0.0012 [-0.0015, -0.0008] | -0.0459 [-0.1217, -0.0083] | -0.0447 [-0.1204, -0.0071] | -0.0003 [-0.0006, -0.0001] |
| tsb | -0.0596 [-0.1749, -0.0019] | -0.1314 [-0.2803, -0.0407] | -0.0718 [-0.1324, -0.0307] | -0.0002 [-0.0004, -0.0001] |
| auto_ets | -0.0116 [-0.0295, -0.0024] | -0.0486 [-0.0886, -0.0201] | -0.0370 [-0.0725, -0.0145] | -0.0008 [-0.0013, -0.0004] |
| lightgbm | -0.0050 [-0.0090, -0.0017] | -0.0093 [-0.0195, -0.0006] | -0.0044 [-0.0139, +0.0031] | -0.0002 [-0.0009, +0.0007] |

| Fold | Target series started | Scored (common) | Series per variant |
|---|---|---|---|
| 2011-03-07 | 4111 | 4110 | netted 4111, dropped 4119, naive 4360, netted_lookahead 4111 |
| 2011-04-04 | 4124 | 4123 | netted 4124, dropped 4132, naive 4375, netted_lookahead 4124 |
| 2011-05-02 | 4196 | 4195 | netted 4196, dropped 4204, naive 4446, netted_lookahead 4196 |
| 2011-05-30 | 4272 | 4271 | netted 4273, dropped 4280, naive 4525, netted_lookahead 4272 |

## FINAL TEST (origin 2011-08-29, last 13 complete weeks; scored once)

Scored after the development run; nothing was chosen from these numbers.

| Variant | Model | RMSSE | MASE | VN1 score | Bias |
|---|---|---|---|---|---|
| netted | ma13 | 0.771 [0.717, 0.828] | 1.000 [0.935, 1.074] | 1.060 [1.011, 1.109] | -9.299 |
| dropped | ma13 | 0.772 [0.718, 0.828] | 1.003 [0.939, 1.077] | 1.053 [1.003, 1.101] | -8.968 |
| naive | ma13 | 0.778 [0.722, 0.835] | 1.022 [0.949, 1.110] | 1.044 [0.996, 1.095] | -8.670 |
| netted_lookahead | ma13 | 0.771 [0.717, 0.828] | 1.000 [0.935, 1.074] | 1.061 [1.012, 1.110] | -9.328 |
| netted | tsb | 0.767 [0.713, 0.823] | 0.995 [0.931, 1.070] | 1.036 [0.990, 1.083] | -8.737 |
| dropped | tsb | 0.791 [0.724, 0.873] | 1.028 [0.947, 1.129] | 1.028 [0.982, 1.082] | -5.989 |
| naive | tsb | 0.834 [0.753, 0.931] | 1.139 [0.997, 1.348] | 1.018 [0.973, 1.075] | -5.401 |
| netted_lookahead | tsb | 0.767 [0.713, 0.823] | 0.995 [0.931, 1.070] | 1.037 [0.991, 1.084] | -8.769 |
| netted | auto_ets | 0.777 [0.722, 0.831] | 1.041 [0.976, 1.118] | 1.028 [0.985, 1.072] | -7.279 |
| dropped | auto_ets | 0.778 [0.722, 0.832] | 1.047 [0.981, 1.125] | 1.024 [0.982, 1.067] | -7.139 |
| naive | auto_ets | 0.804 [0.746, 0.864] | 1.138 [1.036, 1.261] | 1.015 [0.973, 1.058] | -6.715 |
| netted_lookahead | auto_ets | 0.778 [0.723, 0.834] | 1.043 [0.977, 1.120] | 1.031 [0.988, 1.075] | -7.338 |
| netted | lightgbm | 0.751 [0.698, 0.805] | 0.979 [0.916, 1.053] | 1.068 [1.028, 1.111] | -11.371 |
| dropped | lightgbm | 0.752 [0.700, 0.807] | 0.981 [0.918, 1.054] | 1.075 [1.036, 1.116] | -11.549 |
| naive | lightgbm | 0.754 [0.700, 0.808] | 0.986 [0.919, 1.058] | 1.058 [1.017, 1.101] | -10.913 |
| netted_lookahead | lightgbm | 0.752 [0.699, 0.807] | 0.980 [0.917, 1.055] | 1.069 [1.029, 1.111] | -11.383 |

Paired RMSSE differences over series (negative favours the first variant):

| Model | netted - dropped | netted - naive | dropped - naive | netted_lookahead - netted |
|---|---|---|---|---|
| ma13 | -0.0011 [-0.0024, -0.0002] | -0.0070 [-0.0210, -0.0003] | -0.0059 [-0.0206, +0.0006] | +0.0002 [-0.0000, +0.0006] |
| tsb | -0.0245 [-0.0723, -0.0004] | -0.0669 [-0.1439, -0.0115] | -0.0425 [-0.1078, -0.0082] | +0.0003 [-0.0000, +0.0007] |
| auto_ets | -0.0005 [-0.0020, +0.0013] | -0.0273 [-0.0535, -0.0087] | -0.0267 [-0.0527, -0.0079] | +0.0010 [-0.0000, +0.0025] |
| lightgbm | -0.0015 [-0.0033, +0.0003] | -0.0030 [-0.0077, +0.0005] | -0.0015 [-0.0064, +0.0025] | +0.0011 [-0.0002, +0.0028] |

| Fold | Target series started | Scored (common) | Series per variant |
|---|---|---|---|
| final-2011-08-29 | 4448 | 4447 | netted 4448, dropped 4455, naive 4702, netted_lookahead 4448 |

H6 per model (rule fixed in advance: a netted - dropped RMSSE interval below zero holds,
a mean at or above zero refutes, otherwise inconclusive): ma13: holds, tsb: holds, auto_ets: inconclusive, lightgbm: inconclusive.

Figure: `dev_rmsse.png` (development RMSSE by variant and model).
