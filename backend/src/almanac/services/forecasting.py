"""Executes a forecast run inside the worker: load the organization's demand, run the engine, size orders,
and store forecasts, recommendations and the run report atomically.

The run is retried as a whole if the worker dies; writing its output deletes any partial output for the
same run first, inside the same transaction, so a retry can never leave duplicates or a mix of attempts.
Only the worker that holds the run's job writes to it: a worker that lost its lease leaves the run to the
one that took the job over, and a run that is no longer running (cancelled, or finished by another worker)
is never overwritten. When the job dies (the last attempt failed, or the worker was killed during it),
:func:`fail_abandoned` fails the run so it does not block the organization.

Inputs are read in one REPEATABLE READ transaction, so the coverage, demand and catalogue all come from
the same moment. The forecast starts after the last complete week the sales uploads cover (weeks with no
sale at the end of the data are real zero-demand weeks, not missing ones). Gaps between uploads longer than
:data:`~almanac.services.runs.TOLERATED_GAP_DAYS` fail the run; shorter ones are listed in its report.
"""

from __future__ import annotations

import hashlib
import io
import math
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

import numpy as np
import pandas as pd
import structlog
from psycopg import errors as pg_errors
from sqlalchemy import delete, select, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from almanac.config import Settings
from almanac.db.models import (
    DemandDaily,
    ForecastRun,
    ForecastValue,
    Organization,
    Recommendation,
    RunSeries,
    Sku,
)
from almanac.db.session import DbContext, session_scope
from almanac.engine.calendar import complete_weeks, daily_to_weekly, regularize
from almanac.engine.inventory import recommend
from almanac.engine.pipeline import forecast
from almanac.engine.types import (
    PERIOD,
    SERIES,
    ForecastConfig,
    ForecastOutput,
    StockPosition,
    quantile_column,
)
from almanac.jobs.worker import JobContext, LeaseLost, Retryable, Shutdown
from almanac.services import runs
from almanac.storage import LocalBlobStore

log = structlog.get_logger(__name__)

PROGRESS_INTERVAL_SECONDS = 1.0
MAX_HORIZON = 26
TIMEOUT_MESSAGE = (
    "Reading or saving this organization's data took longer than the worker's statement timeout. An "
    "operator can raise ALMANAC_WORKER_STATEMENT_TIMEOUT_MS."
)
RETRIES_EXHAUSTED_MESSAGE = "The database was unavailable on every attempt. Start the forecast again."
ABANDONED_MESSAGE = (
    "The forecast stopped before it finished (the worker was interrupted, for example restarted or out of "
    "memory, on its last attempt). Start it again; if it keeps happening, ask an operator to check the "
    "worker."
)


class RunCancelled(Exception):
    """The run must not be written any more: the user cancelled it, or it is no longer running."""


class CoverageGaps(ValueError):
    """The sales uploads leave a gap long enough to hide weeks of demand."""

    def __init__(self, gaps: list[tuple[date, date]]) -> None:
        super().__init__(runs.gap_message(gaps))
        self.gaps = gaps


@dataclass(frozen=True, slots=True)
class LoadedData:
    panel: pd.DataFrame
    skus: pd.DataFrame
    data_start: date
    data_end: date
    partial_weeks_dropped: int
    coverage_gaps: tuple[tuple[date, date], ...] = ()
    """Short gaps between uploads (counted as days without sales)."""


def load_data(db: Session, org_id: uuid.UUID) -> LoadedData:
    """Weekly regular panel of the organization's demand over the calendar range its sales uploads cover.

    The panel ends at the last complete week of that range, even when no SKU sold anything in its last
    weeks. Raises :class:`CoverageGaps` when the uploads leave a gap longer than
    :data:`~almanac.services.runs.TOLERATED_GAP_DAYS`.
    """
    coverage = runs.sales_coverage(db, org_id)
    if coverage is None:
        raise ValueError("no completed sales upload")
    if coverage.blocking_gaps:
        raise CoverageGaps(coverage.blocking_gaps)
    data_start, data_end = coverage.start, coverage.end
    connection = db.connection()
    daily = pd.read_sql(
        select(
            DemandDaily.sku_id.label(SERIES),
            DemandDaily.day.label("date"),
            DemandDaily.quantity.label("quantity"),
            DemandDaily.stockout.label("stockout"),
        ).where(DemandDaily.org_id == org_id),
        connection,
    )
    skus = pd.read_sql(
        select(
            Sku.id,
            Sku.code,
            Sku.unit_cost,
            Sku.lead_time_weeks,
            Sku.review_period_weeks,
            Sku.service_level,
            Sku.on_hand,
            Sku.on_order,
            Sku.on_order_eta,
            Sku.moq,
            Sku.pack_size,
        ).where(Sku.org_id == org_id, Sku.is_active),
        connection,
    )
    active = set(skus["id"])
    daily = daily.loc[daily[SERIES].isin(active)]
    if daily.empty:
        raise ValueError("no demand for active SKUs")
    daily[SERIES] = daily[SERIES].astype(str)
    daily["date"] = pd.to_datetime(daily["date"])
    daily["quantity"] = daily["quantity"].astype("float64")
    weekly, dropped = daily_to_weekly(
        daily[[SERIES, "date", "quantity"]],
        data_start=pd.Timestamp(data_start),
        data_end=pd.Timestamp(data_end),
    )
    stockout_weeks = (
        daily.loc[daily["stockout"].astype(bool)]
        .assign(**{PERIOD: lambda f: f["date"] - pd.to_timedelta(f["date"].dt.weekday, unit="D")})
        .drop_duplicates([SERIES, PERIOD])[[SERIES, PERIOD]]
        .assign(in_stock=False)
    )
    weekly = weekly.merge(stockout_weeks, on=[SERIES, PERIOD], how="left")
    weekly["in_stock"] = weekly["in_stock"].astype("boolean").fillna(True).astype(bool)
    _, last_full = complete_weeks(pd.Timestamp(data_start), pd.Timestamp(data_end))
    panel = regularize(weekly, end=last_full)
    skus["id"] = skus["id"].astype(str)
    for column in ("lead_time_weeks", "review_period_weeks"):
        skus[column] = pd.to_numeric(skus[column], errors="raise").astype("Float64")
    return LoadedData(panel, skus, data_start, data_end, dropped, tuple(coverage.gaps))


def _arrival_week(eta: date | None, first_week: date, lead_time: int) -> int:
    """Week in which outstanding stock is on the shelf (1 = first forecast week).

    Stock counts from the start of the first forecast week that begins on or after its expected date; a
    date on or before the start of the first forecast week means week 1. Without an expected date the stock
    is assumed to arrive with an order placed now, at the start of week ``lead_time + 1`` (stock ordered
    earlier cannot arrive later): the cautious choice for stockout risk. A week past the forecast horizon is
    returned as is, not moved into the horizon: the stock still counts in the inventory position, but the
    order sizing never lets it serve demand inside the horizon.
    """
    if eta is None or pd.isna(eta):
        return lead_time + 1
    days = (pd.Timestamp(eta).date() - first_week).days
    return 1 if days <= 0 else math.ceil(days / 7) + 1


def _planning_defaults(org: Organization) -> dict[str, int]:
    return {
        "lead_time_weeks_default": org.default_lead_time_weeks,
        "review_period_weeks_default": org.default_review_period_weeks,
    }


def build_positions(
    data: LoadedData, config: dict[str, Any], series_ids: pd.Index, horizon: int
) -> tuple[list[StockPosition], dict[str, str]]:
    """Stock positions for SKUs that were forecast; also the reason for each SKU that cannot get one.

    SKUs without their own lead time or review period use ``config['lead_time_weeks_default']`` and
    ``config['review_period_weeks_default']``, the organization's defaults recorded when the run started.
    """
    first_week = (data.panel[PERIOD].max() + pd.Timedelta(weeks=1)).date()
    catalogue = data.skus.set_index("id")
    positions: list[StockPosition] = []
    skipped: dict[str, str] = {}
    for sku_id in series_ids:
        row = catalogue.loc[sku_id]
        lead_time = (
            int(row["lead_time_weeks"])
            if pd.notna(row["lead_time_weeks"])
            else int(config["lead_time_weeks_default"])
        )
        review = (
            int(row["review_period_weeks"])
            if pd.notna(row["review_period_weeks"])
            else int(config["review_period_weeks_default"])
        )
        if lead_time + review > horizon:
            skipped[sku_id] = (
                f"lead time plus review period ({lead_time + review} weeks) is longer than the "
                f"{horizon}-week forecast horizon (at most {MAX_HORIZON} weeks, and no longer than the sales "
                "history allows)"
            )
            continue
        on_order = float(row["on_order"])
        arrivals = (
            ((_arrival_week(row["on_order_eta"], first_week, lead_time), on_order),) if on_order > 0 else ()
        )
        service = (
            float(row["service_level"]) if pd.notna(row["service_level"]) else float(config["service_level"])
        )
        positions.append(
            StockPosition(
                series_id=sku_id,
                on_hand=float(row["on_hand"]),
                lead_time=lead_time,
                review_period=review,
                on_order=arrivals,
                service_level=service,
                lost_sales=bool(config["lost_sales"]),
                moq=float(row["moq"]),
                pack_size=float(row["pack_size"]),
                unit_cost=float(row["unit_cost"]) if pd.notna(row["unit_cost"]) else None,
            )
        )
    return positions, skipped


class _Progress:
    """Writes progress to the run row at most once a second and stops the run when asked to."""

    def __init__(self, run_id: uuid.UUID, org_id: uuid.UUID, context: JobContext) -> None:
        self.run_id = run_id
        self.org_id = org_id
        self.context = context
        self.last_write = 0.0
        self.last_stage = ""

    def __call__(self, stage: str, fraction: float) -> None:
        self.context.check()
        now = time.monotonic()
        if stage == self.last_stage and now - self.last_write < PROGRESS_INTERVAL_SECONDS:
            return
        with session_scope(DbContext(org_id=self.org_id)) as db:
            run = db.get(ForecastRun, self.run_id)
            if run is None or run.cancel_requested or run.status != "running":
                raise RunCancelled
            run.stage = stage
            run.progress = round(min(max(fraction, 0.0), 1.0), 3)
        self.last_write, self.last_stage = now, stage


def _snapshot(
    store: LocalBlobStore, org_id: uuid.UUID, run_id: uuid.UUID, panel: pd.DataFrame
) -> tuple[str, str]:
    buffer = io.BytesIO()
    panel.to_parquet(buffer, index=False)
    data = buffer.getvalue()
    key = f"orgs/{org_id}/runs/{run_id}/input.parquet"
    store.put_bytes(key, data)
    return key, hashlib.sha256(data).hexdigest()


def _insert_forecasts(
    db: Session, run_id: uuid.UUID, org_id: uuid.UUID, output: ForecastOutput, levels: list[float]
) -> None:
    frame = output.forecasts
    quantile_arrays = [frame[quantile_column(q)].astype(float).tolist() for q in levels]
    columns = ", ".join(f"q{i}" for i in range(len(levels)))
    typed = ", ".join(f"CAST(:q{i} AS float8[])" for i in range(len(levels)))
    db.execute(
        text(
            f"""
            INSERT INTO forecast_values (run_id, sku_id, step, org_id, period, mean, quantiles)
            SELECT :run_id, t.sku, t.step, :org_id, t.period, t.mean, ARRAY[{columns}]
            FROM unnest(CAST(:sku AS uuid[]), CAST(:step AS int[]), CAST(:period AS date[]),
                        CAST(:mean AS float8[]), {typed}) AS t(sku, step, period, mean, {columns})
            """  # noqa: S608 - only generated column aliases are interpolated
        ),
        {
            "run_id": run_id,
            "org_id": org_id,
            "sku": frame[SERIES].tolist(),
            "step": frame["step"].astype(int).tolist(),
            "period": [p.date() for p in pd.to_datetime(frame[PERIOD])],
            "mean": frame["mean"].astype(float).tolist(),
            **{f"q{i}": values for i, values in enumerate(quantile_arrays)},
        },
    )


def _insert_series(db: Session, run_id: uuid.UUID, org_id: uuid.UUID, report: pd.DataFrame) -> None:
    metric_columns = [c for c in report.columns if c.startswith("backtest_")]
    metrics = [
        {
            c.removeprefix("backtest_"): (None if pd.isna(v) else float(v))
            for c, v in zip(metric_columns, values, strict=True)
        }
        for values in report[metric_columns].itertuples(index=False)
    ]
    db.add_all(
        RunSeries(
            run_id=run_id,
            sku_id=uuid.UUID(str(row[SERIES])),
            org_id=org_id,
            demand_class=str(row["demand_class"]),
            history_weeks=int(row["history_weeks"]),
            model=str(row["model"]),
            fallback=row["fallback"] if isinstance(row["fallback"], str) and row["fallback"] else None,
            metrics=metric,
        )
        for row, metric in zip(report.to_dict("records"), metrics, strict=True)
    )


def _insert_recommendations(
    db: Session,
    run_id: uuid.UUID,
    org_id: uuid.UUID,
    *,
    frame: pd.DataFrame,
    positions: list[StockPosition],
    data: LoadedData,
    skipped: dict[str, str],
) -> None:
    """Store each recommendation with the stock position it was sized from (the catalogue may change
    after the run), so it can be explained and reproduced later."""
    arrival_weeks = {p.series_id: p.on_order[0][0] for p in positions if p.on_order}
    etas = data.skus.set_index("id")["on_order_eta"]
    rows = []
    for record in frame.to_dict("records"):
        series_id = str(record[SERIES])
        eta = etas.get(series_id)
        unit_cost = record["unit_cost"]
        order_value = (
            None
            if unit_cost is None or pd.isna(unit_cost)
            else round(float(unit_cost) * float(record["order_qty"]), 2)
        )
        rows.append(
            Recommendation(
                run_id=run_id,
                sku_id=uuid.UUID(series_id),
                org_id=org_id,
                order_qty=round(float(record["order_qty"]), 3),
                on_hand=round(float(record["on_hand"]), 3),
                on_order=round(float(record["on_order"]), 3),
                target_quantile=float(record["target_quantile"]),
                inventory_position=round(float(record["inventory_position"]), 3),
                projected_on_hand_at_arrival=float(record["projected_on_hand_at_arrival"]),
                cover_demand_mean=float(record["cover_demand_mean"]),
                cover_demand_target=float(record["cover_demand_target"]),
                stockout_probability=float(record["stockout_probability"]),
                stockout_probability_without_order=float(record["stockout_probability_without_order"]),
                stockout_probability_before_arrival=float(record["stockout_probability_before_arrival"]),
                expected_fill_rate=float(record["expected_fill_rate"]),
                lead_time_weeks=int(record["lead_time"]),
                review_period_weeks=int(record["review_period"]),
                order_value=order_value,
                details={
                    "method": str(record["method"]),
                    "unrounded_order_qty": float(record["unrounded_order_qty"]),
                    "expected_end_inventory": float(record["expected_end_inventory"]),
                    "lost_sales": bool(record["lost_sales"]),
                    "moq": float(record["moq"]),
                    "pack_size": float(record["pack_size"]),
                    "service_level": _optional_float(record["service_level"]),
                    "on_order_eta": None
                    if eta is None or pd.isna(eta)
                    else pd.Timestamp(eta).date().isoformat(),
                    "on_order_arrival_week": arrival_weeks.get(series_id),
                },
            )
        )
    db.add_all(rows)
    if skipped:
        log.info("run.recommendations_skipped", run_id=str(run_id), count=len(skipped))


def _optional_float(value: Any) -> float | None:
    return None if value is None or pd.isna(value) else float(value)


@dataclass(frozen=True, slots=True)
class _Results:
    data: LoadedData
    output: ForecastOutput
    recommendations: pd.DataFrame
    positions: list[StockPosition]
    skipped: dict[str, str]
    config: dict[str, Any]
    horizon: int
    snapshot_key: str
    snapshot_sha: str


def _start(run_id: uuid.UUID, org_id: uuid.UUID) -> dict[str, Any] | None:
    """Mark the run as running and return its configuration; None if it no longer needs to run.

    The row is locked first, so a cancellation either commits before (the run is then not started) or
    waits and sees the run running (and sets ``cancel_requested``); it is never overwritten. A run found
    ``running`` is a job redelivered after a worker died; it restarts unless cancelled meanwhile.
    """
    with session_scope(DbContext(org_id=org_id)) as db:
        run = db.get(ForecastRun, run_id, with_for_update=True)
        if run is None or run.status not in ("queued", "running"):
            return None
        if run.cancel_requested:
            run.status = run.stage = "cancelled"
            run.finished_at = datetime.now(UTC)
            return None
        run.status, run.stage, run.progress = "running", "loading data", 0.0
        run.started_at = datetime.now(UTC)
        return dict(run.config)


def choose_horizon(data: LoadedData, config: dict[str, Any]) -> int:
    """The forecast horizon: the requested one, raised to cover the longest lead time plus review period
    among the SKUs that have demand, but only as far as :data:`MAX_HORIZON` and the history allow. A SKU
    that needs more is skipped with a reason (see :func:`build_positions`) instead of lengthening the
    horizon for every SKU, or failing the run for lack of history.
    """
    requested = int(config["horizon"])
    periods = data.panel[PERIOD]
    history_limit = int((periods.max() - periods.min()).days // 7)
    if requested > history_limit:
        raise ValueError(
            f"The sales history spans {history_limit + 1} weeks; a {requested}-week forecast needs at least "
            f"{requested + 1} to be tested. Choose a shorter horizon or upload more history."
        )
    forecast = data.skus.loc[data.skus["id"].isin(set(data.panel[SERIES]))]
    lead = forecast["lead_time_weeks"].fillna(int(config["lead_time_weeks_default"]))
    review = forecast["review_period_weeks"].fillna(int(config["review_period_weeks_default"]))
    needs = (lead + review).astype(int)
    reachable = needs.loc[needs <= min(MAX_HORIZON, history_limit)]
    return max(requested, int(reachable.max()) if len(reachable) else 0)


def _compute(
    run_id: uuid.UUID, org_id: uuid.UUID, config: dict[str, Any], settings: Settings, progress: _Progress
) -> _Results:
    with session_scope(
        DbContext(org_id=org_id), statement_timeout_ms=settings.worker_statement_timeout_ms
    ) as db:
        # One snapshot for every input: an upload committing meanwhile is either all in or all out.
        db.connection(execution_options={"isolation_level": "REPEATABLE READ", "postgresql_readonly": True})
        data = load_data(db, org_id)
        org = db.get(Organization, org_id)
        assert org is not None
        config = {**config, **_planning_defaults(org)}
    progress("snapshot", 0.02)
    snapshot_key, snapshot_sha = _snapshot(LocalBlobStore(settings.storage_dir), org_id, run_id, data.panel)

    horizon = choose_horizon(data, config)
    config["horizon"] = horizon
    engine_config = ForecastConfig(
        horizon=horizon,
        quantiles=tuple(config["quantiles"]),
        backtest_windows=int(config["backtest_windows"]),
        backtest_step=int(config["backtest_step"]),
        n_sample_paths=int(config["n_sample_paths"]),
        seed=int(config["seed"]),
    )
    output = forecast(
        data.panel, engine_config, progress=_scaled(progress, 0.05, 0.9), n_jobs=settings.forecast_threads
    )
    progress("sizing orders", 0.92)
    positions, skipped = build_positions(data, config, output.series_index, horizon)
    recommendations = recommend(output.sample_paths, output.series_index, positions)
    return _Results(
        data, output, recommendations, positions, skipped, config, horizon, snapshot_key, snapshot_sha
    )


def _save(run_id: uuid.UUID, org_id: uuid.UUID, settings: Settings, results: _Results) -> None:
    """Replace any earlier output of this run and mark it succeeded and active, in one transaction.

    Raises :class:`RunCancelled`, writing nothing, when the run was cancelled or is no longer running (a
    worker that lost its lease must not overwrite what the user or the job's new owner decided)."""
    config = results.config
    with session_scope(
        DbContext(org_id=org_id), statement_timeout_ms=settings.worker_statement_timeout_ms
    ) as db:
        run = db.get(ForecastRun, run_id, with_for_update=True)
        if run is None or run.cancel_requested or run.status != "running":
            raise RunCancelled
        for table in (ForecastValue, RunSeries, Recommendation):
            db.execute(delete(table).where(table.run_id == run_id))
        output = results.output
        _insert_forecasts(db, run_id, org_id, output, list(config["quantiles"]))
        _insert_series(db, run_id, org_id, output.series_report)
        _insert_recommendations(
            db,
            run_id,
            org_id,
            frame=results.recommendations,
            positions=results.positions,
            data=results.data,
            skipped=results.skipped,
        )
        report = dict(output.report)
        report["data"] = {
            **report["data"],
            "coverage_start": results.data.data_start.isoformat(),
            "coverage_end": results.data.data_end.isoformat(),
            "coverage_gaps": _gaps_json(results.data.coverage_gaps),
            "partial_weeks_dropped": results.data.partial_weeks_dropped,
            "snapshot_sha256": results.snapshot_sha,
        }
        report["recommendations"] = {"computed": len(results.recommendations), "skipped": results.skipped}
        run.status, run.stage, run.progress = "succeeded", "done", 1.0
        run.finished_at = datetime.now(UTC)
        run.report = report
        run.n_series = len(output.series_index)
        run.data_end = results.data.panel[PERIOD].max().date()
        run.engine_version = str(report["engine_version"])
        run.data_fingerprint = str(report["data"]["fingerprint"])
        run.snapshot_key = results.snapshot_key
        run.config = {**config, "horizon": results.horizon}
        db.flush()
        runs.set_active(db, org_id, run_id)


def _gaps_json(gaps: tuple[tuple[date, date], ...] | list[tuple[date, date]]) -> list[dict[str, str]]:
    return [{"from": a.isoformat(), "to": b.isoformat()} for a, b in gaps]


def execute(
    run_id: uuid.UUID,
    org_id: uuid.UUID,
    settings: Settings,
    context: JobContext,
    *,
    final_attempt: bool = False,
) -> None:
    """Run one forecast end to end. Returns normally for succeeded, failed and cancelled runs; raises
    ``Shutdown``/``LeaseLost`` (from ``context.check``) or :class:`Retryable` for transient failures. On
    the job's ``final_attempt`` a transient failure fails the run instead of putting it back in the queue."""
    config = _start(run_id, org_id)
    if config is None:
        return
    progress = _Progress(run_id, org_id, context)
    try:
        results = _compute(run_id, org_id, config, settings, progress)
        context.check()
        progress("saving", 0.96)
        _save(run_id, org_id, settings, results)
    except RunCancelled:
        _finish(run_id, org_id, "cancelled", None)
    except OperationalError as exc:
        if isinstance(exc.orig, pg_errors.QueryCanceled):
            # The statement timeout: the same data would time out again, so retrying cannot help.
            log.warning("run.statement_timeout", run_id=str(run_id))
            _finish(run_id, org_id, "failed", TIMEOUT_MESSAGE)
            return
        if final_attempt:
            _finish(run_id, org_id, "failed", RETRIES_EXHAUSTED_MESSAGE)
        else:
            _requeue(run_id, org_id)
        raise Retryable(f"database error: {exc.__class__.__name__}") from exc
    except CoverageGaps as exc:
        log.warning("run.failed", run_id=str(run_id), error=str(exc))
        _finish(run_id, org_id, "failed", str(exc), report={"data": {"coverage_gaps": _gaps_json(exc.gaps)}})
    except (ValueError, KeyError, np.linalg.LinAlgError, FloatingPointError) as exc:
        log.warning("run.failed", run_id=str(run_id), error=str(exc))
        _finish(run_id, org_id, "failed", f"{exc.__class__.__name__}: {exc}"[:1000])
    except Shutdown:
        _requeue(run_id, org_id)
        raise
    except LeaseLost:
        # Another worker has claimed the job and restarted the run; it owns the run row now.
        raise
    except Exception:
        # A bug, not bad data: retrying would fail the same way, so the run fails with a generic message
        # and the traceback goes to the logs under the run's ID.
        log.exception("run.internal_error", run_id=str(run_id))
        _finish(run_id, org_id, "failed", f"Internal error while forecasting (reference {run_id}).")


def fail_abandoned(run_id: uuid.UUID, org_id: uuid.UUID, reason: str) -> None:
    """Finish a run whose job is dead, so it does not stay queued or running and block new runs. A run the
    user asked to cancel ends cancelled; any other unfinished run fails."""
    log.warning("run.abandoned", run_id=str(run_id), reason=reason)
    with session_scope(DbContext(org_id=org_id)) as db:
        run = db.get(ForecastRun, run_id, with_for_update=True)
        if run is None or run.status not in ("queued", "running"):
            return
        if run.cancel_requested:
            run.status, run.stage, run.error = "cancelled", "cancelled", None
        else:
            run.status, run.stage, run.error = "failed", "failed", ABANDONED_MESSAGE
        run.finished_at = datetime.now(UTC)


def _scaled(progress: _Progress, start: float, end: float) -> Callable[[str, float], None]:
    def callback(stage: str, fraction: float) -> None:
        progress(stage, start + (end - start) * fraction)

    return callback


def _finish(
    run_id: uuid.UUID,
    org_id: uuid.UUID,
    status: str,
    error: str | None,
    *,
    report: dict[str, Any] | None = None,
) -> None:
    """End a run that is still queued or running; a finished run (another worker's, or one the user
    cancelled) is left as it is."""
    with session_scope(DbContext(org_id=org_id)) as db:
        run = db.get(ForecastRun, run_id, with_for_update=True)
        if run is None or run.status not in ("queued", "running"):
            return
        run.status, run.stage, run.error = status, status, error
        run.finished_at = datetime.now(UTC)
        if report is not None:
            run.report = report


def _requeue(run_id: uuid.UUID, org_id: uuid.UUID) -> None:
    """Put an interrupted run back to queued so the retried job starts it cleanly."""
    try:
        with session_scope(DbContext(org_id=org_id)) as db:
            run = db.get(ForecastRun, run_id, with_for_update=True)
            if run is not None and run.status == "running":
                run.status, run.stage, run.progress = "queued", "waiting to retry", 0.0
    except OperationalError:
        log.warning("run.requeue_failed", run_id=str(run_id))
