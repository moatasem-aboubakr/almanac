# Progress log

Working state for the Almanac build. Updated at each milestone.

## Environment (measured 2026-12-07)

- Apple M5 (4 performance + 6 efficiency cores), 16 GB RAM, macOS 26.7.1, arm64.
- The machine is shared with other heavy workloads (load average 48-112 during the session). Every timing
  in this repository records the load conditions it was taken under.
- Python 3.12.13 via uv 0.11.28; Node 24.22.2 / npm 11.19.1; Docker CLI 28.1.1 via Colima (stopped by
  default); gh 2.102.0 authenticated as moatasem-aboubakr; no Homebrew.
- LightGBM on macOS needs libomp. Without Homebrew, local runs source
  `/private/tmp/claude-501/s/293604681898/scratchpad/dev.env`, which sets `DYLD_FALLBACK_LIBRARY_PATH` to a
  copy of scikit-learn's bundled libomp. Linux containers and CI are unaffected.
- numpy is pinned below 2.5 because pandas 2.x (required by statsforecast) emits deprecation warnings on 2.5.
- huggingface.co is unreachable from this network (TLS handshake hangs). Chronos weights come from the
  ModelScope mirror (model cards declare Apache-2.0; SHA-256 digests published).
- PostgreSQL 16.2 for local tests comes from the `pgserver` wheel (tests/conftest.py starts one).
- Git identity: Moatasem Elgharbawy <183997104+moatasem-aboubakr@users.noreply.github.com>. No AI
  co-author trailers (user instruction).

## Phase status

| Phase | Status |
|---|---|
| Profile analysis (CV, GitHub) | done |
| Research and project selection | done: docs/research/PROJECT_SELECTION.md |
| Product and architecture docs | done: PRD, ARCHITECTURE, DATA_MODEL, ENGINE_SPEC, API, DESIGN_SYSTEM, ADRs |
| Platform core (schema, RLS, auth, orgs, jobs) | done, 31 API tests passing (commit 73c3350) |
| ML phase A (engine core, data layer) | done and reviewed (5 bugs fixed by reviewers); commit 0ed3d63 |
| Runs/forecast API, worker execution, SKU/recommendation/overview/monitoring endpoints | done, commit d03647b (7 end-to-end run tests) |
| Feature wave 1 (ingestion, billing/export, frontend, devops) | workflow wf_fa6ce2d5-8a1 running |
| ML phase B (LightGBM + VN1 selection, foundation models, calibration + Online Retail, VN2) | workflow wf_ffbcc3af-71c running (light compute) |
| Security review, bug hunt, E2E, performance, reports, publish | pending |

## Compute constraint (user instruction, 2026-12-07)

Do not run heavily on this laptop. Kaggle was offered but no API token exists; the user chose smaller local
runs: VN1 development on a fixed stratified 2,500-series subsample (research/common.py), `nice -n 15`,
single-threaded BLAS/OpenMP, at most two experiment agents at a time.

## Open items carried from reviews

- Coverage validation must be strictly out of sample (pool origins overlap test weeks) - phase B.
- Scale floor 0.1 gives heavy tails for intermittent series - phase B.
- Zero ties inflate quantile hit rates - phase B.
- Online Retail netting looks ahead; backtests must re-clean per origin - phase B.

## Key decisions so far

- Product: Almanac, calibrated probabilistic demand forecasting and replenishment for SMB sellers.
- Evaluation datasets (all CC BY 4.0): VN1 (forecast accuracy vs public leaderboard, phase 2 scored once
  with a frozen configuration), VN2 (decision quality via the official simulator), UCI Online Retail II
  (ingestion/cleaning realism and the product demo).
- Platform: modular monolith, PostgreSQL only (RLS, job queue, rate limits), server-side sessions, React SPA.
