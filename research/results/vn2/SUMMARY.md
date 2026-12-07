# VN2 decision quality (H5)

Written by `research/experiments/vn2.py`. All 599 Store x Product series (no subsample).
Policy: `engine.pipeline.forecast` (horizon 3, 1,000 sample paths, seed 0) then
`engine.inventory.recommend` with `StockPosition(lost_sales=True, lead_time=2, review_period=1)`,
on hand = End Inventory, on order = In Transit W+1 (week 1) and W+2 (week 2).

## H5 verdict: holds

Frozen configuration `interim-sales-pooled-cost`, played through `vn2_play.play` and
scored by `vn2_simulate`: **official score 4,056.4 EUR** (weeks 3-8),
against the benchmark's 4,334.0 (reproduced: 4,334.0).
Leaderboard: 1st 3,763.2, 5th 3,824.4, benchmark 26th.
Setup (weeks 1-2, the same for every policy): 913.8.
Paired difference frozen minus benchmark over series (weeks 3-8, EUR, total): -277.6 [-419.7, -159.6].

Official weekly costs (EUR):

| Week | Almanac holding | Almanac shortage | Almanac cost | Bench. holding | Bench. shortage |
|---|---|---|---|---|---|
| 1 (setup) | 158.6 | 222.0 | 380.6 | 158.6 | 222.0 |
| 2 (setup) | 204.2 | 329.0 | 533.2 | 204.2 | 329.0 |
| 3 | 535.0 | 139.0 | 674.0 | 637.8 | 147.0 |
| 4 | 617.2 | 246.0 | 863.2 | 573.4 | 342.0 |
| 5 | 504.6 | 266.0 | 770.6 | 478.2 | 255.0 |
| 6 | 448.8 | 139.0 | 587.8 | 487.2 | 116.0 |
| 7 | 472.8 | 90.0 | 562.8 | 487.0 | 117.0 |
| 8 | 460.0 | 138.0 | 598.0 | 592.4 | 101.0 |

Fill rate weeks 3-8: Almanac 0.903, benchmark 0.897.
Units ordered per round: Almanac [3481, 2486, 945, 1012, 1549, 1304], benchmark [3987, 1657, 1043, 1359, 1401, 1932].

![weekly costs](final_weekly.png)

### Every candidate on the official rounds (post-freeze, never used for any choice)

| Candidate | Official score | Minus benchmark, paired [95% CI] | Fill rate |
|---|---|---|---|
| vn1-sales-pooled-cost | 4,041.4 | -292.6 [-429.8, -173.2] | 0.898 |
| vn1-impute-none-cost | 4,045.8 | -288.2 [-792.8, 193.6] | 0.799 |
| interim-sales-pooled-cost | 4,056.4 | -277.6 [-419.7, -159.6] | 0.903 |
| vn1-impute-none-fractile | 4,069.2 | -264.8 [-756.8, 214.7] | 0.824 |
| vn1-impute-pooled-cost | 4,071.6 | -262.4 [-391.4, -141.4] | 0.895 |
| vn1-sales-none-cost | 4,073.0 | -261.0 [-769.8, 243.1] | 0.802 |
| interim-impute-pooled-cost | 4,083.8 | -250.2 [-385.8, -104.8] | 0.898 |
| vn1-sales-none-fractile | 4,111.0 | -223.0 [-718.2, 264.0] | 0.827 |
| vn1-sales-pooled-fractile | 4,212.8 | -121.2 [-260.4, 3.4] | 0.919 |
| interim-sales-pooled-fractile | 4,242.6 | -91.4 [-235.8, 38.8] | 0.922 |
| interim-impute-pooled-fractile | 4,267.2 | -66.8 [-210.0, 73.2] | 0.916 |
| vn1-impute-pooled-fractile | 4,274.8 | -59.2 [-190.4, 73.4] | 0.913 |

## Reading the results

- Pooled seasonality is the factor that matters on development: vn1-sales-pooled-cost minus vn1-sales-none-cost = -13,234.0 [-18,515.0, -9,201.1] EUR. Without it the recipe misses the November-December peaks and the 3-step residual pools replay peak errors in January, so stock piles up (average end stock 6,006 units against 3,650).
- The cost method beats the critical-fractile quantile in every pairing, e.g. interim-sales-pooled-cost minus interim-sales-pooled-fractile = -931.6 [-1,018.2, -854.8] EUR.
- With pooled seasonality neither the censoring treatment nor the recipe changes development cost reliably: impute minus sales (vn1, cost) = -104.4 [-417.8, 185.5] EUR; VN1 minus interim recipe (sales, cost) = 227.8 [-210.7, 646.4] EUR. The choice among the four pooled cost candidates is close to a tie; the rule took the lowest point estimate. Imputation helps only without seasonality: vn1-impute-none-cost minus vn1-sales-none-cost = -929.8 [-1,876.2, -236.0] EUR. Only 1.1% of the development series-weeks are flagged out of stock (4.6% of all history to 2024-04-08), which limits what a censoring treatment can change.
- On development the frozen policy is not reliably better than the benchmark: interim-sales-pooled-cost minus benchmark = -264.2 [-819.3, 377.3] EUR over 24 weeks.
- On the six official rounds it is: -277.6 [-419.7, -159.6] EUR, a score of 4,056.4 against 4,334.0, still 232.0 EUR above 5th place. The test weeks (mid-April to early June) hold no peak like November-December, a plausible (untested) reason why even the variants without seasonality beat the benchmark there (post-freeze table).
- Caveats: the development initial state is constructed (13-week mean sales times the official initial state's ratios); development demand is recorded sales, which understate demand in the flagged weeks exactly as the official simulator does; one development window of 24 scored weeks.

## Development replay (all choices made here)

Development replay of 26 weeks (2023-10-16 to 2024-04-08), orders 1..24, scored weeks 3..26, all 599 series, official play_week arithmetic, demand = recorded sales.
Initial state at dev week 0 (units): {'End Inventory': 2577, 'In Transit W+1': 0, 'In Transit W+2': 1950}.
Selection rule (fixed before the replay): lowest total development cost among the 12 engine candidates. Selected: `interim-sales-pooled-cost`.

| Candidate | Cost weeks 3-26 [95% CI] | Holding | Shortage | Fill rate | Avg end stock |
|---|---|---|---|---|---|
| interim-sales-pooled-cost | 24,010.2 [19,869.6, 28,953.2] | 17,450.2 | 6,560.0 | 0.870 | 3,635 |
| vn1-impute-pooled-cost | 24,133.6 [19,885.1, 29,153.3] | 17,819.6 | 6,314.0 | 0.874 | 3,712 |
| interim-impute-pooled-cost | 24,163.8 [19,955.6, 29,221.0] | 18,068.8 | 6,095.0 | 0.879 | 3,764 |
| vn1-sales-pooled-cost | 24,238.0 [20,104.9, 29,214.0] | 17,519.0 | 6,719.0 | 0.866 | 3,650 |
| interim-sales-pooled-fractile | 24,941.8 [20,841.9, 29,897.9] | 19,121.8 | 5,820.0 | 0.884 | 3,984 |
| interim-impute-pooled-fractile | 25,114.2 [20,930.1, 30,211.2] | 19,712.2 | 5,402.0 | 0.893 | 4,107 |
| vn1-impute-pooled-fractile | 25,130.4 [20,872.2, 30,127.1] | 19,540.4 | 5,590.0 | 0.889 | 4,071 |
| vn1-sales-pooled-fractile | 25,202.8 [21,027.5, 30,153.5] | 19,206.8 | 5,996.0 | 0.881 | 4,001 |
| vn1-impute-none-cost | 36,542.2 [28,987.6, 45,959.8] | 28,269.2 | 8,273.0 | 0.836 | 5,889 |
| vn1-sales-none-cost | 37,472.0 [29,492.2, 47,249.8] | 28,827.0 | 8,645.0 | 0.828 | 6,006 |
| vn1-impute-none-fractile | 37,662.8 [30,099.3, 47,185.6] | 30,042.8 | 7,620.0 | 0.848 | 6,259 |
| vn1-sales-none-fractile | 38,469.8 [30,479.9, 48,290.3] | 30,530.8 | 7,939.0 | 0.842 | 6,361 |
| benchmark | 24,274.4 [20,234.3, 29,195.0] | 17,634.4 | 6,640.0 | 0.868 | 3,674 |

Benchmark policy on the same replay: 24,274.4.

Paired differences (total EUR over weeks 3-26, 95% paired bootstrap interval over series):

| Comparison | Difference [95% CI] |
|---|---|
| vn1-sales-none-cost minus vn1-sales-none-fractile | -997.8 [-1,097.8, -896.4] |
| vn1-sales-none-cost minus benchmark | 13,197.6 [8,958.6, 18,664.2] |
| vn1-sales-none-fractile minus benchmark | 14,195.4 [9,966.9, 19,693.2] |
| vn1-sales-pooled-cost minus vn1-sales-pooled-fractile | -964.8 [-1,041.8, -886.8] |
| vn1-sales-pooled-cost minus vn1-sales-none-cost | -13,234.0 [-18,515.0, -9,201.1] |
| vn1-sales-pooled-cost minus interim-sales-pooled-cost | 227.8 [-210.7, 646.4] |
| vn1-sales-pooled-cost minus benchmark | -36.4 [-527.3, 595.1] |
| vn1-sales-pooled-fractile minus vn1-sales-none-fractile | -13,267.0 [-18,573.9, -9,220.9] |
| vn1-sales-pooled-fractile minus interim-sales-pooled-fractile | 261.0 [-165.0, 661.1] |
| vn1-sales-pooled-fractile minus benchmark | 928.4 [452.3, 1,525.3] |
| vn1-impute-none-cost minus vn1-impute-none-fractile | -1,120.6 [-1,212.2, -1,018.6] |
| vn1-impute-none-cost minus vn1-sales-none-cost | -929.8 [-1,876.2, -236.0] |
| vn1-impute-none-cost minus benchmark | 12,267.8 [8,545.8, 17,190.3] |
| vn1-impute-none-fractile minus vn1-sales-none-fractile | -807.0 [-1,629.4, -143.2] |
| vn1-impute-none-fractile minus benchmark | 13,388.4 [9,677.1, 18,329.5] |
| vn1-impute-pooled-cost minus vn1-impute-pooled-fractile | -996.8 [-1,077.8, -914.4] |
| vn1-impute-pooled-cost minus vn1-sales-pooled-cost | -104.4 [-417.8, 185.5] |
| vn1-impute-pooled-cost minus vn1-impute-none-cost | -12,408.6 [-17,087.0, -8,900.2] |
| vn1-impute-pooled-cost minus interim-impute-pooled-cost | -30.2 [-345.4, 275.8] |
| vn1-impute-pooled-cost minus benchmark | -140.8 [-661.4, 453.2] |
| vn1-impute-pooled-fractile minus vn1-sales-pooled-fractile | -72.4 [-381.0, 205.9] |
| vn1-impute-pooled-fractile minus vn1-impute-none-fractile | -12,532.4 [-17,251.2, -9,002.1] |
| vn1-impute-pooled-fractile minus interim-impute-pooled-fractile | 16.2 [-317.2, 339.8] |
| vn1-impute-pooled-fractile minus benchmark | 856.0 [319.1, 1,486.9] |
| interim-sales-pooled-cost minus interim-sales-pooled-fractile | -931.6 [-1,018.2, -854.8] |
| interim-sales-pooled-cost minus benchmark | -264.2 [-819.3, 377.3] |
| interim-sales-pooled-fractile minus benchmark | 667.4 [108.2, 1,324.6] |
| interim-impute-pooled-cost minus interim-impute-pooled-fractile | -950.4 [-1,036.2, -875.8] |
| interim-impute-pooled-cost minus interim-sales-pooled-cost | 153.6 [-173.9, 418.7] |
| interim-impute-pooled-cost minus benchmark | -110.6 [-729.7, 548.9] |
| interim-impute-pooled-fractile minus interim-sales-pooled-fractile | 172.4 [-146.1, 453.4] |
| interim-impute-pooled-fractile minus benchmark | 839.8 [219.4, 1,515.1] |

![dev cost](dev_cost.png)
