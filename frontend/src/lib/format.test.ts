import { describe, expect, it } from "vitest";

import { formatInterval, formatWeekEnd, formatWeeks } from "./format";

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
});

function formatDateLike(iso: string): string {
  return new Intl.DateTimeFormat(undefined, {
    day: "numeric",
    month: "short",
    year: "numeric",
    timeZone: "UTC",
  }).format(new Date(`${iso}T00:00:00Z`));
}
