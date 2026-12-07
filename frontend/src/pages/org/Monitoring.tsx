import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router";

import { monitoringQuery } from "../../api/queries";
import { can, useOrg } from "../../app/hooks";
import { AccuracyChart } from "../../charts/AccuracyChart";
import { EmptyState, QueryError, SkeletonBlock } from "../../components/Feedback";
import { PageHeader } from "../../components/PageHeader";
import { formatInteger, formatNumber, formatPercent } from "../../lib/format";

/** The server's bias is (units sold - forecast) / forecast, summed over SKUs and weeks (services/insights.py):
 * sales of 150 against a forecast of 100 read "50% above forecast". */
export function biasText(bias: number | null): string {
  if (bias === null) return "–";
  if (Math.abs(bias) < 0.005) return "On target";
  return `${formatPercent(Math.abs(bias))} ${bias > 0 ? "above" : "below"} forecast`;
}

export function Monitoring() {
  const org = useOrg();
  const base = `/o/${encodeURIComponent(org.slug)}`;
  const monitoring = useQuery(monitoringQuery(org.slug));
  const data = monitoring.data;

  return (
    <>
      <PageHeader
        title="Monitoring"
        description="How the active forecast is doing on the sales that arrived after it was made."
        actions={
          data?.run_id ? (
            <Link className="btn btn--secondary" to={`${base}/runs/${data.run_id}`}>
              Active run
            </Link>
          ) : null
        }
      />
      {monitoring.isPending ? (
        <SkeletonBlock label="Loading monitoring" />
      ) : monitoring.isError ? (
        <QueryError error={monitoring.error} onRetry={() => void monitoring.refetch()} />
      ) : !monitoring.data.run_id ? (
        <section className="panel">
          <EmptyState
            action={
              can(org, "write_data") ? (
                <Link className="btn btn--primary" to={`${base}/runs`}>
                  Start a forecast
                </Link>
              ) : undefined
            }
          >
            Monitoring compares the active forecast with new sales. There is no active forecast yet.
          </EmptyState>
        </section>
      ) : monitoring.data.weeks_observed === 0 || !monitoring.data.accuracy ? (
        <section className="panel">
          <EmptyState
            action={
              can(org, "write_data") ? (
                <Link className="btn btn--secondary" to={`${base}/data`}>
                  Upload newer sales
                </Link>
              ) : undefined
            }
          >
            No complete week of sales has arrived since the active forecast was made. Upload newer sales to
            compare them with it.
          </EmptyState>
        </section>
      ) : (
        <div className="stack stack--lg">
          <div className="figures">
            <div className="figure">
              <span className="figure__label">Weeks observed</span>
              <span className="figure__value">{formatInteger(monitoring.data.weeks_observed)}</span>
              <span className="figure__note">
                {formatInteger(monitoring.data.accuracy.pairs)} SKU-weeks compared
              </span>
            </div>
            <div className="figure">
              <span className="figure__label">Error, share of units sold</span>
              <span className="figure__value">{formatPercent(monitoring.data.accuracy.wape)}</span>
              <span className="figure__note">absolute differences summed over SKUs and weeks (WAPE)</span>
            </div>
            <div className="figure">
              <span className="figure__label">Overall, sales ran</span>
              <span className="figure__value">{biasText(monitoring.data.accuracy.bias)}</span>
              <span className="figure__note">
                difference between total units sold and the total forecast, as a share of the forecast
              </span>
            </div>
            <div className="figure">
              <span className="figure__label">Ranges held</span>
              <span className="figure__value">
                {formatPercent(monitoring.data.accuracy.coverage_80)} /{" "}
                {formatPercent(monitoring.data.accuracy.coverage_90)}
              </span>
              <span className="figure__note">
                of SKU-weeks inside the 80% / 90% range, bounds included; weeks with no sales at a zero lower
                bound count as inside, so this can read higher than the model card, which splits such ties
              </span>
            </div>
          </div>

          <section className="panel">
            <div className="panel__body">
              <AccuracyChart
                title="Actual against forecast"
                description="Units sold each week across all SKUs, against the sum of the SKU forecasts."
                rows={monitoring.data.weeks}
              />
            </div>
          </section>

          <section className="panel" aria-labelledby="alerts-title">
            <div className="panel__header">
              <h2 className="panel__title" id="alerts-title">
                Alerts
              </h2>
              <span className="small muted">
                SKUs whose sales left the 90% range in the same direction in two or more weeks
              </span>
            </div>
            {monitoring.data.alerts.length === 0 ? (
              <EmptyState>
                No SKU has sold above its 90% range, or below it, in two or more of the weeks observed.
              </EmptyState>
            ) : (
              <div className="table-wrap">
                <table className="table table--sticky-first">
                  <thead>
                    <tr>
                      <th scope="col">SKU</th>
                      <th scope="col">Sales ran</th>
                      <th scope="col" className="num">
                        Weeks outside
                      </th>
                      <th scope="col" className="num">
                        Sold
                      </th>
                      <th scope="col" className="num">
                        Forecast
                      </th>
                      <th scope="col">What to do</th>
                    </tr>
                  </thead>
                  <tbody>
                    {monitoring.data.alerts.map((alert) => (
                      <tr key={alert.sku}>
                        <th scope="row">
                          <Link to={`${base}/skus/${encodeURIComponent(alert.sku)}`}>{alert.sku}</Link>
                        </th>
                        <td className={alert.direction === "above" ? "risk--high" : "risk--medium"}>
                          {alert.direction === "above" ? "Above the range" : "Below the range"}
                        </td>
                        <td className="num">{formatInteger(alert.weeks_outside)}</td>
                        <td className="num">{formatNumber(alert.actual)}</td>
                        <td className="num">{formatNumber(alert.forecast)}</td>
                        <td>{alert.message}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        </div>
      )}
    </>
  );
}
