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
  fallbackText,
  formatCurrency,
  formatDate,
  formatNumber,
  formatPercent,
  metricLabel,
  modelLabel,
  formatWeeks,
  formatWeekEnd,
  plural,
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
                        <dd className="text-warning">
                          {fallbackText(sku.data.model.fallback, sku.data.model.model)}
                        </dd>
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
                  <FragmentRow
                    label="Unit cost"
                    value={formatCurrency(sku.data.unit_cost, org.currency, { exact: true })}
                  />
                  <CatalogueSettings sku={sku.data} />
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

/** A planning setting: the SKU's own value or the default, alongside what the active forecast used. */
function settingText(own: string | null, used: string | null, orgDefault: string): string {
  if (own !== null) return used !== null && used !== own ? `${own} (the active forecast used ${used})` : own;
  return used !== null
    ? `${used} (default used by the active forecast)`
    : `${orgDefault} (organization default)`;
}

/** Current catalogue stock, with the figure the active forecast used when the two differ. */
function stockText(current: string, used: string | null): string {
  return used !== null && used !== current ? `${current} now; ${used} when the forecast ran` : current;
}

function CatalogueSettings({ sku }: { sku: SkuDetailData }) {
  const org = useOrg();
  const rec = sku.recommendation;
  const units = (n: number) => `${formatNumber(n)} units`;
  const level = (n: number) => formatPercent(n, 1);
  const eta = sku.on_order_eta ? `, due ${formatDate(sku.on_order_eta)}` : "";
  return (
    <>
      <FragmentRow
        label="Lead time"
        value={settingText(
          sku.lead_time_weeks === null ? null : formatWeeks(sku.lead_time_weeks),
          rec ? formatWeeks(rec.lead_time_weeks) : null,
          formatWeeks(org.default_lead_time_weeks),
        )}
      />
      <FragmentRow
        label="Review period"
        value={settingText(
          sku.review_period_weeks === null ? null : formatWeeks(sku.review_period_weeks),
          rec ? formatWeeks(rec.review_period_weeks) : null,
          formatWeeks(org.default_review_period_weeks),
        )}
      />
      <FragmentRow
        label="Service level"
        value={settingText(
          sku.service_level === null ? null : level(sku.service_level),
          // A cost-based order targets the cost ratio rather than a service level.
          rec && rec.details.method !== "cost" ? level(rec.target_quantile) : null,
          level(org.default_service_level),
        )}
      />
      <FragmentRow label="On hand" value={stockText(units(sku.on_hand), rec ? units(rec.on_hand) : null)} />
      <FragmentRow
        label="On order"
        value={`${stockText(units(sku.on_order), rec ? units(rec.on_order) : null)}${eta}`}
      />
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
  let weeks = 0;
  let actual = 0;
  // Weekly averages add up to the average total; weekly medians would not add up to the median total.
  let expected = 0;
  let outside = 0;
  for (const point of sku.actuals_since_forecast) {
    const f = byPeriod.get(point.period);
    if (!f) continue;
    weeks += 1;
    actual += point.y;
    expected += f.mean;
    if (f.lo90 !== null && f.hi90 !== null && (point.y < f.lo90 || point.y > f.hi90)) outside += 1;
  }
  if (weeks === 0) return null;
  return (
    <p className="small muted">
      Since the forecast: {formatNumber(actual)} units sold in {formatWeeks(weeks)} against a forecast average
      of {formatNumber(expected)}.{" "}
      {outside === 0
        ? "Every week stayed inside the 90% range."
        : `${plural(outside, "week")} fell outside the 90% range.`}
    </p>
  );
}
