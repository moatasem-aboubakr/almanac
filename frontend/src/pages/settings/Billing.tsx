import { useMutation, useQuery } from "@tanstack/react-query";

import { billing } from "../../api/endpoints";
import { billingQuery } from "../../api/queries";
import type { Billing, OrgUsage, PlanId, PlanLimits } from "../../api/types";
import { can, useOrg } from "../../app/hooks";
import { Button } from "../../components/Button";
import { FormError, Notice, QueryError, SkeletonRows } from "../../components/Feedback";
import { useDocumentTitle } from "../../components/PageHeader";
import { cx } from "../../lib/cx";
import { formatDate, formatInteger } from "../../lib/format";
import { httpsUrl } from "../../lib/validation";

const STATUS_TEXT: Record<Billing["billing_status"], string> = {
  none: "No subscription",
  active: "Active",
  past_due: "Payment overdue",
  canceled: "Cancelled",
};

const USAGE: { label: string; used: keyof OrgUsage; limit: keyof PlanLimits }[] = [
  { label: "Active SKUs", used: "skus", limit: "max_skus" },
  { label: "Forecast runs this month", used: "runs_this_month", limit: "runs_per_month" },
  { label: "Members", used: "members", limit: "max_members" },
  { label: "API keys", used: "api_keys", limit: "max_api_keys" },
];

function Meter({ label, used, limit }: { label: string; used: number; limit: number }) {
  const share = limit > 0 ? Math.min(1, used / limit) : 1;
  return (
    <div className="meter">
      <div className="row row--between">
        <span>{label}</span>
        <span className="tabular">
          {formatInteger(used)} of {formatInteger(limit)}
        </span>
      </div>
      <div
        className="meter__track"
        role="meter"
        aria-label={label}
        aria-valuemin={0}
        aria-valuemax={limit}
        aria-valuenow={Math.min(used, limit)}
        aria-valuetext={`${formatInteger(used)} of ${formatInteger(limit)}`}
      >
        <div
          className={cx("meter__fill", share >= 1 && "meter__fill--full")}
          style={{ width: `${share * 100}%` }}
        />
      </div>
    </div>
  );
}

const PRICE = new Intl.NumberFormat(undefined, {
  style: "currency",
  currency: "USD",
  maximumFractionDigits: 0,
});

export function BillingSettings() {
  useDocumentTitle("Billing and usage");
  const org = useOrg();
  const query = useQuery(billingQuery(org.slug));
  const manage = can(org, "manage_billing");
  const checkout = useMutation({
    mutationFn: async (plan: PlanId) => httpsUrl((await billing.checkout(org.slug, plan)).url),
    onSuccess: (url) => window.location.assign(url),
  });
  const portal = useMutation({
    mutationFn: async () => httpsUrl((await billing.portal(org.slug)).url),
    onSuccess: (url) => window.location.assign(url),
  });

  if (query.isPending) return <SkeletonRows rows={6} label="Loading billing" />;
  if (query.isError) return <QueryError error={query.error} onRetry={() => void query.refetch()} />;
  const data = query.data;
  const current = data.plans.find((p) => p.id === data.plan);

  return (
    <div className="stack stack--lg">
      <section className="panel" aria-labelledby="plan-title">
        <div className="panel__header">
          <h2 className="panel__title" id="plan-title">
            Current plan: {current?.name ?? data.plan}
          </h2>
          {manage && data.billing_enabled && data.billing_status !== "none" ? (
            <Button pending={portal.isPending} onClick={() => portal.mutate()}>
              {portal.isPending ? "Opening…" : "Manage payment and invoices"}
            </Button>
          ) : null}
        </div>
        <div className="panel__body stack">
          {data.billing_status === "past_due" ? (
            <Notice tone="warning">The last payment failed. Update the card to keep the current plan.</Notice>
          ) : null}
          <dl className="kv">
            <dt>Subscription</dt>
            <dd>{STATUS_TEXT[data.billing_status]}</dd>
            {data.renews_at ? (
              <>
                <dt>Renews</dt>
                <dd>{formatDate(data.renews_at)}</dd>
              </>
            ) : null}
          </dl>
          <div className="grid-2">
            {USAGE.map((item) => (
              <Meter
                key={item.used}
                label={item.label}
                used={data.usage[item.used]}
                limit={data.limits[item.limit]}
              />
            ))}
          </div>
          <FormError error={portal.error} />
        </div>
      </section>

      <section aria-labelledby="plans-title" className="stack">
        <h2 id="plans-title" className="panel__title">
          Plans
        </h2>
        {!data.billing_enabled ? (
          <Notice>
            Online payment is not set up on this installation. Contact the operator to change plans.
          </Notice>
        ) : !manage ? (
          <Notice>Only owners can change the plan.</Notice>
        ) : null}
        <FormError error={checkout.error} />
        <div className="choice-grid">
          {data.plans.map((plan) => {
            const isCurrent = plan.id === data.plan;
            return (
              <div key={plan.id} className={cx("choice", isCurrent && "choice--current")}>
                <h3>{plan.name}</h3>
                <p className="choice__price">
                  {plan.monthly_price_usd === 0 ? "Free" : `${PRICE.format(plan.monthly_price_usd)} a month`}
                </p>
                <ul className="list-plain small">
                  <li>Up to {formatInteger(plan.limits.max_skus)} SKUs</li>
                  <li>{formatInteger(plan.limits.runs_per_month)} forecast runs a month</li>
                  <li>{formatInteger(plan.limits.max_members)} members</li>
                  <li>{formatInteger(plan.limits.max_api_keys)} API keys</li>
                </ul>
                {isCurrent ? (
                  <span className="status status--active">Current plan</span>
                ) : manage && data.billing_enabled && plan.id !== "free" ? (
                  <Button
                    variant="primary"
                    pending={checkout.isPending && checkout.variables === plan.id}
                    disabled={checkout.isPending}
                    onClick={() => checkout.mutate(plan.id)}
                  >
                    Switch to {plan.name}
                  </Button>
                ) : null}
              </div>
            );
          })}
        </div>
      </section>
    </div>
  );
}
