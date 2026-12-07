## Legally usable retail/e-commerce datasets for demand forecasting and inventory: license verification (checked 2026-12-07)
- [high] UCI Online Retail II (id 502) is licensed CC BY 4.0. It has 1,067,371 transaction lines from 2009-12-01 to 2011-12-09, a direct-download zip and unit prices, but no promotion or stock fields. :: License, quoted from the UCI page: 'This dataset is licensed under a Creative Commons Attribution 4.0 International (CC BY 4.0) license.' Redistribution is allowed with attribution. Citation: Chen, D. (2012), DOI 10.24432/C5CG6D. Donated 2019-09-20. UCI API last_updated: 2024-01-05. Retailer: a UK non-store online retailer of gift-ware, and many of its customers are wholesalers.

Download: online_retail_II.xlsx is 43.5 MB. The direct URL https://archive.ics.uci.edu/static/public/502/online+retail+ii.zip returned HTTP 200 (45,622,418 bytes, no login). The UCI API returns data_url=null, so `ucimlrepo` fetch by id is not available; use the zip.

Columns, verified in the downloaded file: the file headers are Invoice, StockCode, Description, Quantity, InvoiceDate, Price, Customer ID, Country. The UCI page instead lists InvoiceNo, UnitPrice and CustomerID. There are two sheets: 'Year 2009-2010' (525,461 rows) and 'Year 2010-2011' (541,910 rows).

My own computations on this file:
- 5,305 unique StockCodes, including non-product codes such as postage.
- 604 distinct trading days.
- 19,494 cancellation rows (Invoice starting with 'C') and 22,950 rows with negative quantity.
- 243,007 rows with no Customer ID.
- Intermittency, daily, counting positive non-cancelled quantity: median share of zero-sale trading days within each SKU's active span is 0.763 (mean 0.67). 1,861 SKUs have 100 or more selling days.

Granularity is transaction-level, so it must be aggregated to daily or weekly. There are no promotion, stock or price-list fields; the price is per line. <https://archive.ics.uci.edu/dataset/502/online+retail+ii https://archive.ics.uci.edu/api/dataset?id=502 https://archive.ics.uci.edu/static/public/502/online+retail+ii.zip>
- [high] UCI Online Retail (id 352) is licensed CC BY 4.0. It has 541,909 lines from 2010-12-01 to 2011-12-09, the same retailer and schema as Online Retail II, and can be loaded with `ucimlrepo`. :: License, quoted from the UCI page: 'This dataset is licensed under a Creative Commons Attribution 4.0 International (CC BY 4.0) license.' DOI 10.24432/C5BW33. Donated 2015-11-05. The file is 'Online Retail.xlsx', 22.6 MB.

Download: the UCI API gives data_url https://archive.ics.uci.edu/static/public/352/data.csv, so `ucimlrepo` fetch_ucirepo(id=352) should work. The static zip https://archive.ics.uci.edu/static/public/352/online+retail.zip returned HTTP 200.

The UCI page lists 8 variables but says num_features=6, which is an inconsistency on UCI's side.

Inference, not verified: its period equals the 'Year 2010-2011' sheet of Online Retail II (541,910 rows there vs 541,909 here). Use Online Retail II instead, since it is a superset of this period. <https://archive.ics.uci.edu/dataset/352/online+retail https://archive.ics.uci.edu/api/dataset?id=352>
- [medium] M5 (Walmart) data is governed by the Kaggle competition rules: non-commercial use only, including academic research and education, and no redistribution to non-participants. Neither the Mcompetitions GitHub repo nor the M5 papers give a separate license. :: Kaggle:
- The data page lists the license as 'Subject to Competition Rules'.
- The rules' Data Access and Use section allows the data 'for non-commercial purposes only, including for participating in the Competition and on Kaggle.com forums, and for academic research and education'.
- Participants must not 'transmit, duplicate, publish, redistribute or otherwise provide or make available' the data to non-participants.
- Caveat: I got this from search-engine extracts of kaggle.com/c/m5-forecasting-accuracy/rules. Kaggle pages are JavaScript-rendered and could not be fetched directly, so check the live page.

Mcompetitions/M5-methods GitHub: no LICENSE file and no data-use statement. The data is hosted on an organizer Google Drive folder (https://drive.google.com/drive/folders/1D6EWdVSaOtrP1LEFh1REjI3vej6iUS_4).

M5 Accuracy paper (Makridakis, Spiliotis, Assimakopoulos; preprint PDF): says the data was 'generously made available by Walmart' and states no license. UNIC/MOFC page: no license.

Dataset facts from the paper:
- 3,049 products in 3 categories and 7 departments, sold in 10 stores across 3 states (CA, TX, WI).
- 42,840 hierarchical series in total; 30,490 bottom-level product-store series.
- Daily, 2011-01-29 to 2016-06-19 (1,969 days). Train is days 1–1,913, validation 1,914–1,941, test 1,942–1,969.
- Weekly store-level selling prices, SNAP (food-aid payment) days used as promotion proxies, and calendar events.
- 'Many of the competition's series are characterized by intermittency.' No stock or inventory data.

Redistributions have no authoritative license:
- Nixtla's datasetsforecast downloads https://github.com/Nixtla/m5-forecasts/raw/main/datasets/m5.zip; that repo has no LICENSE and is archived.
- Zenodo record 12636070 (2024-07-03) is labelled cc-by-4.0 with creator 'Kaggle', uploaded by a third party.

Public-repo use: a download script that calls the Kaggle API with each user's own credentials, after they accept the rules, does not redistribute the data. Kaggle CLI docs note a 403 until rules are accepted at kaggle.com/c/<name>/rules. Do not commit raw data or files that reconstruct it. Use in a commercial product is not covered by 'non-commercial' (inference). <https://www.kaggle.com/c/m5-forecasting-accuracy/rules https://www.kaggle.com/competitions/m5-forecasting-accuracy/data https://github.com/Mcompetitions/M5-methods https://statmodeling.stat.columbia.edu/wp-content/uploads/2021/10/M5_accuracy_competition.pdf https://www.unic.ac.cy/iff/research/forecasting/m-competitions/m5/ https://nixtlaverse.nixtla.io/datasetsforecast/m5.html.md https://github.com/Nixtla/m5-forecasts https://zenodo.org/api/records/12636070 https://github.com/WISEPLAT/kaggle-api https://condor.depaul.edu/ntomuro/courses/578/2024spring/assign/hw7-2024spring/Colab_with_Kaggle.pdf>
- [high] The VN1 Forecasting Accuracy Challenge (2024) data has been officially released under CC BY 4.0, with code under MIT. It is 15,053 weekly product-warehouse series from July 2020 to April 2024, with weekly prices, and has no login. :: License:
- The SupChains/VN1 README says: 'The data, the forecasts and the documentation are under Creative Commons Attribution 4.0' and 'The code (vn1_score.py, vn1_benchmarks.py) is under the MIT license.'
- The LICENSE-DATA file is the CC BY 4.0 legal code.
- The Zenodo record (license cc-by-4.0) was published 2026-10-09 by Nicolas Vandeput (SupChains), DOI 10.5281/zenodo.23265413. The VN1-v1.0.1.zip file is 9,066,931 bytes.
- The GitHub repo was created 2026-10-09.
- supchains.com says: 'The data is free to use. When you use it, please cite the competition.'
- The original DataSource.ai page has no data license, only a citation request.
- Flieber provided the data. I found no separate statement from Flieber; the CC BY release comes from the organizer.

Data:
- 46 clients (e-vendors), 328 warehouses and 11,171 products; anonymized integer IDs; wide CSV with one column per week, labelled by its Monday date.
- Phase 0 sales: 170 weeks, 2020-07-06 to 2023-10-02. Phase 1: 13 weeks to 2024-01-01. Phase 2: 13 weeks to 2024-04-01.
- Weekly transaction-based prices exist only for Phases 0 and 1.
- Stockout weeks are not marked and look like zero demand. Only products that never stocked out in the evaluation period were kept.
- Competition ran 12 Sep–17 Oct 2024.

My computation on Phase 0: median share of zero weeks after a series' first sale is 0.533. 67.3% of series have ADI (average weeks between sales) above 1.32, the usual intermittency cutoff.

Download: git clone or the GitHub archive zip (verified), the Zenodo file, or the zip on supchains.com. <https://github.com/SupChains/VN1 https://raw.githubusercontent.com/SupChains/VN1/main/LICENSE-DATA https://api.github.com/repos/SupChains/VN1 https://zenodo.org/api/records/23265103 https://supchains.com/vn1-forecasting-competition/ https://www.datasource.ai/en/home/data-science-competitions-for-startups/phase-2-vn1-forecasting-accuracy-challenge/description>
- [high] In the Monash Forecasting Repository the only retail/sales datasets are Car Parts and Dominick, both CC BY 4.0 on Zenodo. M5, Favorita and Rossmann are not in Monash. :: forecastingdata.org lists Car Parts (Sales; 2,674 series; length 51; with and without missing values) and Dominick (Sales; 115,704 weekly series; lengths 28–393). No M5, Favorita or Rossmann. The site also says: 'All datasets are intended to use only for research purpose.'

Car Parts:
- Zenodo 4656022 (with missing) and 4656021 (without missing; missing values replaced by zeros). Both cc-by-4.0, published 2020-08-21, about 39.6 KB each.
- '2674 intermittent monthly time series that represent car parts sales from January 1998 to March 2002', extracted from the R expsmooth package (CRAN license GPL-3, v2.4.0, 2026-11-22).
- Direct URL https://zenodo.org/api/records/4656021/files/car_parts_dataset_without_missing_values.zip/content returned HTTP 200.
- Monthly only; no prices, promotions or stock.

Dominick:
- Zenodo 4654802, cc-by-4.0, published 2020-08-27, dominick_dataset.zip 12.3 MB.
- '115704 weekly time series representing the profit of individual stock keeping units'. The target is profit, not units.
- The original source restricts use (see the Dominick finding).

Monash paper (arXiv 2105.06643): no per-dataset license statement. Files use the .tsf format, with loaders in github.com/rakshitha123/TSForecasting. <https://forecastingdata.org/ https://zenodo.org/api/records/4656022 https://zenodo.org/api/records/4656021 https://zenodo.org/api/records/4654802 https://cran.r-project.org/web/packages/expsmooth/index.html https://arxiv.org/abs/2105.06643 https://github.com/rakshitha123/TSForecasting>
- [high] The original Dominick's Finer Foods data (Kilts Center, Chicago Booth) is for academic research only and requires attribution. This conflicts with the CC BY 4.0 label on Monash's derived copy. :: Kilts Center page: 'These data are for academic research purposes only.' Users must acknowledge the Kilts Center in their working papers and publications.

Contents: a 100-store chain; store-level data on more than 3,500 UPCs; from a 1989–1994 partnership; weekly movement files with price, units, profit margin and deal codes; 29 categories; SAS and CSV zips. Free to download, but terms apply.

Implication (inference): treat the Monash Dominick copy as academic-only, whatever its Zenodo license tag says. <https://www.chicagobooth.edu/research/kilts/datasets/dominicks https://zenodo.org/api/records/4654802>
- [medium] Hierarchical Sales Data (Italian grocery pasta, UCI id 611) is CC BY 4.0 on UCI. It has 118 daily SKU series from 2014-01-01 to 2018-12-31 with promotion flags. :: UCI: 'licensed under a Creative Commons Attribution 4.0 International (CC BY 4.0) license'. Donated 2021-07-02. 1,798 instances and 237 features: 118 QTY_B?_? columns plus 118 PROMO_B?_? binary flags, covering 4 brands. Authors: Mancuso, Piccialli, Sudoso.

Download: the UCI page shows 0 bytes and the UCI static zip URL returned 404. The DOI 10.17632/njdkntcpc9.1 resolves to Mendeley Data. Mendeley was unreachable from here, so the license on Mendeley itself is UNVERIFIED.

The dataset is also included in GIFT-Eval and fev-bench as 'Hierarchical Sales' (118 series; daily median length 1,825). No prices or stock. <https://archive.ics.uci.edu/dataset/611/hierarchical+sales+data https://data.mendeley.com/datasets/s8dgbs3rng https://arxiv.org/html/2509.26468v2>
- [medium] FreshRetailNet-50K (Dingdong) is CC BY 4.0. It has 50,000 hourly store-product series with hourly stock status and stockout annotations, the strongest open dataset found for inventory and censored demand. :: arXiv 2505.16319 (v6, 2026-11-20) says 'Released under CC-BY-4.0'. The HF card (Dingdong-Inc/FreshRetailNet-50K) is tagged cc-by-4.0; per search snippets, the v1.0 commit changed it from apache-2.0.

Contents:
- 898 stores in 18 Chinese cities; 863 perishable SKUs; 50,000 series of 90 days, 'March to June 2024'.
- Hourly sales and hourly stock status, with stockout annotations; the card mentions about 20% stockout data.
- Discount-rate ranges, holidays, and daily temperature and precipitation.
- Store IDs are encrypted and personal data pseudonymized.
- About 4.5M training and 350K evaluation rows (card, via search snippet).

Download: Hugging Face (parquet via the `datasets` library). Baseline code: github.com/Dingdong-Inc/frn-50k-baseline.

Caveat: huggingface.co timed out from this network, so card details come from search extracts plus arXiv. Exact dates beyond 'March to June 2024' and zero-rate statistics are UNVERIFIED. <https://arxiv.org/abs/2505.16319 https://arxiv.org/html/2505.16319v6 https://huggingface.co/datasets/Dingdong-Inc/FreshRetailNet-50K https://huggingface.co/datasets/Dingdong-Inc/FreshRetailNet-50K/commit/01a4be637d72261d180f14a96c3c1aec8c0c1e1e>
- [medium] Corporación Favorita (Kaggle 2017-18 and the 'Store Sales' getting-started competition): data is 'Subject to Competition Rules'. The exact data-use clause is UNVERIFIED, and the 2018 winners had to sign License and Non-Disclosure Terms. :: Kaggle pages (search extracts):
- Data files are subject to Competition Rules, which must be accepted before download.
- Training data omits rows where unit sales were zero.
- Winners had to sign 'License and Non-Disclosure Terms' per Ecuadorian law.
- The exact rules text could not be retrieved because the pages are JavaScript-rendered.

Data (Bojer & Meldgaard, arXiv 2009.07701):
- Daily unit sales by product and store; about 210k series; 1,684 daily observations; 55 months.
- 54 stores and 3,901 products.
- Promotion indicators, holidays and oil prices. No prices or stock.
- The range 2013-01-01 to 2017-08-15 is derived, not stated.

The 'Store Sales' version (fev-bench): 1,579 daily series, median length 1,688, sales by product family. <https://www.kaggle.com/c/favorita-grocery-sales-forecasting https://www.kaggle.com/c/favorita-grocery-sales-forecasting/data https://www.kaggle.com/competitions/store-sales-time-series-forecasting https://arxiv.org/pdf/2009.07701 https://arxiv.org/html/2509.26468v2>
- [medium] Rossmann Store Sales (Kaggle 2015) is governed by the competition rules; the exact clause is UNVERIFIED. The data is store-level daily dollar sales, not SKU-level. :: Data (Bojer & Meldgaard):
- Daily dollar sales by store; 1,115 stores; 942 daily observations; forecast horizon 1–48 days.
- Store metadata, promotion indicators and holidays.

Training columns (fastai notebook): Store, DayOfWeek, Date, Sales, Customers, Open, Promo, StateHoliday, SchoolHoliday; 1,017,209 rows. The test period runs 2015-08-01 to 2015-09-17, so training ends 2015-07-31. A start date of 2013-01-01 is derived from the 942 days, not stated.

No prices, SKU or stock. A Kaggle search returned the rules for a course copy (cs3244), not the official rules text. <https://www.kaggle.com/competitions/rossmann-store-sales/overview https://arxiv.org/pdf/2009.07701 https://raw.githubusercontent.com/fastai/fastai1/1.0.49/courses/dl1/lesson3-rossman.ipynb>
- [low] Walmart Recruiting Store Sales Forecasting (Kaggle 2014) has UNVERIFIED terms (Kaggle competition rules apply). The data is weekly dollar sales by store and department, not SKU-level. :: Data (Bojer & Meldgaard):
- 45 stores and 81 departments; 3,331 series; 143 weekly observations; horizon 1–39 weeks.
- Holidays, MarkDown (promotion) indicators, temperature, fuel price, CPI and unemployment.

fev-bench uses 2,936 weekly series. The date range 2010-02-05 to 2012-10-26 comes from a secondary source (a Montana State thesis, via search).

No search or fetch returned the official rules or license text. <https://www.kaggle.com/competitions/walmart-recruiting-store-sales-forecasting https://arxiv.org/pdf/2009.07701 https://arxiv.org/html/2509.26468v2>
- [medium] Rohlik (Kaggle 2024) is effectively unusable outside the competition: the Orders challenge rules restrict data to the competition's purpose and duration and forbid redistribution. The Sales v2 rules are UNVERIFIED. :: Orders challenge rules (search extracts):
- Use the data 'solely for the purpose and duration of the Competition'.
- Participants agree not to 'transmit, duplicate, publish, redistribute' it.
- Participation does not grant a license.
- Data page: 'Subject to Competition Rules'.

Rohlik Sales v2 (fev-bench): 5,390 daily and 5,243 weekly series, with 13 known covariates. <https://www.kaggle.com/competitions/rohlik-orders-forecasting-challenge/rules https://www.kaggle.com/competitions/rohlik-sales-forecasting-challenge-v2/rules https://arxiv.org/html/2509.26468v2>
- [medium] Iowa Liquor Sales (State of Iowa open data) is CC BY 4.0. It has 35.5M store × item × date purchase records from January 2012 to November 2026, updated monthly, with a no-login CSV/JSON API. :: data.iowa.gov catalog entry 1051 lists license 'CC BY (Creative Commons Attribution 4.0)', audience Public, updated monthly, coverage 2012-01-03 to 2026-11-30, 35,501,592 rows, last updated 2026-12-06. data.gov gives the license as https://creativecommons.org/licenses/by/4.0/.

Downloads: https://idh-be.iowa.gov/api/v1/datasets/1051/rows.csv (and rows.json, columns.json).

Caveats:
- These are Class E licensees' (stores') purchases from the state, by product and date: a wholesale proxy for retail demand, not point-of-sale data.
- An older data.gov harvest (search snippet) labelled the predecessor m3tr-qhgy as CC0, so the label has changed over time.
- The column list on the new platform was not verified; price fields are UNVERIFIED. <https://data.iowa.gov/catalog/dataset/1051 https://catalog.data.gov/dataset/iowa-liquor-sales-january-2012-current>
- [low] Zenodo 'Retail Transactions and Stocks Data' (record 19784493) is CC BY 4.0 and has daily store × SKU sales with on-hand stock, receipt dates and discounts. Its provenance is unclear. :: Zenodo metadata: license cc-by-4.0; creator 'Smith, Jimmy' with no affiliation; publication date 2024-03-28 (the record itself was created 2026-04-26); files sales_txn.csv (104.8 MB) and sales_txn.parquet (8.0 MB).

Verified by inspecting the parquet:
- 491,857 rows; TXN_DT from 2023-12-31 to 2026-04-20.
- 29 stores, 338 SKUs, 851 store-SKU pairs; all apparel and footwear.
- Columns include QTY_SOLD, SALES_AMT, COGS, DSC_AMT, DISCOUNT_PCT, QTY_ON_HAND, STOCK_UNIT_COST_PRICE, STOCK_UNIT_SELLING_PRICE, STOCK_STATUS, LAST_RCPT_DT, DAYS_SINCE_RECEIPT, IS_PHASING_OUT and IS_AUDIT_ANOMALY.
- Only 5.8% of rows have QTY_SOLD > 0.

No statement says whether the data is real or synthetic, and the publication date precedes the data's end date, so authenticity is UNVERIFIED. Suitable for inventory pipeline demos, not as evidence of real-world accuracy. <https://zenodo.org/api/records/19784493 https://zenodo.org/records/19784493>
- [medium] Aggregators that rehost Kaggle-derived retail data do not provide a clean license chain: Chronos, LOTSA, GIFT-Eval, fev-bench, Nixtla and third-party Zenodo mirrors. :: - autogluon/chronos_datasets includes m5 and dominick; the HF license field shows 'other' (search snippets). The card's per-dataset text is UNVERIFIED because HF was unreachable.
- fev-bench (arXiv 2509.26468 v2, 2026-02-03) includes M5, Favorita, Rossmann, Walmart and Rohlik, cites the Kaggle competitions as sources, and gives no per-dataset license.
- GIFT-Eval repo: Apache-2.0 code; 'intended for research purposes only'.
- LOTSA: Apache 2.0 is claimed only by a third-party model card; UNVERIFIED.

Inference: rehosting does not relicense data that is under Kaggle competition rules. <https://huggingface.co/datasets/autogluon/chronos_datasets https://arxiv.org/html/2509.26468v2 https://github.com/SalesforceAIResearch/gift-eval https://huggingface.co/datasets/Salesforce/lotsa_data https://huggingface.co/FacultyAI/moirai-small/blob/main/README.md>
- [low] Other candidates checked whose licenses could not be verified from a primary source: Olist, dunnhumby, French bakery and Kaggle pharma sales. :: - Olist Brazilian e-commerce (Kaggle olistbr/brazilian-ecommerce): CC BY-NC-SA 4.0 according to a secondary course page only (UNVERIFIED); about 100k orders 2016–2018; non-commercial if correct.
- dunnhumby Source Files (Breakfast at the Frat: 156 weeks with base and shelf price plus display and promotion; Let's Get Sort-of-Real: 117 weeks, about 760 stores, about 5,000 products): terms page not retrieved (UNVERIFIED).
- Kaggle 'french-bakery-daily-sales' and 'pharma-sales-data': license UNVERIFIED.
- 'Variations of Food Prices in Italian Supermarkets' (Zenodo 14927602, CC BY 4.0, 2025-02-25): prices only, no sales. Usable for price covariates. <https://scripts-and-tables.github.io/daa/data/ https://www.dunnhumby.com/source-files/ https://zenodo.org/api/records/14927602>
REC: Which datasets to use:

1. **Datasets that can go in a public repo or product (CC BY 4.0; redistribution and commercial use allowed with attribution):**
   - UCI Online Retail II (e-commerce transactions with prices; direct zip).
   - VN1 (15,053 weekly multi-SKU series with prices, intermittent; GitHub and Zenodo).
   - FreshRetailNet-50K (hourly sales with stock status and stockout labels; best for inventory and censored-demand work).
   - UCI Hierarchical Sales (daily pasta SKUs with promotion flags).
   - Monash Car Parts (intermittent, monthly).
   - Iowa Liquor Sales (very large; note it is a wholesale-purchase proxy).
   - Even so, prefer download scripts that check file hashes over committing data, and add a NOTICE/ATTRIBUTION file with the citations.

2. **M5, Favorita (both versions), Rossmann, Walmart Recruiting and Rohlik:**
   - Use them only as optional research benchmarks.
   - Load them through a script that calls the Kaggle API with each user's own credentials after they accept the rules.
   - Never commit the raw data or derived files that reconstruct it.
   - Do not use them in commercial demos or hosted products: M5's rules allow non-commercial use including academic research only, and Rohlik's allow use for the competition only.
   - Do not treat third-party mirrors (Nixtla m5.zip, Zenodo 12636070 labelled CC BY, LOTSA, chronos_datasets) as relicensed.

3. **Dominick (including Monash's copy):** academic research only, per the Kilts Center, despite the CC BY tag on Zenodo.

4. **Zenodo 19784493:** provenance is unclear (real or synthetic not stated), so use it only for inventory feature and plumbing tests.

5. **Before release, a human should re-check items I could not read directly:**
   - Kaggle rules pages, which are JavaScript-rendered; what I have came from search extracts.
   - The Hugging Face cards (FreshRetailNet, chronos_datasets), which timed out from this network.
   - Mendeley's license for Hierarchical Sales, which was unreachable.
   - dunnhumby and Olist terms.

6. **Evaluation caveats for inventory work:** VN1 and M5 do not mark stockouts, so zeros there mix no demand with no stock. Only FreshRetailNet-50K and Zenodo 19784493 carry stock information.
