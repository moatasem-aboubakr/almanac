# Research

Offline research for the Almanac forecasting engine: data preparation, exploratory analysis and, later,
the benchmarks that choose the production recipe. The scripts call the same `almanac.engine` functions as
the product, so what is measured here is what ships.

## Reproduce

Use the backend's Python environment (Python 3.12, with the `research` dependency group):

```bash
cd backend && uv sync --group research && source .venv/bin/activate && cd ..
python research/data/download.py   # 55 MB of archives into research/data/raw/, SHA-256 verified
python research/data/prepare.py    # weekly panels into research/data/processed/
python research/eda.py             # research/results/eda/summary.json and figures
```

`download.py` uses only the standard library and skips files that are already verified. Raw and processed
data are not committed (see `.gitignore`); the scripts rebuild them from pinned sources: the UCI zip by its
digest, VN1 and VN2 by an exact GitHub commit and the digest of its archive.

| Path | Contents |
|---|---|
| `data/download.py` | Fetches and verifies the three datasets |
| `data/prepare.py` | Builds the processed panels; Online Retail II goes through `almanac.engine.cleaning` |
| `data/LICENSES.md` | Licence, source, pinned version and citation of each dataset |
| `eda.py` | Dataset statistics and figures |
| `results/eda/` | `summary.json`, `weekly_total_demand.png`, `class_mix.png`, `history_length.png` |
| `notes/EDA.md` | What the data implies for modelling |

## Data licences and citations

All three datasets are licensed under CC BY 4.0: use them freely, cite them, and say what was changed. Full
citations, BibTeX and the list of changes are in [data/LICENSES.md](data/LICENSES.md).

- **VN1** (weekly sales of 15,053 product-warehouse series): Vandeput, N. (2024). VN1 Forecasting –
  Accuracy Challenge. Organized by Nicolas Vandeput (SupChains). Data provided by Flieber. Sponsored by
  Flieber, Syrup and SupChains. https://supchains.com/vn1-forecasting-competition/
- **VN2** (weekly sales and in-stock flags of 599 store-product series, with the official simulator):
  Vandeput, N. (2025). VN2 Inventory Planning Challenge. Organized by Nicolas Vandeput (SupChains).
  Sponsored by Flieber, Daybreak and SupChains. https://supchains.com/vn2-inventory-competition/
- **UCI Online Retail II** (order lines of a UK online retailer, 2009-2011): Chen, D. (2012). Online Retail
  II [Dataset]. UCI Machine Learning Repository. https://doi.org/10.24432/C5CG6D
