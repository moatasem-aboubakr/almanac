import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { keys } from "../../api/queries";
import type { Billing } from "../../api/types";
import { testBilling, testOrg } from "../../test/fixtures";
import { mockFetch, renderRoutes, testQueryClient } from "../../test/utils";
import { BillingSettings } from "./Billing";

function renderBilling(path: string, billing: Billing | (() => Billing)) {
  const org = testOrg({ plan: typeof billing === "function" ? "free" : billing.plan });
  const fetchMock = mockFetch({
    "GET /orgs/acme": { body: org },
    "GET /orgs/acme/billing": () => ({ body: typeof billing === "function" ? billing() : billing }),
    "POST /orgs/acme/billing/portal": {
      status: 503,
      body: { error: { code: "unavailable", message: "Stripe is down." } },
    },
  });
  const queryClient = testQueryClient();
  queryClient.setQueryData(keys.org("acme"), org);
  renderRoutes([{ path: "/o/:slug/settings/billing", element: <BillingSettings /> }], path, queryClient);
  return fetchMock;
}

const calls = (fetchMock: ReturnType<typeof mockFetch>, method: string, path: string) =>
  fetchMock.mock.calls.filter(([url, init]) => (init?.method ?? "GET") === method && url === path).length;

describe("billing settings", () => {
  it("confirms a completed checkout and waits for the plan to update", async () => {
    let served = 0;
    const fetchMock = renderBilling("/o/acme/settings/billing?checkout=success", () => {
      served += 1;
      return served === 1
        ? testBilling()
        : testBilling({ plan: "team", billing_status: "active", renews_at: "2027-01-07T00:00:00Z" });
    });

    expect(await screen.findByText("Payment received. Updating the plan…")).toBeInTheDocument();
    expect(
      await screen.findByText("Payment received. The organization is now on the Team plan.", undefined, {
        timeout: 5000,
      }),
    ).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Current plan: Team" })).toBeInTheDocument();
    // The organization (plan and limits used across the app) is refreshed once the plan changed.
    await waitFor(() => expect(calls(fetchMock, "GET", "/api/v1/orgs/acme")).toBeGreaterThan(0));
  });

  it("says a cancelled checkout changed nothing", async () => {
    renderBilling("/o/acme/settings/billing?checkout=cancelled", testBilling());
    expect(
      await screen.findByText("Checkout was cancelled. Nothing was charged and the plan is unchanged."),
    ).toBeInTheDocument();
  });

  it("sends subscribers to the billing portal instead of offering checkouts that would be refused", async () => {
    const fetchMock = renderBilling(
      "/o/acme/settings/billing",
      testBilling({ plan: "team", billing_status: "active", renews_at: "2027-01-07T00:00:00Z" }),
    );
    const button = await screen.findByRole("button", { name: "Change plan in the billing portal" });
    expect(screen.queryByRole("button", { name: /Switch to/ })).not.toBeInTheDocument();

    await userEvent.setup().click(button);
    await waitFor(() => expect(calls(fetchMock, "POST", "/api/v1/orgs/acme/billing/portal")).toBe(1));
  });

  it("offers checkout when there is no subscription", async () => {
    renderBilling("/o/acme/settings/billing", testBilling());
    expect(await screen.findByRole("button", { name: "Switch to Team" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Switch to Business" })).toBeInTheDocument();
  });

  it("explains that an unpaid subscription has already fallen back to the Free limits", async () => {
    renderBilling(
      "/o/acme/settings/billing",
      testBilling({ plan: "free", billing_status: "past_due", renews_at: "2027-01-07T00:00:00Z" }),
    );
    expect(await screen.findByText(/the paid plan's limits are paused/)).toBeInTheDocument();
    expect(screen.queryByText(/keep the/)).not.toBeInTheDocument();
    expect(screen.queryByText("Renews")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Switch to/ })).not.toBeInTheDocument();
  });

  it("asks to update the card to keep a paid plan whose payment failed", async () => {
    renderBilling(
      "/o/acme/settings/billing",
      testBilling({ plan: "team", billing_status: "past_due", renews_at: "2027-01-07T00:00:00Z" }),
    );
    expect(await screen.findByText(/to keep the Team plan/)).toBeInTheDocument();
  });

  it("counts pending invitations as used seats, as the invite limit does", async () => {
    const org = testOrg();
    renderBilling(
      "/o/acme/settings/billing",
      testBilling({ usage: { ...org.usage, members: 1, pending_invitations: 1 } }),
    );
    expect(await screen.findByRole("meter", { name: /Seats/ })).toHaveAttribute("aria-valuetext", "2 of 2");
  });

  it("says which runs count against the monthly quota", async () => {
    renderBilling("/o/acme/settings/billing", testBilling());
    expect(await screen.findByText(/including failed and cancelled runs/)).toBeInTheDocument();
  });
});
