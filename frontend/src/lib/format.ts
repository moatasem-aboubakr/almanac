const LOCALE = undefined;
const DASH = "–";

const numberFormats = new Map<string, Intl.NumberFormat>();

function numberFormat(options: Intl.NumberFormatOptions): Intl.NumberFormat {
  const key = JSON.stringify(options);
  let format = numberFormats.get(key);
  if (!format) {
    format = new Intl.NumberFormat(LOCALE, options);
    numberFormats.set(key, format);
  }
  return format;
}

const isNumber = (value: number | null | undefined): value is number =>
  typeof value === "number" && Number.isFinite(value);

/** Units and other quantities: whole numbers stay whole, fractions keep up to `digits` decimals. */
export function formatNumber(value: number | null | undefined, digits = 1): string {
  if (!isNumber(value)) return DASH;
  return numberFormat({ maximumFractionDigits: digits }).format(value);
}

/** A count of weeks with the right plural: "1 week", "3 weeks". */
export function formatWeeks(value: number): string {
  return plural(value, "week");
}

/** A confidence interval as "low to high", readable when either end is negative. */
export function formatInterval(
  low: number | null | undefined,
  high: number | null | undefined,
  digits = 2,
): string {
  return `${formatNumber(low, digits)} to ${formatNumber(high, digits)}`;
}

export function formatInteger(value: number | null | undefined): string {
  if (!isNumber(value)) return DASH;
  return numberFormat({ maximumFractionDigits: 0 }).format(value);
}

/** A share in [0, 1] as a percentage. */
export function formatPercent(value: number | null | undefined, digits = 0): string {
  if (!isNumber(value)) return DASH;
  return numberFormat({
    style: "percent",
    maximumFractionDigits: digits,
    minimumFractionDigits: digits,
  }).format(value);
}

/** Money. Amounts of 100 or more are rounded to whole units; smaller amounts, and every amount when `exact`
 * is set (unit costs), keep the currency's minor units, so a unit cost of 0.32 does not show as 0. */
export function formatCurrency(
  value: number | null | undefined,
  currency: string,
  { exact = false }: { exact?: boolean } = {},
): string {
  if (!isNumber(value)) return DASH;
  if (exact || Math.abs(value) < 100) return numberFormat({ style: "currency", currency }).format(value);
  return numberFormat({ style: "currency", currency, maximumFractionDigits: 0 }).format(value);
}

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${formatInteger(bytes)} B`;
  if (bytes < 1024 * 1024) return `${formatNumber(bytes / 1024, 0)} KB`;
  return `${formatNumber(bytes / (1024 * 1024), 1)} MB`;
}

/** `YYYY-MM-DD` read as a calendar date, independent of the viewer's time zone. */
export function parseDate(value: string): Date {
  const [year, month, day] = value.slice(0, 10).split("-").map(Number);
  return new Date(Date.UTC(year ?? 1970, (month ?? 1) - 1, day ?? 1));
}

const dateFormat = new Intl.DateTimeFormat(LOCALE, {
  day: "numeric",
  month: "short",
  year: "numeric",
  timeZone: "UTC",
});
const dateTimeFormat = new Intl.DateTimeFormat(LOCALE, { dateStyle: "medium", timeStyle: "short" });

export function formatDate(value: string | null | undefined): string {
  return value ? dateFormat.format(parseDate(value)) : DASH;
}

/** The Sunday that ends the week starting on `monday`: forecasts use whole weeks, so a run whose last
 * week starts on Monday 28 Nov used sales through Sunday 4 Dec. */
export function formatWeekEnd(monday: string | null | undefined): string {
  if (!monday) return DASH;
  const end = parseDate(monday);
  end.setUTCDate(end.getUTCDate() + 6);
  return dateFormat.format(end);
}

export function formatWeek(period: string): string {
  return `Week of ${formatDate(period)}`;
}

export function formatDateTime(value: string | null | undefined): string {
  return value ? dateTimeFormat.format(new Date(value)) : DASH;
}

const relative = new Intl.RelativeTimeFormat(LOCALE, { numeric: "auto" });

export function formatRelative(value: string, now: number = Date.now()): string {
  const seconds = Math.round((new Date(value).getTime() - now) / 1000);
  const abs = Math.abs(seconds);
  if (abs < 60) return relative.format(seconds, "second");
  if (abs < 3600) return relative.format(Math.round(seconds / 60), "minute");
  if (abs < 86400) return relative.format(Math.round(seconds / 3600), "hour");
  if (abs < 86400 * 30) return relative.format(Math.round(seconds / 86400), "day");
  return formatDateTime(value);
}

/** A count with the right form of its noun: "1 SKU", "3 SKUs". */
export function plural(count: number, singular: string, pluralForm = `${singular}s`): string {
  return `${formatInteger(count)} ${count === 1 ? singular : pluralForm}`;
}

export function capitalize(text: string): string {
  return text.charAt(0).toUpperCase() + text.slice(1);
}

const DEMAND_CLASS_LABELS: Record<string, string> = {
  smooth: "Smooth",
  erratic: "Erratic",
  intermittent: "Intermittent",
  lumpy: "Lumpy",
  short: "Short history",
  all: "All SKUs",
};

export function demandClassLabel(value: string | null | undefined): string {
  if (!value) return DASH;
  return DEMAND_CLASS_LABELS[value] ?? capitalize(value.replace(/_/g, " "));
}

const MODEL_LABELS: Record<string, string> = {
  recipe: "Almanac recipe",
  naive: "Naive (last week)",
  seasonal_naive: "Seasonal naive",
  ma13: "13-week moving average",
  zero: "Zero",
  auto_ets: "Exponential smoothing (ETS)",
  auto_theta: "Theta",
  croston_sba: "Croston (SBA)",
  tsb: "TSB",
  adida: "ADIDA",
  imapa: "IMAPA",
  lightgbm: "LightGBM",
};

function singleModelLabel(name: string): string {
  return MODEL_LABELS[name] ?? name.replace(/_/g, " ");
}

/** "A", "A and B", "A, B and C". */
function listJoin(items: string[]): string {
  return items.length <= 1 ? (items[0] ?? "") : `${items.slice(0, -1).join(", ")} and ${items.at(-1) ?? ""}`;
}

/** The members of a combination named like the engine's recipe labels, `1*lightgbm+1*auto_theta`. */
function parseCombination(value: string): { name: string; weight: number }[] | null {
  if (!value.includes("*")) return null;
  const members = value.split("+").map((part) => {
    const match = /^([0-9.]+(?:e-?[0-9]+)?)\*(.+)$/i.exec(part.trim());
    return match?.[1] && match[2] ? { name: match[2], weight: Number(match[1]) } : null;
  });
  if (members.some((m) => m === null || !(m.weight > 0))) return null;
  return members.filter((m) => m !== null);
}

/** A readable model name. Combinations read "LightGBM and Theta, averaged", or with their shares when the
 * weights differ: "LightGBM (75%) and Theta (25%), weighted average". */
export function modelLabel(value: string | null | undefined): string {
  if (!value) return DASH;
  const members = parseCombination(value);
  if (!members) return singleModelLabel(value);
  if (members.length === 1 && members[0]) return singleModelLabel(members[0].name);
  const total = members.reduce((sum, m) => sum + m.weight, 0);
  if (members.every((m) => m.weight === members[0]?.weight)) {
    return `${listJoin(members.map((m) => singleModelLabel(m.name)))}, averaged`;
  }
  const parts = members.map((m) => `${singleModelLabel(m.name)} (${formatPercent(m.weight / total)})`);
  return `${listJoin(parts)}, weighted average`;
}

/**
 * The engine's fallback note (`<model>: no finite forecast`, several joined with "; ") in plain words, naming
 * the model that was used instead.
 */
export function fallbackText(fallback: string, usedModel: string | null | undefined): string {
  const failed = fallback
    .split(";")
    .map((part) => /^(.+?):\s*no finite forecast$/.exec(part.trim())?.[1])
    .filter((name): name is string => name !== undefined);
  const used = usedModel ? modelLabel(usedModel) : "a simpler model";
  const [preferred, ...also] = failed;
  const which = preferred ? ` (${modelLabel(preferred)})` : "";
  const nor = also.length > 0 ? `, nor could ${listJoin(also.map((name) => modelLabel(name)))}` : "";
  return `The preferred model${which} could not forecast this SKU${nor}, so ${used} was used instead.`;
}

const METRIC_LABELS: Record<string, string> = {
  rmsse: "Scaled error (RMSSE)",
  mase: "Scaled absolute error (MASE)",
  mae: "Average absolute error, units a week",
  bias: "Bias, forecast minus actual, units a week",
  wql: "Weighted quantile loss",
  vn1: "VN1 score",
  scaled_quantile_loss: "Scaled quantile loss",
  coverage_80: "80% range coverage",
  coverage_90: "90% range coverage",
};

export function metricLabel(key: string): string {
  return METRIC_LABELS[key] ?? key.replace(/_/g, " ");
}
