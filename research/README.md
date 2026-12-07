# Research

Offline research for the Almanac forecasting engine: data preparation, exploratory analysis, the
benchmarks that chose the production configuration (engine 1.1.0, git tag `frozen-1.1.0`), and its final
tests on VN1, VN2 and UCI Online Retail II. The scripts call the same `almanac.engine` functions as the
product. Each result states which configuration produced it; not every result covers the shipped
configuration (the pre-registered VN2 result, for one, used a research policy).

**Start here: [REPORT.md](REPORT.md)**, the results, failure cases and verdicts on each hypothesis.
[PROTOCOL.md](PROTOCOL.md) is the evaluation protocol, written before any model was evaluated. The headline
results:
- VN1 phase 2: **58.72%** on the official metric, behind the naive benchmark (50.70%).
- VN2: the pre-registered research policy beat the benchmark (4,056.4 vs 4,334.0 EUR). The shipped
  configuration, checked post hoc, did not (4,765.2 EUR).

## Reproduce

Use the backend's Python environment (Python 3.12, with the `research` dependency group). Run from the
repo root, one process at a time; the recorded runs used `nice -n 15` and single-threaded math libraries
(`common.LIGHT_ENV`, for example `OMP_NUM_THREADS=1`).

```bash
cd backend && uv sync --group research && source .venv/bin/activate && cd ..
export PYTHONPATH=backend/src:.
python research/data/download.py   # 55 MB of archives into research/data/raw/, SHA-256 verified
python research/data/prepare.py    # weekly panels into research/data/processed/
python research/eda.py             # research/results/eda/summary.json and figures
```

`download.py` uses only the standard library and skips files that are already verified. Raw and processed
data are not committed (see `.gitignore`); the scripts rebuild them from pinned sources: the UCI zip by its
digest, VN1 and VN2 by an exact GitHub commit and the digest of its archive.

Every experiment after that, in order, with the section of the report each one feeds, is listed in
[REPORT.md section 14](REPORT.md#14-reproduction). `vn1_final.py frozen` refuses to score a scope whose
result file already exists, so rerunning it needs that file moved aside first.

| Path | Contents |
|---|---|
| `REPORT.md` | Research report: every model, development and final-test results, deviations, reproduction |
| `PROTOCOL.md` | Pre-registered hypotheses, splits, metrics and selection rules |
| `data/download.py`, `data/download_models.py` | Fetch and verify the three datasets and the Chronos weights |
| `data/prepare.py` | Builds the processed panels; Online Retail II goes through `almanac.engine.cleaning` |
| `data/LICENSES.md` | Licence, source, pinned version and citation of each dataset |
| `eda.py`, `notes/EDA.md` | Dataset statistics and figures; what the data implies for modelling |
| `experiments/` | One script per study (VN1 development, calibration, foundation models, frozen configuration, VN2, Online Retail II, final tests, post-hoc checks) |
| `forecasters/`, `lib/` | Research-only forecasters (Chronos) and helpers (censoring, seasonality, ensembles) |
| `results/` | Every result file the report cites (JSON, figures, per-study `SUMMARY.md`); `results/FROZEN_CONFIG.json` is the frozen configuration |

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
