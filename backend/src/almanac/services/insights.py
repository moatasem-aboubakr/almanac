"""Read models for the product screens: SKU catalogue and detail, recommendations, overview and
monitoring of the active forecast against the sales that arrived after it."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

import numpy as np
import pandas as pd
from sqlalchemy import and_, func, or_, select, text
from sqlalchemy.orm import Session

from almanac.db.models import DemandDaily, ForecastRun, ForecastValue, Recommendation, RunSeries, Sku, Upload
from almanac.errors import InvalidInput, NotFound
from almanac.services import demo
from almanac.services.access import OrgAccess, Permission
from almanac.services.runs import active

HISTORY_WEEKS = 156
URGENCY_SORT = "urgency"
AT_RISK_PROBABILITY = 0.5
"""A SKU is at risk when it more likely than not runs out before an order placed now could arrive, a risk
that ordering today cannot remove."""
STALE_FORECAST_WEEKS = 8
"""Recommendations of a run whose sales data ended more weeks ago than this carry a warning: their stock is
netted against forecast demand for weeks that have already passed."""


@dataclass(frozen=True, slots=True)
class Page:
    items: list[dict[str, Any]]
    total: int
    page: int
    page_size: int


def _contains_pattern(search: str) -> str:
    """An ILIKE pattern (used with ``escape="\\"``) matching the typed text literally anywhere. The escape
    character itself is escaped first, then the wildcards."""
    literal = search.strip()[:64].replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{literal}%"


def _run_for(db: Session, access: OrgAccess, run_id: uuid.UUID | None) -> ForecastRun | None:
    if run_id is None:
        return active(db, access)
    run = db.get(ForecastRun, run_id)
    if run is None or run.org_id != access.org.id:
        raise NotFound("Forecast run not found.")
    if run.status != "succeeded":
        raise InvalidInput("That run has no results.")
    return run


def _weekly_demand(
    db: Session, org_id: uuid.UUID, sku_id: uuid.UUID | None, since: date
) -> list[dict[str, Any]]:
    """Weekly totals (weeks start on Monday) from daily demand, for one SKU or all SKUs.

    Weeks are bucketed with ``date_trunc('week', day::timestamp)``: a ``timestamp`` without time zone
    gives the same Monday as the implicit ``timestamptz`` cast but skips a time-zone conversion per row,
    which was about a third of this query's time on the demo dataset (the overview's slowest statement).
    """
    rows = db.execute(
        text(
            """
            SELECT date_trunc('week', day::timestamp)::date AS period, sum(quantity)::float8 AS y,
                   bool_or(stockout) AS stockout
            FROM demand_daily
            WHERE org_id = :org AND day >= :since
              AND (CAST(:sku AS uuid) IS NULL OR sku_id = CAST(:sku AS uuid))
            GROUP BY 1 ORDER BY 1
            """
        ),
        {"org": org_id, "since": since, "sku": str(sku_id) if sku_id else None},
    ).mappings()
    return [dict(r) for r in rows]


def coverage_end(db: Session, org_id: uuid.UUID) -> date | None:
    """Last calendar day the organization's sales uploads cover."""
    return db.scalar(
        select(func.max(Upload.date_to)).where(
            Upload.org_id == org_id, Upload.kind == "sales", Upload.status == "completed"
        )
    )


# --- SKUs ----------------------------------------------------------------------------------------


def list_skus(
    db: Session,
    access: OrgAccess,
    *,
    search: str | None,
    demand_class: str | None,
    page: int,
    page_size: int,
    sort: str,
) -> Page:
    access.require(Permission.READ)
    run = active(db, access)
    org_id = access.org.id
    end = coverage_end(db, org_id) or datetime.now(UTC).date()
    weekly_mean = (
        select(DemandDaily.sku_id, (func.sum(DemandDaily.quantity) / 13.0).label("mean"))
        .where(DemandDaily.org_id == org_id, DemandDaily.day > end - timedelta(weeks=13))
        .group_by(DemandDaily.sku_id)
        .subquery()
    )
    query = (
        select(
            Sku.code,
            Sku.name,
            Sku.on_hand,
            Sku.on_order,
            Sku.lead_time_weeks,
            Sku.unit_cost,
            RunSeries.demand_class,
            Recommendation.order_qty,
            Recommendation.stockout_probability,
            Recommendation.stockout_probability_without_order,
            weekly_mean.c.mean,
        )
        .select_from(Sku)
        .outerjoin(weekly_mean, weekly_mean.c.sku_id == Sku.id)
        .outerjoin(RunSeries, and_(RunSeries.sku_id == Sku.id, RunSeries.run_id == (run.id if run else None)))
        .outerjoin(
            Recommendation,
            and_(Recommendation.sku_id == Sku.id, Recommendation.run_id == (run.id if run else None)),
        )
        .where(Sku.org_id == org_id, Sku.is_active)
    )
    if search:
        pattern = _contains_pattern(search)
        query = query.where(or_(Sku.code.ilike(pattern, escape="\\"), Sku.name.ilike(pattern, escape="\\")))
    if demand_class:
        query = query.where(RunSeries.demand_class == demand_class)
    total = int(db.scalar(select(func.count()).select_from(query.subquery())) or 0)
    orders: dict[str, list[Any]] = {
        "code": [Sku.code],
        "demand": [weekly_mean.c.mean.desc().nulls_last(), Sku.code],
        "risk": [Recommendation.stockout_probability_without_order.desc().nulls_last(), Sku.code],
    }
    order = orders.get(sort)
    if order is None:
        raise InvalidInput("Sort by code, demand or risk.", details={"field": "sort"})
    rows = db.execute(query.order_by(*order).offset((page - 1) * page_size).limit(page_size)).mappings()
    items = [
        {
            "code": r["code"],
            "name": r["name"],
            "demand_class": r["demand_class"],
            "on_hand": float(r["on_hand"]),
            "on_order": float(r["on_order"]),
            "lead_time_weeks": r["lead_time_weeks"],
            "unit_cost": float(r["unit_cost"]) if r["unit_cost"] is not None else None,
            "weekly_mean_13w": round(float(r["mean"] or 0), 3),
            "order_qty": float(r["order_qty"]) if r["order_qty"] is not None else None,
            "stockout_probability": r["stockout_probability"],
            "stockout_probability_without_order": r["stockout_probability_without_order"],
        }
        for r in rows
    ]
    return Page(items=items, total=total, page=page, page_size=page_size)


def sku_detail(db: Session, access: OrgAccess, code: str) -> dict[str, Any]:
    access.require(Permission.READ)
    sku = db.scalar(select(Sku).where(Sku.org_id == access.org.id, Sku.code == code))
    if sku is None:
        raise NotFound("SKU not found.")
    run = active(db, access)
    end = coverage_end(db, access.org.id)
    since = (end or datetime.now(UTC).date()) - timedelta(weeks=HISTORY_WEEKS)
    history = _weekly_demand(db, access.org.id, sku.id, since)
    detail: dict[str, Any] = {
        "code": sku.code,
        "name": sku.name,
        "unit_cost": float(sku.unit_cost) if sku.unit_cost is not None else None,
        "lead_time_weeks": sku.lead_time_weeks,
        "review_period_weeks": sku.review_period_weeks,
        "service_level": float(sku.service_level) if sku.service_level is not None else None,
        "on_hand": float(sku.on_hand),
        "on_order": float(sku.on_order),
        "on_order_eta": sku.on_order_eta,
        "moq": float(sku.moq),
        "pack_size": float(sku.pack_size),
        "history": [
            {"period": h["period"], "y": h["y"], "stockout": h["stockout"]}
            for h in history
            if run is None or run.data_end is None or h["period"] <= run.data_end
        ],
        "forecast": None,
        "model": None,
        "recommendation": None,
        "actuals_since_forecast": [],
    }
    if run is None:
        return detail
    points = db.execute(
        select(ForecastValue.period, ForecastValue.step, ForecastValue.mean, ForecastValue.quantiles)
        .where(ForecastValue.run_id == run.id, ForecastValue.sku_id == sku.id)
        .order_by(ForecastValue.step)
    ).all()
    if points:
        detail["forecast"] = {
            "run_id": run.id,
            "origin": run.data_end,
            "quantile_levels": run.config["quantiles"],
            "points": [
                {"period": p.period, "step": p.step, "mean": p.mean, "quantiles": p.quantiles} for p in points
            ],
        }
        detail["actuals_since_forecast"] = [
            {"period": h["period"], "y": h["y"]}
            for h in history
            if run.data_end is not None and h["period"] > run.data_end and _week_complete(h["period"], end)
        ]
    series = db.get(RunSeries, (run.id, sku.id))
    if series is not None:
        detail["model"] = {
            "demand_class": series.demand_class,
            "model": series.model,
            "fallback": series.fallback,
            "history_weeks": series.history_weeks,
            "backtest": series.metrics,
        }
    recommendation = db.get(Recommendation, (run.id, sku.id))
    if recommendation is not None:
        detail["recommendation"] = _recommendation_dict(recommendation, sku, series, run)
    return detail


def _week_complete(period: date, end: date | None) -> bool:
    return end is not None and period + timedelta(days=6) <= end


def _recommendation_dict(
    rec: Recommendation, sku: Sku, series: RunSeries | None, run: ForecastRun
) -> dict[str, Any]:
    """A recommendation with the stock position the run sized it from. Rows of runs made before that was
    stored fall back to the catalogue's current stock, with ``stock_as_of`` null."""
    if rec.on_hand is not None and rec.on_order is not None:
        on_hand, on_order, stock_as_of = rec.on_hand, rec.on_order, run.finished_at
    else:
        on_hand, on_order, stock_as_of = sku.on_hand, sku.on_order, None
    return {
        "sku": sku.code,
        "name": sku.name,
        "demand_class": series.demand_class if series else None,
        "model": series.model if series else None,
        "order_qty": float(rec.order_qty),
        "order_value": float(rec.order_value) if rec.order_value is not None else None,
        "on_hand": float(on_hand),
        "on_order": float(on_order),
        "stock_as_of": stock_as_of,
        "inventory_position": float(rec.inventory_position),
        "projected_on_hand_at_arrival": rec.projected_on_hand_at_arrival,
        "cover_demand_mean": rec.cover_demand_mean,
        "cover_demand_target": rec.cover_demand_target,
        "stockout_probability": rec.stockout_probability,
        "stockout_probability_without_order": rec.stockout_probability_without_order,
        "stockout_probability_before_arrival": rec.stockout_probability_before_arrival,
        "expected_fill_rate": rec.expected_fill_rate,
        "lead_time_weeks": rec.lead_time_weeks,
        "review_period_weeks": rec.review_period_weeks,
        "target_quantile": rec.target_quantile,
        "details": rec.details,
    }


# --- recommendations -----------------------------------------------------------------------------


def recommendations(
    db: Session,
    access: OrgAccess,
    *,
    run_id: uuid.UUID | None,
    only_reorder: bool,
    search: str | None,
    sort: str,
    page: int,
    page_size: int,
) -> tuple[Page, ForecastRun | None]:
    access.require(Permission.READ)
    run = _run_for(db, access, run_id)
    if run is None:
        return Page([], 0, page, page_size), None
    page_ = _recommendation_page(
        db, run, only_reorder=only_reorder, search=search, sort=sort, page=page, page_size=page_size
    )
    return page_, run


def _recommendation_page(
    db: Session,
    run: ForecastRun,
    *,
    only_reorder: bool,
    search: str | None,
    sort: str,
    page: int,
    page_size: int,
    count_total: bool = True,
) -> Page:
    """One page of a run's recommendations. Without ``count_total`` the total is not queried and is
    reported as the number of rows returned (for callers that show only the first rows)."""
    query = (
        select(Recommendation, Sku, RunSeries)
        .join(Sku, Sku.id == Recommendation.sku_id)
        .outerjoin(
            RunSeries,
            and_(RunSeries.run_id == Recommendation.run_id, RunSeries.sku_id == Recommendation.sku_id),
        )
        .where(Recommendation.run_id == run.id)
    )
    if only_reorder:
        query = query.where(Recommendation.order_qty > 0)
    if search:
        pattern = _contains_pattern(search)
        query = query.where(or_(Sku.code.ilike(pattern, escape="\\"), Sku.name.ilike(pattern, escape="\\")))
    orders: dict[str, list[Any]] = {
        URGENCY_SORT: [
            Recommendation.stockout_probability_without_order.desc(),
            Recommendation.stockout_probability_before_arrival.desc(),
            Recommendation.order_qty.desc(),
            Sku.code,
        ],
        "value": [Recommendation.order_value.desc().nulls_last(), Sku.code],
        "code": [Sku.code],
    }
    order = orders.get(sort)
    if order is None:
        raise InvalidInput("Sort by urgency, value or code.", details={"field": "sort"})
    rows = db.execute(query.order_by(*order).offset((page - 1) * page_size).limit(page_size)).all()
    items = [_recommendation_dict(r, s, rs, run) for r, s, rs in rows]
    total = (
        int(db.scalar(select(func.count()).select_from(query.subquery())) or 0) if count_total else len(items)
    )
    return Page(items, total, page, page_size)


def weeks_since_data_end(data_end: date | None, today: date | None = None) -> int | None:
    """Whole weeks between the Sunday that ends a run's last week of sales (``data_end`` is its Monday) and
    ``today`` (UTC by default); 0 until a full week has passed."""
    if data_end is None:
        return None
    today = today or datetime.now(UTC).date()
    return max((today - (data_end + timedelta(days=6))).days // 7, 0)


def stale_warning(data_end: date | None, weeks: int | None) -> str | None:
    if data_end is None or weeks is None or weeks <= STALE_FORECAST_WEEKS:
        return None
    return (
        f"This forecast uses sales up to {(data_end + timedelta(days=6)).isoformat()}, {weeks} weeks ago: "
        "today's stock is netted against forecast demand for weeks that have already passed. Upload recent "
        "sales and run a new forecast before ordering."
    )


def skipped_skus(db: Session, run: ForecastRun) -> list[dict[str, str]]:
    """SKUs the run forecast but could not size an order for, with the reason, by code."""
    reasons: dict[str, str] = ((run.report or {}).get("recommendations") or {}).get("skipped") or {}
    if not reasons:
        return []
    ids = [uuid.UUID(sku_id) for sku_id in reasons]
    codes: dict[uuid.UUID, str] = dict(
        db.execute(select(Sku.id, Sku.code).where(Sku.org_id == run.org_id, Sku.id.in_(ids))).all()
    )
    rows = [
        {"sku": codes[uuid.UUID(sku_id)], "reason": reason}
        for sku_id, reason in reasons.items()
        if uuid.UUID(sku_id) in codes
    ]
    return sorted(rows, key=lambda row: row["sku"])


def uses_demo_data(db: Session, org_id: uuid.UUID) -> bool:
    """True when every completed sales upload of the organization is the bundled demo file, whose sales
    end in December 2011: its forecasts are historical by design, not out of date."""
    hashes = set(
        db.scalars(
            select(Upload.content_sha256).where(
                Upload.org_id == org_id, Upload.kind == "sales", Upload.status == "completed"
            )
        )
    )
    return hashes == {demo.sales_sha256()}


def recommendation_context(db: Session, run: ForecastRun | None) -> dict[str, Any]:
    """What a page of recommendations needs besides its rows: the SKUs of the run that got none
    (``skipped``), the forecast they come from (``forecast``) and a ``warning`` when its data is stale.
    Demo data is historical by design, so it is flagged as such instead of as stale."""
    if run is None:
        return {"skipped": [], "forecast": None, "warning": None}
    weeks = weeks_since_data_end(run.data_end)
    demo_data = uses_demo_data(db, run.org_id)
    return {
        "skipped": skipped_skus(db, run),
        "forecast": {
            "run_id": run.id,
            "data_end": run.data_end,
            "weeks_since_data_end": weeks,
            "demo_data": demo_data,
        },
        "warning": None if demo_data else stale_warning(run.data_end, weeks),
    }


def recommendation_rows(
    db: Session, access: OrgAccess, run_id: uuid.UUID | None, *, include_all: bool = False
) -> list[dict[str, Any]]:
    """The purchase list of a run (for export), most urgent first: the SKUs to order, or with
    ``include_all`` every recommendation, including those with nothing to order."""
    page, _ = recommendations(
        db,
        access,
        run_id=run_id,
        only_reorder=not include_all,
        search=None,
        sort=URGENCY_SORT,
        page=1,
        page_size=10_000_000,
    )
    return page.items


def forecast_rows(
    db: Session, access: OrgAccess, run_id: uuid.UUID | None
) -> tuple[list[float], list[dict[str, Any]]]:
    access.require(Permission.READ)
    run = _run_for(db, access, run_id)
    if run is None:
        return [], []
    rows = db.execute(
        select(
            Sku.code, ForecastValue.period, ForecastValue.step, ForecastValue.mean, ForecastValue.quantiles
        )
        .join(Sku, Sku.id == ForecastValue.sku_id)
        .where(ForecastValue.run_id == run.id)
        .order_by(Sku.code, ForecastValue.step)
    ).all()
    return list(run.config["quantiles"]), [r._asdict() for r in rows]


# --- overview and monitoring ---------------------------------------------------------------------


def overview(db: Session, access: OrgAccess) -> dict[str, Any]:
    access.require(Permission.READ)
    org_id = access.org.id
    run = active(db, access)
    latest_upload = db.scalar(
        select(Upload).where(Upload.org_id == org_id).order_by(Upload.created_at.desc()).limit(1)
    )
    end = coverage_end(db, org_id)
    history = (
        _weekly_demand(db, org_id, None, (end or datetime.now(UTC).date()) - timedelta(weeks=52))
        if end
        else []
    )
    result: dict[str, Any] = {
        "has_data": end is not None,
        "data_end": end,
        "latest_upload": (
            {
                "id": latest_upload.id,
                "kind": latest_upload.kind,
                "status": latest_upload.status,
                "created_at": latest_upload.created_at,
            }
            if latest_upload
            else None
        ),
        "active_run": None,
        "counts": {
            "skus": int(
                db.scalar(select(func.count()).select_from(Sku).where(Sku.org_id == org_id, Sku.is_active))
                or 0
            )
        },
        "history": [
            {"period": h["period"], "y": h["y"]} for h in history if _week_complete(h["period"], end)
        ],
        "forecast": [],
        "top_recommendations": [],
    }
    if run is None:
        return result
    summary = db.execute(
        select(
            func.count().filter(Recommendation.order_qty > 0),
            func.count().filter(Recommendation.stockout_probability_before_arrival >= AT_RISK_PROBABILITY),
            func.coalesce(func.sum(Recommendation.order_value).filter(Recommendation.order_qty > 0), 0),
        ).where(Recommendation.run_id == run.id)
    ).one()
    weeks = weeks_since_data_end(run.data_end)
    demo_data = uses_demo_data(db, org_id)
    result["active_run"] = {
        "id": run.id,
        "finished_at": run.finished_at,
        "data_end": run.data_end,
        "weeks_since_data_end": weeks,
        "demo_data": demo_data,
        "warning": None if demo_data else stale_warning(run.data_end, weeks),
        "n_series": run.n_series,
        "summary": run_summary(run.report),
    }
    skipped = ((run.report or {}).get("recommendations") or {}).get("skipped") or {}
    result["counts"].update(
        {
            "reorder_now": int(summary[0]),
            "at_risk": int(summary[1]),
            "order_value": float(summary[2]),
            "skipped": len(skipped),
        }
    )
    result["forecast"] = [
        {"period": p, "mean": float(m)}
        for p, m in db.execute(
            select(ForecastValue.period, func.sum(ForecastValue.mean))
            .where(ForecastValue.run_id == run.id)
            .group_by(ForecastValue.period)
            .order_by(ForecastValue.period)
        ).all()
    ]
    # Only the first rows are shown, so the total (a count over the joined rows) is not queried.
    top = _recommendation_page(
        db, run, only_reorder=True, search=None, sort=URGENCY_SORT, page=1, page_size=5, count_total=False
    )
    result["top_recommendations"] = top.items
    return result


def run_summary(report: dict[str, Any] | None) -> dict[str, Any] | None:
    """Headline numbers of a run report: the recipe's backtest RMSSE (with its bootstrap interval) against
    the best baseline, and the out-of-sample coverage of its 80% and 90% intervals over all series."""
    if not report:
        return None
    metrics: dict[str, Any] = report.get("backtest", {}).get("metrics", {})

    def rmsse(model: str) -> dict[str, Any]:
        return dict((metrics.get(model) or {}).get("rmsse") or {})

    recipe = rmsse("recipe")
    baselines = [(name, rmsse(name).get("value")) for name in metrics if name != "recipe"]
    best_name, best_value = min(
        ((n, v) for n, v in baselines if v is not None), key=lambda item: item[1], default=(None, None)
    )
    value = recipe.get("value")
    steps = (((report.get("calibration") or {}).get("coverage") or {}).get("all") or {}).get("steps_mean", {})
    return {
        "rmsse": value,
        "rmsse_ci": [recipe.get("ci_low"), recipe.get("ci_high")],
        "baseline": best_name,
        "baseline_rmsse": best_value,
        "skill": (1 - value / best_value) if value is not None and best_value else None,
        "coverage_80": steps.get("interval_80"),
        "coverage_90": steps.get("interval_90"),
        "class_counts": report.get("class_counts", {}),
    }


def monitoring(db: Session, access: OrgAccess) -> dict[str, Any]:
    """Compare the active run with the complete weeks of sales that arrived after it was made."""
    access.require(Permission.READ)
    run = active(db, access)
    if run is None or run.data_end is None:
        return {"run_id": None, "weeks_observed": 0, "weeks": [], "accuracy": None, "alerts": []}
    end = coverage_end(db, access.org.id)
    levels = list(run.config["quantiles"])
    lo80, hi80 = levels.index(0.1), levels.index(0.9)
    lo90, hi90 = levels.index(0.05), levels.index(0.95)
    rows = db.execute(
        text(
            """
            WITH actual AS (
                SELECT sku_id, date_trunc('week', day::timestamp)::date AS period, sum(quantity)::float8 AS y
                FROM demand_daily WHERE org_id = :org AND day > :origin_end GROUP BY 1, 2
            )
            SELECT f.sku_id, s.code, f.period, f.mean, f.quantiles, COALESCE(a.y, 0) AS y
            FROM forecast_values f
            JOIN skus s ON s.id = f.sku_id
            LEFT JOIN actual a ON a.sku_id = f.sku_id AND a.period = f.period
            WHERE f.run_id = :run AND f.period + 6 <= :coverage_end
            ORDER BY f.period, s.code
            """
        ),
        {
            "org": access.org.id,
            "origin_end": run.data_end + timedelta(days=6),
            "run": run.id,
            "coverage_end": end,
        },
    ).all()
    if not rows:
        return {"run_id": run.id, "weeks_observed": 0, "weeks": [], "accuracy": None, "alerts": []}
    y = np.array([r.y for r in rows])
    mean = np.array([r.mean for r in rows])
    q = np.array([r.quantiles for r in rows])
    totals = (
        pd.DataFrame({"period": [r.period for r in rows], "actual": y, "forecast": mean})
        .groupby("period")
        .sum()
    )
    by_week = [
        {"period": period, "actual": float(t.actual), "forecast": float(t.forecast)}
        for period, t in totals.iterrows()
    ]
    errors = y - mean
    accuracy = {
        "wape": float(np.abs(errors).sum() / y.sum()) if y.sum() > 0 else None,
        # How far total sales ran above (positive) or below (negative) the total forecast, as a share of
        # the forecast: sales of 150 against a forecast of 100 are 0.5, sales of 50 are -0.5.
        "bias": float(errors.sum() / mean.sum()) if mean.sum() > 0 else None,
        "coverage_80": float(((y >= q[:, lo80]) & (y <= q[:, hi80])).mean()),
        "coverage_90": float(((y >= q[:, lo90]) & (y <= q[:, hi90])).mean()),
        "pairs": len(rows),
    }
    alerts = _alerts(rows, q, lo90, hi90)
    return {
        "run_id": run.id,
        "weeks_observed": len(by_week),
        "weeks": by_week,
        "accuracy": accuracy,
        "alerts": alerts,
    }


def _alerts(rows: Sequence[Any], q: np.ndarray, lo: int, hi: int) -> list[dict[str, Any]]:
    """SKUs whose sales left the 90% interval in at least two observed weeks, in the same direction."""
    per_sku: dict[str, dict[str, Any]] = {}
    for row, quantiles in zip(rows, q, strict=True):
        state = per_sku.setdefault(
            row.code, {"sku": row.code, "above": 0, "below": 0, "actual": 0.0, "forecast": 0.0}
        )
        state["actual"] += row.y
        state["forecast"] += row.mean
        if row.y > quantiles[hi]:
            state["above"] += 1
        elif row.y < quantiles[lo]:
            state["below"] += 1
    alerts = []
    for state in per_sku.values():
        direction = "above" if state["above"] >= 2 else "below" if state["below"] >= 2 else None
        if direction is None:
            continue
        gap = state["actual"] - state["forecast"]
        alerts.append(
            {
                "sku": state["sku"],
                "direction": direction,
                "weeks_outside": state[direction],
                "actual": round(state["actual"], 3),
                "forecast": round(state["forecast"], 3),
                "message": (
                    f"Sales ran {'above' if gap > 0 else 'below'} the 90% range in {state[direction]} weeks; "
                    "consider a new forecast."
                ),
            }
        )
    return sorted(alerts, key=lambda a: (-a["weeks_outside"], -abs(a["actual"] - a["forecast"])))
