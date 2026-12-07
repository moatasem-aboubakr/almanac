# Demo dataset

`POST /api/v1/orgs/{slug}/demo` uploads these two files through the normal upload path, so the demo goes
through the same validation, cleaning and storage as a customer's files. Both files are built by
[`research/data/build_demo.py`](../../../../research/data/build_demo.py) and are reproducible byte for
byte from the source data.

## `online_retail_sales.csv.gz`: real order lines

Order lines of a UK online retailer of giftware, 1 December 2009 to 9 December 2011, from the UCI Online
Retail II dataset. The file keeps every line of the 150 product codes with the most units sold net of
cancellations, and the lines of codes that are not products (postage, bank charges, marketplace fees, test
codes, gift vouchers). Cancellations, duplicated lines and zero-price lines are kept as the retailer
recorded them, so loading the demo shows what cleaning does.

Changes from the source: the two yearly sheets were joined and the invoices they both contain counted once;
only the columns `invoice`, `stock_code`, `invoice_date`, `quantity` and `price` were kept (customer IDs,
countries and descriptions were removed); timestamps are written as `YYYY-MM-DD HH:MM`.

Attribution: Chen, D. (2012). Online Retail II [Dataset]. UCI Machine Learning Repository.
https://doi.org/10.24432/C5CG6D. Licensed under Creative Commons Attribution 4.0 International
(CC BY 4.0, https://creativecommons.org/licenses/by/4.0/).

## `demo_catalog.csv`: synthetic catalogue

One row per SKU of the sales file. The `name` column is the product's most common description in the
source data. **Every other value is synthetic**: unit cost, lead time, stock on hand, stock on order and its
arrival date, minimum order quantity and pack size were drawn from a seeded random generator and scaled to
each SKU's demand over the last 26 weeks of the data. They are plausible inputs for trying the planning
features, not the retailer's real costs or stock levels.
