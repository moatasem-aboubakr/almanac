# Contributing

## Setup

Requirements: Python 3.12 with [uv](https://docs.astral.sh/uv/) and Node.js 24. Docker is not needed for
development: the local PostgreSQL comes from the `pgserver` package (installed with the dev dependencies),
and the tests start their own throwaway one unless `ALMANAC_TEST_ADMIN_URL` points at an existing server
(CI does this). Docker is only for the production-like stack (`make up`, see
[DEPLOYMENT.md](docs/operations/DEPLOYMENT.md)).

```bash
make setup      # backend and frontend dependencies
make dev-db     # local PostgreSQL with migrations applied; writes var/dev.env, which make api/worker load
make api        # http://localhost:8000
make worker     # background jobs
make web        # http://localhost:5173, proxies /api to the API
```

On macOS, LightGBM needs the OpenMP runtime (`brew install libomp`).

## Before opening a pull request

```bash
make lint typecheck test
```

CI runs the same checks plus dependency audits, secret scanning, an action-pinning check and a container
smoke test. The backend tests include the migration round trip and `alembic check`
(`backend/tests/test_migrations.py`); after changing `backend/src/almanac/db/models.py`, add a migration
that makes them pass. `make test` includes the one `slow` test; skip it locally with
`cd backend && uv run pytest -m 'not slow'`.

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
