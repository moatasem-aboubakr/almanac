import { useMutation, useQuery } from "@tanstack/react-query";
import { Link, useSearchParams } from "react-router";

import { decisions } from "../../api/endpoints";
import { recommendationsQuery } from "../../api/queries";
import type { RecommendationFilter, RecommendationSort } from "../../api/types";
import { can, useOrg } from "../../app/hooks";
import { Button } from "../../components/Button";
import { EmptyState, Notice, QueryError, SkeletonRows } from "../../components/Feedback";
import { TextField } from "../../components/Field";
import { PageHeader } from "../../components/PageHeader";
import { Pagination } from "../../components/Pagination";
import { useNotify } from "../../components/Toasts";
import { saveFile } from "../../lib/download";
import { errorMessage } from "../../lib/errors";
import { useDebounced } from "../../lib/useDebounced";
import { SkippedSkusNotice, StaleForecastNotice } from "./ForecastNotices";
import { RecommendationTable } from "./RecommendationTable";

const SORTS: readonly RecommendationSort[] = ["urgency", "value", "code"];

export function Replenishment() {
  const org = useOrg();
  const base = `/o/${encodeURIComponent(org.slug)}`;
  const notify = useNotify();
  const [params, setParams] = useSearchParams();
  const filter: RecommendationFilter = params.get("filter") === "all" ? "all" : "reorder";
  const sortParam = params.get("sort");
  const sort: RecommendationSort = SORTS.find((s) => s === sortParam) ?? "urgency";
  const page = Math.max(1, Number(params.get("page")) || 1);
  const run = params.get("run") ?? undefined;
  const search = params.get("search") ?? "";
  const debouncedSearch = useDebounced(search.trim(), 300);

  const update = (changes: Record<string, string | null>) =>
    setParams(
      (current) => {
        const next = new URLSearchParams(current);
        for (const [key, value] of Object.entries(changes)) {
          if (value === null || value === "") next.delete(key);
          else next.set(key, value);
        }
        return next;
      },
      { replace: true },
    );

  const query = useQuery(
    recommendationsQuery(org.slug, {
      filter,
      sort,
      page,
      ...(debouncedSearch ? { search: debouncedSearch } : {}),
      ...(run ? { run } : {}),
    }),
  );

  const exportCsv = useMutation({
    mutationFn: () => decisions.exportRecommendations(org.slug, run),
    onSuccess: (file) => {
      saveFile(file);
      notify("Purchase list downloaded.");
    },
    onError: (error) => notify(errorMessage(error), "error"),
  });

  const noRun = query.data && query.data.run_id === null;
  const skuHref = (code: string) => `${base}/skus/${encodeURIComponent(code)}`;
  const skipped = query.data?.skipped ?? [];

  return (
    <>
      <PageHeader
        title="Replenishment"
        description="What to order now so each SKU meets its service level until the next order arrives."
        actions={
          can(org, "write_data") && !noRun ? (
            <Button variant="primary" pending={exportCsv.isPending} onClick={() => exportCsv.mutate()}>
              {exportCsv.isPending ? "Preparing…" : "Export purchase list (CSV)"}
            </Button>
          ) : null
        }
      />
      {run ? (
        <Notice>
          Showing an earlier forecast run, not the active one.{" "}
          <Link to={`${base}/replenishment`}>Show the active forecast</Link>
        </Notice>
      ) : null}
      {query.data?.forecast ? (
        <StaleForecastNotice
          weeks={query.data.forecast.weeks_since_data_end}
          dataEnd={query.data.forecast.data_end}
          base={base}
          canUpload={can(org, "write_data")}
          demoData={query.data.forecast.demo_data}
        />
      ) : null}
      <SkippedSkusNotice skipped={skipped} skuHref={skuHref} />
      <section className="panel" aria-label="Recommendations">
        <div className="toolbar" role="search">
          <TextField
            label="Search SKUs"
            type="search"
            value={search}
            placeholder="Code or name"
            onChange={(event) => update({ search: event.target.value, page: null })}
          />
          <div className="field">
            <span className="field__label" id="filter-label">
              Show
            </span>
            <div className="segmented" role="group" aria-labelledby="filter-label">
              <button
                type="button"
                className="segmented__option"
                aria-pressed={filter === "reorder"}
                onClick={() => update({ filter: null, page: null })}
              >
                To reorder
              </button>
              <button
                type="button"
                className="segmented__option"
                aria-pressed={filter === "all"}
                onClick={() => update({ filter: "all", page: null })}
              >
                All SKUs
              </button>
            </div>
          </div>
          <span className="toolbar__spacer" />
          <span className="small muted" aria-live="polite">
            {query.isFetching && !query.isPending ? "Updating…" : ""}
          </span>
        </div>
        {query.isPending ? (
          <SkeletonRows rows={8} label="Loading recommendations" />
        ) : query.isError ? (
          <div className="panel__body">
            <QueryError error={query.error} onRetry={() => void query.refetch()} />
          </div>
        ) : noRun ? (
          <EmptyState
            action={
              can(org, "write_data") ? (
                <Link className="btn btn--primary" to={`${base}/runs`}>
                  Start a forecast
                </Link>
              ) : undefined
            }
          >
            Order suggestions appear here after the first successful forecast run.
          </EmptyState>
        ) : query.data.items.length === 0 ? (
          <EmptyState
            action={
              debouncedSearch ? (
                <Button onClick={() => update({ search: null, page: null })}>Clear the search</Button>
              ) : filter === "reorder" ? (
                <Button onClick={() => update({ filter: "all", page: null })}>Show all SKUs</Button>
              ) : undefined
            }
          >
            {debouncedSearch
              ? `No SKU matches “${debouncedSearch}”.`
              : filter === "reorder"
                ? skipped.length > 0
                  ? "Nothing needs ordering now for the SKUs with an order suggestion: stock on hand and on order covers their expected demand."
                  : "Nothing needs ordering now: stock on hand and on order covers expected demand for every SKU."
                : "This forecast has no recommendations."}
          </EmptyState>
        ) : (
          <>
            <div className="table-wrap">
              <RecommendationTable
                rows={query.data.items}
                sort={sort}
                onSort={(next) => update({ sort: next === "urgency" ? null : next, page: null })}
                currency={org.currency}
                skuHref={skuHref}
              />
            </div>
            <Pagination
              page={query.data.page}
              pageSize={query.data.page_size}
              total={query.data.total}
              noun="SKUs"
              onPage={(next) => update({ page: next > 1 ? String(next) : null })}
            />
          </>
        )}
      </section>
    </>
  );
}
