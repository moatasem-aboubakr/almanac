import { useQuery } from "@tanstack/react-query";
import { useMemo } from "react";
import { Link } from "react-router";

import { overviewQuery } from "../../api/queries";
import type { Overview as OverviewData } from "../../api/types";
import { can, useOrg } from "../../app/hooks";
import type { FanInput } from "../../charts/model";
import { FanChart } from "../../charts/FanChart";
import { EmptyState, Notice, QueryError, SkeletonBlock, SkeletonRows } from "../../components/Feedback";
import { PageHeader } from "../../components/PageHeader";
import { StatusLabel } from "../../components/Status";
import {
  formatCurrency,
  formatDate,
  formatDateTime,
  formatInteger,
  formatNumber,
  formatPercent,
  modelLabel,
  formatWeekEnd,
  plural,
} from "../../lib/format";
import { riskLevel, riskText } from "../../lib/recommendation";
import { StaleForecastNotice } from "./ForecastNotices";

/** The overview line is the sum of the SKUs' weekly means (a sum of medians is not a median), drawn on the
 * chart's central line; it is labelled as such. */
function totalsInput(data: OverviewData): FanInput {
  return {
    history: data.history.map((p) => ({ period: p.period, y: p.y })),
    forecast: data.forecast.map((p) => ({
      period: p.period,
      mean: p.mean,
      median: p.mean,
      lo50: null,
      hi50: null,
      lo90: p.lower ?? null,
      hi90: p.upper ?? null,
    })),
  };
}

export function Overview() {
  const org = useOrg();
  const base = `/o/${encodeURIComponent(org.slug)}`;
  const overview = useQuery(overviewQuery(org.slug));
  const data = overview.data;
  const chartInput = useMemo(() => (data ? totalsInput(data) : null), [data]);

  const primary = !data ? null : !data.has_data ? (
    can(org, "write_data") ? (
      <Link className="btn btn--primary" to={`${base}/start`}>
        Load data
      </Link>
    ) : null
  ) : !data.active_run ? (
    can(org, "write_data") ? (
      <Link className="btn btn--primary" to={`${base}/runs`}>
        Start a forecast
      </Link>
    ) : null
  ) : (
    <Link className="btn btn--primary" to={`${base}/replenishment`}>
      Review orders
    </Link>
  );

  return (
    <>
      <PageHeader
        title="Overview"
        description="What to reorder this week, and how far to trust the forecast behind it."
        actions={primary}
      />
      {overview.isPending ? (
        <div className="stack">
          <SkeletonRows rows={3} />
          <SkeletonBlock />
        </div>
      ) : overview.isError ? (
        <QueryError error={overview.error} onRetry={() => void overview.refetch()} />
      ) : !overview.data.has_data ? (
        <section className="panel">
          <EmptyState
            action={
              can(org, "write_data") ? (
                <Link className="btn btn--primary" to={`${base}/start`}>
                  Load data
                </Link>
              ) : undefined
            }
          >
            Order suggestions and forecasts appear here once {org.name} has sales history.{" "}
            {can(org, "write_data")
              ? "Load the demo data or upload your own sales to begin."
              : "Ask an analyst or admin to load sales history."}
          </EmptyState>
        </section>
      ) : (
        <OverviewBody
          data={overview.data}
          chartInput={chartInput}
          base={base}
          currency={org.currency}
          canRun={can(org, "write_data")}
        />
      )}
    </>
  );
}

function OverviewBody({
  data,
  chartInput,
  base,
  currency,
  canRun,
}: {
  data: OverviewData;
  chartInput: FanInput | null;
  base: string;
  currency: string;
  canRun: boolean;
}) {
  const run = data.active_run;
  const summary = run?.summary ?? null;
  const skipped = data.counts.skipped ?? 0;
  return (
    <div className="stack stack--lg">
      {run ? (
        <StaleForecastNotice
          weeks={run.weeks_since_data_end}
          dataEnd={run.data_end}
          base={base}
          canUpload={canRun}
          demoData={run.demo_data}
        />
      ) : null}
      {run && skipped > 0 ? (
        <Notice tone="warning">
          <p>
            {plural(skipped, "SKU")} got no order suggestion from the active forecast.{" "}
            <Link to={`${base}/replenishment`}>See which and why</Link>
          </p>
        </Notice>
      ) : null}
      <div className="figures">
        <div className="figure">
          <span className="figure__label">SKUs to reorder</span>
          <span className="figure__value">{run ? formatInteger(data.counts.reorder_now ?? 0) : "–"}</span>
          <span className="figure__note">of {formatInteger(data.counts.skus)} active SKUs</span>
        </div>
        <div className="figure">
          <span className="figure__label">Likely to run out before restock</span>
          <span className={`figure__value${(data.counts.at_risk ?? 0) > 0 ? " text-danger" : ""}`}>
            {run ? formatInteger(data.counts.at_risk ?? 0) : "–"}
          </span>
          <span className="figure__note">SKUs with almost no stock left when a new order could arrive</span>
        </div>
        <div className="figure">
          <span className="figure__label">Suggested order value</span>
          <span className="figure__value">
            {run ? formatCurrency(data.counts.order_value ?? 0, currency) : "–"}
          </span>
          <span className="figure__note">at unit cost, for SKUs with a cost in the catalogue</span>
        </div>
        <div className="figure">
          <span className="figure__label">Forecast error against the best baseline</span>
          <span className="figure__value">
            {summary?.skill !== null && summary?.skill !== undefined
              ? `${formatPercent(Math.abs(summary.skill))} ${summary.skill >= 0 ? "lower" : "higher"}`
              : "–"}
          </span>
          <span className="figure__note">
            {summary?.baseline
              ? `RMSSE ${formatNumber(summary.rmsse, 2)} vs ${formatNumber(summary.baseline_rmsse, 2)} for ${modelLabel(summary.baseline)}`
              : "Measured on backtests of the active run"}
          </span>
        </div>
      </div>

      <div className="grid-2">
        <section className="panel" aria-labelledby="data-status">
          <div className="panel__header">
            <h2 className="panel__title" id="data-status">
              Data
            </h2>
            <Link to={`${base}/data`}>Manage data</Link>
          </div>
          <div className="panel__body">
            <dl className="kv">
              <dt>Sales through</dt>
              <dd>{formatDate(data.data_end)}</dd>
              <dt>Latest upload</dt>
              <dd>
                {data.latest_upload ? (
                  <span className="row">
                    <StatusLabel status={data.latest_upload.status} />
                    <span>
                      {data.latest_upload.kind === "sales" ? "Sales" : "Catalogue"},{" "}
                      {formatDateTime(data.latest_upload.created_at)}
                    </span>
                  </span>
                ) : (
                  "–"
                )}
              </dd>
            </dl>
          </div>
        </section>
        <section className="panel" aria-labelledby="active-run">
          <div className="panel__header">
            <h2 className="panel__title" id="active-run">
              Active forecast
            </h2>
            {run ? <Link to={`${base}/runs/${run.id}`}>Model card</Link> : null}
          </div>
          <div className="panel__body">
            {run ? (
              <dl className="kv">
                <dt>Made</dt>
                <dd>{formatDateTime(run.finished_at)}</dd>
                <dt>From sales through</dt>
                <dd>{formatWeekEnd(run.data_end)}</dd>
                <dt>SKUs forecast</dt>
                <dd>{formatInteger(run.n_series)}</dd>
              </dl>
            ) : (
              <EmptyState
                action={
                  canRun ? (
                    <Link className="btn btn--primary" to={`${base}/runs`}>
                      Start a forecast
                    </Link>
                  ) : undefined
                }
              >
                No forecast yet. A forecast run turns the sales history into order suggestions.
              </EmptyState>
            )}
          </div>
        </section>
      </div>

      {chartInput && chartInput.history.length > 0 ? (
        <section className="panel">
          <div className="panel__body">
            <FanChart
              title="Total weekly demand"
              description={
                run
                  ? "Units sold across all SKUs, and the sum of the SKU forecasts' weekly averages (means)."
                  : "Units sold across all SKUs. Start a forecast to see the weeks ahead."
              }
              input={chartInput}
              lineLabel="Sum of SKU forecasts (mean)"
            />
          </div>
        </section>
      ) : null}

      {run ? (
        <section className="panel" aria-labelledby="top-orders">
          <div className="panel__header">
            <h2 className="panel__title" id="top-orders">
              Most urgent orders
            </h2>
            <Link to={`${base}/replenishment`}>See all</Link>
          </div>
          {data.top_recommendations.length === 0 ? (
            <EmptyState>
              Nothing needs ordering this week: stock on hand and on order covers expected demand.
            </EmptyState>
          ) : (
            <div className="table-wrap">
              <table className="table table--sticky-first">
                <thead>
                  <tr>
                    <th scope="col">SKU</th>
                    <th scope="col">Name</th>
                    <th scope="col" className="num">
                      Order
                    </th>
                    <th scope="col">Risk without an order</th>
                  </tr>
                </thead>
                <tbody>
                  {data.top_recommendations.map((rec) => (
                    <tr key={rec.sku}>
                      <th scope="row">
                        <Link to={`${base}/skus/${encodeURIComponent(rec.sku)}`}>{rec.sku}</Link>
                      </th>
                      <td>{rec.name ?? "–"}</td>
                      <td className="num">{formatNumber(rec.order_qty)} units</td>
                      <td className={`risk--${riskLevel(rec.stockout_probability_without_order)}`}>
                        {riskText(rec.stockout_probability_without_order)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      ) : null}
    </div>
  );
}
