import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { useSearchParams } from "react-router";

import { billing } from "../../api/endpoints";
import { billingQuery, keys } from "../../api/queries";
import type { Billing, OrgUsage, PlanId, PlanLimits } from "../../api/types";
import { can, useOrg } from "../../app/hooks";
import { Button } from "../../components/Button";
import { FormError, Notice, QueryError, SkeletonRows } from "../../components/Feedback";
import { useDocumentTitle } from "../../components/PageHeader";
import { cx } from "../../lib/cx";
import { formatDate, formatInteger } from "../../lib/format";
import { httpsUrl } from "../../lib/validation";
import { QUOTA_RULE } from "../runs/StartRun";

const STATUS_TEXT: Record<Billing["billing_status"], string> = {
  none: "No subscription",
  active: "Active",
  past_due: "Payment overdue",
  canceled: "Cancelled",
};

const USAGE: { label: string; used: (usage: OrgUsage) => number; limit: keyof PlanLimits }[] = [
  { label: "Active SKUs", used: (u) => u.skus, limit: "max_skus" },
  { label: "Forecast runs this month", used: (u) => u.runs_this_month, limit: "runs_per_month" },
  // Pending invitations hold a seat: the server counts them against the member limit.
  {
    label: "Seats (members and pending invitations)",
    used: (u) => u.members + u.pending_invitations,
    limit: "max_members",
  },
  { label: "API keys", used: (u) => u.api_keys, limit: "max_api_keys" },
];

/** Statuses with a subscription linked in Stripe: plan changes go through the billing portal. */
const LIVE: ReadonlySet<Billing["billing_status"]> = new Set(["active", "past_due"]);

/** While Stripe's webhook has not yet reached the server after a checkout, poll for this long. */
const CHECKOUT_POLL_MS = 2000;
const CHECKOUT_WAIT_MS = 30_000;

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

/** What Stripe Checkout sent the user back with (`?checkout=success|cancelled`), while the plan catches up. */
function CheckoutOutcome({ outcome, data, timedOut }: { outcome: string; data: Billing; timedOut: boolean }) {
  if (outcome === "cancelled") {
    return <Notice>Checkout was cancelled. Nothing was charged and the plan is unchanged.</Notice>;
  }
  if (outcome !== "success") return null;
  if (data.billing_status === "active") {
    const plan = data.plans.find((p) => p.id === data.plan)?.name ?? data.plan;
    return <Notice tone="success">Payment received. The organization is now on the {plan} plan.</Notice>;
  }
  if (!timedOut) return <Notice>Payment received. Updating the plan…</Notice>;
  return (
    <Notice tone="warning">
      Payment received, but the plan has not updated yet. Stripe can take a few minutes to confirm a
      subscription; reload this page shortly.
    </Notice>
  );
}

export function BillingSettings() {
  useDocumentTitle("Billing and usage");
  const org = useOrg();
  const queryClient = useQueryClient();
  const [params] = useSearchParams();
  const outcome = params.get("checkout");
  const [timedOut, setTimedOut] = useState(false);
  useEffect(() => {
    if (outcome !== "success") return;
    const timer = setTimeout(() => setTimedOut(true), CHECKOUT_WAIT_MS);
    return () => clearTimeout(timer);
  }, [outcome]);
  const query = useQuery({
    ...billingQuery(org.slug),
    refetchInterval: (q) =>
      outcome === "success" && !timedOut && q.state.data?.billing_status !== "active"
        ? CHECKOUT_POLL_MS
        : false,
  });
  const upgraded = outcome === "success" && query.data?.billing_status === "active";
  useEffect(() => {
    // The plan and limits shown across the app come from the organization; refresh it once the plan changed.
    if (upgraded) void queryClient.invalidateQueries({ queryKey: keys.org(org.slug) });
  }, [upgraded, queryClient, org.slug]);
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
  const live = LIVE.has(data.billing_status);
  // Stripe's unpaid/paused states: the subscription is still linked but the paid limits are withdrawn.
  const suspended = data.billing_status === "past_due" && data.plan === "free";
  const portalButton = (label: string) => (
    <Button pending={portal.isPending} onClick={() => portal.mutate()}>
      {portal.isPending ? "Opening…" : label}
    </Button>
  );

  return (
    <div className="stack stack--lg">
      {outcome ? (
        <div role="status">
          <CheckoutOutcome outcome={outcome} data={data} timedOut={timedOut} />
        </div>
      ) : null}
      <section className="panel" aria-labelledby="plan-title">
        <div className="panel__header">
          <h2 className="panel__title" id="plan-title">
            Current plan: {current?.name ?? data.plan}
          </h2>
          {manage && data.billing_enabled && data.billing_status !== "none"
            ? portalButton("Manage payment and invoices")
            : null}
        </div>
        <div className="panel__body stack">
          {suspended ? (
            <Notice tone="warning">
              The subscription is unpaid, so the paid plan&apos;s limits are paused and the Free plan&apos;s
              limits apply. Update the card under Manage payment and invoices to restore them.
            </Notice>
          ) : data.billing_status === "past_due" ? (
            <Notice tone="warning">
              The last payment failed. Update the card under Manage payment and invoices to keep the{" "}
              {current?.name ?? data.plan} plan.
            </Notice>
          ) : null}
          <dl className="kv">
            <dt>Subscription</dt>
            <dd>{suspended ? "Unpaid, paid limits paused" : STATUS_TEXT[data.billing_status]}</dd>
            {data.renews_at && !suspended ? (
              <>
                <dt>Renews</dt>
                <dd>{formatDate(data.renews_at)}</dd>
              </>
            ) : null}
          </dl>
          <div className="grid-2">
            {USAGE.map((item) => (
              <Meter
                key={item.limit}
                label={item.label}
                used={item.used(data.usage)}
                limit={data.limits[item.limit]}
              />
            ))}
          </div>
          <p className="small muted">{QUOTA_RULE}</p>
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
        ) : live ? (
          <div className="row row--between">
            <p>
              The subscription is managed in Stripe&apos;s billing portal: change or cancel the plan there.
            </p>
            {portalButton("Change plan in the billing portal")}
          </div>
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
                ) : manage && data.billing_enabled && !live && plan.id !== "free" ? (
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
