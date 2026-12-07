import { describe, expect, it } from "vitest";

import {
  fallbackText,
  formatCurrency,
  formatInterval,
  formatWeekEnd,
  formatWeeks,
  modelLabel,
} from "./format";

describe("format", () => {
  it("names the Sunday that ends a forecast's last whole week", () => {
    expect(formatWeekEnd("2011-11-28")).toBe(formatDateLike("2011-12-04"));
    expect(formatWeekEnd(null)).toBe("–");
  });

  it("pluralizes weeks and writes intervals readably", () => {
    expect(formatWeeks(1)).toBe("1 week");
    expect(formatWeeks(3)).toBe("3 weeks");
    expect(formatInterval(-38.8, -2.36)).toBe(`${(-38.8).toLocaleString()} to ${(-2.36).toLocaleString()}`);
  });

  it("keeps the cents of unit costs and small amounts, and rounds large totals to whole units", () => {
    const cents = (value: number) =>
      new Intl.NumberFormat(undefined, { style: "currency", currency: "GBP" }).format(value);
    const whole = (value: number) =>
      new Intl.NumberFormat(undefined, {
        style: "currency",
        currency: "GBP",
        maximumFractionDigits: 0,
      }).format(value);
    expect(formatCurrency(0.32, "GBP")).toBe(cents(0.32));
    expect(formatCurrency(0.32, "GBP")).not.toBe(whole(0.32));
    expect(formatCurrency(99.5, "GBP")).toBe(cents(99.5));
    expect(formatCurrency(1234.56, "GBP")).toBe(whole(1234.56));
    expect(formatCurrency(123.456, "GBP", { exact: true })).toBe(cents(123.456));
    expect(formatCurrency(null, "GBP")).toBe("–");
  });

  it("names models and model combinations in plain words", () => {
    expect(modelLabel("lightgbm")).toBe("LightGBM");
    expect(modelLabel("1*lightgbm+1*auto_theta")).toBe("LightGBM and Theta, averaged");
    expect(modelLabel("0.5*imapa+0.5*auto_ets+0.5*ma13")).toBe(
      "IMAPA, Exponential smoothing (ETS) and 13-week moving average, averaged",
    );
    expect(modelLabel("3*lightgbm+1*auto_theta")).toBe(
      `LightGBM (${(0.75).toLocaleString(undefined, { style: "percent" })}) and Theta (${(0.25).toLocaleString(undefined, { style: "percent" })}), weighted average`,
    );
    expect(modelLabel("auto_ets")).toBe("Exponential smoothing (ETS)");
    expect(modelLabel("some_new_model")).toBe("some new model");
  });

  it("explains a model fallback without the engine's wording", () => {
    expect(fallbackText("1*lightgbm+1*auto_theta: no finite forecast", "auto_ets")).toBe(
      "The preferred model (LightGBM and Theta, averaged) could not forecast this SKU, so Exponential smoothing (ETS) was used instead.",
    );
    expect(fallbackText("imapa: no finite forecast; auto_ets: no finite forecast", "ma13")).toBe(
      "The preferred model (IMAPA) could not forecast this SKU, nor could Exponential smoothing (ETS), so 13-week moving average was used instead.",
    );
    expect(fallbackText("something else", null)).toBe(
      "The preferred model could not forecast this SKU, so a simpler model was used instead.",
    );
  });
});

function formatDateLike(iso: string): string {
  return new Intl.DateTimeFormat(undefined, {
    day: "numeric",
    month: "short",
    year: "numeric",
    timeZone: "UTC",
  }).format(new Date(`${iso}T00:00:00Z`));
}
