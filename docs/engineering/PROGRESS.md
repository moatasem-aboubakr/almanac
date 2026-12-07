# Progress log

Working state for the Almanac build. Newest entries at the bottom of each section.

## Environment (measured 2026-12-07)

- Apple M5 (4 performance + 6 efficiency cores), 16 GB RAM, macOS 26.7.1, arm64.
- The machine is shared with other heavy workloads (load average 48-70 during the session). Every timing
  in this repository records the load conditions it was taken under.
- Python 3.12.13 via uv 0.11.28; Node 24.22.2 / npm 11.19.1; Docker CLI 28.1.1 via Colima (stopped by
  default); gh 2.102.0 authenticated; no Homebrew.
- LightGBM on macOS needs libomp. Without Homebrew, local runs set
  `DYLD_FALLBACK_LIBRARY_PATH` to scikit-learn's bundled `sklearn/.dylibs` (same OpenMP runtime file, so
  only one runtime is loaded). Linux containers and CI are unaffected.
- huggingface.co is unreachable from this network (TLS handshake hangs). Chronos weights are available
  from the ModelScope mirror with published SHA-256 digests.
- PostgreSQL 16.2 for local tests comes from the `pgserver` wheel; Docker Compose uses postgres:16.

## Phase status

| Phase | Status |
|---|---|
| 1. Profile analysis (CV, GitHub) | done |
| 2. Research and project selection | in progress |
