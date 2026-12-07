import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { Link } from "react-router";

import { isRunInFlight, runsQuery } from "../../api/queries";
import type { Run } from "../../api/types";
import { can, useOrg } from "../../app/hooks";
import { EmptyState, QueryError, SkeletonRows } from "../../components/Feedback";
import { PageHeader } from "../../components/PageHeader";
import { Pagination } from "../../components/Pagination";
import { Progress, StatusLabel } from "../../components/Status";
import { formatDateTime, formatInteger, formatPercent, formatWeekEnd } from "../../lib/format";
import { StartRunButton } from "./StartRun";

export function duration(run: Run): string {
  if (!run.started_at || !run.finished_at) return "–";
  const seconds = Math.max(
    0,
    (new Date(run.finished_at).getTime() - new Date(run.started_at).getTime()) / 1000,
  );
  if (seconds < 60) return `${Math.round(seconds)} s`;
  return `${Math.floor(seconds / 60)} min ${Math.round(seconds % 60)} s`;
}

export function skillText(skill: number | null | undefined): string {
  if (skill === null || skill === undefined) return "–";
  return `${formatPercent(Math.abs(skill))} ${skill >= 0 ? "lower" : "higher"}`;
}

/** Announces when a run changes status, not every progress tick. */
function useStatusAnnouncement(items: Run[] | undefined): string {
  const previous = useRef(new Map<string, Run["status"]>());
  const [message, setMessage] = useState("");
  useEffect(() => {
    if (!items) return;
    for (const run of items) {
      const before = previous.current.get(run.id);
      if (before && before !== run.status) {
        setMessage(`Forecast run from ${formatDateTime(run.created_at)} is now ${run.status}.`);
      }
      previous.current.set(run.id, run.status);
    }
  }, [items]);
  return message;
}

export function RunsPage() {
  const org = useOrg();
  const base = `/o/${encodeURIComponent(org.slug)}`;
  const [page, setPage] = useState(1);
  const runs = useQuery({ ...runsQuery(org.slug, page), placeholderData: keepPreviousData });
  const announcement = useStatusAnnouncement(runs.data?.items);
  const writable = can(org, "write_data");

  return (
    <>
      <PageHeader
        title="Forecast runs"
        description="Each run backtests the models, forecasts every SKU and records how well its ranges held up."
        actions={writable ? <StartRunButton org={org} /> : null}
      />
      <p className="visually-hidden" aria-live="polite">
        {announcement}
      </p>
      <section className="panel" aria-label="Forecast runs">
        {runs.isPending ? (
          <SkeletonRows rows={5} label="Loading forecast runs" />
        ) : runs.isError ? (
          <div className="panel__body">
            <QueryError error={runs.error} onRetry={() => void runs.refetch()} />
          </div>
        ) : runs.data.items.length === 0 ? (
          <EmptyState action={writable ? <StartRunButton org={org} /> : undefined}>
            No forecast runs yet. A run needs sales history; upload it on the Data page first if you have not.
          </EmptyState>
        ) : (
          <>
            <div className="table-wrap">
              <table className="table table--sticky-first">
                <thead>
                  <tr>
                    <th scope="col">Started</th>
                    <th scope="col">Status</th>
                    <th scope="col" className="num">
                      SKUs
                    </th>
                    <th scope="col">Sales through</th>
                    <th scope="col">Error vs best baseline</th>
                    <th scope="col" className="num">
                      Duration
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {runs.data.items.map((run) => (
                    <tr key={run.id}>
                      <th scope="row">
                        <Link to={`${base}/runs/${run.id}`}>{formatDateTime(run.created_at)}</Link>
                      </th>
                      <td>
                        {isRunInFlight(run) ? (
                          <Progress value={run.progress} stage={run.stage} />
                        ) : (
                          <span className="row">
                            <StatusLabel status={run.status} />
                            {run.is_active ? <span className="status status--active">Active</span> : null}
                          </span>
                        )}
                      </td>
                      <td className="num">{formatInteger(run.n_series)}</td>
                      <td>{formatWeekEnd(run.data_end)}</td>
                      <td>{skillText(run.summary?.skill)}</td>
                      <td className="num">{duration(run)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <Pagination
              page={runs.data.page}
              pageSize={runs.data.page_size}
              total={runs.data.total}
              noun="runs"
              onPage={setPage}
            />
          </>
        )}
      </section>
    </>
  );
}
