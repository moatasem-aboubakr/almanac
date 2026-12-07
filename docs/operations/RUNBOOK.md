# Runbook

Procedures for the compose deployment described in [DEPLOYMENT.md](DEPLOYMENT.md). Commands run from the
repository root on the host. To shorten them:

```sh
alias dc='docker compose -f deploy/docker-compose.yml'
alias psql-owner='docker compose -f deploy/docker-compose.yml exec db psql -U almanac -d almanac'
```

`psql-owner` connects as the schema owner, a superuser that bypasses row-level security: use it for
operations only, and prefer the product's own endpoints whenever one exists. Inside the `db` container
local connections need no password.

Compose names the volumes `almanac_pgdata` (database) and `almanac_storage` (uploads and run snapshots):
the project name, then the volume key. Never give a volume an explicit `name:` in the compose file; the
project prefix is what keeps the restore drill's volumes apart from production's.

## Incident checks

Work down the list; each step narrows the cause.

1. **What is up?** `dc ps --all`: `api` should be `healthy`, `worker` `running`, `migrate` `exited (0)`
   (without `--all`, exited containers such as `migrate` are not listed).
   Restart loops show as `restarting`; `docker inspect --format '{{.State.OOMKilled}}' <container>` tells
   whether memory was the cause.
2. **Is the API ready?** `curl -fsS -H 'Host: almanac.example.com' http://127.0.0.1:8000/readyz` (the
   `Host` header must be one of `ALMANAC_ALLOWED_HOSTS`, or the API answers 400). A 503 means the database
   is down (`dc logs --tail 100 db`), or its schema is older than the running release (`dc logs migrate`;
   the error's `details` give the database's `schema` and the `expected` revision).
3. **Errors in the logs.** Users see a `request_id` in error responses; find the request with
   `dc logs --since 1h api | grep <request_id>`. Recent errors:
   `dc logs --since 30m api worker | grep -E '"level": "(error|critical)"'`.
4. **The database.**

   ```sql
   SELECT state, count(*) FROM pg_stat_activity WHERE datname = 'almanac' GROUP BY state;
   SELECT pid, now() - query_start AS running, left(query, 120)
     FROM pg_stat_activity WHERE state <> 'idle' ORDER BY running DESC LIMIT 10;
   SELECT count(*) FROM pg_locks WHERE NOT granted;
   ```

   Connections near `max_connections` (100) point at too many workers or a pool leak (DEPLOYMENT.md,
   "Scaling on one host"). Statements are cut off by `ALMANAC_DATABASE_STATEMENT_TIMEOUT_MS`, except a
   forecast run's reads and writes in the worker, which cover a whole organization and use
   `ALMANAC_WORKER_STATEMENT_TIMEOUT_MS` (default 10 minutes; a run that hits it fails with a message
   naming the setting).
5. **Disk.** `df -h /var/lib/docker` and `docker system df -v`. PostgreSQL stops accepting writes when its
   disk fills; free space, then check `dc logs db`.
6. **The job queue.**

   ```sql
   SELECT kind, status, count(*), min(run_after) AS oldest
     FROM jobs WHERE status IN ('queued', 'running', 'dead') GROUP BY kind, status ORDER BY kind, status;
   ```

   Queued jobs piling up with no `running` ones mean no worker is working: `dc logs --tail 200 worker`,
   then `dc restart worker`. The same numbers are exported as `almanac_jobs{status}` and
   `almanac_jobs_oldest_queued_seconds`.
7. **Email.** Verification and reset emails are `auth_email` jobs, invitations `invitation_email`. SMTP
   failures are retried with backoff and show up as `job.failed` log lines with the SMTP error.

### Suspected security incident

1. Preserve evidence before changing anything: `dc logs --no-color --timestamps > incident-<date>.log`
   and a database backup (below).
2. Read the audit trail, newest first:

   ```sql
   SELECT created_at, org_id, actor_user_id, actor_api_key_id, action, target_type, target_id, ip_address
     FROM audit_events ORDER BY created_at DESC LIMIT 200;
   ```

3. Contain: revoke the affected API keys and sessions, rotate the exposed secrets (below), and patch.

## Dead jobs

A job that fails `max_attempts` times is marked `dead` and kept with its last error:

```sql
SELECT id, kind, org_id, attempts, finished_at, left(last_error, 200) AS error
  FROM jobs WHERE status = 'dead' ORDER BY finished_at DESC LIMIT 50;
```

Find the cause in the worker logs (`grep '"job_id": <id>'`) and fix it first. Then, by kind:

| Kind | What the user sees | Action |
|---|---|---|
| `auth_email`, `invitation_email` | No email | Requeue. A new token is issued when the email is sent (ADR 008), so a retry never resends a stale link |
| `process_upload` | The upload is `failed` with "could not be processed because of an internal error": when the job dies, the worker fails the upload (also when the job died with its worker, for example out of memory) | The user uploads the file again once the cause is fixed. Requeueing does nothing: the job skips an upload that is no longer `pending` or `processing` |
| `forecast_run` | The run is `failed` (or `cancelled`, if the user had asked to cancel it): when the job dies (its last attempt failed, or its lease expired after the last attempt because the worker was killed), the worker finishes the run, so it no longer blocks new runs | The user starts a new run once the cause is fixed. Requeueing does nothing for a finished run. If a run still shows `queued` or `running` with its job dead (the worker logged `job.dead_hook_failed`, for example because the database was down), the user can cancel it (cancelling a run whose job is dead or gone finishes it), or fail it with the SQL in "Worker restarts in a loop" |
| `cancel_subscription` | Nothing in the product (the organization is gone), but **Stripe keeps charging the customer** for the deleted organization | Act promptly. The job has no `org_id`; the subscription is in `payload ->> 'subscription_id'`. Requeue (cancelling an already cancelled or unknown subscription counts as done), or cancel that subscription in the Stripe dashboard and leave the job dead. Alert on dead jobs of this kind |
| `purge_org_files` | Nothing; files of a deleted organization remain | Requeue |
| `maintenance` | Nothing; the next one is scheduled within 15 minutes | Leave it |

Dead `cancel_subscription` jobs:

```sql
SELECT id, payload ->> 'subscription_id' AS subscription, attempts, finished_at, left(last_error, 200)
  FROM jobs WHERE kind = 'cancel_subscription' AND status = 'dead';
```

Requeue one job:

```sql
UPDATE jobs
   SET status = 'queued', attempts = 0, run_after = now(), last_error = NULL, finished_at = NULL,
       locked_by = NULL, locked_until = NULL
 WHERE id = <id> AND status = 'dead';
```

Succeeded jobs are deleted by the maintenance job after 14 days; dead jobs stay until you delete them:
`DELETE FROM jobs WHERE status = 'dead' AND finished_at < now() - interval '30 days';`

### Worker restarts in a loop

A worker that is killed (out of memory, host restart) does not mark its job failed; the job is claimed again
when its lease expires, and the attempt counter keeps rising. If the same job keeps killing workers:

```sql
SELECT id, kind, org_id, attempts, max_attempts, locked_by FROM jobs
 WHERE status = 'running' ORDER BY attempts DESC LIMIT 10;
```

Raise `ALMANAC_WORKER_MEMORY` (or lower `ALMANAC_FORECAST_THREADS`) and `dc up -d worker`, or park the job
while you investigate:

```sql
UPDATE jobs SET status = 'dead', finished_at = now(), last_error = 'parked by operator',
                locked_by = NULL, locked_until = NULL
 WHERE id = <id>;
-- For a forecast_run job, also fail its run, which otherwise stays "running" and blocks new runs:
UPDATE forecast_runs SET status = 'failed', stage = 'failed', finished_at = now(),
                         error = 'Stopped by the operator. Start a new run.'
 WHERE id = (SELECT (payload ->> 'run_id')::uuid FROM jobs WHERE id = <id>)
   AND status IN ('queued', 'running');
```

## Backups

A backup is three things, and all three are needed to restore:

1. the database dump,
2. the storage volume (uploaded files and forecast snapshots),
3. `.env` and `deploy/.env`, kept in your secret store. Without the same `ALMANAC_ENCRYPTION_KEY`, every
   user's two-factor login fails after a restore.

Dump the database first and copy the storage volume second: a file without a database row is harmless, a
row whose file is missing is not.

```sh
sudo install -d -m 700 -o "$USER" /var/backups/almanac   # outside the checkout
stamp=$(date -u +%Y%m%dT%H%M%SZ)
dc exec -T db pg_dump -U almanac -d almanac --format=custom > "/var/backups/almanac/almanac-$stamp.dump"
docker run --rm -v almanac_storage:/data:ro -v /var/backups/almanac:/backup alpine:3 \
  tar -C /data -czf "/backup/storage-$stamp.tar.gz" .
```

- Run it daily from cron or a systemd timer and keep at least 14 daily and 8 weekly copies.
- Copy every backup off the host, encrypted (for example `restic`, or `age` before upload). The dump
  contains customer sales data and credential hashes.
- `pg_dump` is consistent and does not block the application. For point-in-time recovery, move to a
  managed PostgreSQL or add WAL archiving; a daily dump loses up to a day of changes.
- Check that the dump is readable: `docker run --rm -i postgres:16-alpine pg_restore --list < /var/backups/almanac/almanac-$stamp.dump | head`.

## Restore drill

Run it monthly and after every change to this procedure. It restores into a separate compose project on
the same host, so production keeps running. Record the date, the backup used and the time taken.

The drill must be isolated from production in three ways: its own compose project **and its own volumes**,
its own published port, and settings that cannot reach customers or Stripe. The restored database holds
production's queued jobs; with production settings the drill's worker would email real users (links to
production that do not work there) and call Stripe with the live key.

1. Pick a backup pair (`almanac-<stamp>.dump`, `storage-<stamp>.tar.gz`) and the matching `.env` files.
2. Write drill settings: production's `.env` without mail and billing, in development mode so console mail
   is allowed. The file holds secrets; `mktemp` creates it readable only by you.

   ```sh
   drill_env=$(mktemp)
   grep -v -E '^ALMANAC_(ENVIRONMENT|MAIL_BACKEND|SMTP_[A-Z_]+|STRIPE_[A-Z_]+)=' .env > "$drill_env"
   printf '%s\n' ALMANAC_ENVIRONMENT=development ALMANAC_MAIL_BACKEND=console >> "$drill_env"
   export ALMANAC_ENV_FILE="$drill_env" ALMANAC_HTTP_BIND=127.0.0.1:8100
   alias drill='docker compose -p almanac-drill -f deploy/docker-compose.yml'
   ```

3. Check the isolation before starting anything: every volume must belong to the drill project, and
   the api and worker must have no mail or Stripe settings.

   ```sh
   drill config --format json | jq -r '.volumes[].name'          # only almanac-drill_* names
   drill config --format json | jq -r '.services.worker.environment | keys[]' | grep -E 'SMTP|STRIPE'  # nothing
   ```

   If a volume shows without the `almanac-drill_` prefix (an explicit `name:` in the compose file), stop:
   the drill would open production's data.
4. Start an empty database and restore into it:

   ```sh
   drill up -d db
   drill exec -T db pg_restore -U almanac -d almanac --exit-on-error < /var/backups/almanac/almanac-<stamp>.dump
   ```

   The fresh `db` created `almanac_app` with the password from `deploy/.env`, so the restored grants
   apply to it.
5. Park the restored queue, so the drill's worker runs none of production's pending jobs:

   ```sh
   drill exec -T db psql -U almanac -d almanac -c "UPDATE jobs SET status = 'dead', finished_at = now(),
     last_error = 'parked by restore drill', locked_by = NULL, locked_until = NULL
     WHERE status IN ('queued', 'running')"
   ```

6. Restore the files:

   ```sh
   docker run --rm -v almanac-drill_storage:/data -v /var/backups/almanac:/backup:ro alpine:3 \
     sh -c 'tar -C /data -xzf /backup/storage-<stamp>.tar.gz && chown -R 10001:10001 /data'
   ```

7. Start the rest (`migrate` applies any migrations newer than the dump) and check it:

   ```sh
   drill up -d
   curl -fsS -H 'Host: almanac.example.com' http://127.0.0.1:8100/readyz
   drill exec db psql -U almanac -d almanac -c \
     'SELECT (SELECT count(*) FROM organizations) AS orgs, (SELECT count(*) FROM uploads) AS uploads,
             (SELECT max(created_at) FROM audit_events) AS last_event'
   ```

   Compare the counts with production at the backup time, then sign in through an SSH tunnel to port 8100
   and open a SKU detail page (it reads forecast data) and an upload report (it reads the stored file).
   Mail the drill sends (for example a password reset you trigger) appears in `drill logs api worker`.
8. Tear down: `drill down --volumes`, then `rm "$drill_env"` and
   `unset ALMANAC_ENV_FILE ALMANAC_HTTP_BIND drill_env`.

## Restoring production

1. Stop writers: `dc stop api worker`.
2. Restore the database into the existing one, then the files:

   ```sh
   dc exec -T db pg_restore -U almanac -d almanac --clean --if-exists --single-transaction \
     --exit-on-error < /var/backups/almanac/almanac-<stamp>.dump
   docker run --rm -v almanac_storage:/data -v /var/backups/almanac:/backup:ro alpine:3 \
     sh -c 'find /data -mindepth 1 -delete && tar -C /data -xzf /backup/storage-<stamp>.tar.gz \
            && chown -R 10001:10001 /data'
   ```

3. Make sure `.env` and `deploy/.env` hold the secrets that were in use at backup time, then `dc up -d`
   and run the checks from step 4 of the drill against production.

If the `db` volume itself is lost, remove it (`dc down`, then `docker volume rm` the volume the `db`
service mounts: `almanac_pgdata`, or `almanac_pgdata17` after the major upgrade below; check with
`dc config --format json | jq -r '.volumes[].name'`), run `dc up -d db` so the init script recreates
`almanac_app`, and restore as above.

## Rollback

**Application only**: go back to the previous image and recreate.

```sh
git checkout <previous-tag> && make docker-build      # or set ALMANAC_IMAGE to the previous tag
dc up -d
```

This is also the normal path when the release added migrations, as long as they are expand-then-contract
(DEPLOYMENT.md, "Upgrades"): new tables and columns only, every new `NOT NULL` column with a server default,
nothing the previous release reads dropped or renamed. Check before relying on it:
`git diff <previous-tag> <tag> -- backend/migrations`. If a migration breaks the rule, roll back the schema
too (below).

**Schema too**: downgrade with the image that contains the newer migrations, before switching images.
Check the downgrade first: some drop columns or tables and lose the data written since the upgrade.

```sh
dc stop api worker
dc run --rm --entrypoint alembic migrate -c /app/alembic.ini history --indicate-current
dc run --rm --entrypoint alembic migrate -c /app/alembic.ini downgrade <target-revision>
# then switch to the previous image as above and: dc up -d
```

If a downgrade is not possible or would lose data, restore the backup taken before the upgrade
(Restoring production) and accept the loss of changes made since, or fix forward with a new release.

Forecast results have their own rollback inside the product: `POST /orgs/{slug}/runs/{id}/activate` makes an
earlier successful run the active one.

## Rotating secrets

Recreate the containers after changing `.env` (`dc up -d` recreates every service whose configuration
changed); a plain `restart` keeps the old environment.

| Secret | Procedure | Effect on users |
|---|---|---|
| `ALMANAC_APP_DB_PASSWORD` | `psql-owner -c '\password almanac_app'` (prompts; the password never appears in a process list), put the same value in `deploy/.env`, `dc up -d` | `db`, `api` and `worker` are recreated: a few seconds of errors |
| `POSTGRES_PASSWORD` | `psql-owner -c '\password almanac'`, update `deploy/.env`, `dc up -d` | Same as above |
| `ALMANAC_SECRET_KEY` | New `secrets.token_hex(32)` in `.env`, `dc up -d` | Sessions stay valid; each session's CSRF token changes, so open pages fail their next write until reloaded |
| `ALMANAC_ENCRYPTION_KEY` | Not rotatable in place: stored TOTP secrets are encrypted with it and there is no re-encryption command yet. A new key makes every enrolled user's two-factor login fail. Keep it in the secret store; if it leaks, treat the TOTP secrets as exposed and have users re-enrol two-factor | |
| `ALMANAC_STRIPE_SECRET_KEY` | Roll the key in the Stripe dashboard, update `.env`, `dc up -d` | None |
| `ALMANAC_STRIPE_WEBHOOK_SECRET` | Roll the endpoint secret in Stripe, update `.env`, `dc up -d` promptly. Events rejected in between are retried by Stripe for up to three days | None |
| `ALMANAC_SMTP_PASSWORD` | Update at the provider and in `.env`, `dc up -d`; failed sends meanwhile are retried | Delayed email |
| `ALMANAC_METRICS_TOKEN` | Update `.env` and the Prometheus scrape config together, `dc up -d` | None |

### API keys and sessions

- **Planned rotation of an organization's API key**: an admin creates a new key
  (`POST /orgs/{slug}/api-keys`), updates the client, then deletes the old one
  (`DELETE /orgs/{slug}/api-keys/{id}`). Both steps are audited.
- **Leaked API key, owner unreachable**: keys look like `alm_<prefix>_<secret>`; revoke by prefix and check
  what it did:

  ```sql
  UPDATE api_keys SET revoked_at = now() WHERE prefix = '<prefix>' AND revoked_at IS NULL RETURNING id, org_id;
  SELECT created_at, action, target_type, target_id, ip_address FROM audit_events
   WHERE actor_api_key_id = '<id>' ORDER BY created_at DESC;
  ```

- **Sign out one user everywhere**: the user can do it from account settings; as an operator,
  `DELETE FROM sessions WHERE user_id = (SELECT id FROM users WHERE email = '<email>');`.
- **Sign out everyone** (for example after a suspected session-store leak): `DELETE FROM sessions;`.

## PostgreSQL major upgrade

The data directory of one major version cannot be opened by the next, so a major upgrade (for example 16
to 17) is a dump and restore into a new volume. The old volume stays untouched as the way back.

1. Take a backup (above) and stop writers: `dc stop api worker`, then `dc stop db`.
2. In `deploy/docker-compose.yml`, change the `db` image to the new major version (pin its digest) and
   mount a new volume key instead of `pgdata`. Use a new key, never an explicit `name:`: compose prefixes
   keys with the project name (`almanac_pgdata17` here, `almanac-drill_pgdata17` in the restore drill),
   while an explicit name is shared by every project, so the drill would mount production's data:

   ```yaml
   services:
     db:
       volumes:
         - pgdata17:/var/lib/postgresql/data
         - ./postgres/initdb:/docker-entrypoint-initdb.d:ro
   volumes:
     pgdata:      # the old data, kept as the way back
     pgdata17:
     storage:
   ```

3. `dc up -d db` initialises the new volume and creates `almanac_app`. Restore the dump into it:
   `dc exec -T db pg_restore -U almanac -d almanac --exit-on-error < /var/backups/almanac/almanac-<stamp>.dump`.
4. `dc up -d` and run the checks from step 4 of the restore drill.
5. To go back, revert the compose change and `dc up -d`; the old volume `almanac_pgdata` still holds the
   data as of step 1. Remove it (and its `pgdata:` key) only after the new version has run through a
   backup cycle.

Dependabot is configured not to propose major PostgreSQL versions for this reason.
