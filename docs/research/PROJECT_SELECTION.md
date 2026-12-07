# Project selection

Decision date: 2026-12-07. This document records why Almanac was built instead of eleven other candidates.
Every market or licensing claim carries a source; items that could not be verified from a primary source
are marked as such.

## 1. Starting point

The portfolio this project joins already shows deep-learning classification with transfer learning, a
retrieval-augmented chatbot, web scraping and data cleaning, an analytics dashboard, a team-built Flask
task-management application with tests and CI, competitive machine learning (a Kaggle bronze medal), and
professional work designing ML benchmark challenges across tabular, NLP, vision and time-series tasks.

What it does not yet show:

1. A model running inside a product, with its whole lifecycle: versioned runs, monitoring, rollback.
2. A written evaluation that would survive review: leakage-safe splits, baselines, uncertainty,
   significance, failure analysis.
3. Forecasting or uncertainty quantification, despite time-series work in the challenge-design role.
4. Turning predictions into decisions whose value is measured in money.
5. A hardened, multi-tenant system with a typed front end.

## 2. What employers ask for

Posting analyses from 2025-2026 are keyword counts with differing methods, so they are read as ranges:

- Data Scientist postings mention forecasting or time series in roughly 11-16% of roles, A/B testing in
  10-28% and MLOps in 8-18% ([realanalystjobs, Dec 2026](https://realanalystjobs.com/data-scientist-job-market);
  [InterviewStack, Dec 2026](https://interviewstack.io/blog/data-scientist-skills-companies-want-2026)).
- AI Engineer postings mention LLMs in about 66%, observability in 19% and MLOps in 18%
  ([InterviewStack, May 2026](https://dev.to/gnana_6392e836fd500a957dc/ai-engineer-skills-companies-want-in-2026-3449-posting-analysis-5f9l)).
  Foundation models appear in about half of AI-engineering postings
  ([Axial Search](https://axialsearch.com/insights/ai-engineering-jobs)).
- Hiring managers test depth on one project: trade-offs, error analysis, how the model is measured and
  monitored ([Yan and Liu, 2024](https://eugeneyan.com/writing/how-to-interview/)). Production readiness
  rubrics stress tests and monitoring across data, model and infrastructure
  ([Google, The ML Test Score](https://research.google/pubs/the-ml-test-score-a-rubric-for-ml-production-readiness-and-technical-debt-reduction/)).
- Leakage, and temporal leakage in particular, is the most documented methodological failure
  ([Kapoor and Narayanan, 2023](https://reproducible.cs.princeton.edu/)); forecasting work is expected to
  report simple baselines ([Hyndman and Athanasopoulos, FPP3 5.2](https://otexts.com/fpp3/simple-methods.html)).

## 3. Candidates

Twelve concepts were evaluated. Scores are 0-10 per criterion; the weighted total uses the weights set for
this project.

| # | Concept | Relevance (20%) | AI/ML depth (20%) | Software depth (15%) | Commercial (15%) | Originality (10%) | DS rigor (10%) | Feasibility (5%) | Results (5%) | Weighted |
|---|---|---|---|---|---|---|---|---|---|---|
| 1 | **Probabilistic demand forecasting and replenishment SaaS** | 9 | 9 | 9 | 9 | 7 | 10 | 8 | 9 | **8.85** |
| 2 | ML observability with label-free performance estimation | 7 | 9 | 8 | 7 | 8 | 9 | 7 | 8 | 7.90 |
| 3 | Entity resolution / record deduplication SaaS | 6 | 8 | 8 | 7 | 8 | 8 | 7 | 8 | 7.40 |
| 4 | Dataset audit for ML benchmarks (leakage, label noise, split validity) | 9 | 7 | 7 | 4 | 8 | 8 | 8 | 6 | 7.15 |
| 5 | Uplift modelling for retention targeting | 6 | 8 | 7 | 6 | 8 | 9 | 4 | 6 | 6.95 |
| 6 | Energy load / solar generation forecasting | 7 | 8 | 7 | 6 | 5 | 8 | 7 | 7 | 6.95 |
| 7 | Price elasticity and markdown optimization | 6 | 8 | 7 | 7 | 7 | 9 | 4 | 5 | 6.95 |
| 8 | Hybrid search with learned reranking | 7 | 8 | 8 | 6 | 4 | 7 | 6 | 7 | 6.85 |
| 9 | LLM evaluation and regression testing platform | 8 | 8 | 8 | 5 | 4 | 7 | 4 | 6 | 6.75 |
| 10 | Predictive maintenance (remaining useful life) | 6 | 7 | 7 | 6 | 4 | 7 | 7 | 6 | 6.30 |
| 11 | Invoice and receipt document intelligence | 6 | 8 | 7 | 6 | 4 | 6 | 5 | 6 | 6.30 |
| 12 | Card-transaction fraud scoring | 5 | 7 | 7 | 6 | 2 | 7 | 7 | 5 | 5.85 |

### Notes on the strongest alternatives

**ML observability (7.90).** There is a real gap: NannyML, the main open-source label-free performance
estimator, has had no release since July 2025 after [Soda acquired it](https://soda.io/blog/soda-acquires-nannyml),
and [WhyLabs stopped commercial operations](https://docs.whylabs.ai/docs/open-source-project) in 2025.
Against it: the buyers are ML teams who can use [Evidently](https://github.com/evidentlyai/evidently) for
free, the funded vendors have moved to LLM and agent observability, the natural evaluation data (American
Community Survey microdata via folktables) is under Census Bureau terms rather than an open licence, and a
reviewer needs to imagine a customer's model to see the product work.

**Entity resolution (7.40).** The Leipzig benchmarks are CC BY 4.0 and the hosted dedupe.io service
[shut down in 2023](https://dedupe.io/), but strong open tools already exist ([Splink](https://github.com/moj-analytical-services/splink),
MIT) and the work demonstrates fewer of the skills listed in section 1.

**Benchmark auditing (7.15).** The closest match to the challenge-design role, but the commercial market is
small and the product would mostly repeat what that role already demonstrates.

**Uplift modelling (6.95).** Methodologically attractive, but the usable data is non-commercial
([Criteo, CC BY-NC-SA](https://ailab.criteo.com/criteo-uplift-prediction-dataset/)) or carries no licence
(Hillstrom, X5).

**LLM evaluation (6.75).** Very relevant to AI-engineer postings, but the market is consolidating around
well-funded players ([OpenAI acquiring Promptfoo](https://openai.com/index/openai-to-acquire-promptfoo/),
[ClickHouse acquiring Langfuse](https://langfuse.com/blog/announcing-acquisition),
[Braintrust's $80M round](https://siliconangle.com/2026/02/17/braintrust-breaks-80m-series-b-funding-round-become-observability-layer-ai/)),
and judging with local models on a shared 16 GB laptop limits rigour.

**Fraud (5.85)** and **predictive maintenance (6.30)** are saturated portfolio topics with saturated
benchmarks ([Amazon Fraud Dataset Benchmark](https://github.com/amazon-science/fraud-dataset-benchmark):
AUC 0.99 on the ULB set; C-MAPSS has no stated licence on [data.nasa.gov](https://data.nasa.gov/dataset/cmapss-jet-engine-simulated-data)).

## 4. Why demand forecasting and replenishment

### The market has a gap at the small end

- Amazon Forecast [closed to new customers on 29 July 2024](https://aws.amazon.com/blogs/machine-learning/transition-your-amazon-forecast-usage-to-amazon-sagemaker-canvas/);
  its replacement, SageMaker Canvas, is a low-code ML workbench billed per hour, not a replenishment tool.
- Shopify's free Stocky app ended on 31 August 2026 (community and reseller sources; Shopify's own help
  page could not be fetched), and [Cogsy has been discontinued](https://mayple.ai/cogsy).
- The low-priced tools size safety stock as days of cover ([Prediko](https://www.prediko.io/blog/shopify-safety-stock))
  or use deterministic lead-time cover ([Inventory Planner](https://help.inventory-planner.com/en/articles/589017-replenishment)).
  Service-level or probabilistic planning starts around $900 a month (Netstock, secondary source) and
  goes up to $2,500 a month and more ([Lokad](https://www.lokad.com/inventory-optimization-as-a-service)).
- None of the vendors reviewed publishes a backtest protocol or interval coverage; claims such as
  "90%+ forecast accuracy" come without a metric definition ([Prediko](https://www.prediko.io/blog/inventory-planner-forecasting)),
  and merchants call recommendations a "black box" ([Shopify review](https://apps.shopify.com/reviews/2360203)).
- Survey evidence of the pain: 44% of inventory-holding businesses report stockouts at least monthly and
  74% run planning mainly in spreadsheets ([inFlow 2026, n=400](https://www.inflowinventory.com/blog/state-of-inventory-management-2026/));
  these are vendor surveys and may be biased.

### The data is real, open and externally benchmarked

| Dataset | Licence | Content | Role |
|---|---|---|---|
| [VN1 Forecasting Accuracy Challenge](https://github.com/SupChains/VN1) | CC BY 4.0 (data), MIT (code) | 15,053 weekly product-warehouse series from 46 e-commerce vendors, July 2020 to April 2024, with prices; official scorer and the top-5 results | Forecast accuracy against a public leaderboard |
| [VN2 Inventory Planning Challenge](https://github.com/SupChains/VN2) | CC BY 4.0 (data), MIT (code) | 599 store-product series, 157 weeks of history, in-stock flags, official lost-sales simulator and leaderboard | Replenishment decisions against a public leaderboard |
| [UCI Online Retail II](https://archive.ics.uci.edu/dataset/502/online+retail+ii) | CC BY 4.0 | 1,067,371 raw order lines of a UK online wholesaler, Dec 2009 to Dec 2011, with cancellations and data errors | End-to-end ingestion and cleaning; product demo |

M5 (Walmart) was excluded: its [competition rules](https://www.kaggle.com/c/m5-forecasting-accuracy/rules)
restrict use to non-commercial purposes and forbid redistribution, and third-party mirrors do not
relicense it.

### The problem exercises every skill in section 1

- Data engineering on messy transactions (netting cancellations, partial periods, non-product codes).
- Classical, intermittent-demand, gradient-boosted and pretrained foundation models, compared honestly.
- Uncertainty quantification and calibration, measured by coverage.
- A decision layer optimized for cost, scored by an official simulator.
- A multi-tenant SaaS with background jobs, monitoring of live forecast accuracy, and rollback.

## 5. Risks accepted

| Risk | Mitigation |
|---|---|
| Forecasting projects are common in portfolios | Differentiate on calibration, decision quality measured by a public simulator, and a production system around them |
| VN1 and VN2 do not mark all stockouts (VN1 not at all) | VN2's in-stock flags are used to treat censored weeks; the limitation is reported |
| Shared, heavily loaded laptop | CPU-friendly models; experiments sized to finish in minutes; load recorded with every timing |
| No live Shopify integration | CSV and REST ingestion share one canonical record format so a connector is additive |
