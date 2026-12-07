# Performance benchmarks

This page covers API read latency on one local stack, the one forecast run that seeds it, and the size of the
frontend production bundle. Every number here was measured on a single shared laptop that was busy with
other work, against a small dataset. Read the numbers as **relative** evidence (before and after a change,
one endpoint against another). They are not capacity figures for a deployment.

Raw results: [`results/`](results/). Script: [`backend/benchmarks/api_latency.py`](../../backend/benchmarks/api_latency.py).

## Method

`api_latency.py` does the following, all on one host:

1. Starts a throwaway PostgreSQL 16.2 (pgserver) and applies the Alembic migrations. Then it starts the
   production API entry point (`almanac.cli.serve_api`: uvicorn, **2 workers**, SQLAlchemy pool 10 + 10
   overflow per worker) and **one worker process** (`almanac.cli.run_worker`), on port 8772.
2. Seeds one organization through the real HTTP paths: register, verify by email, sign in, create the
   organization, `POST /uploads` with the demo catalogue and the demo sales file (UCI Online Retail II subset),
   then `POST /runs` for one forecast with the defaults (13-week horizon, `ALMANAC_FORECAST_THREADS=1`).
3. Creates read API keys. The limit is 600 requests per minute per key, which a load test exceeds, so the
   script switches the organization to the `business` plan with one admin SQL statement, creates 20 keys and
   rotates through them. It clears the API-key rate-limit counters at the start of every run, so back-to-back
   runs do not share a window. Responses with status 429 are counted separately.
4. For concurrency 1, 5 and 20, and for each endpoint, sends 30 warm-up requests and then **300 measured
   requests** with `httpx.AsyncClient`. Each concurrency level has its own client with that many connections.
   The script records p50/p95/p99/max, throughput (measured requests / wall time), non-200 responses,
   response size and the PostgreSQL sessions opened during the measurement.
5. Profiles each endpoint's service function in the same process, through the application role with the
   tenant context set (row-level security in force). It records the statement count, database time and
   slowest statement as the median of 15 calls. It runs cProfile on the slowest endpoint and on
   recommendations, and runs `EXPLAIN (ANALYZE, BUFFERS)` on their slowest statements.
6. Optionally (`--during-forecast`) sends sequential recommendation-list requests while the worker runs a
   second forecast. Also optionally (`--frontend`) runs `npm run build` into a temporary directory and records
   the asset sizes.

Endpoints (all `GET /api/v1/orgs/{slug}/…`): `overview`, `recommendations?filter=all&page=1&page_size=50`,
`skus?page=1&page_size=50`, `skus/{code}` (the SKU with the highest recent demand), `runs`, `monitoring`.

```sh
cd backend
python benchmarks/api_latency.py --work-dir /tmp/almanac-bench --label before   # seeds once, then reuses
python benchmarks/api_latency.py --work-dir /tmp/almanac-bench --during-forecast --frontend
```

All runs on this page were started under `nice -n 15` with single-threaded BLAS/OpenMP, as the shared machine
requires. One benchmark run takes 25–60 s of wall time when it reuses the seeded data. The first run adds
about 20 s to seed and forecast.

## Environment

| | |
|---|---|
| Machine | Apple M5, 10 cores, 16 GB RAM, macOS 26.7.1 (arm64) |
| Software | Python 3.12.13, FastAPI 0.165.2, uvicorn 0.55.0, Starlette 1.10.0, Pydantic 2.14.4, SQLAlchemy 2.1.10, psycopg 3.3.9, httpx 0.29.0, PostgreSQL 16.2, Node 24.22.2 |
| Code | git `659add5` plus uncommitted work in the tree (30 changed files at measurement time) |
| Load | 1-minute load average 2.9–8.1 during the runs (recorded per run, before and after); the benchmark ran at niceness 15 |
| Date | 2026-12-07 |

## Dataset and forecast

| | |
|---|---|
| Catalogue upload | 150 rows, 8.5 KB, 0.54 s to completed |
| Sales upload | 202,645 order lines, 7.6 MB, 1.55 s to completed |
| Stored rows | 150 SKUs, 61,585 `demand_daily`, 1,950 `forecast_values`, 150 recommendations |
| Forecast | 150 series, 13-week horizon, data to 2011-11-28: **13.2 s** from request to observed success (12.5 s server-side) |
| Stage timings (run report) | backtest 8.95 s, fit 2.75 s, calibrate 0.40 s, report 0.10 s, validate 0.005 s, classify 0.005 s |

The "during forecast" probe ran a second forecast of the same data, which took 11.7 s.

## Results (final run, code after the change below)

File: `results/api_latency_2026-12-07.json`. Load average at start was 7.1. There were 0 errors in 5,400
measured requests.

| Endpoint | c | p50 ms | p95 ms | p99 ms | max ms | req/s | bytes |
|---|---:|---:|---:|---:|---:|---:|---:|
| overview | 1 | 19.8 | 28.7 | 39.2 | 52.4 | 49 | 6,739 |
| recommendations | 1 | 7.5 | 10.1 | 11.2 | 53.9 | 126 | 35,507 |
| skus | 1 | 11.3 | 18.7 | 29.6 | 32.3 | 82 | 13,093 |
| sku_detail | 1 | 6.9 | 8.2 | 9.1 | 9.3 | 144 | 9,138 |
| runs | 1 | 4.9 | 6.3 | 7.6 | 10.0 | 200 | 909 |
| monitoring | 1 | 5.9 | 7.4 | 8.1 | 9.8 | 168 | 107 |
| overview | 5 | 26.0 | 31.4 | 32.8 | 36.5 | 191 | |
| recommendations | 5 | 16.6 | 22.4 | 46.8 | 51.0 | 318 | |
| skus | 5 | 15.7 | 21.4 | 47.2 | 50.4 | 304 | |
| sku_detail | 5 | 13.1 | 17.0 | 18.3 | 19.3 | 404 | |
| runs | 5 | 7.7 | 11.1 | 12.2 | 14.9 | 622 | |
| monitoring | 5 | 6.8 | 9.4 | 11.1 | 12.1 | 712 | |
| overview | 20 | 60.4 | 112.8 | 136.9 | 148.7 | 309 | |
| recommendations | 20 | 34.6 | 100.7 | 176.3 | 204.8 | 406 | |
| skus | 20 | 25.0 | 261.5 | 397.1 | 516.1 | 323 | |
| sku_detail | 20 | 33.6 | 198.9 | 272.4 | 367.3 | 315 | |
| runs | 20 | 30.8 | 176.7 | 290.3 | 335.1 | 350 | |
| monitoring | 20 | 22.6 | 137.9 | 226.7 | 289.1 | 456 | |

Service time measured in the same process (median of 15 calls, no HTTP, auth or serialization):

| Endpoint | total ms | SQL ms | statements | slowest statement ms |
|---|---:|---:|---:|---:|
| overview | 9.0 | 7.8 | 8 | 6.4 (weekly demand history) |
| skus | 3.5 | 2.7 | 4 | 2.4 |
| recommendations | 2.1 | 0.9 | 3 | 0.5 |
| sku_detail | 1.5 | 0.7 | 7 | 0.2 |
| monitoring | 1.0 | 0.7 | 3 | 0.5 |
| runs | 0.5 | 0.2 | 2 | 0.2 |

Slowest endpoint's main query is the overview's 52-week demand history for all SKUs. Plan (application role,
RLS in force):

```
Sort  (actual time=7.570..7.572 rows=52)
  ->  HashAggregate  Group Key: (date_trunc('week', (day)::timestamp without time zone))::date
        ->  Result  One-Time Filter: (app.org_id = <org>)          (actual time=0.009..5.733 rows=31260)
              ->  Seq Scan on demand_daily  Filter: day >= '2010-12-10' AND org_id = <org>
                    Rows Removed by Filter: 30325   Buffers: shared hit=753
Planning Time: 0.028 ms   Execution Time: 7.583 ms
```

The statement reads half of the organization's rows and aggregates them in memory, and every buffer hit was in
cache. An index on `(org_id, day)` would not help here: the scan takes 1.9 ms of the 7.6 ms, and the rest is
per-row expression evaluation and aggregation.

## Investigation: the replenishment list and the slowest endpoint

**Replenishment list (recommendations).** A manual check once saw about 4 s. This was **not reproduced**.
In every run the list (50 of 150 rows) had a p50 of 3.9–15.5 ms and a max of at most 56 ms at concurrency 1.
In-process it takes about 2 ms: 3 statements, 0.9 ms of SQL, and an execution time of 0.23 ms for the
paged query. The in-process cost of the whole request is about 4.4 ms, broken down as API-key lookup
0.5 ms, rate-limit counter 0.2 ms, org resolution 0.6 ms, service 2.3 ms, response validation 0.5 ms and
JSON rendering 0.2 ms (scratch measurement). The code has no N+1 pattern and no missing index: rows are
fetched by the `(run_id, sku_id)` primary keys or by hash joins over 150 rows. The list also stayed fast while
the worker process ran a forecast: 1,800 sequential requests during 11.7 s gave p50 5.8 ms, p99 10.7 ms and
max 45.5 ms, with no errors. One likely explanation is the e2e development harness, which runs the job worker
**in a thread inside the API process**, so a forecast competes with requests for the GIL. A heavily loaded
machine is another. Neither cause was measured. In the production process layout (separate worker process),
a forecast did not affect list latency.

**Overview (slowest endpoint at every level).** Two pieces of unneeded work were removed in
`backend/src/almanac/services/insights.py`:

1. Weeks were bucketed with `date_trunc('week', day)`. This casts each `date` to `timestamptz`, so every row
   pays for a time-zone conversion. `date_trunc('week', day::timestamp)` gives the same Monday without it. A
   test checks that the buckets are Mondays and that the sums are correct under four session time zones.
   The same expression is used by SKU detail and monitoring. Timed directly (25 alternating runs) the query
   went from a median of 10.6 ms to 7.1 ms. `EXPLAIN ANALYZE` went from 10.7 ms to 7.6 ms.
2. The overview built its top-five list through the paged recommendations function. That function also ran a
   `count(*)` over all joined recommendation rows, and the overview discarded the result. The overview now asks
   for the rows only. A test asserts that the paged count is gone and that the active run is loaded once.

Before and after under the same method. The runs were interleaved (before, after, before, after, before,
after) on the same database, and a fourth run with the change applied is the final run above:

| Measure | before (3 runs) | after (4 runs) |
|---|---|---|
| overview service time in-process, ms (median of 15 calls) | 22.8 / 16.9 / 21.2 | 9.6 / 10.1 / 10.9 / 9.0 |
| overview statements | 9 | 8 |
| weekly history statement in-process, ms | 15.5 / 11.9 / 15.1 | 6.5 / 6.9 / 7.2 / 6.4 |
| overview HTTP p50 at c=1, ms | 33.1 / 14.2 / 27.9 | 12.4 / 21.1 / 18.1 / 19.8 |
| overview HTTP p50 at c=20, ms | 92.2 / 88.2 / 120.0 | 48.9 / 54.4 / 54.9 / 60.4 |
| overview HTTP p95 at c=20, ms | 163.6 / 159.8 / 207.0 | 86.7 / 92.7 / 101.2 / 112.8 |
| overview throughput at c=20, req/s | 205 / 210 / 159 | 379 / 362 / 326 / 309 |

The in-process time and the concurrency-20 numbers moved consistently: overview service time fell by about
half and throughput at c=20 rose by about 1.6–1.9×. At concurrency 1 the HTTP p50 is dominated by machine
noise. The ranges overlap, so no claim is made there. The other endpoints were not changed. Their run-to-run
spread at c=1 (for example recommendations p50 3.9–15.5 ms) shows how large the noise is.

## Frontend production bundle

`npm run build` (`tsc --noEmit && vite build`, Vite 8.4.1) took 2.0 s. The script builds into a temporary
directory and leaves `frontend/dist` untouched. Sizes are raw / gzip -9:

| Asset | raw | gzip |
|---|---:|---:|
| `index-*.js` (entry: React, router, query client, app shell) | 397.8 KB | 122.4 KB |
| `ChartFrame-*.js` (chart library chunk, lazy) | 59.6 KB | 19.2 KB |
| `AccountPage-*.js` (lazy) | 33.7 KB | 11.1 KB |
| `RunDetail-*.js` (lazy) | 17.2 KB | 5.1 KB |
| 29 other lazy route and component chunks | 106.8 KB | 40.8 KB |
| **All JavaScript** | **615.2 KB** | **198.7 KB** |
| CSS (`index-*.css`) | 24.1 KB | 5.2 KB |

The first load of a page that has no chart fetches about 128 KB gzip of JS and CSS (entry plus stylesheet),
plus that route's chunk.

## Limitations

- **Shared, loaded laptop.** The 1-minute load average was 3–8 on 10 cores, and the benchmark ran at
  niceness 15, so other work preempted it. Latencies include scheduling delay, and repeated runs of unchanged
  endpoints differed by up to 4×. Before and after comparisons were interleaved for this reason, and only
  differences that held in every run are reported.
- **Single host.** The client, API, worker and database share the same CPUs, and the asyncio client runs in
  one Python process. At concurrency 20 the client itself competes for CPU. Throughput figures are not
  capacity figures.
- **Small dataset.** The dataset has 150 SKUs and about 62 k daily rows, all of it in shared buffers. The
  business plan allows 25,000 SKUs. Queries that aggregate an organization's whole history (the overview's
  weekly history, the SKU list's 13-week means) grow with row count and were not measured at that size.
- **No network, no TLS, no reverse proxy.** Development settings were used. Only read endpoints were measured,
  each from one tenant with a single active run, and API keys were the only authentication path.
- **Repeated identical requests.** These keep PostgreSQL's caches warm and give no result variety.

## Open issues found

- **Connection churn at concurrency 20.** About 16–27 new PostgreSQL sessions were opened per 330 requests
  at c=20, with about 0–7 at c=5. Each API-key request holds two pooled connections at once: the request
  session, plus a separate connection for the rate-limit counter (`security/ratelimit.hit`). Around 10
  concurrent requests per uvicorn worker therefore exceed `pool_size=10`, and SQLAlchemy opens and then
  closes overflow connections. That probably contributes to the long p95/p99 tails at c=20 on trivial
  endpoints (runs p95 177 ms against p50 31 ms), but this was not isolated. Possible fixes, left untouched
  because they are outside this change: a larger pool, or writing the counter on the request's connection.
- **API-key rate limit against load tests.** At 600 requests per minute per key, one client cannot measure
  more than 10 req/s with a single key. That is by design, so the benchmark spreads its load over 20 keys.
- **The 4 s observation** is unexplained (see above). Running the in-thread worker harness during a forecast
  would confirm or rule out GIL contention.
