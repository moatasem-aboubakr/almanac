import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useParams } from "react-router";

import { decisions, runs } from "../../api/endpoints";
import { isRunInFlight, runQuery } from "../../api/queries";
import type { MetricEstimate, Run } from "../../api/types";
import { can, useOrg } from "../../app/hooks";
import { CalibrationChart } from "../../charts/CalibrationChart";
import { Button } from "../../components/Button";
import { ConfirmDialog } from "../../components/Dialog";
import { Notice, QueryError, SkeletonBlock } from "../../components/Feedback";
import { PageHeader } from "../../components/PageHeader";
import { Progress, StatusLabel } from "../../components/Status";
import { useNotify } from "../../components/Toasts";
import { saveFile } from "../../lib/download";
import { errorMessage } from "../../lib/errors";
import {
  demandClassLabel,
  formatDate,
  formatDateTime,
  formatInteger,
  formatNumber,
  formatPercent,
  modelLabel,
  formatInterval,
  formatWeeks,
  formatWeekEnd,
} from "../../lib/format";
import { ALL, calibrationPoints, classRows, modelRows, RECIPE, sumCoverageRows } from "./reportModel";
import { duration, skillText } from "./RunsPage";

function estimate(metric: MetricEstimate | undefined, digits = 3): string {
  if (!metric || metric.value === null) return "–";
  const ci =
    metric.ci_low !== null && metric.ci_high !== null
      ? ` (${formatInterval(metric.ci_low, metric.ci_high, digits)})`
      : "";
  return `${formatNumber(metric.value, digits)}${ci}`;
}

function coverageText(observed: number | null, nominal: number): string {
  if (observed === null) return "–";
  const gap = observed - nominal;
  const verdict = Math.abs(gap) <= 0.05 ? "within 5 points" : gap < 0 ? "too narrow" : "too wide";
  return `${formatPercent(observed, 1)} (${verdict})`;
}

type Pending = "cancel" | "activate" | null;

export function RunDetail() {
  const org = useOrg();
  const { runId = "" } = useParams();
  const base = `/o/${encodeURIComponent(org.slug)}`;
  const queryClient = useQueryClient();
  const notify = useNotify();
  const run = useQuery(runQuery(org.slug, runId));
  const [confirming, setConfirming] = useState<Pending>(null);

  const refresh = async () => {
    await queryClient.invalidateQueries({ queryKey: ["org", org.slug] });
  };
  const cancel = useMutation({
    mutationFn: () => runs.cancel(org.slug, runId),
    onSuccess: async () => {
      setConfirming(null);
      await refresh();
      notify("Cancellation requested.");
    },
  });
  const activate = useMutation({
    mutationFn: () => runs.activate(org.slug, runId),
    onSuccess: async () => {
      setConfirming(null);
      await refresh();
      notify("This run is now the active forecast.");
    },
  });
  const exportCsv = useMutation({
    mutationFn: () => decisions.exportForecasts(org.slug, runId),
    onSuccess: (file) => {
      saveFile(file);
      notify("Forecasts downloaded.");
    },
    onError: (error) => notify(errorMessage(error), "error"),
  });

  const data = run.data;
  const writable = can(org, "write_data");
  const actions = data ? (
    <>
      {writable && isRunInFlight(data) ? (
        <Button variant="danger" onClick={() => setConfirming("cancel")}>
          Cancel run
        </Button>
      ) : null}
      {data.status === "succeeded" ? (
        <>
          <Link
            className="btn btn--secondary"
            to={`${base}/replenishment${data.is_active ? "" : `?run=${data.id}`}`}
          >
            See its orders
          </Link>
          {writable ? (
            <Button pending={exportCsv.isPending} onClick={() => exportCsv.mutate()}>
              {exportCsv.isPending ? "Preparing…" : "Export forecasts (CSV)"}
            </Button>
          ) : null}
          {writable && !data.is_active ? (
            <Button variant="primary" onClick={() => setConfirming("activate")}>
              Make active
            </Button>
          ) : null}
        </>
      ) : null}
    </>
  ) : null;

  return (
    <>
      <PageHeader
        title={data ? `Forecast run, ${formatDateTime(data.created_at)}` : "Forecast run"}
        description="The model card: how the forecast was made and how well it did on history it had not seen."
        breadcrumb={<Link to={`${base}/runs`}>Forecast runs</Link>}
        actions={actions}
      />
      {run.isPending ? (
        <SkeletonBlock label="Loading the run" />
      ) : run.isError ? (
        <QueryError error={run.error} onRetry={() => void run.refetch()} />
      ) : (
        <RunBody run={run.data} />
      )}
      <ConfirmDialog
        open={confirming === "cancel"}
        title="Cancel this run?"
        confirmLabel="Cancel run"
        pendingLabel="Cancelling…"
        tone="danger"
        pending={cancel.isPending}
        error={cancel.error}
        onConfirm={() => cancel.mutate()}
        onClose={() => setConfirming(null)}
      >
        <p>
          The run stops at its next checkpoint and its partial results are discarded. It still counts toward
          this month’s runs.
        </p>
      </ConfirmDialog>
      <ConfirmDialog
        open={confirming === "activate"}
        title="Make this run the active forecast?"
        confirmLabel="Make active"
        pendingLabel="Switching…"
        pending={activate.isPending}
        error={activate.error}
        onConfirm={() => activate.mutate()}
        onClose={() => setConfirming(null)}
      >
        <p>
          Replenishment, the overview and monitoring switch to this run’s forecasts. Use this to roll back to
          an earlier run; you can switch again at any time.
        </p>
      </ConfirmDialog>
    </>
  );
}

function RunBody({ run }: { run: Run }) {
  const summary = run.summary;
  const all = run.report?.calibration?.coverage?.[ALL];
  const points = calibrationPoints(all);
  const models = modelRows(run.report);
  const classes = classRows(run);
  const sums = sumCoverageRows(all);
  const report = run.report;

  return (
    <div className="stack stack--lg">
      <div className="row" aria-live="polite">
        {isRunInFlight(run) ? (
          <Progress value={run.progress} stage={run.stage} />
        ) : (
          <>
            <StatusLabel status={run.status} />
            {run.is_active ? <span className="status status--active">Active forecast</span> : null}
            <span className="muted small">
              {run.finished_at ? `Finished ${formatDateTime(run.finished_at)} after ${duration(run)}` : null}
            </span>
          </>
        )}
      </div>
      {run.status === "failed" ? (
        <Notice tone="error" title="The run failed">
          <p>{run.error ?? "The run stopped without a result."}</p>
        </Notice>
      ) : null}
      {run.status === "cancelled" ? <Notice>This run was cancelled before it finished.</Notice> : null}

      {summary ? (
        <div className="figures">
          <div className="figure">
            <span className="figure__label">Error against the best baseline</span>
            <span className="figure__value">{skillText(summary.skill)}</span>
            <span className="figure__note">
              RMSSE {formatNumber(summary.rmsse, 3)}
              {summary.rmsse_ci[0] !== null && summary.rmsse_ci[1] !== null
                ? ` (95% CI ${formatInterval(summary.rmsse_ci[0], summary.rmsse_ci[1], 3)})`
                : ""}{" "}
              vs {formatNumber(summary.baseline_rmsse, 3)}
              {summary.baseline ? ` for ${modelLabel(summary.baseline)}` : ""}
            </span>
          </div>
          <div className="figure">
            <span className="figure__label">80% ranges held</span>
            <span className="figure__value">{formatPercent(summary.coverage_80, 1)}</span>
            <span className="figure__note">of held-out weeks; calibrated means close to 80%</span>
          </div>
          <div className="figure">
            <span className="figure__label">90% ranges held</span>
            <span className="figure__value">{formatPercent(summary.coverage_90, 1)}</span>
            <span className="figure__note">of held-out weeks; calibrated means close to 90%</span>
          </div>
          <div className="figure">
            <span className="figure__label">SKUs forecast</span>
            <span className="figure__value">{formatInteger(run.n_series)}</span>
            <span className="figure__note">
              from complete weeks of sales through {formatWeekEnd(run.data_end)}
            </span>
          </div>
        </div>
      ) : null}

      {models.length > 0 ? (
        <section className="panel" aria-labelledby="accuracy-title">
          <div className="panel__header">
            <h2 className="panel__title" id="accuracy-title">
              Backtest accuracy
            </h2>
            <span className="small muted">
              {report?.backtest?.origins.length
                ? `${report.backtest.origins.length} forecast origins, ${formatDate(report.backtest.origins[0])} to ${formatDate(report.backtest.origins[report.backtest.origins.length - 1])}`
                : null}
            </span>
          </div>
          <div className="table-wrap">
            <table className="table table--sticky-first">
              <caption>
                Lower is better. RMSSE and MASE scale each SKU’s error by its own week-to-week variation, so
                SKUs of any size count equally; brackets show 95% confidence intervals over SKUs.
              </caption>
              <thead>
                <tr>
                  <th scope="col">Model</th>
                  <th scope="col" className="num">
                    RMSSE
                  </th>
                  <th scope="col" className="num">
                    MASE
                  </th>
                  <th scope="col" className="num">
                    Bias, units a week
                  </th>
                  <th scope="col" className="num">
                    SKUs
                  </th>
                </tr>
              </thead>
              <tbody>
                {models.map((row) => (
                  <tr key={row.model}>
                    <th scope="row">
                      {modelLabel(row.model)}
                      {row.model === RECIPE ? <span className="muted"> (used)</span> : null}
                    </th>
                    <td className="num">{estimate(row.metrics.rmsse)}</td>
                    <td className="num">{estimate(row.metrics.mase)}</td>
                    <td className="num">{estimate(row.metrics.bias, 2)}</td>
                    <td className="num">{formatInteger(row.metrics.rmsse?.n_series)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      ) : null}

      {points.length > 0 ? (
        <div className="grid-2">
          <section className="panel">
            <div className="panel__body">
              <CalibrationChart
                points={points}
                description="How often actual weekly sales fell at or below each forecast quantile, and inside each range, on held-out weeks. Points on the diagonal mean the ranges can be taken at face value."
              />
            </div>
          </section>
          <section className="panel" aria-labelledby="sums-title">
            <div className="panel__header">
              <h2 className="panel__title" id="sums-title">
                Ranges for multi-week totals
              </h2>
            </div>
            {sums.length > 0 ? (
              <div className="table-wrap">
                <table className="table">
                  <caption>
                    Orders are sized from demand summed over lead time and review period, so these ranges
                    matter most.
                  </caption>
                  <thead>
                    <tr>
                      <th scope="col">Total over</th>
                      <th scope="col" className="num">
                        80% range held
                      </th>
                      <th scope="col" className="num">
                        90% range held
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {sums.map((row) => (
                      <tr key={row.weeks}>
                        <th scope="row">
                          {row.weeks} {row.weeks === 1 ? "week" : "weeks"}
                        </th>
                        <td className="num">{coverageText(row.c80, 0.8)}</td>
                        <td className="num">{coverageText(row.c90, 0.9)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <p className="panel__body muted">No multi-week coverage was measured for this run.</p>
            )}
          </section>
        </div>
      ) : null}

      {classes.length > 0 ? (
        <section className="panel" aria-labelledby="classes-title">
          <div className="panel__header">
            <h2 className="panel__title" id="classes-title">
              By demand pattern
            </h2>
          </div>
          <div className="table-wrap">
            <table className="table table--sticky-first">
              <caption>
                Smooth SKUs sell most weeks in similar amounts; erratic ones vary in size; intermittent ones
                sell in occasional weeks; lumpy ones do both.
              </caption>
              <thead>
                <tr>
                  <th scope="col">Pattern</th>
                  <th scope="col" className="num">
                    SKUs
                  </th>
                  <th scope="col" className="num">
                    RMSSE
                  </th>
                  <th scope="col">Best baseline</th>
                  <th scope="col" className="num">
                    80% range held
                  </th>
                  <th scope="col" className="num">
                    90% range held
                  </th>
                </tr>
              </thead>
              <tbody>
                {classes.map((row) => (
                  <tr key={row.demandClass}>
                    <th scope="row">{demandClassLabel(row.demandClass)}</th>
                    <td className="num">{formatInteger(row.skus)}</td>
                    <td className="num">{formatNumber(row.rmsse, 3)}</td>
                    <td>
                      {row.baseline
                        ? `${modelLabel(row.baseline)}, ${formatNumber(row.baselineRmsse, 3)}`
                        : "–"}
                    </td>
                    <td className="num">{formatPercent(row.coverage80, 1)}</td>
                    <td className="num">{formatPercent(row.coverage90, 1)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      ) : null}

      <section className="panel" aria-labelledby="provenance-title">
        <div className="panel__header">
          <h2 className="panel__title" id="provenance-title">
            Provenance
          </h2>
        </div>
        <div className="panel__body">
          <dl className="kv">
            <dt>Horizon</dt>
            <dd>{run.config.horizon !== undefined ? formatWeeks(run.config.horizon) : "–"}</dd>
            <dt>Service level</dt>
            <dd>
              {run.config.service_level !== undefined ? formatPercent(run.config.service_level, 1) : "–"}
            </dd>
            <dt>Engine version</dt>
            <dd>{report?.engine_version ?? "–"}</dd>
            <dt>Data fingerprint</dt>
            <dd>
              <code>{report?.data?.fingerprint ?? "–"}</code>
            </dd>
            <dt>History used</dt>
            <dd>
              {report?.data
                ? `${formatDate(report.data.first_period)} to ${formatDate(report.data.last_period)}`
                : "–"}
            </dd>
            <dt>Model fallbacks</dt>
            <dd>{report?.fallbacks !== undefined ? formatInteger(report.fallbacks) : "–"}</dd>
            {report?.models_used ? (
              <>
                <dt>Models used</dt>
                <dd>
                  {Object.entries(report.models_used)
                    .map(([model, count]) => `${modelLabel(model)} (${formatInteger(count)})`)
                    .join(", ")}
                </dd>
              </>
            ) : null}
            {report?.recommendations ? (
              <>
                <dt>Orders sized</dt>
                <dd>
                  <SkippedOrders
                    computed={report.recommendations.computed}
                    skipped={report.recommendations.skipped}
                  />
                </dd>
              </>
            ) : null}
          </dl>
        </div>
      </section>
    </div>
  );
}

function SkippedOrders({ computed, skipped }: { computed: number; skipped: Record<string, string> }) {
  const reasons = Object.values(skipped);
  if (reasons.length === 0) return <>{formatInteger(computed)}</>;
  const distinct = [...new Set(reasons)].slice(0, 3);
  return (
    <>
      {formatInteger(computed)}; {formatInteger(reasons.length)} skipped ({distinct.join("; ")})
    </>
  );
}
