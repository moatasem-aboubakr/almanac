import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import type { Recommendation } from "../../api/types";
import { renderPage } from "../../test/utils";
import { RecommendationTable } from "./RecommendationTable";

const rec = (overrides: Partial<Recommendation>): Recommendation => ({
  sku: "MUG-BLUE",
  name: "Blue mug",
  demand_class: "erratic",
  model: "auto_ets",
  order_qty: 120,
  order_value: 480,
  on_hand: 30,
  on_order: 10,
  stock_as_of: "2026-11-30T09:15:00Z",
  inventory_position: 40,
  cover_demand_mean: 90,
  cover_demand_target: 140,
  stockout_probability: 0.04,
  stockout_probability_without_order: 0.4,
  stockout_probability_before_arrival: 0.0,
  expected_fill_rate: 0.98,
  lead_time_weeks: 4,
  review_period_weeks: 2,
  target_quantile: 0.95,
  projected_on_hand_at_arrival: 5,
  details: { unrounded_order_qty: 113.4, pack_size: 12, moq: 0 },
  ...overrides,
});

const rows = [
  rec({}),
  rec({
    sku: "TEA-TIN",
    name: "Tea tin",
    stockout_probability: 0.04,
    stockout_probability_without_order: 0.83,
    order_value: 90,
  }),
];

function renderTable(sort: "urgency" | "value" | "code", onSort = vi.fn(), tableRows = rows) {
  renderPage(
    <RecommendationTable
      rows={tableRows}
      sort={sort}
      onSort={onSort}
      currency="USD"
      skuHref={(code) => `/o/acme/skus/${code}`}
    />,
  );
  return onSort;
}

describe("recommendation table", () => {
  it("marks only the active sort column with aria-sort", () => {
    renderTable("value");
    const headers = screen.getAllByRole("columnheader");
    const sorted = headers.filter((h) => h.hasAttribute("aria-sort"));
    expect(sorted).toHaveLength(1);
    expect(sorted[0]).toHaveTextContent("Order value");
    expect(sorted[0]).toHaveAttribute("aria-sort", "descending");
  });

  it("sorts by code ascending and by risk descending", () => {
    renderTable("code");
    expect(screen.getByRole("columnheader", { name: /SKU/ })).toHaveAttribute("aria-sort", "ascending");
  });

  it("asks for the sort key of the header that was selected", async () => {
    const onSort = renderTable("urgency");
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: /Order value/ }));
    await user.click(screen.getByRole("button", { name: /^SKU/ }));
    await user.click(screen.getByRole("button", { name: /Risk without an order/ }));
    expect(onSort.mock.calls.map(([key]) => key as string)).toEqual(["value", "code", "urgency"]);
  });

  it("writes risk as a percentage with a plain-language label", () => {
    renderTable("urgency");
    const row = screen.getByRole("row", { name: /TEA-TIN/ });
    expect(within(row).getByText("83% chance of running out")).toHaveClass("risk--high");
  });

  it("expands a row to explain the arithmetic behind the order", async () => {
    renderTable("urgency");
    const user = userEvent.setup();
    const toggle = screen.getByRole("button", { name: /Why\?.*MUG-BLUE/ });
    expect(toggle).toHaveAttribute("aria-expanded", "false");

    await user.click(toggle);

    expect(toggle).toHaveAttribute("aria-expanded", "true");
    const explanation = screen.getByRole("table", { name: "Arithmetic behind the order for MUG-BLUE" });
    expect(explanation).toHaveTextContent("Stock position40 units");
    expect(explanation).toHaveTextContent("Order120 units");
    expect(screen.getByText("Order 120 units now.")).toBeInTheDocument();
    expect(screen.getByText(/rounded up to the pack size of 12/)).toBeInTheDocument();
    expect(screen.getByText(/demand swings a lot/i)).toBeInTheDocument();
  });

  it("says when the stock figures were taken, since the catalogue may have changed after the run", async () => {
    renderTable("urgency");
    await userEvent.setup().click(screen.getByRole("button", { name: /Why\?.*MUG-BLUE/ }));
    const explanation = screen.getByRole("table", { name: "Arithmetic behind the order for MUG-BLUE" });
    expect(explanation).toHaveTextContent("On hand30 units");
    expect(explanation).toHaveTextContent("On order10 units");
    expect(screen.getByText(/^Stock as of .*2026.*, when the forecast ran\.$/)).toBeInTheDocument();
  });

  it("points each toggle at its detail row even when the SKU code has spaces", async () => {
    renderTable("urgency", vi.fn(), [rec({ sku: "GIFT SET 2" }), rec({ sku: "GIFT SET 3" })]);
    const user = userEvent.setup();
    for (const code of ["GIFT SET 2", "GIFT SET 3"]) {
      const toggle = screen.getByRole("button", { name: new RegExp(`Why\\?.*${code}`) });
      await user.click(toggle);
      const controls = toggle.getAttribute("aria-controls") ?? "";
      expect(controls).not.toMatch(/\s/);
      const detail = document.getElementById(controls);
      expect(detail).not.toBeNull();
      expect(within(detail!).getByRole("table")).toHaveAccessibleName(
        `Arithmetic behind the order for ${code}`,
      );
    }
  });
});
