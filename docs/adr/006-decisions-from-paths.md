# ADR 006: Order quantities from sample paths

## Decision
Recommendations simulate each sample path week by week from on-hand stock and scheduled arrivals. With
backorders, the order raises the inventory position to the target quantile of protection-period demand.
With lost sales, unmet demand before the order arrives is lost, and the order covers the target quantile
of demand during the weeks it must cover, given the projected stock at arrival. With explicit holding and
shortage costs, the order minimizes the simulated expected cost.

## Consequences
The same code is scored against the VN2 inventory competition's official simulator, which gives an
external, money-denominated check of decision quality.
