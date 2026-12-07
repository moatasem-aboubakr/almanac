import { extent, max } from "d3-array";
import { scaleLinear, scaleUtc, type ScaleLinear, type ScaleTime } from "d3-scale";
import { area, line } from "d3-shape";

import type { ForecastPoint } from "../api/types";
import { parseDate } from "../lib/format";

export interface Margin {
  top: number;
  right: number;
  bottom: number;
  left: number;
}

export interface Frame {
  width: number;
  height: number;
  margin: Margin;
}

export interface Tick {
  value: number;
  position: number;
  label: string;
}

const WEEK_MS = 7 * 86_400_000;

/** Domain spanning the dates; a single date gets a week of width so it does not collapse to a point. */
function timeDomain(dates: Date[]): [Date, Date] | [number, number] {
  const [start, end] = extent(dates);
  if (!start) return [0, 1];
  return [start, end.getTime() === start.getTime() ? new Date(end.getTime() + WEEK_MS) : end];
}

const monthFormat = new Intl.DateTimeFormat(undefined, { month: "short", year: "numeric", timeZone: "UTC" });
const compactFormat = new Intl.NumberFormat(undefined, { notation: "compact", maximumFractionDigits: 1 });

export const innerWidth = (frame: Frame) => Math.max(0, frame.width - frame.margin.left - frame.margin.right);
export const innerHeight = (frame: Frame) =>
  Math.max(0, frame.height - frame.margin.top - frame.margin.bottom);

function timeTicks(x: ScaleTime<number, number>, width: number): Tick[] {
  const count = Math.max(2, Math.floor(width / 110));
  return x.ticks(count).map((date) => ({
    value: date.getTime(),
    position: x(date),
    label: monthFormat.format(date),
  }));
}

function valueTicks(y: ScaleLinear<number, number>, height: number): Tick[] {
  const count = Math.max(2, Math.floor(height / 50));
  return y.ticks(count).map((value) => ({ value, position: y(value), label: compactFormat.format(value) }));
}

// --- fan chart ------------------------------------------------------------------------------------

/** A forecast week reduced to what the fan chart draws. Missing quantiles leave the band out. */
export interface FanForecastPoint {
  period: string;
  mean: number;
  median: number;
  lo50: number | null;
  hi50: number | null;
  lo90: number | null;
  hi90: number | null;
}

export interface FanInput {
  history: { period: string; y: number; stockout?: boolean }[];
  forecast: FanForecastPoint[];
  actuals?: { period: string; y: number }[];
}

function levelIndex(levels: number[], target: number): number | null {
  const index = levels.findIndex((level) => Math.abs(level - target) < 1e-6);
  return index === -1 ? null : index;
}

/** Pick the median and the 50% and 90% central intervals out of a forecast's quantile columns. */
export function fanPoints(levels: number[], points: ForecastPoint[]): FanForecastPoint[] {
  const at = (point: ForecastPoint, index: number | null) =>
    index === null ? null : (point.quantiles[index] ?? null);
  const iMedian = levelIndex(levels, 0.5);
  const i25 = levelIndex(levels, 0.25);
  const i75 = levelIndex(levels, 0.75);
  const i05 = levelIndex(levels, 0.05);
  const i95 = levelIndex(levels, 0.95);
  return points.map((point) => ({
    period: point.period,
    mean: point.mean,
    median: at(point, iMedian) ?? point.mean,
    lo50: at(point, i25),
    hi50: at(point, i75),
    lo90: at(point, i05),
    hi90: at(point, i95),
  }));
}

export interface FanCursorPoint {
  period: string;
  x: number;
  y: number;
  kind: "history" | "forecast";
  history: { y: number; stockout: boolean } | null;
  forecast: FanForecastPoint | null;
  actual: number | null;
}

export interface FanModel {
  x: ScaleTime<number, number>;
  y: ScaleLinear<number, number>;
  xTicks: Tick[];
  yTicks: Tick[];
  historyPath: string | null;
  medianPath: string | null;
  band50Path: string | null;
  band90Path: string | null;
  originX: number | null;
  origin: string | null;
  actuals: { period: string; y: number; cx: number; cy: number }[];
  stockouts: { period: string; cx: number; cy: number }[];
  points: FanCursorPoint[];
}

/**
 * Scales, paths and cursor positions of a fan chart. History is drawn up to the forecast origin (the week
 * before the first forecast week); sales after the origin are drawn as separate points over the fan.
 */
export function buildFanModel(input: FanInput, frame: Frame): FanModel {
  const width = innerWidth(frame);
  const height = innerHeight(frame);
  const firstForecast = input.forecast[0];
  const originTime = firstForecast ? parseDate(firstForecast.period).getTime() - WEEK_MS : null;
  const history = input.history.filter(
    (point) => originTime === null || parseDate(point.period).getTime() <= originTime,
  );
  const actuals = input.actuals ?? [];

  const times = [
    ...history.map((p) => parseDate(p.period)),
    ...input.forecast.map((p) => parseDate(p.period)),
    ...actuals.map((p) => parseDate(p.period)),
  ];
  const x = scaleUtc().domain(timeDomain(times)).range([0, width]);

  const top =
    max([
      max(history, (p) => p.y) ?? 0,
      max(input.forecast, (p) => Math.max(p.hi90 ?? 0, p.hi50 ?? 0, p.median, p.mean)) ?? 0,
      max(actuals, (p) => p.y) ?? 0,
    ]) ?? 0;
  const y = scaleLinear()
    .domain([0, top > 0 ? top : 1])
    .range([height, 0])
    .nice();

  const px = (period: string) => x(parseDate(period));
  const historyLine = line<{ period: string; y: number }>()
    .x((p) => px(p.period))
    .y((p) => y(p.y));
  const medianLine = line<FanForecastPoint>()
    .x((p) => px(p.period))
    .y((p) => y(p.median));
  const band = (lo: "lo50" | "lo90", hi: "hi50" | "hi90") => {
    const rows = input.forecast.filter((p) => p[lo] !== null && p[hi] !== null);
    if (rows.length !== input.forecast.length || rows.length === 0) return null;
    return (
      area<FanForecastPoint>()
        .x((p) => px(p.period))
        .y0((p) => y(p[lo] ?? 0))
        .y1((p) => y(p[hi] ?? 0))(rows) ?? null
    );
  };

  const historyByPeriod = new Map(history.map((p) => [p.period, p]));
  const forecastByPeriod = new Map(input.forecast.map((p) => [p.period, p]));
  const actualByPeriod = new Map(actuals.map((p) => [p.period, p.y]));
  const periods = [
    ...new Set([...history.map((p) => p.period), ...input.forecast.map((p) => p.period)]),
  ].sort();
  const points: FanCursorPoint[] = periods.map((period) => {
    const h = historyByPeriod.get(period);
    const f = forecastByPeriod.get(period);
    return {
      period,
      x: px(period),
      y: y(f ? f.median : (h?.y ?? 0)),
      kind: f ? "forecast" : "history",
      history: h ? { y: h.y, stockout: h.stockout ?? false } : null,
      forecast: f ?? null,
      actual: actualByPeriod.get(period) ?? null,
    };
  });

  const origin = originTime === null ? null : new Date(originTime).toISOString().slice(0, 10);
  return {
    x,
    y,
    xTicks: timeTicks(x, width),
    yTicks: valueTicks(y, height),
    historyPath: history.length > 1 ? (historyLine(history) ?? null) : null,
    medianPath: input.forecast.length > 0 ? (medianLine(input.forecast) ?? null) : null,
    band50Path: band("lo50", "hi50"),
    band90Path: band("lo90", "hi90"),
    originX: originTime === null || history.length === 0 ? null : x(new Date(originTime)),
    origin,
    actuals: actuals.map((p) => ({ period: p.period, y: p.y, cx: px(p.period), cy: y(p.y) })),
    stockouts: history
      .filter((p) => p.stockout)
      .map((p) => ({ period: p.period, cx: px(p.period), cy: y(p.y) })),
    points,
  };
}

// --- actual vs forecast over time -------------------------------------------------------------------

export interface AccuracyInput {
  period: string;
  actual: number;
  forecast: number;
  lower?: number | undefined;
  upper?: number | undefined;
}

export interface AccuracyModel {
  xTicks: Tick[];
  yTicks: Tick[];
  actualPath: string | null;
  forecastPath: string | null;
  bandPath: string | null;
  points: (AccuracyInput & { x: number; yActual: number; yForecast: number })[];
}

export function buildAccuracyModel(rows: AccuracyInput[], frame: Frame): AccuracyModel {
  const width = innerWidth(frame);
  const height = innerHeight(frame);
  const x = scaleUtc()
    .domain(timeDomain(rows.map((r) => parseDate(r.period))))
    .range([0, width]);
  const top = max(rows, (r) => Math.max(r.actual, r.forecast, r.upper ?? 0)) ?? 0;
  const y = scaleLinear()
    .domain([0, top > 0 ? top : 1])
    .range([height, 0])
    .nice();
  const px = (r: AccuracyInput) => x(parseDate(r.period));
  const withBand = rows.length > 0 && rows.every((r) => r.lower !== undefined && r.upper !== undefined);
  return {
    xTicks: timeTicks(x, width),
    yTicks: valueTicks(y, height),
    actualPath:
      rows.length > 1
        ? (line<AccuracyInput>()
            .x(px)
            .y((r) => y(r.actual))(rows) ?? null)
        : null,
    forecastPath:
      rows.length > 1
        ? (line<AccuracyInput>()
            .x(px)
            .y((r) => y(r.forecast))(rows) ?? null)
        : null,
    bandPath: withBand
      ? (area<AccuracyInput>()
          .x(px)
          .y0((r) => y(r.lower ?? 0))
          .y1((r) => y(r.upper ?? 0))(rows) ?? null)
      : null,
    points: rows.map((r) => ({ ...r, x: px(r), yActual: y(r.actual), yForecast: y(r.forecast) })),
  };
}

// --- calibration -------------------------------------------------------------------------------------

export interface CalibrationPoint {
  label: string;
  series: "quantile" | "interval";
  nominal: number;
  observed: number;
}

export interface CalibrationModel {
  size: number;
  ticks: Tick[];
  diagonal: { x1: number; y1: number; x2: number; y2: number };
  points: (CalibrationPoint & { cx: number; cy: number })[];
}

/** Nominal against observed coverage on equal 0-100% axes, so a calibrated forecast sits on the diagonal. */
export function buildCalibrationModel(points: CalibrationPoint[], frame: Frame): CalibrationModel {
  const size = Math.min(innerWidth(frame), innerHeight(frame));
  const scale = scaleLinear().domain([0, 1]).range([0, size]);
  const ticks = [0, 0.25, 0.5, 0.75, 1].map((value) => ({
    value,
    position: scale(value),
    label: `${Math.round(value * 100)}%`,
  }));
  return {
    size,
    ticks,
    diagonal: { x1: scale(0), y1: size - scale(0), x2: scale(1), y2: size - scale(1) },
    points: points.map((p) => ({ ...p, cx: scale(p.nominal), cy: size - scale(p.observed) })),
  };
}

/** Index of the point whose x is closest to `target`; points must be sorted by x. */
export function nearestIndex(xs: number[], target: number): number {
  let best = 0;
  for (let i = 1; i < xs.length; i += 1) {
    if (Math.abs((xs[i] ?? 0) - target) < Math.abs((xs[best] ?? 0) - target)) best = i;
  }
  return best;
}
