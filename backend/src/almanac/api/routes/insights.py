"""SKUs, recommendations, forecasts export, overview and monitoring."""

from __future__ import annotations

import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query
from fastapi.responses import StreamingResponse

from almanac.api.deps import DbDep, OrgDep
from almanac.csvsafe import iter_csv
from almanac.services import audit, insights
from almanac.services.access import Permission

router = APIRouter(prefix="/api/v1/orgs/{slug}", tags=["planning"])

PageQuery = Annotated[int, Query(ge=1)]
PageSizeQuery = Annotated[int, Query(ge=1, le=200)]
SearchQuery = Annotated[str | None, Query(max_length=64)]

RECOMMENDATION_EXPORT_COLUMNS = (
    "sku",
    "name",
    "order_qty",
    "order_value",
    "on_hand",
    "on_order",
    "inventory_position",
    "cover_demand_mean",
    "cover_demand_target",
    "stockout_probability",
    "stockout_probability_without_order",
    "stockout_probability_before_arrival",
    "expected_fill_rate",
    "lead_time_weeks",
    "review_period_weeks",
    "target_quantile",
    "demand_class",
    "model",
)


def _page(page: insights.Page) -> dict[str, Any]:
    return {"items": page.items, "total": page.total, "page": page.page, "page_size": page.page_size}


@router.get("/skus")
def list_skus(
    db: DbDep,
    access: OrgDep,
    search: SearchQuery = None,
    demand_class: Literal["smooth", "erratic", "intermittent", "lumpy", "short"] | None = None,
    sort: Literal["code", "demand", "risk"] = "code",
    page: PageQuery = 1,
    page_size: PageSizeQuery = 50,
) -> dict[str, Any]:
    result = insights.list_skus(
        db, access, search=search, demand_class=demand_class, page=page, page_size=page_size, sort=sort
    )
    return _page(result)


@router.get("/skus/{code}")
def sku_detail(code: str, db: DbDep, access: OrgDep) -> dict[str, Any]:
    return insights.sku_detail(db, access, code)


@router.get("/recommendations")
def recommendations(
    db: DbDep,
    access: OrgDep,
    run: uuid.UUID | None = None,
    filter: Literal["reorder", "all"] = "reorder",
    search: SearchQuery = None,
    sort: Literal["urgency", "value", "code"] = "urgency",
    page: PageQuery = 1,
    page_size: PageSizeQuery = 50,
) -> dict[str, Any]:
    result, used = insights.recommendations(
        db,
        access,
        run_id=run,
        only_reorder=filter == "reorder",
        search=search,
        sort=sort,
        page=page,
        page_size=page_size,
    )
    return {
        **_page(result),
        "run_id": used.id if used else None,
        **insights.recommendation_context(db, used),
    }


@router.post("/recommendations/export.csv", response_class=StreamingResponse)
def export_recommendations(
    db: DbDep, access: OrgDep, run: uuid.UUID | None = None, all: bool = False
) -> StreamingResponse:
    """The purchase list as CSV: the SKUs to order, or every recommendation with ``?all=true``. A POST, so
    it needs the CSRF header: the export is audited, so another site must not be able to trigger it with a
    link."""
    access.require(Permission.WRITE_DATA)
    rows = insights.recommendation_rows(db, access, run, include_all=all)
    audit.record(
        db, access.actor, "export.recommendations", org_id=access.org.id, details={"rows": len(rows)}
    )
    db.commit()
    body = iter_csv(
        RECOMMENDATION_EXPORT_COLUMNS, ([r[c] for c in RECOMMENDATION_EXPORT_COLUMNS] for r in rows)
    )
    return StreamingResponse(
        body,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{access.org.slug}-purchase-list.csv"'},
    )


@router.post("/forecasts/export.csv", response_class=StreamingResponse)
def export_forecasts(db: DbDep, access: OrgDep, run: uuid.UUID | None = None) -> StreamingResponse:
    """Forecasts in long format as CSV; a POST for the same reason as the purchase list."""
    access.require(Permission.WRITE_DATA)
    levels, rows = insights.forecast_rows(db, access, run)
    audit.record(db, access.actor, "export.forecasts", org_id=access.org.id, details={"rows": len(rows)})
    db.commit()
    header = ["sku", "week", "step", "mean", *(f"p{round(q * 100):02d}" for q in levels)]
    body = iter_csv(header, ([r["code"], r["period"], r["step"], r["mean"], *r["quantiles"]] for r in rows))
    return StreamingResponse(
        body,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{access.org.slug}-forecasts.csv"'},
    )


@router.get("/overview")
def overview(db: DbDep, access: OrgDep) -> dict[str, Any]:
    return insights.overview(db, access)


@router.get("/monitoring")
def monitoring(db: DbDep, access: OrgDep) -> dict[str, Any]:
    return insights.monitoring(db, access)
