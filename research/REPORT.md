# Almanac forecasting engine: research report

Scope: the evidence behind the production forecasting configuration of Almanac (engine 1.1.0, frozen at git tag `frozen-1.1.0`) and its final tests on three public retail datasets. The protocol ([PROTOCOL.md](PROTOCOL.md)) was written before any model was evaluated. Every number below is copied from the result file cited next to it (paths relative to `research/results/`), or is simple arithmetic on numbers in that file. Brackets are 95% bootstrap intervals over series (1,000 resamples); differences are paired over series. "Post-freeze" and "post hoc" mark numbers computed after the configuration was frozen; none of them was used for any choice (PROTOCOL rule 4).

## 1. Summary of findings

| Question | Answer | Source |
|---|---|---|
| VN1 final test, 2,500-series subsample (phase 2) | RMSSE **0.648 [0.612, 0.687]**, MASE 0.949 [0.893, 1.012], VN1 score 0.556 [0.481, 0.704], relative bias +1.6% [−6.2%, +10.3%] | `final/vn1_frozen_subsample.json` |
| VN1 final test, all 15,053 series, official scorer | **58.72%** (MAE% 52.21%, Bias% +6.51%), bootstrap [53.67%, 64.45%]; RMSSE 0.672 [0.650, 0.696] | `final/vn1_frozen_full.json`, `final/vn1_score_output.txt` |
| VN1 leaderboard | **Behind the naive benchmark (50.70%)** by +8.03 [+1.57, +11.68] points, paired over series, and behind the five winners (46.37%-48.08%). Ahead only of the 12-week moving average (80.46%). Cause: over-forecast bias after the Q4 peak, with RMSSE as the selection metric (section 10) | `final/vn1_frozen_full.json` |
| Published interval coverage, final test (PIT) | 80% / 90%: single weeks 83.0 / 91.7 (subsample), 83.2 / 91.9 (all); 13-week sums 82.6 / 90.9 and 81.8 / 91.2. All within 5 points of nominal | `final/vn1_frozen_*.json` |
| H4 as pre-registered (sample paths) | Refuted. The raw sample paths, which inventory decisions use, cover 69.0% at 80% on the final test, because the lower tail is too high. Their upper quantiles are slightly conservative (q0.9 hit 92.6%) | `final/vn1_final.json` (post-freeze, `cap99`) |
| H1 LightGBM beats statistical methods | Refuted on development (RMSSE +0.055 [+0.043, +0.067] vs IMAPA). Not better on the final test either (post-freeze, +0.012 [−0.002, +0.027]) | `vn1/dev_selection.json`, `final/vn1_final.json` |
| H3 zero-shot Chronos | Not refuted by the pre-registered rule: the Chronos variants that matched LightGBM under-forecast intermittent series (development scaled bias of the medians −0.97 and −0.99). The Chronos medians beat LightGBM on RMSSE on development and on the final test, which contradicts H3's first clause | `foundation/foundation.json`, `final/vn1_final.json` |
| H5 VN2 decisions (pre-registered) | Holds, **but only for a VN2-specific research policy that Almanac does not ship**: interim recipe (AutoETS / TSB / MA13), pooled seasonality, cost-minimising orders, horizon 3, engine 1.0.0. Official score 4,056.4 EUR vs the benchmark's 4,334.0 (paired −277.6 [−419.7, −159.6]). The same policy on engine 1.1.0 (post hoc): 4,057.6 EUR | `vn2/final.json`, `vn2/engine_1_1_0_recheck.json` |
| VN2, the shipped production configuration (post hoc) | **Loses to the benchmark.** 4,765.2 EUR over the six official rounds, +431.2 [+245.0, +636.2] EUR (about 10%) more than the benchmark; on the development replay +8,377.8 [+5,317.1, +12,531.5] EUR. It holds more stock than the benchmark (average end stock 3,351 vs 2,713 units) and gets a higher fill rate (0.929 vs 0.897), but the extra holding cost outweighs the lost sales it avoids | `vn2/production_config_check.json` |
| H6 netting returns | Final test: lower RMSSE for MA(13) and TSB, inconclusive for AutoETS and LightGBM | `online_retail/final.json` |

The two main negative results:
- **VN1.** The frozen recipe scored 58.72% on the official VN1 metric, 8.03 points behind the naive benchmark (50.70%). It carried the Q4 sales level into Q1 and over-forecast. It was selected on RMSSE, where it does beat naive on the final subsample (−0.045 [−0.062, −0.028]). Section 10 covers the causes and the next steps.
- **VN2.** The decision evidence for H5 comes from a policy that differs from production in recipe, seasonality, ordering method and engine version. The shipped configuration was checked after the fact, and it costs more than the benchmark (section 8).

## 2. Data

| | VN1 | VN2 | UCI Online Retail II |
|---|---|---|---|
| Content | weekly sales and prices, product x warehouse | weekly sales, in-stock flags, official simulator | order lines of a UK online retailer |
| Series used | 15,053 | 599 | 4,685 (cleaned) |
| History | 183 weeks, 2020-07-06 to 2024-01-01 (phases 0+1) | 157 weeks, 2021-04-12 to 2024-04-08 | 104 weeks, 2009-12-07 to 2011-11-28 |
| Licence | CC BY 4.0 (data), MIT (code) | CC BY 4.0 (data), MIT (code) | CC BY 4.0 |

Sources, pinned versions, digests and citations are in [data/LICENSES.md](data/LICENSES.md).

EDA facts (`eda/summary.json`, [notes/EDA.md](notes/EDA.md)):
- Half the weeks are zero in VN1 (50.0%) and Online Retail (53.2%).
- 63.0% (VN1), 81.3% (VN2) and 63.5% (Online Retail) of series are intermittent or lumpy.
- VN1 volume is concentrated: the top 1% of series sell 42.7% of units and 7.9% of series sell 80%. Its volume-weighted competition score therefore depends on few series: on the final test, 323 series made half of the absolute error (`final/vn1_final.json`).
- Seasonality is visible in totals (yearly correlation 0.667-0.902) but not per series (median 0.035-0.176).
- VN1 has no stockout flags, so stockouts look like zero demand. VN2 has them (4.6% of weeks out of stock).

Figures: `eda/weekly_total_demand.png`, `eda/class_mix.png`, `eda/history_length.png`.

Cleaning applies to Online Retail II only (`engine.cleaning`; counts in `eda/summary.json`, `cleaning`):
- Removed: 11,814 exact duplicates, 5,820 non-product codes and 5,962 invalid prices.
- 13,972 return and cancellation lines were netted against the sales they reverse (423,478 units); 3,942 unmatched ones were dropped.

For VN1, weeks that sold at a price of zero or below had their price set to missing (`data/prepare.py`). All panels are regular weekly panels from each series' first sale.

## 3. Protocol

Pre-registered in [PROTOCOL.md](PROTOCOL.md): selection on development data only; configuration frozen and committed before any final-test score; every candidate also scored post-freeze in a separate table.

| Dataset | Development | Final test (scored once) |
|---|---|---|
| VN1 | origins 2023-01-02, 2023-04-03, 2023-07-03 (inside phase 0) and phase 1, 13 weeks each, on a fixed class-stratified 2,500-series subsample (`common.vn1_subsample`, seed 0) | phase 2 (2024-01-08 to 2024-04-01) from phases 0+1, subsample and all series |
| VN2 | replay of the 26 weeks 2023-10-16 to 2024-04-08 (24 scored weeks) with the official arithmetic | the six official rounds via `vn2_simulate.py` |
| Online Retail II | origins 2011-03-07, 2011-04-04, 2011-05-02, 2011-05-30 | the 13 weeks after origin 2011-08-29 (the last 13 complete weeks) |

Metrics:
- Point: RMSSE (primary), MASE, MAE, bias, and the VN1 score `(Σ|e| + |Σe|)/Σy`.
- Probabilistic: PIT coverage of 50/80/90% intervals for single weeks and 4/8/13-week sums; Winkler score and scaled quantile loss (SQL), both divided by the MASE scale.
- Decisions: VN2 holding plus lost-sales cost, fill rate, average end stock.

Coverage uses the randomized PIT: ties at a quantile, mostly zeros, are counted in proportion (`calibration/SUMMARY.md`).

Documented deviations:

1. **Residual cap (scale-rule deviation).** The scale study's pre-registered rule did not adopt the 99th-percentile cap (`level_floor0.1_cap99`: coverage error 12.8 vs 12.7 points). The cap was adopted anyway as a bug fix. Rare huge scaled errors of series with a tiny scale made one SKU's mean 13-week path sum exceed its own 95th percentile (1 of the 2,500 at phase 1; 0 with the cap). The largest ratio of a SKU's mean path sum to its point-forecast sum fell from 581 to 225 (99th percentile 15.0 to 6.1). SQL was never reliably worse: sum8 and sum13 are reliably better (sum13 −0.0037 [−0.0046, −0.0029]), and weeks and sum4 change by less than 0.0001 (`calibration/SUMMARY.md`, `calibration/recalibration.json`, `FROZEN_CONFIG.json`).
2. **Recalibration amendment 1.** The pre-registered recalibration stage adopted the two-sided per-class quantile map. In the production configuration that map made SQL reliably worse on every target (weeks +0.0065 [+0.0034, +0.0100]). A development diagnostic showed that the map improved q0.05-q0.25 and worsened q0.5-q0.95 (q0.95 +0.042), mostly at fold 2023-01-02 (`calibration/recalibration_diagnostic.json`). A lower-tail-only variant (levels below 0.5 remapped) was then added and adopted, because it passed the same rule in both stages (weeks SQL −0.0051 [−0.0061, −0.0042]). **Caveat:** the variant was defined after the per-quantile breakdown had been seen, so its development coverage error (0.9 points) and SQL are in-sample to that choice; the final test (section 7) is the independent evidence (`vn1/frozen_confirm.json`, `final_config.py` docstring).
3. **Final tests before the production freeze.** The VN2 and Online Retail II final tests ran at git 2b0e545 (engine 1.0.0), before engine 1.1.0 was frozen. The VN2 policy was frozen before its rounds were scored; the Online Retail II comparison was scored after its development run, under the H6 rule fixed in advance. Neither tests the shipped configuration; for VN2 that was checked post hoc (section 8).
4. **Smaller departures.** VN1 development used the 2,500-series subsample, not all 15,053 series (compute). 13-week sums were added to the 4- and 8-week sums. Weighted quantile loss was computed only for Chronos' own quantiles (`foundation/foundation.json`); everywhere else SQL is reported.

Timing of the final tests (`environment.timestamp` of each file):
- VN2: the policy was frozen at 05:23 UTC on 2026-12-07 (`vn2/frozen_policy.json`) and scored at 05:30 UTC (`vn2/final.json`).
- Online Retail II: scored at 04:40 UTC (`online_retail/final.json`).
- VN1: the configuration was tagged `frozen-1.1.0` at 06:15 UTC. The VN1 final results were written from 06:21 UTC, after checking that `backend/src` equals the tag (`final/vn1_frozen_subsample.json`, `frozen_checks`).

## 4. Models

- Baselines: naive, seasonal naive (52), MA(13), zero.
- Statistical (statsforecast 2.1.1): AutoETS, AutoTheta, Croston-SBA, TSB, ADIDA, IMAPA.
- Global LightGBM 4.7.0, direct multi-horizon, six variants: Tweedie or L2 objective, with or without price and calendar features, one with static IDs (`vn1/dev_models.json`).
- Combinations: equal-weight pairs and triples with LightGBM, the interim recipe and per-class recipes.
- Zero-shot (research only): Chronos-Bolt Small and Chronos-2 (`forecasters/chronos.py`; mean = probability-weighted quantile average, median = 0.5 quantile).
- Uncertainty: residual sample paths around the point forecast, built from scaled backtest errors of 4 origins 4 weeks apart, pooled per demand class.

**Frozen configuration** (`FROZEN_CONFIG.json`):
- Smooth, intermittent and lumpy series → IMAPA.
- Erratic series → mean of LightGBM (Tweedie, price, no calendar) and AutoTheta.
- Short series → naive.
- Fallback chain: AutoETS → MA(13) → zero.
- Residual errors capped at the pool's 99th percentile.
- Published q0.05/q0.1/q0.25 read at per-class recalibrated path levels; the median and upper quantiles, and the sample paths, are not recalibrated.
- No pooled seasonality.

## 5. Development results (H1, H2)

Sources: `vn1/DEV_SUMMARY.md`, `vn1/dev_models.json`, `vn1/dev_selection.json`; figures `vn1/dev_rmsse.png`, `vn1/dev_rmsse_by_class.png`.

| Model (4 folds, 2,500 series) | RMSSE | VN1 score |
|---|---|---|
| chosen recipe (pipeline) | 1.021 [0.916, 1.162] | 0.504 [0.432, 0.590] |
| IMAPA (best statistical) | 1.041 [0.936, 1.178] | 0.529 [0.451, 0.630] |
| MA(13) (best baseline) | 1.055 [0.950, 1.192] | 0.553 [0.471, 0.660] |
| naive | 1.080 [0.976, 1.220] | 0.487 [0.431, 0.606] |
| LightGBM `lgb_tweedie_nocal` | 1.096 [0.990, 1.233] | 0.498 [0.454, 0.603] |

- **H1 refuted on development.** LightGBM minus IMAPA RMSSE is +0.0547 [+0.0431, +0.0666]. LightGBM's VN1 score is lower than IMAPA's, but the protocol's criterion is RMSSE. Seed variance is negligible (RMSSE sd 0.0003).
- **H2 consistent.** The mean relative RMSSE gain of LightGBM over IMAPA is +0.019 on smooth/erratic and −0.020 on intermittent/lumpy (erratic +0.045, intermittent −0.050).
- **Recipe.** The routed recipe beat the single best route in leave-one-fold-out (−0.0179 [−0.0233, −0.0129]).
- **Naive had the lowest development VN1 score of all models** (0.487, against the recipe's 0.504). Selection used RMSSE only, so this signal was not acted on (section 10).

## 6. Foundation models (H3)

Sources: `foundation/SUMMARY.md`, `foundation/foundation.json`; figures `foundation/foundation_rmsse.png`, `foundation/foundation_bias_by_class.png`.

Development results:
- Chronos-2 median RMSSE 1.022 [0.917, 1.161]; Chronos-Bolt Small median 1.034.
- Both are reliably below LightGBM: −0.0737 [−0.0874, −0.0610] and −0.0619 [−0.0754, −0.0494].
- Chronos-2 median ties with the recipe: −0.0005 [−0.0075, +0.0066].
- Their scaled bias on intermittent series is strongly negative: −0.987 and −0.968.
- The derived Chronos-2 mean is poor (RMSSE 1.552).
- CPU inference with 2 threads: 1.26 s (Bolt) and 5.09 s (Chronos-2) per 1,000 series.

Verdict:
- By the pre-registered rule H3 is **not refuted**: every variant that matches LightGBM under-forecasts intermittent demand.
- Its first clause ("do not beat a tuned LightGBM") is contradicted by the medians.
- A relative-bias measure, added after the results were seen, would refute it.

## 7. Calibration (H4): before and after

Sources: `calibration/SUMMARY.md`, `vn1/frozen_confirm.json`, `final/vn1_final.json`; figures `calibration/coverage_dev.png`, `calibration/scale_study.png`, `final/final_coverage.png`.

| PIT coverage 80% / 90% | weeks | sum13 | mean abs. coverage error |
|---|---|---|---|
| Development, engine 1.0.0 calibration | 66.1 / 80.2 | 67.0 / 80.6 | 12.4 points |
| Development, frozen 1.1.0 | 79.2 / 89.5 | 79.2 / 88.9 | 0.9 points |
| Final test subsample, 1.0.0 calibration (post-freeze) | 69.0 / 81.7 | 69.0 / 81.7 | 11.0 points |
| **Final test subsample, frozen** | **83.0 / 91.7** | **82.6 / 90.9** | 3.1 points |
| **Final test all series, frozen** | **83.2 / 91.9** | **81.8 / 91.2** | 2.3 points |

Before and after:
- The 1.0.0 intervals were too narrow because the lower tail sat too high: q0.05 was hit 14.8% of the time on development.
- The lower-tail map fixes the published intervals. On the final test, 80% and 90% coverage is 0.9-3.2 points above nominal (all targets, both scopes).
- The 50% interval is too wide (57.1% on the subsample), because the median, read at its nominal level, is hit 66.7% of the time.
- Single-week SQL on the final test: frozen 0.332 [0.307, 0.358] vs 0.335 [0.311, 0.361] without recalibration.

**H4 verdict:**
- PROTOCOL.md states H4 for the backtest-residual sample paths. As worded, it is **refuted**: path coverage at 80% is 65.5% on development (`calibration/SUMMARY.md`) and 69.0% on the final test.
- The published quantiles, recalibrated under amendment 1, meet the 5-point bound on development and on the final test.
- The paths are deliberately not recalibrated. Their upper quantiles, which inventory decisions use, hit 92.6% / 96.2% at q0.9 / q0.95 on the final test.

Sum coverage is read at the sum map's levels, as in the development confirmation.

## 8. Decisions on VN2 (H5)

Sources: `vn2/SUMMARY.md`, `vn2/final.json`, `vn2/engine_1_1_0_recheck.json`, `vn2/production_config_check.json`, `vn2/record_check.json`; figures `vn2/dev_cost.png`, `vn2/final_weekly.png`.

**Pre-registered result (the frozen research policy).** The policy `interim-sales-pooled-cost` had the lowest development cost among 12 candidates: interim recipe (AutoETS / TSB / MA13), recorded sales as demand, pooled yearly seasonality around `forecast()`, horizon 3, and orders that minimise expected cost over 1,000 sample paths with lead time 2, review period 1 and lost sales. Engine 1.0.0 (git 2b0e545).
- **4,056.4 EUR** over the six official rounds, against the benchmark's 4,334.0 (reproduced); paired −277.6 [−419.7, −159.6]; fill rate 0.903 vs 0.897. **H5 holds for this policy.** It is still 232.0 EUR above 5th place (3,824.4).
- On development the policy was not reliably better than the benchmark (−264.2 [−819.3, +377.3] over 24 weeks). Pooled seasonality was the decisive factor there: with the VN1 recipe and the cost method, pooled minus no seasonality = −13,234.0 [−18,515.0, −9,201.1] EUR.
- **Post-hoc check on engine 1.1.0** (`vn2/engine_1_1_0_recheck.json`; it does not replace the result above): 4,057.6 EUR; minus engine 1.0.0 +1.2 [−7.2, +10.8] EUR; minus benchmark −276.4 [−420.0, −155.0]. Engine 1.1.0 changes the paths only through the residual cap (recalibration changes published quantiles, not paths), and only 3-17 of 599 orders changed per round.

**Post-hoc check of the production configuration** (`vn2/production_config_check.json`, `vn2_production.py`; run after the final test, nothing chosen from it). This is what Almanac ships: `forecast(panel, ForecastConfig())` on engine 1.1.0 with the production recipe, horizon 13, no seasonality, and sales with the in-stock flags. Orders are the service-level quantile at 0.833 (the critical fractile 1/1.2 of VN2's costs), because the product passes no costs to the ordering step.

| Policy | Official rounds (EUR) | Minus benchmark [95% CI] | Development replay (EUR) | Minus benchmark [95% CI] |
|---|---|---|---|---|
| **Production configuration** | **4,765.2** | **+431.2 [+245.0, +636.2]** | **32,652.2** | **+8,377.8 [+5,317.1, +12,531.5]** |
| Same paths, cost method (not offered by the product) | 4,506.8 | +172.8 [−10.0, +369.5] | 31,692.0 | +7,417.6 [+4,388.1, +11,556.2] |
| Frozen research policy (engine 1.0.0) | 4,056.4 | −277.6 [−419.7, −159.6] | 24,010.2 | −264.2 [−819.3, +377.3] |
| Benchmark | 4,334.0 | - | 24,274.4 | - |

What this means:
- **The shipped configuration loses to the benchmark on VN2**, reliably, on both the official rounds and the development replay. On the official rounds it costs about 10% more.
- It holds more stock than the benchmark (average end stock 3,351 vs 2,713 units) and reaches a higher fill rate (0.929 vs 0.897). The extra holding cost outweighs the lost sales it saves.
- The cost method on the same paths is cheaper than the quantile method (−258.4 [−294.6, −220.0] EUR on the official rounds). Against the benchmark it is not reliably different on the official rounds and reliably worse on development.
- With the service's seed (20261207) instead of 0, the score is 4,782.6 EUR (+17.4 [−46.8, +98.4]), so the result does not depend on the seed.
- The H5 result is therefore evidence for the frozen research policy only. It does not show that Almanac's shipped orders beat a simple benchmark.

Record integrity:
- `dev.json` was rewritten from the unchanged development caches after the final test. The payload is identical, and its selection is the frozen candidate (`vn2/record_check.json`).
- The research candidates compute seasonality and imputation on each round's whole panel. The engine's internal backtest therefore sees transformed values from weeks up to the round's last week, but never a test week. For the frozen candidate the seasonal factors involved shift by up to 8.5% (`vn2/SUMMARY.md`, `vn2/record_check.json`). The production configuration has no such step.

## 9. Cleaning (H6)

Sources: `online_retail/SUMMARY.md`, `online_retail/final.json`. The comparison is netting returns against the sales they reverse versus dropping return lines.

Paired RMSSE differences (netted minus dropped) on the final test, scored once:

| Model | Netted minus dropped |
|---|---|
| MA(13) | −0.0011 [−0.0024, −0.0002] |
| TSB | −0.0245 [−0.0723, −0.0004] |
| AutoETS | −0.0005 [−0.0020, +0.0013] |
| LightGBM | −0.0015 [−0.0033, +0.0003] |

- **H6 holds for MA(13) and TSB, inconclusive for AutoETS and LightGBM.**
- On development the difference was below zero for all four models.
- Effects are small except for TSB.
- The target is itself netted demand, which favours netting by construction.
- Against the naive cleaning (only negative-quantity and cancelled lines dropped), engine cleaning is better for MA(13), TSB and AutoETS on the final test.

## 10. Final test results (VN1 phase 2)

Sources: `final/SUMMARY.md` (every table), `final/vn1_frozen_subsample.json`, `final/vn1_frozen_full.json`, `final/vn1_final.json`. Figures: `final/final_vn1_leaderboard.png`, `final/final_model_comparison.png`, `final/final_coverage.png`, `final/final_coverage_by_class.png`, `final/final_failure_cases.png`.

**(a) Subsample (2,500 series)** and **(b) all series**, frozen configuration, no fallbacks:

| Class | n (a) | RMSSE (a) | VN1 (a) | 80/90% weeks (a) | n (b) | RMSSE (b) | VN1 (b) | 80/90% weeks (b) |
|---|---|---|---|---|---|---|---|---|
| all | 2,500 | 0.648 [0.612, 0.687] | 0.556 [0.481, 0.704] | 83.0 / 91.7 | 15,053 | 0.672 [0.650, 0.696] | 0.587 [0.538, 0.643] | 83.2 / 91.9 |
| smooth | 408 | 1.071 | 0.423 | 82.2 / 91.8 | 2,446 | 1.059 | 0.453 | 80.9 / 90.7 |
| erratic | 363 | 0.675 | 0.779 | 82.4 / 90.9 | 2,204 | 0.794 | 0.635 | 82.4 / 91.1 |
| intermittent | 1,014 | 0.576 | 0.626 | 81.5 / 90.7 | 6,011 | 0.556 | 0.578 | 82.4 / 91.7 |
| lumpy | 566 | 0.575 | 2.709 | 84.6 / 92.8 | 3,471 | 0.607 | 1.608 | 84.1 / 92.5 |
| short | 149 | 0.191 | 2.000 | 91.5 / 95.4 | 921 | 0.356 | 2.000 | 92.4 / 95.9 |

RMSSE is lower than on development (1.021) because the scales and the quarter differ; it is not comparable across periods.

Runtime of the frozen pipeline (single-threaded math, nice 15, load average 5-8 on a shared machine):
- 27 s for 2,500 series, peak RSS 1.1 GB.
- 154 s for 15,053 series, peak RSS 3.0 GB.

**Leaderboard (official `vn1_score.py`, all 15,053 series; lower is better):**

| Forecast | Score | MAE% | Bias% | Almanac minus it (paired, points) |
|---|---|---|---|---|
| 1st Figura & Stubbs | 46.37% | 45.25% | +1.12% | +12.35 [+7.83, +16.26] |
| 5th An Hoang | 48.08% | 44.99% | +3.09% | +10.64 [+7.37, +14.02] |
| Naive benchmark | 50.70% | 50.13% | −0.56% | +8.03 [+1.57, +11.68] |
| **Almanac frozen 1.1.0** | **58.72%** | 52.21% | +6.51% | - |
| 12-week MA benchmark | 80.46% | 60.97% | +19.49% | −21.74 [−27.78, −16.99] |

**Result.** The frozen recipe scored 58.72% on the official VN1 metric. That is 8.03 points worse than the naive benchmark (50.70%), which repeats the last week's sales, and 10.64-12.35 points behind the five winners. On the measure the competition uses, Almanac lost to the simplest possible forecast.

**Why:**
- **Bias from carrying the Q4 level into Q1.** Sales fell from 3,905,806 units in phase 1 (Oct-Dec) to 3,242,739 in phase 2. The forecast totalled 3,453,944 units: Bias% +6.51% against naive's −0.56%. Of the 8.03-point gap, 5.95 points are bias and 2.08 points MAE (52.21% vs 50.13%). Lumpy and smooth series carry most of it (section 11).
- **RMSSE was the selection metric.** The protocol made RMSSE primary. RMSSE weights every series equally and ignores the sign of the total error; the VN1 score is volume-weighted and adds the absolute total bias. The recipe does beat naive on RMSSE on the final subsample (−0.045 [−0.062, −0.028]), but that is not what the VN1 score rewards. The warning was visible on development: naive had the lowest development VN1 score (0.487 vs the recipe's 0.504, section 5), and the selection rule did not use it.

**What would be done next** (each change chosen on development folds and tested on a fresh window, since phase 2 has now been seen):
- Select and tune on a metric aligned with the business: the volume-weighted VN1 score or a cost that penalises total bias, with RMSSE as a secondary check and a per-class Bias% limit as a selection gate.
- Handle level shifts at season boundaries, for example a seasonal level adjustment or shorter level windows at origins that follow a Q4 peak. Pooled seasonality helped at the only January development origin (−0.0107 [−0.0172, −0.0044], `vn1/seasonality.json`); whether it would have cut the phase 2 bias is untested.
- Treat probable stockouts (failure case 3) and lumpy spikes (failure case 2) explicitly instead of averaging them into the level.

**POST-FREEZE table (subsample; never used for any choice).** The full table with MASE and scaled bias is in `final/SUMMARY.md`. Differences are candidate minus the frozen pipeline.

| Model | RMSSE | VN1 score | RMSSE minus frozen |
|---|---|---|---|
| Chronos-2 (median) | 0.613 [0.574, 0.652] | 0.619 | −0.0354 [−0.0473, −0.0238] |
| Chronos-Bolt Small (median) | 0.629 [0.590, 0.669] | 0.604 | −0.0187 [−0.0337, −0.0049] |
| LightGBM with static IDs (not runnable by the pipeline) | 0.634 [0.596, 0.673] | 0.575 | −0.0144 [−0.0251, −0.0042] |
| LightGBM Tweedie with calendar: no price / with price | 0.648 / 0.648 | 0.540 / 0.546 | −0.0004 / +0.0000 |
| **FROZEN recipe (pipeline)** | **0.648 [0.612, 0.687]** | **0.556** | - |
| recipe rebuilt from cached members | 0.650 | 0.589 | +0.0018 [+0.0005, +0.0033] |
| LightGBM + AutoTheta (all series) | 0.662 | 0.516 | +0.0143 [+0.0051, +0.0241] |
| AutoTheta | 0.669 | 0.542 | +0.0204 [+0.0094, +0.0331] |
| IMAPA | 0.672 | 0.733 | +0.0235 [+0.0168, +0.0300] |
| MA(13) | 0.675 | 0.845 | +0.0268 [+0.0177, +0.0357] |
| TSB | 0.681 | 0.796 | +0.0324 [+0.0227, +0.0412] |
| LightGBM `lgb_tweedie_nocal` (the selected variant) | 0.684 | 0.522 | +0.0353 [+0.0225, +0.0505] |
| interim recipe | 0.684 | 0.659 | +0.0355 [+0.0264, +0.0458] |
| AutoETS | 0.685 | 0.603 | +0.0371 [+0.0223, +0.0546] |
| naive | 0.693 | 0.596 | +0.0447 [+0.0281, +0.0623] |
| Chronos-2 (mean) | 0.721 | 0.572 | +0.0726 [+0.0564, +0.0901] |
| zero / L2 LightGBM / seasonal naive / Croston-SBA | 0.851 / 0.871 / 0.921 / 1.405 | 2.000 / 0.853 / 0.944 / 0.927 | all reliably worse |

Why the rebuilt recipe differs from the pipeline: the pipeline fits LightGBM on the erratic series only (`RecipeForecaster` fits each model on the series whose class uses it), while the cached member was fitted on all series. The largest absolute difference between the two point forecasts is 180 units.

Post-freeze readings of the hypotheses:
- H1 still unsupported: LightGBM minus IMAPA +0.0118 [−0.0020, +0.0274].
- H2 consistent: LightGBM's relative gain over IMAPA is +0.101 on smooth/erratic and −0.008 on intermittent/lumpy.
- H3: Chronos-2 median minus LightGBM −0.0707 [−0.0865, −0.0570], with intermittent scaled bias −0.487. The Chronos-Bolt Small mean meets the refutation rule on the final test.
- The selected LightGBM variant was the second-worst of the five Tweedie variants on the final test (only the no-price, no-calendar variant was worse). The two variants with calendar features were about 0.035 better.

## 11. Failure cases

Sources: `final/vn1_final.json` (`failure_cases_full`) and `final/SUMMARY.md`; figure `final/final_failure_cases.png`.

1. **Post-holiday level carried into Q1 (the VN1 score loss).**
   - Total units fell from 3,905,806 in phase 1 (Oct-Dec) to 3,242,739 in phase 2, close to the same weeks a year earlier (3,213,544).
   - The frozen forecast totals 3,453,944 (Bias% +6.51%).
   - Of the 8.03-point gap to the naive benchmark, 5.95 points are bias and 2.08 points MAE.
   - Lumpy series add +3.24 points of bias and 2.55 points more MAE than naive (8.22% vs 5.67% of sales).
   - Smooth series add +2.53 points of bias (naive: −0.32).
   - Erratic series (LightGBM + AutoTheta) have lower MAE than naive (15.43% vs 16.22%).
2. **Lumpy series over-forecast.**
   - The 3,471 lumpy series were forecast 336,029 units and sold 231,016; 38.5% sold nothing in phase 2.
   - The forecast is above even the last 52 weeks' sales scaled to 13 weeks (254,240). The 20 most over-forecast lumpy series carry 57% of the class's net over-forecast.
   - Example: 2-251-2723 was forecast 16,493 and sold 7,736. It sold 15,524 in the 13 weeks before the origin and 7,747 in the same weeks a year earlier.
   - Example: 32-193-7056 was forecast 15,019 and sold 7,060 (13 weeks before the origin 13,268; a year earlier 6,237).
3. **Probable stockout read as a collapse of demand.**
   - 38-68-4902 (smooth) sold about 3,000-4,500 a week, then near zero in the last weeks before the origin and for most of phase 2, then recovered to about 4,800 (`final/final_failure_cases.png`).
   - VN1 has no stockout flags, so the history cannot tell no demand from no stock.
   - This one series makes 1.04% of all absolute error.
4. **Level shifts after the origin.**
   - 38-298-4902 (smooth, IMAPA) sold 28,514 in the 13 weeks before the origin and 37,785 in phase 2; forecast 23,702.
   - 41-2-9410 fell: 21,939 before the origin, 8,603 in phase 2; forecast 18,760.
5. **Concentration.** The top 1% of series carry 36.6% of the absolute error; 323 series make half of it.
6. **Short series.**
   - The 921 `short` series (naive route) were forecast zero units and sold 349 units in phase 2. The class's VN1 score is 2.0, negligible in the total (0.02% of the absolute error).
   - Their intervals over-cover (92.4% at 80%).
7. **Under-forecast bias of foundation models on intermittent series.**
   - Post-freeze scaled bias on intermittent series: Chronos-2 median −0.487 [−0.624, −0.380], Chronos-Bolt Small median −0.429 [−0.561, −0.319], frozen recipe −0.142.
   - On development the two medians were −0.987 and −0.968.
   - Their medians win on RMSSE where most weeks are zero, but they are biased low as demand estimates.
8. **Smooth and short under-coverage.**
   - On development the frozen intervals under-covered smooth series (sum13 80% coverage 72.3%) and short series (weeks 72.2%) (`calibration/SUMMARY.md`).
   - On the final test, smooth sums still sit below nominal at 80% (sum4 75.7%, sum13 77.6%, all series), while short series over-cover.

## 12. Limitations

- VN1 development and the post-freeze table use a 2,500-series subsample because of compute. The subsample's VN1 score has a wide interval ([0.481, 0.704]) because the score is dominated by a few high-volume series. Only the frozen configuration was run on all 15,053 series.
- Everything ran CPU-only on a shared laptop at low priority. Timings include other users' load, which is recorded with each result.
- VN1 has no stockout flags; its zeros mix no demand with no stock (failure case 3).
- The pre-registered VN2 result (H5) covers a research policy, not the shipped configuration. The shipped configuration was only checked post hoc, and it lost (section 8).
- VN2 has a single development window (24 scored weeks) and six official rounds. The official-round gain of the research policy may reflect the season (no November-December peak), as the VN2 summary notes.
- The recalibration amendment was chosen after seeing the development per-quantile breakdown (section 3).
- LightGBM is likely under-tuned: six variants and no hyperparameter search. The static-ID and calendar variants did better post-freeze.
- Pooled seasonality was rejected on development overall, yet at the only January development origin it helped (seasonal minus plain RMSSE −0.0107 [−0.0172, −0.0044], `vn1/seasonality.json`). Whether it would have reduced the phase 2 bias is untested.
- There is one phase 2 window and no repeated final test. Phase 2 has now been seen, so any change made in response to it needs a new test window.

## 13. Hypotheses

| ID | Hypothesis | Development | Final test | Verdict |
|---|---|---|---|---|
| H1 | Global LightGBM beats best statistical and naive on RMSSE and VN1 score | RMSSE +0.055 [+0.043, +0.067] vs IMAPA | +0.012 [−0.002, +0.027] (post-freeze) | **Refuted** |
| H2 | LightGBM's gain is smaller on intermittent/lumpy | +0.019 vs −0.020 | +0.101 vs −0.008 (post-freeze) | **Not refuted** (consistent) |
| H3 | Zero-shot Chronos does not beat tuned LightGBM and under-forecasts intermittent demand | medians beat LightGBM; intermittent scaled bias −0.97 / −0.99 | Chronos-2 median −0.071 vs LightGBM; bias −0.49; Bolt mean meets the refutation rule | **Mixed**: not refuted by the pre-registered rule on development; first clause contradicted |
| H4 | Sample-path coverage within 5 points of nominal (80/90%, weeks and sums) | paths 65.5 / 79.6; published quantiles after the amendment 79.2 / 89.5 | paths 69.0 / 81.7; published 83.0 / 91.7 (subsample) and 83.2 / 91.9 (all) | **Refuted as worded** (sample paths); the published, recalibrated intervals meet the bound |
| H5 | Orders beat the VN2 benchmark (4,334.0 EUR) | frozen research policy −264.2 [−819.3, +377.3] | frozen research policy 4,056.4 EUR, −277.6 [−419.7, −159.6] | **Holds for the frozen research policy** (interim recipe, pooled seasonality, cost method, engine 1.0.0). **Not for the shipped configuration** (post hoc): 4,765.2 EUR, +431.2 [+245.0, +636.2] |
| H6 | Netting cancellations lowers forecast error | all four models below zero | MA(13), TSB below zero; AutoETS, LightGBM inconclusive | **Partly supported** |

## 14. Reproduction

Environment (recorded in every result file): macOS 26.7.1 on arm64, 10 CPU cores, Python 3.12.13, numpy 2.4.6, pandas 2.3.3, scipy 1.18.1, statsforecast 2.1.1, LightGBM 4.7.0, torch 2.15.0, chronos-forecasting 3.0.0.

Seeds: subsample seed 0; `ForecastConfig.seed` 0 (1,000 paths); LightGBM seed 0 (seeds 1 and 2 for the variance check); bootstrap seed 0.

Every run used `OMP_NUM_THREADS=1` and the other math-library limits in `common.LIGHT_ENV` (Chronos: 2 torch threads), under `nice -n 15`, one process at a time. From the repo root:

```bash
cd backend && uv sync --group research && source .venv/bin/activate && cd ..
export PYTHONPATH=backend/src:.
python research/data/download.py && python research/data/prepare.py && python research/eda.py
python research/data/download_models.py                       # Chronos weights, pinned digests
python research/experiments/vn1_dev.py forecast && python research/experiments/vn1_dev.py select \
  && python research/experiments/vn1_dev.py confirm             # section 5
python research/experiments/calibration.py                     # section 7 (before)
python research/experiments/foundation.py forecast --model chronos_bolt_small
python research/experiments/foundation.py forecast --model chronos_2
python research/experiments/foundation.py report               # section 6
python research/experiments/final_config.py seasonality
python research/experiments/final_config.py recalibration
python research/experiments/recalibration_diagnostic.py        # calibration/recalibration_diagnostic.json
python research/experiments/final_config.py confirm            # FROZEN_CONFIG.json
python research/experiments/vn2.py dev && python research/experiments/vn2.py freeze \
  && python research/experiments/vn2.py final                  # section 8, pre-registered
python research/experiments/online_retail.py && python research/experiments/online_retail.py --final
# final tests (backend/src at tag frozen-1.1.0)
python research/experiments/vn1_final.py frozen --scope subsample
python research/experiments/vn1_final.py frozen --scope full   # writes and scores the submission
python research/experiments/vn1_final.py candidates            # post-freeze
python research/experiments/vn1_final.py chronos --model chronos_bolt_small
python research/experiments/vn1_final.py chronos --model chronos_2
python research/experiments/vn1_final.py report                # tables, figures, final/SUMMARY.md
python research/experiments/vn2_engine110.py                   # post hoc: VN2 policy on engine 1.1.0
python research/experiments/vn2_production.py records          # post hoc: VN2 record and leakage checks
python research/experiments/vn2_production.py run              # post hoc: production configuration on VN2
python research/experiments/vn2.py summary                     # vn2/SUMMARY.md with the post-hoc sections
python research/data/raw/vn1/vn1_score.py research/results/final/vn1_phase2_submission.csv
```

`vn1_final.py frozen` refuses to run a scope twice. The final tests can no longer be run blind: their results are in the repository.

Runtimes of the final and post-hoc runs (load average 3.6-8.7):

| Run | Runtime |
|---|---|
| Frozen pipeline, subsample | 27 s |
| Frozen pipeline, all series | 154 s |
| Post-freeze AutoETS | 48 s |
| Post-freeze AutoTheta | 13 s |
| Post-freeze LightGBM, each variant | 8-11 s |
| Chronos-Bolt Small inference, 2,500 series | 1.7 s |
| Chronos-2 inference, 2,500 series | 8.5 s |
| VN2 recheck on engine 1.1.0 | 121 s |
| VN2 production configuration, official rounds / development replay | 59 s / 146 s |

Development runtimes per fold are in `vn1/DEV_SUMMARY.md` and `foundation/SUMMARY.md`.
