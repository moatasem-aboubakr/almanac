import type { DemandClass, Recommendation } from "../api/types";
import { formatDateTime, formatNumber, formatPercent, formatWeeks } from "./format";

export type RiskLevel = "high" | "medium" | "low";

export function riskLevel(probability: number): RiskLevel {
  if (probability >= 0.2) return "high";
  if (probability >= 0.05) return "medium";
  return "low";
}

/** "12% chance of running out", with the plain-language label the design system asks for. */
export function riskText(probability: number): string {
  return `${formatPercent(probability, probability > 0 && probability < 0.01 ? 1 : 0)} chance of running out`;
}

const VOLATILE: ReadonlySet<DemandClass> = new Set(["erratic", "lumpy", "intermittent"]);

const CLASS_REASON: Record<DemandClass, string> = {
  smooth: "Demand is steady, so the buffer above the average stays small.",
  erratic: "Demand swings a lot from week to week, so the buffer is larger than usual.",
  intermittent:
    "Sales come in occasional weeks, so the buffer covers the chance of a sale landing in the window.",
  lumpy: "Sales are occasional and vary in size, so the buffer is larger than usual.",
  short: "There is little sales history, so the range is wide and the buffer is larger than usual.",
};

export interface Explanation {
  headline: string;
  reasons: string[];
  rows: { label: string; value: string; total?: boolean }[];
  /** When the stock figures were taken: the run's snapshot, which the catalogue may have moved on from. */
  stockAsOf: string | null;
}

/** The arithmetic behind a recommendation, written out in plain words. */
export function explain(rec: Recommendation): Explanation {
  const units = (n: number) => `${formatNumber(n)} units`;
  const level = formatPercent(rec.target_quantile, (rec.target_quantile * 100) % 1 === 0 ? 0 : 1);
  const lead = rec.lead_time_weeks;
  const review = rec.review_period_weeks;
  const buffer = Math.max(0, rec.cover_demand_target - rec.cover_demand_mean);
  const unrounded = rec.details.unrounded_order_qty;

  const headline =
    rec.order_qty > 0
      ? `Order ${units(rec.order_qty)} now.`
      : "No order needed this week: the stock on hand and on order covers the demand.";

  const reasons: string[] = [
    lead > 0
      ? `An order placed now arrives in ${formatWeeks(lead)}, then has to last ${formatWeeks(review)} until the next order arrives.`
      : `An order placed now arrives this week and has to last ${formatWeeks(review)}.`,
    `${review === 1 ? "In that week" : `In those ${review} weeks`}, demand averages ${units(rec.cover_demand_mean)}; in ${level} of simulated outcomes it stays at or under ${units(rec.cover_demand_target)}.`,
  ];
  reasons.push(
    `The order fills the gap between that demand and the ${units(rec.projected_on_hand_at_arrival)} expected on the shelf when it arrives, in ${level} of outcomes.`,
  );
  if (rec.demand_class && VOLATILE.has(rec.demand_class) && buffer > 0) {
    reasons.push(CLASS_REASON[rec.demand_class]);
  } else if (rec.demand_class === "short" || rec.demand_class === "smooth") {
    reasons.push(CLASS_REASON[rec.demand_class]);
  }
  if (rec.order_qty > 0 && unrounded !== undefined && rec.order_qty > unrounded + 1e-9) {
    const packs = [
      rec.details.pack_size && rec.details.pack_size > 1
        ? `the pack size of ${formatNumber(rec.details.pack_size)}`
        : null,
      rec.details.moq && rec.details.moq > 0 ? `the minimum order of ${formatNumber(rec.details.moq)}` : null,
    ].filter(Boolean);
    if (packs.length) reasons.push(`The quantity is rounded up to ${packs.join(" and ")}.`);
  }
  reasons.push(
    `Without a new order there is a ${riskText(rec.stockout_probability_without_order)} before the following order arrives; with this order, a ${riskText(rec.stockout_probability)}, and about ${formatPercent(rec.expected_fill_rate)} of demand is expected to be met from stock.`,
  );
  if (rec.stockout_probability_before_arrival >= 0.05) {
    reasons.push(
      `There is a ${riskText(rec.stockout_probability_before_arrival)} before this order can arrive; ordering now cannot change that, so consider expediting stock already on order.`,
    );
  }

  const rows = [
    { label: "On hand", value: units(rec.on_hand) },
    { label: "On order", value: units(rec.on_order) },
    { label: "Stock position", value: units(rec.inventory_position), total: true },
    {
      label:
        lead > 0
          ? `Expected on the shelf when the order arrives (after ${formatWeeks(lead)} of sales)`
          : "Expected on the shelf when the order arrives",
      value: units(rec.projected_on_hand_at_arrival),
    },
    {
      label: `Demand to cover, ${level} level (average ${formatNumber(rec.cover_demand_mean)})`,
      value: units(rec.cover_demand_target),
    },
    ...(unrounded !== undefined
      ? [{ label: `Gap at the ${level} level, before rounding`, value: units(unrounded) }]
      : []),
    { label: "Order", value: units(rec.order_qty), total: true },
  ];
  const stockAsOf = rec.stock_as_of
    ? `Stock as of ${formatDateTime(rec.stock_as_of)}, when the forecast ran.`
    : null;
  return { headline, reasons, rows, stockAsOf };
}
