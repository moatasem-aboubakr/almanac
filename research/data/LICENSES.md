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

## Pretrained forecasting models (research only)

Used zero-shot by `research/experiments/foundation.py` (hypothesis H3); not shipped with the product.
Weights are fetched by `research/data/download_models.py` from the ModelScope mirror of the official
Amazon repositories (huggingface.co is not reachable from the research machines), pinned by ModelScope
commit and SHA-256, and stored under `research/.cache/models/` (not committed). The model card
(`README.md`) is kept next to each set of weights.

| Model | Licence (model card) | Mirror repository | `model.safetensors` SHA-256 |
|---|---|---|---|
| Chronos-Bolt Small (48M parameters) | Apache-2.0 | https://modelscope.cn/models/amazon/chronos-bolt-small, commit `170926c82a620f787203191d1eda5204375e0f68` | `06a6a19bbe74bc10a9cd193bd4bf2bf638ae07f7e0d51653ae7ab8ea968a21dd` |
| Chronos-2 (120M parameters) | Apache-2.0 | https://modelscope.cn/models/amazon/chronos-2, commit `b34f25ec7af3f5ad34da93645c703c1a013aef2c` | `ddcda3c7508bf2528087723e98a20707cc04b7f370ae275a9fd88078ddba4f42` |

The inference code is `chronos-forecasting` 3.0.0 (Apache-2.0, https://github.com/amazon-science/chronos-forecasting).
Citations, as requested by the model cards:

```bibtex
@article{ansari2024chronos,
  title   = {Chronos: Learning the Language of Time Series},
  author  = {Ansari, Abdul Fatir and Stella, Lorenzo and Turkmen, Caner and Zhang, Xiyuan and Mercado, Pedro and Shen, Huibin and Shchur, Oleksandr and Rangapuram, Syama Sundar and Pineda Arango, Sebastian and Kapoor, Shubham and Zschiegner, Jasper and Maddix, Danielle C. and Mahoney, Michael W. and Torkkola, Kari and Gordon Wilson, Andrew and Bohlke-Schneider, Michael and Wang, Yuyang},
  journal = {Transactions on Machine Learning Research},
  issn    = {2835-8856},
  year    = {2024},
  url     = {https://openreview.net/forum?id=gerNCVqqtR}
}

@article{ansari2025chronos2,
  title   = {Chronos-2: From Univariate to Universal Forecasting},
  author  = {Abdul Fatir Ansari and Oleksandr Shchur and Jaris Küken and Andreas Auer and Boran Han and Pedro Mercado and Syama Sundar Rangapuram and Huibin Shen and Lorenzo Stella and Xiyuan Zhang and Mononito Goswami and Shubham Kapoor and Danielle C. Maddix and Pablo Guerron and Tony Hu and Junming Yin and Nick Erickson and Prateek Mutalik Desai and Hao Wang and Huzefa Rangwala and George Karypis and Yuyang Wang and Michael Bohlke-Schneider},
  year    = {2025},
  url     = {https://arxiv.org/abs/2510.15821}
}
```
