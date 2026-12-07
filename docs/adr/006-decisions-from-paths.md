# ADR 006: Order quantities from sample paths

## Decision
Recommendations simulate each sample path week by week from on-hand stock and scheduled arrivals. With
backorders, the order raises the inventory position to the target quantile of protection-period demand.
With lost sales, unmet demand before the order arrives is lost, and the order covers the target quantile
of demand during the weeks it must cover, given the projected stock at arrival. With explicit holding and
shortage costs, the order minimizes the simulated expected cost.

The product passes a service level and never costs (`services.forecasting.build_positions`), so every
production order uses the quantile method. The cost method exists in `engine.inventory` and is used only
by research.

## Consequences
The same `engine.inventory.recommend` code is scored against the VN2 inventory competition's official
simulator, which gives an external, money-denominated check of decision quality. The VN2 numbers come from
different configurations (research/results/vn2/SUMMARY.md, "Which configuration produced which number").
All use 1,000 sample paths, lost sales, lead time 2 and review period 1. The benchmark scores 4,334.0 EUR
on the official rounds and 24,274.4 EUR on the development replay.

| VN2 number | Forecast | Ordering | Engine | Status |
|---|---|---|---|---|
| Official **4,056.4 EUR**, paired vs benchmark -277.6 [-419.7, -159.6] (`vn2/final.json`) | `interim-sales-pooled-cost`: interim recipe (AutoETS, TSB, MA13), pooled yearly seasonality applied around `forecast()`, sales as demand without in-stock flags, horizon 3 | cost method (holding 0.2, shortage 1.0) | 1.0.0 | Pre-registered H5 result; frozen on the development replay (24,010.2 EUR) |
| Official 4,057.6 EUR (`vn2/engine_1_1_0_recheck.json`) | the same frozen policy | cost method | 1.1.0 | Post hoc |
| Official **4,765.2 EUR**, paired vs benchmark +431.2 [+245.0, +636.2]; development 32,652.2 EUR, +8,377.8 [+5,317.1, +12,531.5] (`vn2/production_config_check.json`) | **the production configuration**: `forecast(panel, ForecastConfig())`, production recipe, horizon 13, no seasonality, sales as demand with the in-stock flags | quantile method, service level 1/1.2 = 0.833 (the critical fractile) | 1.1.0 | Post hoc, after the final test |
| Official 4,506.8 EUR, paired vs benchmark +172.8 [-10.0, +369.5]; development 31,692.0 EUR (same file) | the production sample paths | cost method (not offered by the product) | 1.1.0 | Post hoc comparison |

So H5 ("orders sized from these sample paths beat the benchmark") holds for the frozen research policy, not
for the configuration that ships. Run as production runs it, the engine loses to the benchmark on VN2,
reliably on both the official rounds and the development replay, and it ends the official weeks with more
stock (3,351 units a week against 2,713). On these data the policy differs from production in two ways that
matter. Pooled seasonality cut development cost by 13,234.0 [9,201.1, 18,515.0] EUR (VN1 recipe, cost
method, engine 1.0.0). The cost method is cheaper than the service-level quantile on the same paths: -258.4
[-294.6, -220.0] EUR on the official rounds with engine 1.1.0. Neither is part of the product, so the VN2
evidence does not show that production orders beat a simple benchmark.
