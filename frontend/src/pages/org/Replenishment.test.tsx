import { screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { keys } from "../../api/queries";
import type { RecommendationPage } from "../../api/types";
import { testOrg } from "../../test/fixtures";
import { mockFetch, renderRoutes, testQueryClient } from "../../test/utils";
import { Replenishment } from "./Replenishment";

function page(overrides: Partial<RecommendationPage> = {}): RecommendationPage {
  return {
    items: [],
    total: 0,
    page: 1,
    page_size: 50,
    run_id: "r1",
    skipped: [],
    forecast: { run_id: "r1", data_end: "2026-11-23", weeks_since_data_end: 1, demo_data: false },
    ...overrides,
  };
}

function renderPage(body: RecommendationPage) {
  mockFetch({ "GET /orgs/acme/recommendations": { body } });
  const queryClient = testQueryClient();
  queryClient.setQueryData(keys.org("acme"), testOrg());
  renderRoutes(
    [{ path: "/o/:slug/replenishment", element: <Replenishment /> }],
    "/o/acme/replenishment",
    queryClient,
  );
}

describe("replenishment", () => {
  it("lists the SKUs that got no order suggestion, and why, instead of implying every SKU is covered", async () => {
    renderPage(
      page({
        skipped: [
          { sku: "SLOW BOAT", reason: "lead time plus review period (30 weeks) exceeds the 26-week horizon" },
        ],
      }),
    );
    const notice = (await screen.findByText("1 SKU without an order suggestion")).parentElement!;
    expect(within(notice).getByRole("link", { name: "SLOW BOAT" })).toHaveAttribute(
      "href",
      "/o/acme/skus/SLOW%20BOAT",
    );
    expect(notice).toHaveTextContent("exceeds the 26-week horizon");
    expect(screen.queryByText(/for every SKU/)).not.toBeInTheDocument();
  });

  it("says every SKU is covered only when none was skipped", async () => {
    renderPage(page());
    expect(await screen.findByText(/covers expected demand for every SKU/)).toBeInTheDocument();
    expect(screen.queryByText(/without an order suggestion/)).not.toBeInTheDocument();
  });

  it("warns when the forecast was made from sales that ended more than 8 weeks ago", async () => {
    renderPage(
      page({
        forecast: { run_id: "r1", data_end: "2026-09-07", weeks_since_data_end: 12, demo_data: false },
      }),
    );
    expect(await screen.findByText("This forecast is out of date")).toBeInTheDocument();
    expect(screen.getByText(/12 weeks ago/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Upload newer sales" })).toHaveAttribute("href", "/o/acme/data");
  });

  it("labels the historical demo data instead of calling it out of date", async () => {
    renderPage(
      page({
        forecast: { run_id: "r1", data_end: "2011-11-28", weeks_since_data_end: 783, demo_data: true },
      }),
    );
    expect(await screen.findByText("Demo data")).toBeInTheDocument();
    expect(screen.queryByText("This forecast is out of date")).not.toBeInTheDocument();
  });

  it("does not warn about a recent forecast", async () => {
    renderPage(
      page({ forecast: { run_id: "r1", data_end: "2026-10-12", weeks_since_data_end: 8, demo_data: false } }),
    );
    await screen.findByText(/covers expected demand/);
    expect(screen.queryByText("This forecast is out of date")).not.toBeInTheDocument();
  });
});
