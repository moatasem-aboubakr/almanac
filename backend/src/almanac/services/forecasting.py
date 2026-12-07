"""Executes a forecast run inside the worker: load the organization's demand, run the engine, size orders,
and store forecasts, recommendations and the run report atomically.

The run is retried as a whole if the worker dies; writing its output deletes any partial output for the
same run first, inside the same transaction, so a retry can never leave duplicates or a mix of attempts.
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
from sqlalchemy import delete, func, select, text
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
    Upload,
)
from almanac.db.session import DbContext, session_scope
from almanac.engine.calendar import daily_to_weekly, regularize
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


class RunCancelled(Exception):
    """The user cancelled the run while it was working."""


@dataclass(frozen=True, slots=True)
class LoadedData:
    panel: pd.DataFrame
    skus: pd.DataFrame
    data_start: date
    data_end: date
    partial_weeks_dropped: int


def load_data(db: Session, org_id: uuid.UUID) -> LoadedData:
    """Weekly regular panel of the organization's demand over the calendar range its sales uploads cover."""
    coverage = db.execute(
        select(func.min(Upload.date_from), func.max(Upload.date_to)).where(
            Upload.org_id == org_id, Upload.kind == "sales", Upload.status == "completed"
        )
    ).one()
    data_start, data_end = coverage
    if data_start is None or data_end is None:
        raise ValueError("no completed sales upload")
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
    end = weekly[PERIOD].max()
    panel = regularize(weekly, end=end)
    skus["id"] = skus["id"].astype(str)
    for column in ("lead_time_weeks", "review_period_weeks"):
        skus[column] = pd.to_numeric(skus[column], errors="raise").astype("Float64")
    return LoadedData(panel, skus, data_start, data_end, dropped)


def _arrival_week(eta: date | None, first_week: date, lead_time: int, horizon: int) -> int:
    """Week in which outstanding stock is on the shelf (1 = first forecast week). Without an expected date
    the stock is assumed to arrive at the end of the lead time, the cautious choice for stockout risk."""
    if eta is None or pd.isna(eta):
        week = max(lead_time, 1)
    else:
        days = (pd.Timestamp(eta).date() - first_week).days
        week = 1 if days <= 0 else math.ceil(days / 7) + 1
    return min(max(week, 1), horizon)


def build_positions(
    data: LoadedData, org: Organization, config: dict[str, Any], series_ids: pd.Index, horizon: int
) -> tuple[list[StockPosition], dict[str, str]]:
    """Stock positions for SKUs that were forecast; also the reason for each SKU that cannot get one."""
    first_week = (data.panel[PERIOD].max() + pd.Timedelta(weeks=1)).date()
    catalogue = data.skus.set_index("id")
    positions: list[StockPosition] = []
    skipped: dict[str, str] = {}
    for sku_id in series_ids:
        row = catalogue.loc[sku_id]
        lead_time = (
            int(row["lead_time_weeks"]) if pd.notna(row["lead_time_weeks"]) else org.default_lead_time_weeks
        )
        review = (
            int(row["review_period_weeks"])
            if pd.notna(row["review_period_weeks"])
            else org.default_review_period_weeks
        )
        if lead_time + review > horizon:
            skipped[sku_id] = (
                f"lead time plus review period ({lead_time + review} weeks) "
                f"exceeds the {horizon}-week horizon"
            )
            continue
        on_order = float(row["on_order"])
        arrivals = (
            ((_arrival_week(row["on_order_eta"], first_week, lead_time, horizon), on_order),)
            if on_order > 0
            else ()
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
            if run is None or run.cancel_requested:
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
    db: Session, run_id: uuid.UUID, org_id: uuid.UUID, frame: pd.DataFrame, skipped: dict[str, str]
) -> None:
    rows = []
    for record in frame.to_dict("records"):
        unit_cost = record["unit_cost"]
        order_value = (
            None
            if unit_cost is None or pd.isna(unit_cost)
            else round(float(unit_cost) * float(record["order_qty"]), 2)
        )
        rows.append(
            Recommendation(
                run_id=run_id,
                sku_id=uuid.UUID(str(record[SERIES])),
                org_id=org_id,
                order_qty=round(float(record["order_qty"]), 3),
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
                },
            )
        )
    db.add_all(rows)
    if skipped:
        log.info("run.recommendations_skipped", run_id=str(run_id), count=len(skipped))


@dataclass(frozen=True, slots=True)
class _Results:
    data: LoadedData
    output: ForecastOutput
    recommendations: pd.DataFrame
    skipped: dict[str, str]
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


def _compute(
    run_id: uuid.UUID, org_id: uuid.UUID, config: dict[str, Any], settings: Settings, progress: _Progress
) -> _Results:
    with session_scope(DbContext(org_id=org_id)) as db:
        data = load_data(db, org_id)
        org = db.get(Organization, org_id)
        assert org is not None
        db.expunge(org)
    progress("snapshot", 0.02)
    snapshot_key, snapshot_sha = _snapshot(LocalBlobStore(settings.storage_dir), org_id, run_id, data.panel)

    lead = data.skus["lead_time_weeks"].fillna(org.default_lead_time_weeks)
    review = data.skus["review_period_weeks"].fillna(org.default_review_period_weeks)
    needed = int((lead + review).max()) if len(data.skus) else 0
    horizon = min(max(int(config["horizon"]), needed), MAX_HORIZON)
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
    positions, skipped = build_positions(data, org, config, output.series_index, horizon)
    recommendations = recommend(output.sample_paths, output.series_index, positions)
    return _Results(data, output, recommendations, skipped, horizon, snapshot_key, snapshot_sha)


def _save(run_id: uuid.UUID, org_id: uuid.UUID, config: dict[str, Any], results: _Results) -> None:
    """Replace any earlier output of this run and mark it succeeded and active, in one transaction."""
    with session_scope(DbContext(org_id=org_id)) as db:
        run = db.get(ForecastRun, run_id, with_for_update=True)
        if run is None or run.cancel_requested:
            raise RunCancelled
        for table in (ForecastValue, RunSeries, Recommendation):
            db.execute(delete(table).where(table.run_id == run_id))
        output = results.output
        _insert_forecasts(db, run_id, org_id, output, list(config["quantiles"]))
        _insert_series(db, run_id, org_id, output.series_report)
        _insert_recommendations(db, run_id, org_id, results.recommendations, results.skipped)
        report = dict(output.report)
        report["data"] = {
            **report["data"],
            "coverage_start": results.data.data_start.isoformat(),
            "coverage_end": results.data.data_end.isoformat(),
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


def execute(run_id: uuid.UUID, org_id: uuid.UUID, settings: Settings, context: JobContext) -> None:
    """Run one forecast end to end. Returns normally for succeeded, failed and cancelled runs; raises
    ``Shutdown``/``LeaseLost`` (from ``context.check``) or :class:`Retryable` for transient failures."""
    config = _start(run_id, org_id)
    if config is None:
        return
    progress = _Progress(run_id, org_id, context)
    try:
        results = _compute(run_id, org_id, config, settings, progress)
        context.check()
        progress("saving", 0.96)
        _save(run_id, org_id, config, results)
    except RunCancelled:
        _finish(run_id, org_id, "cancelled", None)
    except OperationalError as exc:
        _requeue(run_id, org_id)
        raise Retryable(f"database error: {exc.__class__.__name__}") from exc
    except (ValueError, KeyError, np.linalg.LinAlgError, FloatingPointError) as exc:
        log.warning("run.failed", run_id=str(run_id), error=str(exc))
        _finish(run_id, org_id, "failed", f"{exc.__class__.__name__}: {exc}"[:1000])
    except (Shutdown, LeaseLost):
        _requeue(run_id, org_id)
        raise
    except Exception:
        # A bug, not bad data: retrying would fail the same way, so the run fails with a generic message
        # and the traceback goes to the logs.
        log.exception("run.internal_error", run_id=str(run_id))
        _finish(run_id, org_id, "failed", "Internal error while forecasting. The team has been notified.")


def _scaled(progress: _Progress, start: float, end: float) -> Callable[[str, float], None]:
    def callback(stage: str, fraction: float) -> None:
        progress(stage, start + (end - start) * fraction)

    return callback


def _finish(run_id: uuid.UUID, org_id: uuid.UUID, status: str, error: str | None) -> None:
    with session_scope(DbContext(org_id=org_id)) as db:
        run = db.get(ForecastRun, run_id)
        if run is not None:
            run.status, run.stage, run.error = status, status, error
            run.finished_at = datetime.now(UTC)


def _requeue(run_id: uuid.UUID, org_id: uuid.UUID) -> None:
    """Put an interrupted run back to queued so the retried job starts it cleanly."""
    try:
        with session_scope(DbContext(org_id=org_id)) as db:
            run = db.get(ForecastRun, run_id)
            if run is not None and run.status == "running":
                run.status, run.stage, run.progress = "queued", "waiting to retry", 0.0
    except OperationalError:
        log.warning("run.requeue_failed", run_id=str(run_id))
