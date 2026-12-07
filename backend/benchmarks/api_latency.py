# Imports of almanac and the database drivers happen after the environment is configured; subprocesses
# run this interpreter, uvicorn and npm with fixed arguments; credentials are for a throwaway local stack.
# ruff: noqa: PLC0415, PLR0915, PLR0917, S105, S603
"""API latency benchmark on a local, single-host stack.

Starts a throwaway PostgreSQL (pgserver), applies the migrations, runs the production API entry point
(``almanac.cli.serve_api``: uvicorn with 2 workers) and one worker process, seeds one organization with
the demo dataset through the real upload endpoint, runs one forecast, creates read API keys and measures
the latency of the main read endpoints with ``httpx.AsyncClient`` at several concurrency levels. Then it
profiles every endpoint's service function in-process (statement count and database time) and runs
``EXPLAIN (ANALYZE, BUFFERS)`` on the slowest endpoint's slowest statement, as the application role with
row-level security in force.

Usage (from ``backend/``, at low priority on a shared machine)::

    python benchmarks/api_latency.py --work-dir /tmp/almanac-bench --label before
    python benchmarks/api_latency.py --work-dir /tmp/almanac-bench --label after   # reuses the seeded data
    python benchmarks/api_latency.py --frontend-only                             # bundle sizes only

With ``--work-dir`` the database, blob store and seeded state are kept between runs (the forecast is then
not repeated); without it everything lives in a temporary directory that is deleted at the end.

The API key rate limit (600 requests a minute per key) is far below what a load test sends, so the script
raises the organization to the ``business`` plan with an admin SQL statement (plans are normally set by
Stripe webhooks) and spreads requests round-robin over 20 read keys. Responses with status 429 are still
counted, separately, so a run that hit the limit is visible.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import cProfile
import gzip
import io
import json
import os
import platform
import pstats
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from datetime import UTC, datetime
from importlib import metadata
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy.pool import NullPool

BACKEND = Path(__file__).resolve().parents[1]
ROOT = BACKEND.parent
RESULTS = ROOT / "docs/performance/results"
DEMO = BACKEND / "src/almanac/demo"
PASSWORD = "correct horse battery staple"
EMAIL = "loadtest@example.com"
APP_PASSWORD = "bench-app-pw"
N_KEYS = 20


# --- environment ---------------------------------------------------------------------------------


def _run(cmd: list[str], cwd: Path | None = None) -> str:
    try:
        return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, check=False).stdout.strip()
    except OSError:
        return ""


def environment() -> dict[str, Any]:
    """Like ``research/common.environment``: hardware, versions, git commit, load."""
    packages = (
        "fastapi",
        "uvicorn",
        "starlette",
        "pydantic",
        "sqlalchemy",
        "psycopg",
        "httpx",
        "numpy",
        "pandas",
    )
    versions = {}
    for package in packages:
        try:
            versions[package] = metadata.version(package)
        except metadata.PackageNotFoundError:
            continue
    memsize = _run(["sysctl", "-n", "hw.memsize"])
    return {
        "timestamp": datetime.now(UTC).isoformat(timespec="seconds"),
        "platform": platform.platform(),
        "machine": platform.machine(),
        "cpu": _run(["sysctl", "-n", "machdep.cpu.brand_string"]) or platform.processor(),
        "cpu_count": os.cpu_count(),
        "ram_gb": round(int(memsize) / 2**30, 1) if memsize.isdigit() else None,
        "python": platform.python_version(),
        "node": _run(["node", "--version"]),
        "packages": versions,
        "git_commit": _run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT),
        "git_dirty_files": len(_run(["git", "status", "--porcelain"], cwd=ROOT).splitlines()),
        "niceness": os.nice(0),
        "load_average": [round(x, 2) for x in os.getloadavg()],
    }


# --- stack ---------------------------------------------------------------------------------------


class Stack:
    """PostgreSQL + migrations + API (2 uvicorn workers) + 1 worker, all owned by this process."""

    def __init__(self, work_dir: Path, port: int) -> None:
        self.work_dir = work_dir
        self.port = port
        self.base = f"http://127.0.0.1:{port}"
        self.procs: list[subprocess.Popen[bytes]] = []
        self.server: Any = None

    def start_database(self, *, keep: bool) -> None:
        import pgserver
        from sqlalchemy import create_engine, text

        self.server = pgserver.get_server(self.work_dir / "pg", cleanup_mode="stop" if keep else "delete")
        socket_dir = urlsplit(self.server.get_uri()).query.removeprefix("host=")
        root = create_engine(
            f"postgresql+psycopg://postgres@/postgres?host={socket_dir}", isolation_level="AUTOCOMMIT"
        )
        with root.connect() as c:
            if not c.execute(text("SELECT 1 FROM pg_database WHERE datname = 'almanac_bench'")).first():
                c.execute(text("CREATE DATABASE almanac_bench"))
            self.pg_version = c.execute(text("SHOW server_version")).scalar_one()
        root.dispose()
        self.admin_url = f"postgresql+psycopg://postgres@/almanac_bench?host={socket_dir}"
        self.app_url = f"postgresql+psycopg://almanac_app:{APP_PASSWORD}@/almanac_bench?host={socket_dir}"
        os.environ.update(self.env())
        from alembic import command
        from alembic.config import Config

        cwd = os.getcwd()
        os.chdir(BACKEND)
        try:
            command.upgrade(Config(str(BACKEND / "alembic.ini")), "head")
        finally:
            os.chdir(cwd)
        admin = create_engine(self.admin_url, isolation_level="AUTOCOMMIT")
        with admin.connect() as c:
            c.execute(text(f"ALTER ROLE almanac_app LOGIN PASSWORD '{APP_PASSWORD}'"))
        admin.dispose()

    def env(self) -> dict[str, str]:
        return {
            "ALMANAC_ENVIRONMENT": "development",
            "ALMANAC_DATABASE_ADMIN_URL": self.admin_url,
            "ALMANAC_DATABASE_URL": self.app_url,
            "ALMANAC_SECRET_KEY": "benchmark-local-secret-key-0123456789abcdef",
            "ALMANAC_ENCRYPTION_KEY": base64.b64encode(b"b" * 32).decode(),
            "ALMANAC_COOKIE_SECURE": "false",
            "ALMANAC_MAIL_BACKEND": "console",
            "ALMANAC_STORAGE_DIR": str(self.work_dir / "storage"),
            "ALMANAC_LOG_JSON": "false",
            "ALMANAC_LOG_LEVEL": "WARNING",
            "ALMANAC_ALLOWED_HOSTS": '["localhost", "127.0.0.1"]',
            "ALMANAC_PUBLIC_URL": f"http://localhost:{self.port}",
            "ALMANAC_WORKER_POLL_SECONDS": "0.5",
            "ALMANAC_FORECAST_THREADS": "1",
            "ALMANAC_HOST": "127.0.0.1",
            "ALMANAC_PORT": str(self.port),
            "ALMANAC_WEB_CONCURRENCY": "2",
            "OMP_NUM_THREADS": "1",
        }

    def _spawn(self, name: str, cmd: list[str]) -> None:
        log = (self.work_dir / f"{name}.log").open("ab")
        env = {**os.environ, **self.env()}
        self.procs.append(
            subprocess.Popen(
                cmd, cwd=BACKEND, env=env, stdout=log, stderr=subprocess.STDOUT, start_new_session=True
            )
        )

    def start_processes(self) -> None:
        import httpx

        self._spawn(
            "worker", [sys.executable, __file__, "--role", "worker", "--work-dir", str(self.work_dir)]
        )
        self._spawn("api", [sys.executable, "-c", "from almanac.cli import serve_api; serve_api()"])
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            try:
                if (
                    httpx.get(f"{self.base}/readyz", headers={"Host": "localhost"}, timeout=2).status_code
                    == 200
                ):
                    return
            except httpx.HTTPError:
                pass
            if any(p.poll() is not None for p in self.procs):
                break
            time.sleep(0.5)
        raise RuntimeError(f"stack did not become ready; see logs in {self.work_dir}")

    def stop(self) -> None:
        for proc in self.procs:
            if proc.poll() is None:
                os.killpg(proc.pid, signal.SIGTERM)
        for proc in self.procs:
            try:
                proc.wait(timeout=25)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait()
        self.procs.clear()
        if self.server is not None:
            self.server.cleanup()
            self.server = None


def worker_role(work_dir: Path) -> None:
    """The worker process: the production worker loop, with console mail also written to a file so the
    benchmark can read the verification link."""
    from almanac import mail
    from almanac.cli import run_worker

    outbox = work_dir / "outbox.jsonl"
    original = mail.ConsoleMailer.send

    def send(self: mail.ConsoleMailer, email: mail.Email) -> None:
        original(self, email)
        with outbox.open("a") as handle:
            handle.write(json.dumps({"to": email.to, "subject": email.subject, "text": email.text}) + "\n")

    mail.ConsoleMailer.send = send  # type: ignore[method-assign]
    run_worker()


# --- seeding -------------------------------------------------------------------------------------


def _wait(predicate: Callable[[], Any], timeout: float, what: str, interval: float = 1.0) -> Any:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(interval)
    raise TimeoutError(what)


def seed(stack: Stack) -> dict[str, Any]:
    """Register, verify, sign in, create an org, upload the demo files, run one forecast, create keys."""
    import httpx
    from sqlalchemy import create_engine, text

    client = httpx.Client(base_url=f"{stack.base}/api/v1", headers={"Host": "localhost"}, timeout=120)

    def call(method: str, path: str, **kwargs: Any) -> httpx.Response:
        headers = kwargs.pop("headers", {})
        if method != "GET" and client.cookies.get("almanac_csrf"):
            headers["X-CSRF-Token"] = client.cookies.get("almanac_csrf")
        response = client.request(method, path, headers=headers, **kwargs)
        if response.status_code >= 400:
            raise RuntimeError(f"{method} {path}: {response.status_code} {response.text[:300]}")
        return response

    call("POST", "/auth/register", json={"email": EMAIL, "password": PASSWORD, "display_name": "Bench"})
    outbox = stack.work_dir / "outbox.jsonl"

    def token() -> str | None:
        if not outbox.exists():
            return None
        found = re.findall(r"verify-email\?token=([\w-]+)", outbox.read_text())
        return found[-1] if found else None

    call(
        "POST",
        "/auth/verify-email",
        json={"token": _wait(token, 60, "verification email"), "password": PASSWORD},
    )
    call("POST", "/auth/login", json={"email": EMAIL, "password": PASSWORD})
    slug = call("POST", "/orgs", json={"name": "Benchmark Gifts"}).json()["slug"]
    admin = create_engine(stack.admin_url)
    with admin.begin() as c:
        c.execute(text("UPDATE organizations SET plan = 'business' WHERE slug = :slug"), {"slug": slug})
    admin.dispose()

    timings: dict[str, float] = {}
    files = [
        ("catalog", "demo_catalog.csv", (DEMO / "demo_catalog.csv").read_bytes()),
        (
            "sales",
            "online_retail_sales.csv",
            gzip.decompress((DEMO / "online_retail_sales.csv.gz").read_bytes()),
        ),
    ]
    uploads = []
    for kind, name, body in files:
        started = time.perf_counter()
        upload = call(
            "POST", f"/orgs/{slug}/uploads", data={"kind": kind}, files={"file": (name, body, "text/csv")}
        )
        upload_id = upload.json()["id"]

        def done(upload_id: str = upload_id) -> dict[str, Any] | None:
            row = call("GET", f"/orgs/{slug}/uploads/{upload_id}").json()
            return row if row["status"] in ("completed", "failed") else None

        row = _wait(done, 300, f"{kind} upload", interval=0.5)
        timings[f"upload_{kind}_seconds"] = round(time.perf_counter() - started, 2)
        if row["status"] != "completed":
            raise RuntimeError(f"{kind} upload failed: {row['error']}")
        uploads.append({"kind": kind, "bytes": len(body), "rows": row["row_count"], "layout": row["layout"]})

    started = time.perf_counter()
    run_id = call("POST", f"/orgs/{slug}/runs", json={}).json()["id"]

    def finished() -> dict[str, Any] | None:
        row = call("GET", f"/orgs/{slug}/runs/{run_id}").json()
        return row if row["status"] in ("succeeded", "failed", "cancelled") else None

    run = _wait(finished, 900, "forecast run", interval=1.0)
    wall = round(time.perf_counter() - started, 1)
    if run["status"] != "succeeded":
        raise RuntimeError(f"forecast run {run['status']}: {run['error']}")
    server_seconds = (
        datetime.fromisoformat(run["finished_at"]) - datetime.fromisoformat(run["started_at"])
    ).total_seconds()
    keys = [
        call("POST", f"/orgs/{slug}/api-keys", json={"name": f"bench-read-{i}", "scope": "read"}).json()[
            "secret"
        ]
        for i in range(N_KEYS)
    ]
    sku = call("GET", f"/orgs/{slug}/skus", params={"sort": "demand", "page_size": 1}).json()["items"][0][
        "code"
    ]
    client.close()
    return {
        "slug": slug,
        "run_id": run_id,
        "sku": sku,
        "keys": keys,
        "seed": {
            "uploads": uploads,
            **timings,
            "forecast": {
                "wall_seconds_from_request": wall,
                "server_seconds_started_to_finished": round(server_seconds, 1),
                "n_series": run["n_series"],
                "data_end": run["data_end"],
                "horizon_weeks": run["config"].get("horizon"),
                "stage_timings_seconds": (run["report"] or {}).get("timings_seconds"),
                "forecast_threads": 1,
            },
        },
    }


# --- load ----------------------------------------------------------------------------------------


def endpoints(state: dict[str, Any]) -> dict[str, str]:
    org = f"/api/v1/orgs/{state['slug']}"
    return {
        "overview": f"{org}/overview",
        "recommendations": f"{org}/recommendations?filter=all&page=1&page_size=50",
        "skus": f"{org}/skus?page=1&page_size=50",
        "sku_detail": f"{org}/skus/{state['sku']}",
        "runs": f"{org}/runs",
        "monitoring": f"{org}/monitoring",
    }


async def _measure(
    base: str, path: str, keys: list[str], concurrency: int, n: int, warmup: int
) -> dict[str, Any]:
    import httpx
    import numpy as np

    limits = httpx.Limits(max_connections=concurrency, max_keepalive_connections=concurrency)
    async with httpx.AsyncClient(
        base_url=base, headers={"Host": "localhost"}, limits=limits, timeout=60
    ) as client:
        counter = {"i": 0}
        latencies: list[float] = []
        statuses: dict[int, int] = {}
        sizes: list[int] = []

        async def one(record: bool) -> None:
            i = counter["i"]
            counter["i"] += 1
            headers = {"Authorization": f"Bearer {keys[i % len(keys)]}"}
            started = time.perf_counter()
            try:
                response = await client.get(path, headers=headers)
                code = response.status_code
                size = len(response.content)
            except httpx.HTTPError:
                code, size = -1, 0
            elapsed = time.perf_counter() - started
            if record:
                latencies.append(elapsed)
                statuses[code] = statuses.get(code, 0) + 1
                sizes.append(size)

        async def loop(total: int, record: bool) -> None:
            remaining = {"n": total}

            async def task() -> None:
                while remaining["n"] > 0:
                    remaining["n"] -= 1
                    await one(record)

            await asyncio.gather(*(task() for _ in range(concurrency)))

        await loop(warmup, record=False)
        started = time.perf_counter()
        await loop(n, record=True)
        wall = time.perf_counter() - started
    ms = np.array(latencies) * 1000
    ok = statuses.get(200, 0)
    return {
        "concurrency": concurrency,
        "requests": n,
        "warmup": warmup,
        "p50_ms": round(float(np.percentile(ms, 50)), 1),
        "p95_ms": round(float(np.percentile(ms, 95)), 1),
        "p99_ms": round(float(np.percentile(ms, 99)), 1),
        "max_ms": round(float(ms.max()), 1),
        "mean_ms": round(float(ms.mean()), 1),
        "throughput_rps": round(n / wall, 1),
        "errors": n - ok,
        "rate_limited": statuses.get(429, 0),
        "statuses": {str(k): v for k, v in sorted(statuses.items())},
        "response_bytes": int(np.median(sizes)) if sizes else 0,
        "wall_seconds": round(wall, 2),
    }


def load_test(
    stack: Stack, state: dict[str, Any], levels: list[int], n: int, warmup: int
) -> list[dict[str, Any]]:
    from sqlalchemy import create_engine, text

    admin = create_engine(stack.admin_url, poolclass=NullPool)
    sessions_sql = text(
        "SELECT (SELECT sessions FROM pg_stat_database WHERE datname = current_database()),"
        " (SELECT count(*) FROM pg_stat_activity"
        "  WHERE datname = current_database() AND usename = 'almanac_app')"
    )

    def sessions() -> tuple[int, int]:
        with admin.connect() as c:
            c.execute(text("SELECT pg_stat_clear_snapshot()"))
            opened, open_now = c.execute(sessions_sql).one()
        return int(opened), int(open_now)

    # Back-to-back runs share the per-key, per-minute rate-limit windows: start every run from zero.
    with admin.begin() as c:
        c.execute(text("DELETE FROM rate_limit_counters WHERE bucket LIKE 'api-key:%'"))
    results = []
    for concurrency in levels:
        for name, path in endpoints(state).items():
            opened_before, _ = sessions()
            row = asyncio.run(_measure(stack.base, path, state["keys"], concurrency, n, warmup))
            opened_after, open_now = sessions()
            row = {
                "endpoint": name,
                "path": path.split("/", 5)[-1],
                **row,
                # PostgreSQL sessions opened during warm-up + measurement (less this script's 2 probes; the
                # counter is flushed lazily, so it can lag) and app-role connections open afterwards.
                "pg_sessions_opened": opened_after - opened_before - 1,
                "pg_app_connections_after": open_now,
            }
            print(
                f"  c={concurrency:<3} {name:<16} p50 {row['p50_ms']:>7} p95 {row['p95_ms']:>7} "
                f"p99 {row['p99_ms']:>7} ms  {row['throughput_rps']:>6} req/s  errors {row['errors']}",
                flush=True,
            )
            results.append(row)
    admin.dispose()
    return results


def first_requests(stack: Stack, state: dict[str, Any]) -> dict[str, Any]:
    """One request per endpoint on a fresh connection right after the API started (cold caches and pools in
    whichever uvicorn worker accepts the connection)."""
    import httpx

    headers = {"Host": "localhost", "Authorization": f"Bearer {state['keys'][0]}"}
    out = {}
    with httpx.Client(base_url=stack.base, headers=headers, timeout=60) as client:
        for name, path in endpoints(state).items():
            started = time.perf_counter()
            response = client.get(path)
            out[name] = {
                "ms": round((time.perf_counter() - started) * 1000, 1),
                "status": response.status_code,
            }
    return out


def during_forecast(stack: Stack, state: dict[str, Any]) -> dict[str, Any]:
    """Sequential recommendation-list requests while the worker process runs a second forecast. Leaves the
    new run active, so run this last."""
    import httpx
    import numpy as np

    browser = httpx.Client(base_url=f"{stack.base}/api/v1", headers={"Host": "localhost"}, timeout=60)
    browser.post("/auth/login", json={"email": EMAIL, "password": PASSWORD}).raise_for_status()
    csrf = {"X-CSRF-Token": browser.cookies.get("almanac_csrf") or ""}
    run = browser.post(f"/orgs/{state['slug']}/runs", json={}, headers=csrf)
    run.raise_for_status()
    run_url = f"/orgs/{state['slug']}/runs/{run.json()['id']}"
    path = endpoints(state)["recommendations"]
    latencies: list[float] = []
    statuses: dict[int, int] = {}
    started = time.perf_counter()
    status = "queued"
    with httpx.Client(base_url=stack.base, headers={"Host": "localhost"}, timeout=60) as client:
        while time.perf_counter() - started < 600:
            key = state["keys"][len(latencies) % len(state["keys"])]
            t0 = time.perf_counter()
            code = client.get(path, headers={"Authorization": f"Bearer {key}"}).status_code
            latencies.append(time.perf_counter() - t0)
            statuses[code] = statuses.get(code, 0) + 1
            if len(latencies) % 10 == 0:
                status = browser.get(run_url).json()["status"]
                if status not in ("queued", "running"):
                    break
    browser.close()
    ms = np.array(latencies) * 1000
    return {
        "endpoint": "recommendations",
        "concurrency": 1,
        "run_status": status,
        "seconds": round(time.perf_counter() - started, 1),
        "requests": len(latencies),
        "p50_ms": round(float(np.percentile(ms, 50)), 1),
        "p95_ms": round(float(np.percentile(ms, 95)), 1),
        "p99_ms": round(float(np.percentile(ms, 99)), 1),
        "max_ms": round(float(ms.max()), 1),
        "statuses": {str(k): v for k, v in sorted(statuses.items())},
    }


# --- in-process profile --------------------------------------------------------------------------


def profile(state: dict[str, Any], slowest: str, repeats: int) -> dict[str, Any]:
    """Call each endpoint's service function in this process with the same tenant context the API uses,
    recording statements and database time; cProfile the slowest endpoint; EXPLAIN its slowest query."""
    from sqlalchemy import create_engine, event, text

    from almanac.db.models import Organization
    from almanac.db.session import DbContext, get_engine, get_sessionmaker, set_context
    from almanac.services import insights, runs
    from almanac.services.access import OrgAccess

    engine = get_engine()
    statements: list[tuple[str, Any, float]] = []
    pending: dict[int, float] = {}

    def before(conn: Any, cursor: Any, statement: str, params: Any, context: Any, many: bool) -> None:
        pending[id(cursor)] = time.perf_counter()

    def after(conn: Any, cursor: Any, statement: str, params: Any, context: Any, many: bool) -> None:
        statements.append(
            (statement, params, time.perf_counter() - pending.pop(id(cursor), time.perf_counter()))
        )

    admin = create_engine(os.environ["ALMANAC_DATABASE_ADMIN_URL"])
    with admin.connect() as c:
        org_id = c.execute(
            text("SELECT id FROM organizations WHERE slug = :s"), {"s": state["slug"]}
        ).scalar_one()
    admin.dispose()

    def session_for() -> tuple[Any, OrgAccess]:
        db = get_sessionmaker()()
        set_context(db, DbContext(org_id=org_id))
        org = db.get(Organization, org_id)
        return db, OrgAccess(org=org, role="viewer", user=None, api_key=None, ip_address=None)

    calls: dict[str, Callable[[Any, OrgAccess], Any]] = {
        "overview": insights.overview,
        "recommendations": lambda db, a: insights.recommendations(
            db, a, run_id=None, only_reorder=False, search=None, sort="urgency", page=1, page_size=50
        ),
        "skus": lambda db, a: insights.list_skus(
            db, a, search=None, demand_class=None, page=1, page_size=50, sort="code"
        ),
        "sku_detail": lambda db, a: insights.sku_detail(db, a, state["sku"]),
        "runs": lambda db, a: runs.list_runs(db, a, page=1, page_size=25),
        "monitoring": insights.monitoring,
    }
    out: dict[str, Any] = {}
    event.listen(engine, "before_cursor_execute", before)
    event.listen(engine, "after_cursor_execute", after)
    try:
        for name, fn in calls.items():
            per_call = []
            for _ in range(repeats):
                db, access = session_for()
                statements.clear()
                started = time.perf_counter()
                fn(db, access)
                total = time.perf_counter() - started
                db.rollback()
                db.close()
                per_call.append((total, list(statements)))
            per_call.sort(key=lambda item: item[0])
            total, stmts = per_call[len(per_call) // 2]  # the median call
            sql = sum(s[2] for s in stmts)
            top = max(stmts, key=lambda s: s[2])
            out[name] = {
                "median_total_ms": round(total * 1000, 2),
                "median_sql_ms": round(sql * 1000, 2),
                "statements": len(stmts),
                "slowest_statement_ms": round(top[2] * 1000, 2),
                "slowest_statement": " ".join(top[0].split())[:600],
                "_slowest": top,
                "_all": [[round(st[2] * 1000, 2), " ".join(st[0].split())[:160]] for st in stmts],
            }
        targets = list(dict.fromkeys([slowest, "recommendations"]))
        profiles = {}
        for target in targets:
            db, access = session_for()
            profiler = cProfile.Profile()
            profiler.enable()
            for _ in range(repeats):
                calls[target](db, access)
            profiler.disable()
            db.rollback()
            db.close()
            profiles[target] = profiler
    finally:
        event.remove(engine, "before_cursor_execute", before)
        event.remove(engine, "after_cursor_execute", after)
    detail = {}
    for target in targets:
        buffer = io.StringIO()
        pstats.Stats(profiles[target], stream=buffer).sort_stats("cumulative").print_stats(16)
        lines = [
            line.replace(str(BACKEND / ".venv/lib/python3.12/site-packages") + "/", "").replace(
                str(BACKEND) + "/", ""
            )
            for line in buffer.getvalue().splitlines()
            if line.strip()
        ]
        statement, params, _ = out[target]["_slowest"]
        db, _ = session_for()
        plan = [
            r[0] for r in db.connection().exec_driver_sql("EXPLAIN (ANALYZE, BUFFERS) " + statement, params)
        ]
        db.rollback()
        db.close()
        text_plan = "\n".join(plan)
        timing = {
            k: float(m.group(1))
            for k in ("Planning Time", "Execution Time")
            for m in [re.search(rf"{k}: ([\d.]+) ms", text_plan)]
            if m
        }
        detail[target] = {
            "statements_ms": out[target]["_all"],
            "explain_analyze_buffers": {"statement": " ".join(statement.split()), "plan": plan, **timing},
            "cprofile_cumulative_top": lines[:30],
        }
    for value in out.values():
        value.pop("_slowest")
        value.pop("_all")
    return {"repeats": repeats, "endpoints": out, "slowest_endpoint": slowest, "detail": detail}


def table_sizes(stack: Stack) -> dict[str, int]:
    from sqlalchemy import create_engine, text

    admin = create_engine(stack.admin_url)
    with admin.connect() as c:
        rows = {
            t: int(c.execute(text(f"SELECT count(*) FROM {t}")).scalar_one())  # noqa: S608 - fixed names
            for t in (
                "skus",
                "demand_daily",
                "forecast_runs",
                "forecast_values",
                "recommendations",
                "run_series",
            )
        }
    admin.dispose()
    return rows


# --- frontend ------------------------------------------------------------------------------------


def frontend_bundle() -> dict[str, Any]:
    """``npm run build`` (type check + Vite production build) into a temporary directory, so a dev server
    serving ``frontend/dist`` is not disturbed; sizes raw and gzip -9 per asset."""
    frontend = ROOT / "frontend"
    npm = shutil.which("npm")
    if npm is None:
        return {"error": "npm not found"}
    out_dir = Path(tempfile.mkdtemp(prefix="almanac-bundle-"))
    started = time.perf_counter()
    proc = subprocess.run(
        [npm, "run", "build", "--", "--outDir", str(out_dir), "--emptyOutDir"],
        cwd=frontend,
        capture_output=True,
        text=True,
        check=False,
    )
    seconds = round(time.perf_counter() - started, 1)
    if proc.returncode != 0:
        shutil.rmtree(out_dir, ignore_errors=True)
        return {"error": (proc.stdout + proc.stderr)[-2000:]}
    assets = []
    for path in sorted(out_dir.rglob("*")):
        if path.is_file() and path.suffix in (".js", ".css", ".html", ".svg"):
            raw = path.read_bytes()
            assets.append(
                {
                    "file": str(path.relative_to(out_dir)),
                    "bytes": len(raw),
                    "gzip_bytes": len(gzip.compress(raw, compresslevel=9)),
                }
            )
    shutil.rmtree(out_dir, ignore_errors=True)
    js = [a for a in assets if a["file"].endswith(".js")]
    css = [a for a in assets if a["file"].endswith(".css")]
    vite_lines = [
        ln.replace(str(out_dir), "<outDir>")
        for ln in proc.stdout.splitlines()
        if "kB" in ln or "built in" in ln
    ]
    return {
        "build_seconds": seconds,
        "assets": assets,
        "total_js_bytes": sum(a["bytes"] for a in js),
        "total_js_gzip_bytes": sum(a["gzip_bytes"] for a in js),
        "total_css_bytes": sum(a["bytes"] for a in css),
        "total_css_gzip_bytes": sum(a["gzip_bytes"] for a in css),
        "vite_output": vite_lines,
    }


# --- main ----------------------------------------------------------------------------------------


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--role", choices=["bench", "worker"], default="bench", help=argparse.SUPPRESS)
    parser.add_argument("--work-dir", type=Path, help="keep database and seeded state here between runs")
    parser.add_argument("--port", type=int, default=8772)
    parser.add_argument("--levels", default="1,5,20")
    parser.add_argument("--requests", type=int, default=300)
    parser.add_argument("--warmup", type=int, default=30)
    parser.add_argument("--repeats", type=int, default=15, help="in-process profile calls per endpoint")
    parser.add_argument("--label", default="", help="suffix for the result file, e.g. before/after")
    parser.add_argument("--frontend", action="store_true", help="also run npm run build and record sizes")
    parser.add_argument("--frontend-only", action="store_true")
    parser.add_argument(
        "--during-forecast", action="store_true", help="finally, measure the list during a second forecast"
    )
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if args.role == "worker":
        worker_role(args.work_dir)
        return

    date = datetime.now(UTC).date().isoformat()
    out = args.out or RESULTS / f"api_latency_{date}{'_' + args.label if args.label else ''}.json"
    started = time.perf_counter()
    result: dict[str, Any] = {"environment_before": environment()}
    if args.frontend_only:
        result["frontend_bundle"] = frontend_bundle()
        _write(out, result, started)
        return

    keep = args.work_dir is not None
    work_dir = args.work_dir or Path(tempfile.mkdtemp(prefix="almanac-bench-"))
    work_dir.mkdir(parents=True, exist_ok=True)
    stack = Stack(work_dir, args.port)
    try:
        print("starting database and migrating", flush=True)
        stack.start_database(keep=keep)
        stack.start_processes()
        state_file = work_dir / "state.json"
        if state_file.exists():
            state = json.loads(state_file.read_text())
            print(f"reusing seeded org {state['slug']}", flush=True)
            result["seed_reused"] = True
        else:
            print("seeding demo data and running one forecast", flush=True)
            state = seed(stack)
            state_file.write_text(json.dumps(state))
            result["seed_reused"] = False
        result["seed"] = state["seed"]
        result["dataset"] = table_sizes(stack)
        result["postgres"] = stack.pg_version
        result["first_requests_after_start"] = first_requests(stack, state)
        levels = [int(x) for x in args.levels.split(",")]
        print(f"load test: levels {levels}, {args.requests} requests after {args.warmup} warm-up", flush=True)
        result["method"] = {
            "client": "httpx.AsyncClient in one asyncio process on the same host",
            "auth": f"read API keys (Bearer), round-robin over {len(state['keys'])} keys",
            "requests_per_level": args.requests,
            "warmup_per_level": args.warmup,
            "levels": levels,
            "api": "almanac.cli.serve_api, uvicorn 2 workers, pool size 10 each",
            "worker": "1 process, idle during the load test",
        }
        result["latency"] = load_test(stack, state, levels, args.requests, args.warmup)
        first = [r for r in result["latency"] if r["concurrency"] == levels[0]]
        slowest = max(first, key=lambda r: r["p50_ms"])["endpoint"]
        print(f"profiling (slowest endpoint at c={levels[0]}: {slowest})", flush=True)
        result["profile"] = profile(state, slowest, args.repeats)
        if args.during_forecast:
            print("recommendations during a second forecast", flush=True)
            result["during_forecast"] = during_forecast(stack, state)
    finally:
        stack.stop()
        if not keep:
            shutil.rmtree(work_dir, ignore_errors=True)
    if args.frontend:
        result["frontend_bundle"] = frontend_bundle()
    _write(out, result, started)


def _write(out: Path, result: dict[str, Any], started: float) -> None:
    result["environment_after"] = environment()
    result["benchmark_wall_seconds"] = round(time.perf_counter() - started, 1)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=2, default=str) + "\n")
    print(f"wrote {out} in {result['benchmark_wall_seconds']} s", flush=True)


if __name__ == "__main__":
    main()
