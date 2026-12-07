import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { keys } from "../../api/queries";
import type { Overview as OverviewData } from "../../api/types";
import { testOrg } from "../../test/fixtures";
import { mockFetch, renderRoutes, testQueryClient } from "../../test/utils";
import { Overview } from "./Overview";

function overview(weeksSinceDataEnd: number, skipped: number): OverviewData {
  return {
    has_data: true,
    data_end: "2026-09-13",
    latest_upload: null,
    active_run: {
      id: "r1",
      finished_at: "2026-09-14T08:00:00Z",
      data_end: "2026-09-07",
      weeks_since_data_end: weeksSinceDataEnd,
      demo_data: false,
      n_series: 3,
      summary: null,
    },
    counts: { skus: 3, reorder_now: 0, at_risk: 0, order_value: 0, skipped },
    history: [
      { period: "2026-08-31", y: 10 },
      { period: "2026-09-07", y: 12 },
    ],
    forecast: [
      { period: "2026-09-14", mean: 11.5 },
      { period: "2026-09-21", mean: 11.5 },
    ],
    top_recommendations: [],
  };
}

function renderOverview(data: OverviewData) {
  mockFetch({ "GET /orgs/acme/overview": { body: data } });
  const queryClient = testQueryClient();
  queryClient.setQueryData(keys.org("acme"), testOrg());
  renderRoutes([{ path: "/o/:slug", element: <Overview /> }], "/o/acme", queryClient);
}

describe("overview", () => {
  it("warns that an old forecast is out of date and that some SKUs got no suggestion", async () => {
    renderOverview(overview(12, 2));
    expect(await screen.findByText("This forecast is out of date")).toBeInTheDocument();
    expect(screen.getByText(/2 SKUs got no order suggestion/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "See which and why" })).toHaveAttribute(
      "href",
      "/o/acme/replenishment",
    );
  });

  it("stays quiet about a recent forecast that covers every SKU", async () => {
    renderOverview(overview(3, 0));
    await screen.findByText("Total weekly demand");
    expect(screen.queryByText("This forecast is out of date")).not.toBeInTheDocument();
    expect(screen.queryByText(/got no order suggestion/)).not.toBeInTheDocument();
  });

  it("calls the total line a sum of SKU means, not a median", async () => {
    renderOverview(overview(3, 0));
    await userEvent.setup().click(await screen.findByRole("button", { name: "Show as table" }));
    const table = screen.getByRole("table", { name: /Total weekly demand/ });
    expect(table).toHaveTextContent("Sum of SKU forecasts (mean)");
    expect(table).not.toHaveTextContent(/median/i);
  });
});
