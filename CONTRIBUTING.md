# Contributing

## Setup

Requirements: Python 3.12 with [uv](https://docs.astral.sh/uv/), Node.js 24, and either Docker or the
`pgserver` package (installed with the dev dependencies) for a local PostgreSQL.

```bash
make setup      # backend and frontend dependencies
make dev-db     # local PostgreSQL with migrations applied; prints the environment to export
make api        # http://localhost:8000
make worker     # background jobs
make web        # http://localhost:5173, proxies /api to the API
```

On macOS, LightGBM needs the OpenMP runtime (`brew install libomp`).

## Before opening a pull request

```bash
make lint typecheck test
```

CI runs the same checks plus dependency audits, secret scanning and a container smoke test.

## Rules of the codebase

- `almanac.engine` is pure: no database, network or file access. The worker and the research benchmark
  both call it, so changes there change the published evaluation; rerun `research/` before merging.
- Every tenant table has `org_id` and a row-level security policy. A migration that adds one must enable
  and force RLS, add the policy and grant the application role only what it needs; extend
  `tests/api/test_tenancy.py` accordingly.
- Routes stay thin: validation and permissions in services, explicit commits in routes.
- Tests run against real PostgreSQL. New behaviour needs a test; new security boundaries need a test
  that tries to cross them.
- Never commit data files, secrets or `.env` files. Datasets are downloaded by `research/data/download.py`.
