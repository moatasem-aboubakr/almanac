import { useQuery } from "@tanstack/react-query";
import { useMemo } from "react";
import { Link, useParams } from "react-router";

import { skuQuery } from "../../api/queries";
import type { SkuDetail as SkuDetailData } from "../../api/types";
import { useOrg } from "../../app/hooks";
import { FanChart } from "../../charts/FanChart";
import { fanPoints, type FanInput } from "../../charts/model";
import { EmptyState, QueryError, SkeletonBlock } from "../../components/Feedback";
import { PageHeader } from "../../components/PageHeader";
import {
  demandClassLabel,
  formatCurrency,
  formatDate,
  formatNumber,
  formatPercent,
  metricLabel,
  modelLabel,
  formatWeeks,
  formatWeekEnd,
} from "../../lib/format";
import { Explanation } from "./RecommendationTable";

function fanInput(sku: SkuDetailData): FanInput {
  return {
    history: sku.history,
    forecast: sku.forecast ? fanPoints(sku.forecast.quantile_levels, sku.forecast.points) : [],
    actuals: sku.actuals_since_forecast,
  };
}

export function SkuDetail() {
  const org = useOrg();
  const { code = "" } = useParams();
  const base = `/o/${encodeURIComponent(org.slug)}`;
  const sku = useQuery(skuQuery(org.slug, code));
  const input = useMemo(() => (sku.data ? fanInput(sku.data) : null), [sku.data]);

  return (
    <>
      <PageHeader
        title={code}
        description={sku.data?.name ?? undefined}
        breadcrumb={<Link to={`${base}/replenishment`}>Replenishment</Link>}
      />
      {sku.isPending ? (
        <SkeletonBlock label="Loading the SKU" />
      ) : sku.isError ? (
        <QueryError error={sku.error} onRetry={() => void sku.refetch()} />
      ) : (
        <div className="stack stack--lg">
          {sku.data.recommendation ? (
            <section className="panel" aria-labelledby="sku-order">
              <div className="panel__header">
                <h2 className="panel__title" id="sku-order">
                  Order recommendation
                </h2>
              </div>
              <div className="panel__body">
                <Explanation rec={sku.data.recommendation} />
              </div>
            </section>
          ) : null}

          <section className="panel">
            <div className="panel__body">
              {input && (input.history.length > 0 || input.forecast.length > 0) ? (
                <FanChart
                  title="Weekly demand and forecast"
                  description={
                    sku.data.forecast
                      ? `Forecast made from complete weeks of sales through ${formatWeekEnd(sku.data.forecast.origin)}. The bands hold 50% and 90% of likely outcomes.`
                      : "No forecast for this SKU yet. Start a forecast run to see the weeks ahead."
                  }
                  input={input}
                />
              ) : (
                <EmptyState>No sales recorded for this SKU in the last three years.</EmptyState>
              )}
              {sku.data.actuals_since_forecast.length > 0 && sku.data.forecast ? (
                <ActualsNote sku={sku.data} />
              ) : null}
            </div>
          </section>

          <div className="grid-2">
            <section className="panel" aria-labelledby="sku-model">
              <div className="panel__header">
                <h2 className="panel__title" id="sku-model">
                  Model and backtest
                </h2>
              </div>
              <div className="panel__body">
                {sku.data.model ? (
                  <dl className="kv">
                    <dt>Demand pattern</dt>
                    <dd>{demandClassLabel(sku.data.model.demand_class)}</dd>
                    <dt>Model</dt>
                    <dd>{modelLabel(sku.data.model.model)}</dd>
                    {sku.data.model.fallback ? (
                      <>
                        <dt>Fallback</dt>
                        <dd className="text-warning">{sku.data.model.fallback}</dd>
                      </>
                    ) : null}
                    <dt>History used</dt>
                    <dd>{formatWeeks(sku.data.model.history_weeks)}</dd>
                    {Object.entries(sku.data.model.backtest ?? {}).map(([key, value]) => (
                      <FragmentRow key={key} label={metricLabel(key)} value={formatNumber(value, 2)} />
                    ))}
                  </dl>
                ) : (
                  <p className="muted">This SKU was not part of the active forecast run.</p>
                )}
              </div>
            </section>
            <section className="panel" aria-labelledby="sku-catalogue">
              <div className="panel__header">
                <h2 className="panel__title" id="sku-catalogue">
                  Catalogue
                </h2>
              </div>
              <div className="panel__body">
                <dl className="kv">
                  <FragmentRow label="Unit cost" value={formatCurrency(sku.data.unit_cost, org.currency)} />
                  <FragmentRow
                    label="Lead time"
                    value={
                      sku.data.lead_time_weeks === null
                        ? `${formatWeeks(org.default_lead_time_weeks)} (organization default)`
                        : formatWeeks(sku.data.lead_time_weeks)
                    }
                  />
                  <FragmentRow
                    label="Review period"
                    value={
                      sku.data.review_period_weeks === null
                        ? `${formatWeeks(org.default_review_period_weeks)} (organization default)`
                        : formatWeeks(sku.data.review_period_weeks)
                    }
                  />
                  <FragmentRow
                    label="Service level"
                    value={
                      sku.data.service_level === null
                        ? `${formatPercent(org.default_service_level, 1)} (organization default)`
                        : formatPercent(sku.data.service_level, 1)
                    }
                  />
                  <FragmentRow label="On hand" value={`${formatNumber(sku.data.on_hand)} units`} />
                  <FragmentRow
                    label="On order"
                    value={`${formatNumber(sku.data.on_order)} units${sku.data.on_order_eta ? `, due ${formatDate(sku.data.on_order_eta)}` : ""}`}
                  />
                  <FragmentRow label="Minimum order" value={formatNumber(sku.data.moq)} />
                  <FragmentRow label="Pack size" value={formatNumber(sku.data.pack_size)} />
                </dl>
              </div>
            </section>
          </div>
        </div>
      )}
    </>
  );
}

function FragmentRow({ label, value }: { label: string; value: string }) {
  return (
    <>
      <dt>{label}</dt>
      <dd>{value}</dd>
    </>
  );
}

function ActualsNote({ sku }: { sku: SkuDetailData }) {
  const forecast = sku.forecast;
  if (!forecast) return null;
  const byPeriod = new Map(fanPoints(forecast.quantile_levels, forecast.points).map((p) => [p.period, p]));
  let actual = 0;
  let median = 0;
  let outside = 0;
  for (const point of sku.actuals_since_forecast) {
    const f = byPeriod.get(point.period);
    if (!f) continue;
    actual += point.y;
    median += f.median;
    if (f.lo90 !== null && f.hi90 !== null && (point.y < f.lo90 || point.y > f.hi90)) outside += 1;
  }
  const weeks = sku.actuals_since_forecast.length;
  return (
    <p className="small muted">
      Since the forecast: {formatNumber(actual)} units sold in {weeks} {weeks === 1 ? "week" : "weeks"}{" "}
      against a median of {formatNumber(median)}.{" "}
      {outside === 0
        ? "Every week stayed inside the 90% range."
        : `${outside} ${outside === 1 ? "week" : "weeks"} fell outside the 90% range.`}
    </p>
  );
}
