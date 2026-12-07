import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { FanChart } from "./FanChart";
import { fanPoints } from "./model";

const input = {
  history: [
    { period: "2026-01-05", y: 10, stockout: false },
    { period: "2026-01-12", y: 12, stockout: false },
  ],
  forecast: fanPoints(
    [0.05, 0.25, 0.5, 0.75, 0.95],
    [
      { period: "2026-01-19", step: 1, mean: 11, quantiles: [4, 8, 11, 14, 20] },
      { period: "2026-01-26", step: 2, mean: 11, quantiles: [3, 7, 11, 15, 24] },
    ],
  ),
};

describe("FanChart", () => {
  it("is an image with a plain-language summary", () => {
    render(<FanChart title="Weekly demand" input={input} />);
    const chart = screen.getByRole("img", { name: /2 weeks of sales history/ });
    expect(chart).toHaveAccessibleName(expect.stringContaining("2-week forecast"));
    expect(chart).toHaveAccessibleName(expect.stringContaining("90% range runs from 4–20"));
  });

  it("reads values week by week with the arrow keys", () => {
    render(<FanChart title="Weekly demand" input={input} />);
    const chart = screen.getByRole("img");
    chart.focus();
    fireEvent.keyDown(chart, { key: "End" });
    expect(screen.getByText(/forecast median 11 units, 90% range 3–24/)).toBeInTheDocument();
    fireEvent.keyDown(chart, { key: "Home" });
    expect(screen.getByText(/sold 10 units/)).toBeInTheDocument();
  });

  it("shows the same numbers as a table", async () => {
    render(<FanChart title="Weekly demand" input={input} />);
    await userEvent.setup().click(screen.getByRole("button", { name: "Show as table" }));
    const table = screen.getByRole("table", { name: /Weekly demand/ });
    expect(table).toHaveTextContent("2026-01-26");
    expect(table).toHaveTextContent("7–15");
    expect(table).toHaveTextContent("3–24");
    expect(screen.getByRole("button", { name: "Show as chart" })).toHaveAttribute("aria-expanded", "true");
  });

  it("names the forecast line as the caller says, for lines that are not a median", async () => {
    render(<FanChart title="Total" input={input} lineLabel="Sum of SKU forecasts (mean)" />);
    const chart = screen.getByRole("img");
    expect(chart).toHaveAccessibleName(expect.stringContaining("sum of SKU forecasts (mean)"));
    expect(chart).not.toHaveAccessibleName(expect.stringContaining("median"));
    chart.focus();
    fireEvent.keyDown(chart, { key: "End" });
    expect(screen.getByText(/sum of SKU forecasts \(mean\) 11 units/)).toBeInTheDocument();
    await userEvent.setup().click(screen.getByRole("button", { name: "Show as table" }));
    expect(screen.getByRole("columnheader", { name: "Sum of SKU forecasts (mean)" })).toBeInTheDocument();
  });
});
