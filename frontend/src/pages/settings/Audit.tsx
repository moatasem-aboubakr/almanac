import { useInfiniteQuery } from "@tanstack/react-query";

import { orgs } from "../../api/endpoints";
import { keys } from "../../api/queries";
import type { AuditEvent } from "../../api/types";
import { useOrg } from "../../app/hooks";
import { Button } from "../../components/Button";
import { EmptyState, QueryError, SkeletonRows } from "../../components/Feedback";
import { useDocumentTitle } from "../../components/PageHeader";
import { formatDateTime } from "../../lib/format";

const PAGE = 50;

const ACTION_LABELS: Record<string, string> = {
  "org.created": "Created the organization",
  "org.settings_changed": "Changed settings",
  "org.exported": "Exported all data",
  "org.deleted": "Deleted the organization",
  "member.role_changed": "Changed a role",
  "member.removed": "Removed a member",
  "member.left": "Left the organization",
  "invitation.created": "Sent an invitation",
  "invitation.revoked": "Withdrew an invitation",
  "invitation.accepted": "Accepted an invitation",
  "api_key.created": "Created an API key",
  "api_key.revoked": "Revoked an API key",
  "upload.created": "Uploaded a file",
  "upload.retried": "Retried an upload",
  "run.created": "Started a forecast run",
  "run.cancel_requested": "Cancelled a forecast run",
  "run.activated": "Made a run the active forecast",
  "export.recommendations": "Exported the purchase list",
  "export.forecasts": "Exported forecasts",
  "billing.checkout_started": "Opened checkout",
  "billing.portal_opened": "Opened the billing portal",
  "billing.plan_changed": "Plan changed",
};

export function actionLabel(action: string): string {
  return ACTION_LABELS[action] ?? action.replace(/[._]/g, " ");
}

function detailsText(details: Record<string, unknown>): string {
  return Object.entries(details)
    .map(
      ([key, value]) =>
        `${key.replace(/_/g, " ")}: ${typeof value === "string" ? value : JSON.stringify(value)}`,
    )
    .join("; ");
}

function actor(event: AuditEvent): string {
  if (event.actor_email) return event.actor_email;
  if (event.actor_api_key_id) return "API key";
  return "Almanac";
}

export function AuditSettings() {
  useDocumentTitle("Audit log");
  const org = useOrg();
  const log = useInfiniteQuery({
    queryKey: keys.audit(org.slug),
    queryFn: ({ pageParam }) => orgs.audit(org.slug, pageParam, PAGE),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (last) => (last.length === PAGE ? last[last.length - 1]?.created_at : undefined),
  });
  const events = log.data?.pages.flat() ?? [];

  return (
    <section className="panel" aria-labelledby="audit-title">
      <div className="panel__header">
        <h2 className="panel__title" id="audit-title">
          Audit log
        </h2>
        <span className="small muted">Security and data changes in {org.name}, newest first</span>
      </div>
      {log.isPending ? (
        <SkeletonRows rows={6} label="Loading the audit log" />
      ) : log.isError ? (
        <div className="panel__body">
          <QueryError error={log.error} onRetry={() => void log.refetch()} />
        </div>
      ) : events.length === 0 ? (
        <EmptyState>Actions such as invitations, uploads and forecast runs are recorded here.</EmptyState>
      ) : (
        <>
          <div className="table-wrap">
            <table className="table table--sticky-first">
              <thead>
                <tr>
                  <th scope="col">When</th>
                  <th scope="col">Who</th>
                  <th scope="col">What</th>
                  <th scope="col">Details</th>
                  <th scope="col">IP address</th>
                </tr>
              </thead>
              <tbody>
                {events.map((event) => (
                  <tr key={event.id}>
                    <th scope="row">{formatDateTime(event.created_at)}</th>
                    <td>{actor(event)}</td>
                    <td>{actionLabel(event.action)}</td>
                    <td className="small">{detailsText(event.details) || "–"}</td>
                    <td className="mono small">{event.ip_address ?? "–"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="pagination">
            <span>{events.length} events shown</span>
            {log.hasNextPage ? (
              <Button small pending={log.isFetchingNextPage} onClick={() => void log.fetchNextPage()}>
                {log.isFetchingNextPage ? "Loading…" : "Show older events"}
              </Button>
            ) : (
              <span>This is the oldest event.</span>
            )}
          </div>
        </>
      )}
    </section>
  );
}
