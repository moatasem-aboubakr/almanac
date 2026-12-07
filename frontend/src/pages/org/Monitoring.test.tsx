import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { keys } from "../../api/queries";
import type { Monitoring as MonitoringData } from "../../api/types";
import { testOrg } from "../../test/fixtures";
import { mockFetch, renderRoutes, testQueryClient } from "../../test/utils";
import { Monitoring, biasText } from "./Monitoring";

const DATA: MonitoringData = {
  run_id: "r1",
  weeks_observed: 2,
  weeks: [
    { period: "2026-11-02", actual: 80, forecast: 50 },
    { period: "2026-11-09", actual: 70, forecast: 50 },
  ],
  // 150 units sold against a forecast of 100: (150 - 100) / 100.
  accuracy: { wape: 0.4, bias: 0.5, coverage_80: 0.8, coverage_90: 0.9, pairs: 6 },
  alerts: [],
};

describe("monitoring", () => {
  it("states the bias as a share of the forecast, which is how the server computes it", () => {
    const pct = (value: number) => value.toLocaleString(undefined, { style: "percent" });
    expect(biasText(0.5)).toBe(`${pct(0.5)} above forecast`);
    expect(biasText(-0.5)).toBe(`${pct(0.5)} below forecast`);
    expect(biasText(0.001)).toBe("On target");
  });

  it("says only what the alerts checked when there are none", async () => {
    mockFetch({ "GET /orgs/acme/monitoring": { body: DATA } });
    const queryClient = testQueryClient();
    queryClient.setQueryData(keys.org("acme"), testOrg());
    renderRoutes(
      [{ path: "/o/:slug/monitoring", element: <Monitoring /> }],
      "/o/acme/monitoring",
      queryClient,
    );

    expect(
      await screen.findByText(
        "No SKU has sold above its 90% range, or below it, in two or more of the weeks observed.",
      ),
    ).toBeInTheDocument();
    expect(screen.queryByText(/Nothing needs attention/)).not.toBeInTheDocument();
    expect(screen.getByText(/as a share of the forecast/)).toBeInTheDocument();
  });
});
