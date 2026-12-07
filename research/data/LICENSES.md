# Dataset licences and citations

All three datasets are published under the Creative Commons Attribution 4.0 International licence
(CC BY 4.0, https://creativecommons.org/licenses/by/4.0/). Use, redistribution and commercial use are
allowed with attribution. Cite each dataset as below and say when the data was changed.

The raw files are not stored in this repository. `download.py` fetches them from the sources below and
checks their SHA-256 digests. The files that `prepare.py` writes to `processed/` are changed versions of
the data:

- reshaped from wide tables to long weekly panels;
- VN1: weekly prices of zero set to missing;
- Online Retail II: cleaned (duplicates, non-product codes, invalid prices and netted returns removed) and
  aggregated to days and weeks, without customer identifiers.

## UCI Online Retail II

- Licence: CC BY 4.0, as stated on the dataset page.
- Source: https://archive.ics.uci.edu/dataset/502/online+retail+ii
- File used: https://archive.ics.uci.edu/static/public/502/online+retail+ii.zip
  (SHA-256 `572e36277c2390fbfde10664750731e0a86f55e33470d91919085f0408e67bfb`; the `online_retail_II.xlsx`
  inside it has SHA-256 `bcbe73b35f5b7babf197fb0cb983a11f5d9ff929078d4aa53d171b1f2df2e980`).
- Citation:

  > Chen, D. (2012). Online Retail II [Dataset]. UCI Machine Learning Repository.
  > https://doi.org/10.24432/C5CG6D

  ```bibtex
  @misc{chen2012onlineretail2,
    author       = {Chen, Daqing},
    title        = {{Online Retail II}},
    year         = {2012},
    howpublished = {UCI Machine Learning Repository},
    doi          = {10.24432/C5CG6D}
  }
  ```

## VN1 Forecasting – Accuracy Challenge

- Licence: data and documentation CC BY 4.0 (`LICENSE-DATA` in the repository); code MIT (`LICENSE`).
- Source: https://github.com/SupChains/VN1 (archived on Zenodo, DOI 10.5281/zenodo.23265103).
- Version used: commit `281dccfa449442774690e9ad639a7d9405e6620c`, downloaded as
  https://codeload.github.com/SupChains/VN1/zip/281dccfa449442774690e9ad639a7d9405e6620c
  (SHA-256 `4c6b9620a3c3e3ee9ca6ac954c2b3744aa33ee8c93a555e0224a3d114bc0695a`).
- Citation, as requested by the organizer:

  > Vandeput, N. (2024). VN1 Forecasting – Accuracy Challenge. Organized by Nicolas Vandeput
  > (SupChains). Data provided by Flieber. Sponsored by Flieber, Syrup and SupChains.
  > https://supchains.com/vn1-forecasting-competition/

  ```bibtex
  @misc{vandeput2024vn1,
    author       = {Vandeput, Nicolas},
    title        = {{VN1} Forecasting -- Accuracy Challenge},
    year         = {2024},
    howpublished = {\url{https://supchains.com/vn1-forecasting-competition/}},
    note         = {Organized by Nicolas Vandeput (SupChains). Data provided by Flieber. Sponsored by Flieber, Syrup and SupChains.}
  }
  ```

## VN2 Inventory Planning Challenge

- Licence: data and documentation CC BY 4.0 (`LICENSE-DATA` in the repository); code MIT (`LICENSE`).
- Source: https://github.com/SupChains/VN2 (archived on Zenodo, DOI 10.5281/zenodo.23265105).
- Version used: commit `41058c56e6e981f97f2a584a563f51ae8434d6a3`, downloaded as
  https://codeload.github.com/SupChains/VN2/zip/41058c56e6e981f97f2a584a563f51ae8434d6a3
  (SHA-256 `6ea66b4da3a50f836c563e413885e30ca2654ebab36d1551375f27d010c778b5`).
- Citation, as requested by the organizer:

  > Vandeput, N. (2025). VN2 Inventory Planning Challenge. Organized by Nicolas Vandeput
  > (SupChains). Sponsored by Flieber, Daybreak and SupChains.
  > https://supchains.com/vn2-inventory-competition/

  ```bibtex
  @misc{vandeput2025vn2,
    author       = {Vandeput, Nicolas},
    title        = {{VN2} Inventory Planning Challenge},
    year         = {2025},
    howpublished = {\url{https://supchains.com/vn2-inventory-competition/}},
    note         = {Organized by Nicolas Vandeput (SupChains). Sponsored by Flieber, Daybreak and SupChains.}
  }
  ```
