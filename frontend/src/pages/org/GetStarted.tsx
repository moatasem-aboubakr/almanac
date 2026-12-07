import { useMutation, useQueries, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate } from "react-router";

import { data, runs } from "../../api/endpoints";
import { isUploadInFlight, keys, uploadQuery } from "../../api/queries";
import { can, useOrg } from "../../app/hooks";
import { Button } from "../../components/Button";
import { FormError, Notice } from "../../components/Feedback";
import { PageHeader } from "../../components/PageHeader";
import { StatusLabel } from "../../components/Status";
import { formatDateTime } from "../../lib/format";

export function GetStarted() {
  const org = useOrg();
  const base = `/o/${encodeURIComponent(org.slug)}`;
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const demo = useMutation({
    mutationFn: () => data.loadDemo(org.slug),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: keys.uploads(org.slug) }),
  });
  const uploads = useQueries({
    queries: (demo.data?.uploads ?? []).map((upload) => ({
      ...uploadQuery(org.slug, upload.id),
      initialData: upload,
    })),
  });
  const demoRequested = demo.isSuccess;
  const start = useMutation({
    mutationFn: () => runs.start(org.slug, {}),
    onSuccess: async (run) => {
      await queryClient.invalidateQueries({ queryKey: keys.runs(org.slug) });
      void navigate(`${base}/runs/${run.id}`);
    },
  });

  const items = uploads.map((query) => query.data);
  const loading = items.some(isUploadInFlight);
  const failed = items.filter((u) => u.status === "failed");
  const ready = demoRequested && items.length > 0 && !loading && failed.length === 0;

  if (!can(org, "write_data")) {
    return (
      <>
        <PageHeader title="Get started" description={`Welcome to ${org.name}.`} />
        <Notice>
          Your role can view forecasts but not load data. Ask an analyst or admin of {org.name} to load sales
          history and start the first forecast.
        </Notice>
      </>
    );
  }

  return (
    <>
      <PageHeader
        title="Get started"
        description="Almanac needs weekly sales history to forecast. Try it on demo data first, or bring your own."
      />
      {demoRequested ? (
        <section className="panel" aria-labelledby="demo-progress">
          <div className="panel__header">
            <h2 className="panel__title" id="demo-progress">
              Demo data
            </h2>
          </div>
          <div className="panel__body stack">
            <ul className="list-plain" aria-live="polite">
              {items.map((upload) => (
                <li key={upload.id} className="row">
                  <StatusLabel status={upload.status} />
                  <span>{upload.filename}</span>
                  <span className="caption">{formatDateTime(upload.created_at)}</span>
                </li>
              ))}
            </ul>
            {loading ? (
              <p className="muted">Checking and loading the files. This takes up to a minute.</p>
            ) : null}
            {failed.length > 0 ? (
              <Notice tone="error" title="The demo data could not be loaded">
                <Link to={`${base}/data/uploads/${failed[0]?.id ?? ""}`}>See what went wrong</Link>
              </Notice>
            ) : null}
            <FormError error={start.error} />
            <div className="form-actions">
              <Button
                variant="primary"
                disabled={!ready}
                pending={start.isPending}
                onClick={() => start.mutate()}
              >
                {start.isPending ? "Starting…" : "Start the first forecast"}
              </Button>
              {!ready && !failed.length ? (
                <span className="small muted">Available once the files are loaded.</span>
              ) : null}
            </div>
          </div>
        </section>
      ) : (
        <div className="choice-grid">
          <section className="choice" aria-labelledby="choice-demo">
            <h2 className="panel__title" id="choice-demo">
              Load demo data
            </h2>
            <p className="muted">
              Real orders from a UK online gift retailer (a subset of UCI Online Retail II, CC BY 4.0) with a
              synthetic catalogue of costs, lead times and stock, labelled as such. Good for seeing every
              screen in a few minutes.
            </p>
            <FormError error={demo.error} />
            <Button variant="primary" pending={demo.isPending} onClick={() => demo.mutate()}>
              {demo.isPending ? "Loading…" : "Load demo data"}
            </Button>
          </section>
          <section className="choice" aria-labelledby="choice-upload">
            <h2 className="panel__title" id="choice-upload">
              Upload your sales
            </h2>
            <p className="muted">
              A CSV of order lines or daily totals with a date, a SKU and a quantity, exported from your store
              or spreadsheet. Add a product catalogue for costs, lead times and stock.
            </p>
            <Link className="btn btn--secondary" to={`${base}/data`}>
              Upload files
            </Link>
          </section>
        </div>
      )}
    </>
  );
}
