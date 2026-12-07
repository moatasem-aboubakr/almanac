# Exploratory data analysis

Every number below comes from `research/results/eda/summary.json`, written by `research/eda.py` from the
panels that `research/data/prepare.py` builds, or from the prepare.py log. Figures are in
`research/results/eda/`. Panels are regular weekly panels: each series runs from its first sale to the
last week, with zeros in between.

| | VN1 (phases 0+1) | VN2 (before round 1) | Online Retail II (cleaned) |
|---|---|---|---|
| Series | 15,053 | 599 | 4,685 |
| Weeks, range | 183, 2020-07-06 to 2024-01-01 | 157, 2021-04-12 to 2024-04-08 | 104, 2009-12-07 to 2011-11-28 |
| Zero weeks (pooled) | 50.0% | 38.5% | 53.2% |
| Zero-week share per series, median | 56.1% | 42.9% | 51.0% |
| Smooth / erratic / intermittent / lumpy / short | 2,446 / 2,204 / 6,011 / 3,471 / 921 | 69 / 43 / 301 / 186 / 0 | 223 / 1,282 / 461 / 2,515 / 204 |
| Intermittent or lumpy | 63.0% | 81.3% | 63.5% |
| History, weeks: p10 / median / p90 | 28 / 111 / 183 | 106.8 / 156 / 157 | 30 / 104 / 104 |
| Series with 104+ weeks | 7,954 (52.8%) | 555 (92.7%) | 2,352 (50.2%) |
| Units sold by the top 1% / 10% of series | 42.7% / 84.0% | 21.2% / 60.4% | 18.2% / 60.2% |
| Share of series selling 80% of units | 7.9% | 33.9% | 22.5% |
| Yearly correlation of the total | 0.778 | 0.902 | 0.667 |
| Yearly correlation per series (p25 / median / p75) | -0.066 / 0.057 / 0.266 | 0.026 / 0.176 / 0.341 | -0.052 / 0.035 / 0.199 |

Classes come from `engine.classify` with `min_history` = 8 weeks (ADI 1.32, CV² 0.49). "Yearly correlation"
is the Pearson correlation of the last 52 weeks with the 52 before them (total: all series; series: those
with 104+ weeks).

## What it implies for modelling

1. **Intermittent demand is the norm.** About half of all weeks are zero in VN1 and Online Retail II, and
   63-81% of series are intermittent or lumpy. Percentage errors are undefined for most series, so
   evaluation needs scaled errors (MASE, RMSSE) and probabilistic scores, and the candidate set must include
   intermittent-demand methods (Croston SBA, TSB, ADIDA, IMAPA) next to ETS and Theta. Inventory decisions
   should come from quantiles or sample paths, not from a mean.
2. **Volume is very concentrated in VN1.** The top 1% of series sell 42.7% of the units and 7.9% of
   series sell 80%. The VN1 competition score, (Σ|e| + |Σe|) / Σy, is therefore decided by a few hundred
   high-volume series; scale-free metrics must be reported alongside it so that the long tail is not ignored.
   VN2 (33.9% of series for 80% of units) and Online Retail II (22.5%) are less extreme.
3. **Seasonality is visible in totals, not in single series.** Totals repeat their yearly shape (0.667 to
   0.902), but the median series correlates with its own previous year at only 0.035 to 0.176. Per-series
   seasonal models will mostly fit noise; seasonality should be pooled: week-of-year features in the global
   LightGBM model, or seasonal factors shared across series, as the VN2 benchmark does. Online Retail II has
   exactly 104 weeks, so at every backtest origin a 52-week seasonal model has less than two seasons.
4. **History length varies a lot.** Nearly half of the VN1 (47.2%) and Online Retail II (49.8%) series
   have less than two years of history, and 10% have 28-30 weeks or fewer; 921 VN1 and 204 Online Retail II
   series are `short`. Seasonal AutoETS needs two seasons, so it is unavailable for about half the series;
   this favours a global model trained across series over per-series fits.
5. **Censored demand matters in VN2.** 4.6% of VN2 weeks end out of stock, 12.0% of its zero weeks are out
   of stock, and 446 of 599 series ran out at least once. Those weeks understate demand and must be masked
   or down-weighted in training and in residual pools. VN1 has the same problem without flags (its README
   says stockouts look like zero demand), so VN1 zeros mix no demand with no stock.
6. **Prices are available for VN1 and Online Retail II, not VN2.** In VN1, 99.3% of selling weeks have a
   price (Online Retail II: all); 5,605 weeks that sold at a price of zero were set to missing by
   prepare.py.

## Online Retail II: what cleaning changes

Loading: the two sheets overlap on 2010-12-01..09; prepare.py removes the 22,523 rows (1,088 invoices) of
the earlier sheet that the later sheet repeats, leaving 1,044,848 lines. Cleaning by `engine.cleaning`
(`cleaning_report.json`):

| Rule | Lines |
|---|---|
| Missing sku, timestamp or quantity, or zero quantity | 0 |
| Exact duplicates | 11,814 |
| Codes merged with a case variant (kept, renamed) | 3,201 |
| Non-product codes (defaults plus M, D, S, B, DOT, C2, C3, CRUK, PADS) | 5,820 |
| Missing or non-positive unit price | 5,962 |
| Returns and cancellations netted against an earlier sale | 13,972 |
| Returns and cancellations without a match (dropped) | 3,942 |
| Sale lines fully cancelled by netting | 5,242 |
| Lines flagged as quantity outliers (kept) | 556 |

Netting removed 423,478 units from earlier sales and dropped 44,261 units of unmatched negative lines;
10,764,263 units of daily demand remain. Cleaning took 4.2 s for the 1,044,848 lines (reading the xlsx took
79.8 s).

Against the naive variant (only negative-quantity and cancelled lines dropped), the cleaned weekly panel has
271 fewer series (4,685 against 4,956: postage, fees, vouchers and case variants), 637,560 fewer units
(the naive panel has 6.1% more) and 204 short series instead of 295. The class mix barely moves (63.5%
against 63.6% intermittent or lumpy). Both weekly totals show near-zero weeks at each Christmas closure.
Whether netting improves forecasts and inventory decisions is a question for the research phase, which can
now compare `weekly.parquet` with `weekly_naive.parquet`.
