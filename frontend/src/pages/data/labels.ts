import type { SalesLayout, UploadKind } from "../../api/types";

export const KIND_LABELS: Record<UploadKind, string> = {
  sales: "Sales history",
  catalog: "Product catalogue",
};

export const LAYOUT_LABELS: Record<SalesLayout, string> = {
  order_lines: "Order lines",
  daily_totals: "Daily totals",
  weekly_totals: "Weekly totals",
};

const CLEANING_LABELS: Record<string, string> = {
  missing_required: "Rows missing a date, SKU or quantity, dropped",
  duplicate_lines: "Exact duplicate lines, dropped",
  sku_variants_merged: "SKU codes differing only in letter case, merged",
  non_product_codes: "Postage, fees and other non-product codes, dropped",
  invalid_unit_price: "Lines with a zero or negative price, dropped",
  negative_lines_netted: "Cancellations and returns netted against their orders",
  negative_lines_unmatched: "Cancellations with no matching order, dropped",
  sale_lines_fully_netted: "Order lines cancelled in full",
  quantity_outliers_flagged: "Unusually large quantities, kept and flagged",
};

export function cleaningLabel(rule: string): string {
  return CLEANING_LABELS[rule] ?? rule.replace(/_/g, " ");
}
