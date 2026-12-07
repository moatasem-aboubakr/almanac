import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { keys } from "../../api/queries";
import type { SkuDetail as SkuDetailData } from "../../api/types";
import { testOrg, testRecommendation } from "../../test/fixtures";
import { mockFetch, renderRoutes, testQueryClient } from "../../test/utils";
import { SkuDetail } from "./SkuDetail";

const LEVELS = [0.05, 0.25, 0.5, 0.75, 0.95];

function sku(overrides: Partial<SkuDetailData> = {}): SkuDetailData {
  return {
    code: "MUG-BLUE",
    name: "Blue mug",
    unit_cost: 0.32,
    lead_time_weeks: null,
    review_period_weeks: null,
    service_level: null,
    on_hand: 50,
    on_order: 0,
    on_order_eta: null,
    moq: 0,
    pack_size: 1,
    history: [{ period: "2026-10-26", y: 3, stockout: false }],
    forecast: {
      run_id: "r1",
      origin: "2026-10-26",
      quantile_levels: LEVELS,
      // An intermittent SKU: most weeks sell nothing, so each weekly median is 0 while the mean is 1.5.
      points: [
        { period: "2026-11-02", step: 1, mean: 1.5, quantiles: [0, 0, 0, 2, 6] },
        { period: "2026-11-09", step: 2, mean: 1.5, quantiles: [0, 0, 0, 2, 6] },
      ],
    },
    model: {
      demand_class: "erratic",
      model: "auto_ets",
      fallback: "1*lightgbm+1*auto_theta: no finite forecast",
      history_weeks: 52,
      backtest: null,
    },
    recommendation: testRecommendation({
      on_hand: 30,
      on_order: 10,
      lead_time_weeks: 3,
      review_period_weeks: 2,
      target_quantile: 0.9,
    }),
    actuals_since_forecast: [
      { period: "2026-11-02", y: 2 },
      { period: "2026-11-09", y: 1 },
    ],
    ...overrides,
  };
}

function renderSku(data: SkuDetailData) {
  mockFetch({ "GET /orgs/acme/skus/MUG-BLUE": { body: data } });
  const queryClient = testQueryClient();
  queryClient.setQueryData(
    keys.org("acme"),
    testOrg({ currency: "GBP", default_lead_time_weeks: 6, default_service_level: 0.95 }),
  );
  renderRoutes(
    [{ path: "/o/:slug/skus/:code", element: <SkuDetail /> }],
    "/o/acme/skus/MUG-BLUE",
    queryClient,
  );
}

const row = (label: string) => screen.getByText(label, { selector: "dt" }).nextElementSibling;

describe("SKU page", () => {
  it("compares sales since the forecast with the forecast mean, not a sum of medians", async () => {
    renderSku(sku());
    const note = await screen.findByText(/^Since the forecast:/);
    expect(note).toHaveTextContent("3 units sold in 2 weeks against a forecast average of 3.");
    expect(note).not.toHaveTextContent(/median/);
  });

  it("shows the planning values the active forecast used, not today's organization defaults", async () => {
    renderSku(sku());
    await screen.findByText("Catalogue");
    expect(row("Lead time")).toHaveTextContent("3 weeks (default used by the active forecast)");
    expect(row("Review period")).toHaveTextContent("2 weeks (default used by the active forecast)");
    expect(row("Service level")).toHaveTextContent(/^90(\.0)?% \(default used by the active forecast\)$/);
    expect(row("On hand")).toHaveTextContent("50 units now; 30 units when the forecast ran");
    expect(row("On order")).toHaveTextContent("0 units now; 10 units when the forecast ran");
  });

  it("falls back to the organization defaults without a recommendation", async () => {
    renderSku(sku({ recommendation: null }));
    await screen.findByText("Catalogue");
    expect(row("Lead time")).toHaveTextContent("6 weeks (organization default)");
    expect(row("On hand")).toHaveTextContent(/^50 units$/);
  });

  it("explains a model fallback in plain words and keeps the cents of the unit cost", async () => {
    renderSku(sku());
    await screen.findByText("Catalogue");
    expect(row("Fallback")).toHaveTextContent(
      "The preferred model (LightGBM and Theta, averaged) could not forecast this SKU, so Exponential smoothing (ETS) was used instead.",
    );
    expect(row("Unit cost")).toHaveTextContent(
      new Intl.NumberFormat(undefined, { style: "currency", currency: "GBP" }).format(0.32),
    );
  });
});
