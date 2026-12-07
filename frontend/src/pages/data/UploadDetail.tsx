import { useQuery } from "@tanstack/react-query";
import { Link, useParams } from "react-router";

import { isUploadInFlight, uploadQuery } from "../../api/queries";
import type { CatalogReport, IssueExample, SalesReport, Upload, UploadIssue } from "../../api/types";
import { useOrg } from "../../app/hooks";
import { Notice, QueryError, SkeletonRows, Spinner } from "../../components/Feedback";
import { PageHeader } from "../../components/PageHeader";
import { StatusLabel } from "../../components/Status";
import { formatBytes, formatDate, formatDateTime, formatInteger } from "../../lib/format";
import { cleaningLabel, KIND_LABELS, LAYOUT_LABELS } from "./labels";

const SEVERITY_ORDER = { error: 0, warning: 1, info: 2 } as const;
const SEVERITY_LABELS = { error: "Error", warning: "Warning", info: "Note" } as const;

function isSalesReport(upload: Upload, report: SalesReport | CatalogReport): report is SalesReport {
  return upload.kind === "sales" && "rows_used" in report;
}

function exampleText(example: IssueExample): string {
  const where = typeof example.row === "number" ? `Row ${formatInteger(example.row)}` : null;
  const what =
    typeof example.message === "string"
      ? example.message
      : Object.entries(example)
          .filter(([key]) => key !== "row")
          .map(([key, value]) => `${key}: ${String(value)}`)
          .join(", ");
  return [where, what].filter(Boolean).join(": ");
}

function Issues({ issues }: { issues: UploadIssue[] }) {
  if (issues.length === 0) return <p className="muted">No problems found.</p>;
  const sorted = [...issues].sort((a, b) => SEVERITY_ORDER[a.severity] - SEVERITY_ORDER[b.severity]);
  return (
    <div className="table-wrap">
      <table className="table">
        <caption className="visually-hidden">Problems found in the file</caption>
        <thead>
          <tr>
            <th scope="col">Severity</th>
            <th scope="col">Problem</th>
            <th scope="col" className="num">
              Rows
            </th>
            <th scope="col">Examples</th>
          </tr>
        </thead>
        <tbody>
          {sorted.map((issue) => (
            <tr key={`${issue.severity}-${issue.code}`}>
              <td>
                <span
                  className={`status status--${issue.severity === "error" ? "failed" : issue.severity === "warning" ? "warning" : "queued"}`}
                >
                  {SEVERITY_LABELS[issue.severity]}
                </span>
              </td>
              <td>{issue.message}</td>
              <td className="num">{formatInteger(issue.count)}</td>
              <td>
                {issue.examples.length ? (
                  <ul className="list-plain small">
                    {issue.examples.map((example, index) => (
                      <li key={index}>{exampleText(example)}</li>
                    ))}
                  </ul>
                ) : (
                  "–"
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function Report({ upload }: { upload: Upload }) {
  const report = upload.report;
  if (!report) return null;
  if (isSalesReport(upload, report)) {
    const cleaning = Object.entries(report.cleaning).filter(([, count]) => count > 0);
    return (
      <>
        <section className="panel" aria-labelledby="summary-title">
          <div className="panel__header">
            <h2 className="panel__title" id="summary-title">
              What was read
            </h2>
          </div>
          <div className="panel__body">
            <dl className="kv">
              <dt>Layout</dt>
              <dd>{report.layout ? LAYOUT_LABELS[report.layout] : "Not detected"}</dd>
              <dt>Rows read</dt>
              <dd>{formatInteger(report.rows_read)}</dd>
              <dt>Rows used</dt>
              <dd>{formatInteger(report.rows_used)}</dd>
              <dt>SKUs</dt>
              <dd>{formatInteger(report.skus)}</dd>
              <dt>Dates</dt>
              <dd>
                {report.date_from ? `${formatDate(report.date_from)} – ${formatDate(report.date_to)}` : "–"}
              </dd>
              <dt>Complete weeks</dt>
              <dd>{formatInteger(report.weeks_complete)}</dd>
            </dl>
            {report.notes?.length ? (
              <ul className="list-bullets small muted">
                {report.notes.map((note) => (
                  <li key={note}>{note}</li>
                ))}
              </ul>
            ) : null}
          </div>
        </section>
        {cleaning.length > 0 ? (
          <section className="panel" aria-labelledby="cleaning-title">
            <div className="panel__header">
              <h2 className="panel__title" id="cleaning-title">
                Cleaning
              </h2>
            </div>
            <div className="table-wrap">
              <table className="table">
                <caption className="visually-hidden">Cleaning applied to the order lines</caption>
                <thead>
                  <tr>
                    <th scope="col">Rule</th>
                    <th scope="col" className="num">
                      Lines
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {cleaning.map(([rule, count]) => (
                    <tr key={rule}>
                      <td>{cleaningLabel(rule)}</td>
                      <td className="num">{formatInteger(count)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        ) : null}
        <IssuesPanel issues={report.issues} />
      </>
    );
  }
  return (
    <>
      <section className="panel" aria-labelledby="summary-title">
        <div className="panel__header">
          <h2 className="panel__title" id="summary-title">
            What was read
          </h2>
        </div>
        <div className="panel__body">
          <dl className="kv">
            <dt>Rows read</dt>
            <dd>{formatInteger(report.rows_read)}</dd>
            <dt>New SKUs</dt>
            <dd>{formatInteger(report.skus_created)}</dd>
            <dt>Updated SKUs</dt>
            <dd>{formatInteger(report.skus_updated)}</dd>
          </dl>
        </div>
      </section>
      <IssuesPanel issues={report.issues} />
    </>
  );
}

function IssuesPanel({ issues }: { issues: UploadIssue[] }) {
  return (
    <section className="panel" aria-labelledby="issues-title">
      <div className="panel__header">
        <h2 className="panel__title" id="issues-title">
          Checks
        </h2>
      </div>
      <div className="panel__body panel__body--flush">
        <Issues issues={issues} />
      </div>
    </section>
  );
}

export function UploadDetail() {
  const org = useOrg();
  const { uploadId = "" } = useParams();
  const base = `/o/${encodeURIComponent(org.slug)}`;
  const upload = useQuery(uploadQuery(org.slug, uploadId));

  return (
    <>
      <PageHeader
        title={upload.data?.filename ?? "Upload"}
        description={
          upload.data
            ? `${KIND_LABELS[upload.data.kind]}, ${formatBytes(upload.data.size_bytes)}, uploaded ${formatDateTime(upload.data.created_at)}`
            : undefined
        }
        breadcrumb={<Link to={`${base}/data`}>Data</Link>}
      />
      {upload.isPending ? (
        <SkeletonRows rows={5} label="Loading the upload" />
      ) : upload.isError ? (
        <QueryError error={upload.error} onRetry={() => void upload.refetch()} />
      ) : (
        <div className="stack stack--lg">
          <div className="row" aria-live="polite">
            <StatusLabel status={upload.data.status} />
            {isUploadInFlight(upload.data) ? (
              <Spinner label="Checking the file. This page updates by itself." />
            ) : null}
            {upload.data.processed_at ? (
              <span className="muted small">Finished {formatDateTime(upload.data.processed_at)}</span>
            ) : null}
          </div>
          {upload.data.status === "failed" ? (
            <Notice tone="error" title="Nothing from this file was stored">
              <p>
                {upload.data.error ??
                  "The file has problems that must be fixed first. They are listed below."}
              </p>
              <p>
                <Link to={`${base}/data`}>Upload a corrected file</Link>
              </p>
            </Notice>
          ) : null}
          {upload.data.status === "completed" ? (
            <Notice tone="success">
              {upload.data.kind === "sales"
                ? "The sales history is stored. Start a forecast run to use it."
                : "The catalogue is stored. The next forecast run uses it."}{" "}
              <Link to={`${base}/runs`}>Go to forecast runs</Link>
            </Notice>
          ) : null}
          <Report upload={upload.data} />
        </div>
      )}
    </>
  );
}
