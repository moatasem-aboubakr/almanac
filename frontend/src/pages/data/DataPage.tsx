import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";

import { skusQuery, uploadsQuery } from "../../api/queries";
import type { DemandClass } from "../../api/types";
import { can, useOrg } from "../../app/hooks";
import { EmptyState, Notice, QueryError, SkeletonRows } from "../../components/Feedback";
import { SelectField, TextField } from "../../components/Field";
import { PageHeader } from "../../components/PageHeader";
import { Pagination } from "../../components/Pagination";
import { SortHeader } from "../../components/SortHeader";
import { StatusLabel } from "../../components/Status";
import {
  demandClassLabel,
  formatBytes,
  formatCurrency,
  formatDate,
  formatDateTime,
  formatInteger,
  formatNumber,
} from "../../lib/format";
import { riskLevel, riskText } from "../../lib/recommendation";
import { useDebounced } from "../../lib/useDebounced";
import { FormatHelp } from "./FormatHelp";
import { KIND_LABELS, LAYOUT_LABELS } from "./labels";
import { UploadForm } from "./UploadForm";

export function DataPage() {
  const org = useOrg();
  const writable = can(org, "write_data");
  return (
    <>
      <PageHeader
        title="Data"
        description="Sales history and the product catalogue that forecasts are built from."
      />
      <div className="stack stack--lg">
        {writable ? (
          <section className="panel" aria-labelledby="upload-title">
            <div className="panel__header">
              <h2 className="panel__title" id="upload-title">
                Upload a file
              </h2>
            </div>
            <div className="panel__body grid-2">
              <UploadForm slug={org.slug} />
              <FormatHelp />
            </div>
          </section>
        ) : (
          <Notice>
            Your role can view data but not upload it. Analysts, admins and owners can upload files.
          </Notice>
        )}
        <UploadsList />
        <Catalogue />
      </div>
    </>
  );
}

function UploadsList() {
  const org = useOrg();
  const base = `/o/${encodeURIComponent(org.slug)}`;
  const [page, setPage] = useState(1);
  const uploads = useQuery({ ...uploadsQuery(org.slug, page), placeholderData: keepPreviousData });
  return (
    <section className="panel" aria-labelledby="uploads-title">
      <div className="panel__header">
        <h2 className="panel__title" id="uploads-title">
          Uploads
        </h2>
      </div>
      {uploads.isPending ? (
        <SkeletonRows rows={4} label="Loading uploads" />
      ) : uploads.isError ? (
        <div className="panel__body">
          <QueryError error={uploads.error} onRetry={() => void uploads.refetch()} />
        </div>
      ) : uploads.data.items.length === 0 ? (
        <EmptyState>Files you upload appear here with the results of their checks.</EmptyState>
      ) : (
        <>
          <div className="table-wrap">
            <table className="table table--sticky-first">
              <thead>
                <tr>
                  <th scope="col">File</th>
                  <th scope="col">Contents</th>
                  <th scope="col">Status</th>
                  <th scope="col" className="num">
                    Rows
                  </th>
                  <th scope="col">Dates covered</th>
                  <th scope="col" className="num">
                    Size
                  </th>
                  <th scope="col">Uploaded</th>
                </tr>
              </thead>
              <tbody aria-live="polite">
                {uploads.data.items.map((upload) => (
                  <tr key={upload.id}>
                    <th scope="row">
                      <Link to={`${base}/data/uploads/${upload.id}`}>{upload.filename}</Link>
                    </th>
                    <td>
                      {KIND_LABELS[upload.kind]}
                      {upload.layout ? (
                        <span className="muted"> · {LAYOUT_LABELS[upload.layout]}</span>
                      ) : null}
                    </td>
                    <td>
                      <StatusLabel status={upload.status} />
                    </td>
                    <td className="num">{formatInteger(upload.row_count)}</td>
                    <td>
                      {upload.date_from
                        ? `${formatDate(upload.date_from)} – ${formatDate(upload.date_to)}`
                        : "–"}
                    </td>
                    <td className="num">{formatBytes(upload.size_bytes)}</td>
                    <td>{formatDateTime(upload.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <Pagination
            page={uploads.data.page}
            pageSize={uploads.data.page_size}
            total={uploads.data.total}
            noun="uploads"
            onPage={setPage}
          />
        </>
      )}
    </section>
  );
}

type CatalogueSort = "code" | "demand" | "risk";
const CLASSES: DemandClass[] = ["smooth", "erratic", "intermittent", "lumpy", "short"];

function Catalogue() {
  const org = useOrg();
  const base = `/o/${encodeURIComponent(org.slug)}`;
  const [search, setSearch] = useState("");
  const [demandClass, setDemandClass] = useState<DemandClass | "">("");
  const [sort, setSort] = useState<CatalogueSort>("code");
  const [page, setPage] = useState(1);
  const debounced = useDebounced(search.trim(), 300);
  const skus = useQuery(
    skusQuery(org.slug, {
      search: debounced || undefined,
      demand_class: demandClass || undefined,
      sort,
      page,
    }),
  );

  const sortBy = (next: CatalogueSort) => {
    setSort(next);
    setPage(1);
  };

  return (
    <section className="panel" aria-labelledby="catalogue-title">
      <div className="panel__header">
        <h2 className="panel__title" id="catalogue-title">
          Catalogue
        </h2>
      </div>
      <div className="toolbar" role="search">
        <TextField
          label="Search SKUs"
          type="search"
          placeholder="Code or name"
          value={search}
          onChange={(event) => {
            setSearch(event.target.value);
            setPage(1);
          }}
        />
        <SelectField
          label="Demand pattern"
          value={demandClass}
          onChange={(event) => {
            setDemandClass(CLASSES.find((c) => c === event.target.value) ?? "");
            setPage(1);
          }}
        >
          <option value="">All patterns</option>
          {CLASSES.map((c) => (
            <option key={c} value={c}>
              {demandClassLabel(c)}
            </option>
          ))}
        </SelectField>
      </div>
      {skus.isPending ? (
        <SkeletonRows rows={6} label="Loading the catalogue" />
      ) : skus.isError ? (
        <div className="panel__body">
          <QueryError error={skus.error} onRetry={() => void skus.refetch()} />
        </div>
      ) : skus.data.items.length === 0 ? (
        <EmptyState>
          {debounced || demandClass
            ? "No SKU matches these filters."
            : "SKUs appear here once a sales history or catalogue file is loaded."}
        </EmptyState>
      ) : (
        <>
          <div className="table-wrap">
            <table className="table table--sticky-first">
              <thead>
                <tr>
                  <SortHeader
                    label="SKU"
                    direction="ascending"
                    active={sort === "code"}
                    onSort={() => sortBy("code")}
                  />
                  <th scope="col">Name</th>
                  <th scope="col">Demand pattern</th>
                  <SortHeader
                    label="Weekly sales, last 13 weeks"
                    direction="descending"
                    numeric
                    active={sort === "demand"}
                    onSort={() => sortBy("demand")}
                  />
                  <th scope="col" className="num">
                    On hand
                  </th>
                  <th scope="col" className="num">
                    On order
                  </th>
                  <th scope="col" className="num">
                    Unit cost
                  </th>
                  <th scope="col" className="num">
                    Suggested order
                  </th>
                  <SortHeader
                    label="Risk without an order"
                    direction="descending"
                    active={sort === "risk"}
                    onSort={() => sortBy("risk")}
                  />
                </tr>
              </thead>
              <tbody>
                {skus.data.items.map((sku) => (
                  <tr key={sku.code}>
                    <th scope="row">
                      <Link to={`${base}/skus/${encodeURIComponent(sku.code)}`}>{sku.code}</Link>
                    </th>
                    <td>{sku.name ?? "–"}</td>
                    <td>{demandClassLabel(sku.demand_class)}</td>
                    <td className="num">{formatNumber(sku.weekly_mean_13w)}</td>
                    <td className="num">{formatNumber(sku.on_hand)}</td>
                    <td className="num">{formatNumber(sku.on_order)}</td>
                    <td className="num">{formatCurrency(sku.unit_cost, org.currency, { exact: true })}</td>
                    <td className="num">{sku.order_qty === null ? "–" : formatNumber(sku.order_qty)}</td>
                    <td
                      className={
                        sku.stockout_probability_without_order === null
                          ? undefined
                          : `risk--${riskLevel(sku.stockout_probability_without_order)}`
                      }
                    >
                      {sku.stockout_probability_without_order === null
                        ? "–"
                        : riskText(sku.stockout_probability_without_order)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <Pagination
            page={skus.data.page}
            pageSize={skus.data.page_size}
            total={skus.data.total}
            noun="SKUs"
            onPage={setPage}
          />
        </>
      )}
    </section>
  );
}
