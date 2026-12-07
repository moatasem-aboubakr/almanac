# Deployment

Almanac ships as one container image with three commands: `almanac-api` (the default), `almanac-worker`
and `almanac-migrate`. The reference deployment is a single Linux host running
[`deploy/docker-compose.yml`](../../deploy/docker-compose.yml) behind a TLS-terminating reverse proxy.
Day-2 procedures (backups, restores, rollbacks, secret rotation, incidents) are in [RUNBOOK.md](RUNBOOK.md).

```mermaid
flowchart LR
  internet([Internet]) -->|443| proxy[Reverse proxy on the host<br/>TLS, Caddy or nginx]
  subgraph compose [docker compose project "almanac"]
    api[api<br/>almanac-api]
    worker[worker x N<br/>almanac-worker]
    migrate[migrate<br/>one-off, almanac-migrate]
    db[(db<br/>postgres:16)]
    storage[(volume: storage<br/>/data)]
  end
  proxy -->|127.0.0.1:8000| api
  api --> db
  worker --> db
  migrate -->|owner role| db
  api --> storage
  worker --> storage
  api -->|SMTP| smtp[Mail provider]
  worker -->|SMTP| smtp
```

## What runs

| Service | Image | Role | Notes |
|---|---|---|---|
| `db` | `postgres:16-alpine` | All state, including the job queue | Not published on the host. Volume `pgdata`. First start runs `deploy/postgres/initdb/10-almanac-app-role.sh`, which creates the `almanac_app` login role |
| `migrate` | Almanac | `alembic upgrade head` as the schema owner | Runs on every `up` and exits; `api` and `worker` start only after it succeeds |
| `api` | Almanac | HTTP API and the built SPA on port 8000 | Published on `127.0.0.1:8000` only. Health check: `GET /healthz` |
| `worker` | Almanac | Background jobs: uploads, forecasts, email, maintenance | Scales by count (`--scale worker=N`) |
| `mailpit` | `axllent/mailpit` | Catches outgoing email | Profile `dev` only; never in production |

Hardening that the compose file applies to the application containers: non-root user (uid 10001),
read-only root filesystem with a 256 MB `/tmp` tmpfs, all Linux capabilities dropped, `no-new-privileges`,
memory and CPU limits, log rotation (5 x 10 MB per container). Base images are pinned by digest and
updated through Dependabot.

The application connects as `almanac_app`, a role that owns nothing and cannot bypass row-level security.
Only `db` and `migrate` ever see the owner password.

## Host requirements

- Linux with Docker Engine 25 or newer and the Compose plugin (`docker compose version`).
- At least 4 vCPUs and 12 GB of RAM for the default limits (db 2 GB, api 2 GB, one worker 4 GB), plus disk
  for the database and uploads; uploads are at most 50 MB each.
- A DNS name pointing at the host, and outbound SMTP to a mail provider.
- A firewall that admits only 22 (or your management path), 80 and 443.

## Configuration

Two files, both created from committed templates, both kept out of git (`.gitignore` covers them) and
readable only by the deploying user (`chmod 600`):

| File | Template | Read by | Holds |
|---|---|---|---|
| `deploy/.env` | [`deploy/.env.example`](../../deploy/.env.example) | Compose, for `${...}` substitution | `POSTGRES_PASSWORD` (owner), `ALMANAC_APP_DB_PASSWORD`, optional image tag, bind address and resource limits |
| `.env` | [`.env.example`](../../.env.example) | `api` and `worker` containers | Every `ALMANAC_*` application setting |

Compose builds both database URLs itself from `deploy/.env`, so `.env` contains no database credentials.
Use hex passwords (`python3 -c 'import secrets; print(secrets.token_hex(32))'`): they appear inside URLs.

Values in both files are not taken literally. Compose expands `$VAR` and `${VAR}` in unquoted and
double-quoted values of `.env` (it reads the file as an `env_file`) and of `deploy/.env`, strips quotes, and
ends an unquoted value at ` #`. A value that contains `$`, ` #` or quotes, such as a provider's SMTP
password, goes in single quotes (`ALMANAC_SMTP_PASSWORD='pa$word #1'`), which are read literally. The
generated secrets above never contain these characters.

Settings that production requires (the process refuses to start otherwise, see `Settings.check_production`
in `backend/src/almanac/config.py`):

| Setting | Production value |
|---|---|
| `ALMANAC_ENVIRONMENT` | `production` |
| `ALMANAC_SECRET_KEY` | `secrets.token_hex(32)`; must not contain "dev", be a value published in the repository (test or template keys) or have little variety |
| `ALMANAC_ENCRYPTION_KEY` | base64 of 32 random bytes (same rules); back it up with the database, see the runbook |
| `ALMANAC_PUBLIC_URL` | `https://<your host>` |
| `ALMANAC_ALLOWED_HOSTS` | `["<your host>"]`; `"*"` is refused |
| `ALMANAC_FORWARDED_ALLOW_IPS` | the reverse proxy's address (see below); `"*"` is refused. In every environment a value that is not a comma-separated list of IP addresses or networks (such as the template's placeholder) stops the API and the worker from starting |
| `ALMANAC_COOKIE_SECURE` | `true` (default) |
| `ALMANAC_MAIL_BACKEND` | `smtp` (default) with `ALMANAC_SMTP_*` set |
| `ALMANAC_SMTP_STARTTLS` / `ALMANAC_SMTP_IMPLICIT_TLS` | one of them `true` unless `ALMANAC_SMTP_HOST` is a loopback address; the relay's certificate and host name are verified |
| `ALMANAC_METRICS_TOKEN` | `secrets.token_urlsafe(32)`; or `ALMANAC_METRICS_PUBLIC=true` if `/metrics` is reachable only from a private network |
| `ALMANAC_STRIPE_WEBHOOK_SECRET` | required when `ALMANAC_STRIPE_SECRET_KEY` is set |
| `ALMANAC_LOG_LEVEL` | not `DEBUG` |

`ALMANAC_ENVIRONMENT` has no default, so a `.env` without it does not start (instead of skipping these
checks). Block `/metrics` at the proxy as well, as in the examples below.

## Reverse proxy

The proxy terminates TLS, forwards to `127.0.0.1:8000`, keeps the original `Host` header (it must be in
`ALMANAC_ALLOWED_HOSTS`) and sets `X-Forwarded-Proto`. Per-IP rate limits and the audit log use the client
address from `X-Forwarded-For`, so the API must trust that header from the proxy only:

- Set `ALMANAC_FORWARDED_ALLOW_IPS` to the proxy's address as the API container sees it, never `*` (with
  `*`, anything that can reach port 8000, such as another local user or container, or a proxy that appends
  instead of replacing, picks the address). With the proxy on the host, connections arrive from the
  gateway of the compose network:
  `docker network inspect almanac_default --format '{{range .IPAM.Config}}{{.Gateway}}{{end}}'`
  (for example `172.18.0.1`). Check it again whenever the network is recreated (`docker compose down`); if
  it is wrong, every request appears to come from the gateway and all users share the per-IP limits.
- Keep the API port published on loopback (`ALMANAC_HTTP_BIND`, the default).
- The proxy must **replace** any client-supplied `X-Forwarded-For` with the client address.

Caddy (automatic certificates; it replaces `X-Forwarded-For` by default):

```caddyfile
almanac.example.com {
	request_body {
		max_size 60MB
	}
	@metrics path /metrics
	respond @metrics 404
	reverse_proxy 127.0.0.1:8000
}
```

nginx:

```nginx
server {
    listen 443 ssl;
    http2 on;
    server_name almanac.example.com;
    ssl_certificate     /etc/letsencrypt/live/almanac.example.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/almanac.example.com/privkey.pem;

    client_max_body_size 60m;
    location = /metrics { return 404; }
    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_read_timeout 120s;
    }
}
```

The API itself sends HSTS, CSP and the other security headers; the proxy should not add conflicting ones.

## First deployment

1. Check out the release you are deploying (a tag) on the host. The compose file and the templates come
   from the checkout even when the image comes from a registry (the compose file's `build:` points at it).
2. Create the settings files:

   ```sh
   cp deploy/.env.example deploy/.env && cp .env.example .env && chmod 600 deploy/.env .env
   # fill both in; generate every secret, never reuse the examples
   ```

3. Get the image, either built on the host or pulled from your registry:

   ```sh
   make docker-build                                   # tags almanac:local, the compose default
   # or: set ALMANAC_IMAGE=registry.example.com/almanac:1.0.0 in deploy/.env, then
   docker compose -f deploy/docker-compose.yml pull db migrate api worker
   ```

   Name the services: `pull --ignore-buildable` skips every Almanac service, because each also has a
   `build:` section. This repository's CI builds the image only to test it; nothing publishes it to a
   registry. To use a registry, build and push the tag yourself from the release checkout
   (`docker build -f deploy/Dockerfile -t registry.example.com/almanac:<tag> . && docker push ...`).

4. Start everything. On an empty volume PostgreSQL initialises, creates `almanac_app`, then `migrate`
   creates the schema, then `api` and `worker` start:

   ```sh
   docker compose -f deploy/docker-compose.yml up -d
   docker compose -f deploy/docker-compose.yml ps --all    # api healthy, migrate exited (0)
   # The proxy is not configured yet: ask the API directly, with a Host from ALMANAC_ALLOWED_HOSTS.
   curl -fsS -H 'Host: almanac.example.com' http://127.0.0.1:8000/readyz
   # {"status":"ready","schema":"<revision>","expected":"<revision>"}
   ```

   `ps` without `--all` does not list `migrate`, which has exited by then.

5. Configure the reverse proxy (it needs the compose network's gateway address, which exists only after
   step 4), then check `https://almanac.example.com/readyz` through it, sign up through the web app and
   confirm the verification email arrives.
6. Schedule backups (RUNBOOK.md, "Backups") before any customer data arrives, and run a restore drill.

For a local trial on plain http, use the `dev` profile and development settings in `.env`
(`ALMANAC_ENVIRONMENT=development`, `ALMANAC_PUBLIC_URL=http://localhost:8000`,
`ALMANAC_ALLOWED_HOSTS=["localhost","127.0.0.1"]`, `ALMANAC_COOKIE_SECURE=false`,
`ALMANAC_SMTP_HOST=mailpit`, `ALMANAC_SMTP_PORT=1025`, `ALMANAC_SMTP_STARTTLS=false`), then
`docker compose -f deploy/docker-compose.yml --profile dev up -d`; mail appears at http://127.0.0.1:8025.
For day-to-day development without Docker, see the `make dev-db`, `make api`, `make worker` and `make web`
targets.

## Upgrades

Releases apply migrations automatically: `up` re-runs `migrate` with the new image before replacing `api`
and `worker`.

1. Read what changed for operators. The project publishes no separate release notes, so read the
   history between the deployed tag and the new one:
   `git log --oneline <deployed-tag>..<tag> -- backend/migrations deploy .env.example docs/operations`.
2. Take a backup (RUNBOOK.md, "Backups"); it is the rollback point if a migration has to be undone.
3. Get the new image (`git checkout <tag> && make docker-build`, or change `ALMANAC_IMAGE` and `pull` the
   services as in step 3 of the first deployment).
4. Apply:

   ```sh
   docker compose -f deploy/docker-compose.yml up -d
   docker compose -f deploy/docker-compose.yml logs migrate        # alembic output for this release
   curl -fsS https://almanac.example.com/readyz                    # "schema" equals "expected"
   ```

While `migrate` runs, the previous `api` and `worker` keep serving against the migrated schema, so
migrations are written expand-then-contract: add columns and tables in one release, stop using the old ones,
drop them in a later release. A new `NOT NULL` column keeps a server default for at least one release, so
the previous image, which does not know the column, can still insert rows (0004 does this;
`backend/tests/test_migrations.py` checks it). A release whose migrations break this needs a short stop
instead:

```sh
docker compose -f deploy/docker-compose.yml stop api worker
docker compose -f deploy/docker-compose.yml run --rm migrate
docker compose -f deploy/docker-compose.yml up -d
```

Replacing `api` drops connections for a few seconds (the proxy answers 502 meanwhile). A stopping worker
hands its current job back to the queue on SIGTERM (60 s grace period) and the new worker resumes it; a
forecast that was interrupted restarts from the beginning.

## Scaling on one host

- **Workers**: `docker compose -f deploy/docker-compose.yml up -d --scale worker=3`. Workers claim jobs
  with `FOR UPDATE SKIP LOCKED`, so they never run the same job twice at once. Keep
  `ALMANAC_FORECAST_THREADS` x workers at or below the host's cores, and raise `ALMANAC_WORKER_MEMORY` for
  large catalogues. A worker killed for memory restarts, and its job is claimed again once the lease
  (`ALMANAC_JOB_LEASE_SECONDS`) expires; a job that keeps doing this is handled as in RUNBOOK.md,
  "Worker restarts in a loop".
- **API**: raise `ALMANAC_WEB_CONCURRENCY` (uvicorn processes in the one container, default 2) and
  `ALMANAC_API_MEMORY` together. With more than one process, `almanac-api` puts Prometheus in multiprocess
  mode: each process writes its request counters under `/tmp/almanac-metrics` (the container's own tmpfs,
  emptied at every start, overridable with `PROMETHEUS_MULTIPROC_DIR`), and `/metrics` adds them up, so one
  scrape covers every process in the container. Per-process metrics (`process_*`, `python_gc_*`) are not
  reported in that mode.
- **Database connections**: every process holds up to `2 x ALMANAC_DATABASE_POOL_SIZE` connections (pool
  plus overflow), opened on demand; PostgreSQL's default `max_connections` is 100. With the defaults, the API
  (2 processes) can reach 40 and each worker 20. Lower the pool size or raise `max_connections` (add
  `command: ["postgres", "-c", "max_connections=200"]` to `db`) before adding many workers.

## Scaling beyond one host

The application tier is stateless apart from blob storage, so more hosts work once these hold:

| Concern | What is needed |
|---|---|
| Blob storage | Every API and worker instance must read and write the same files: uploads are written by the API and read by a worker; snapshots are written by workers. Today the only backend is `LocalBlobStore` (a directory), so mount one shared filesystem (NFS, EFS, Filestore) at `/data` on every instance. An S3-compatible backend, planned in the architecture, removes this requirement. |
| Database | One PostgreSQL 16 shared by all instances, ideally managed with point-in-time recovery. The application role must keep `NOBYPASSRLS` and own nothing. |
| Migrations | Run `almanac-migrate` once per release from the deployment pipeline, never per instance. |
| Load balancing | Any algorithm; sessions, rate-limit counters and the queue live in PostgreSQL, so no stickiness is needed. Health-check `GET /readyz`: it answers 503 while the database's schema is older than the instance's release, so a new instance that starts before the pipeline's migration step stays out of rotation, while instances of the previous release stay ready after it. |
| Workers | Run any number anywhere with database and storage access; the periodic maintenance job is deduplicated per 15-minute window, so several workers schedule it only once. |
| Metrics | Scrape `/metrics` on each API instance (one scrape covers all of its processes); job-queue gauges are read from the database and are identical on every instance, so aggregate them with `max`, not `sum`. |
| Secrets | Identical `.env` on every instance; a different `ALMANAC_SECRET_KEY` or `ALMANAC_ENCRYPTION_KEY` per instance breaks CSRF checks and two-factor login. |

## Observability

- Logs: JSON lines on stdout with `request_id` (also returned to clients in error bodies and the
  `X-Request-ID` header). `docker compose -f deploy/docker-compose.yml logs -f api worker`.
- Metrics: `GET /metrics` (Prometheus, bearer `ALMANAC_METRICS_TOKEN`): request counts and latency by route,
  `almanac_jobs{status}` and `almanac_jobs_oldest_queued_seconds`. Alert on dead jobs above zero, the oldest
  queued job above 15 minutes, and 5xx rates.
- Metrics are summed over the API processes of the container (see "Scaling on one host").
- Probes: `GET /healthz` (process up) and `GET /readyz` (database reachable and at this release's schema
  revision or a newer one; it reports `schema` and the `expected` head).

## CI

[`.github/workflows/ci.yml`](../../.github/workflows/ci.yml) runs on every push to `main` and every pull
request: backend lint, format, strict typing and tests against PostgreSQL 16; frontend lint, type check, tests
and build; dependency audits (pip-audit on the locked runtime set, `npm audit --audit-level=high`) and a
gitleaks scan; and an image build followed by a compose smoke test in production mode (migrations, health,
readiness, SPA, security headers, trusted-host rejection, read-only root filesystem, and a demo-data upload
and forecast run end to end in the hardened containers, then `/metrics` across two API processes). The
backend tests include `tests/test_migrations.py`: upgrade to head, downgrade to base and upgrade again on a
throwaway database, `alembic check` for drift between the models and the migrations, and the readiness
check against the head revision. CI does not publish images or write release notes. Repositories owned by
an organization need a `GITLEAKS_LICENSE` secret for the gitleaks action.
