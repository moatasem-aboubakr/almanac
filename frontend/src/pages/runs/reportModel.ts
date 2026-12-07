import type { ClassCoverage, MetricSet, Run, RunReport } from "../../api/types";
import type { CalibrationPoint } from "../../charts/model";

export const RECIPE = "recipe";
export const ALL = "all";

/** Observed coverage of the central interval with `percent` nominal coverage, e.g. 80 or 90. */
function intervalCoverage(coverage: ClassCoverage | undefined, percent: number): number | null {
  return coverage?.steps_mean[`interval_${percent}`] ?? null;
}

/** Nominal against observed points for the calibration chart, quantiles first, then central intervals. */
export function calibrationPoints(coverage: ClassCoverage | undefined): CalibrationPoint[] {
  if (!coverage) return [];
  const points: CalibrationPoint[] = [];
  for (const [key, observed] of Object.entries(coverage.steps_mean)) {
    if (observed === null) continue;
    const quantile = /^q(\d*\.?\d+)$/.exec(key);
    const interval = /^interval_(\d*\.?\d+)$/.exec(key);
    if (quantile?.[1]) {
      const nominal = Number(quantile[1]);
      points.push({ label: `${Math.round(nominal * 100)}%`, series: "quantile", nominal, observed });
    } else if (interval?.[1]) {
      const nominal = Number(interval[1]) / 100;
      points.push({ label: `${interval[1]}%`, series: "interval", nominal, observed });
    }
  }
  return points.sort((a, b) =>
    a.series === b.series ? a.nominal - b.nominal : a.series === "quantile" ? -1 : 1,
  );
}

export interface ModelRow {
  model: string;
  metrics: MetricSet;
}

/** Backtest metrics per model, the production recipe first and baselines by RMSSE. */
export function modelRows(report: RunReport | null | undefined): ModelRow[] {
  const metrics = report?.backtest?.metrics ?? {};
  return Object.entries(metrics)
    .map(([model, set]) => ({ model, metrics: set }))
    .sort((a, b) => {
      if (a.model === RECIPE) return -1;
      if (b.model === RECIPE) return 1;
      return (a.metrics.rmsse?.value ?? Infinity) - (b.metrics.rmsse?.value ?? Infinity);
    });
}

export interface ClassRow {
  demandClass: string;
  skus: number;
  rmsse: number | null;
  baseline: string | null;
  baselineRmsse: number | null;
  coverage80: number | null;
  coverage90: number | null;
}

export function classRows(run: Run): ClassRow[] {
  const report = run.report;
  const counts = run.summary?.class_counts ?? report?.class_counts ?? {};
  const byClass = report?.backtest?.metrics_by_class ?? {};
  const coverage = report?.calibration?.coverage ?? {};
  return Object.entries(counts).map(([demandClass, skus]) => {
    const models = byClass[demandClass] ?? {};
    const best = Object.entries(models)
      .filter(([name, set]) => name !== RECIPE && set.rmsse?.value !== null && set.rmsse?.value !== undefined)
      .sort((a, b) => (a[1].rmsse?.value ?? Infinity) - (b[1].rmsse?.value ?? Infinity))[0];
    return {
      demandClass,
      skus,
      rmsse: models[RECIPE]?.rmsse?.value ?? null,
      baseline: best?.[0] ?? null,
      baselineRmsse: best?.[1].rmsse?.value ?? null,
      coverage80: intervalCoverage(coverage[demandClass], 80),
      coverage90: intervalCoverage(coverage[demandClass], 90),
    };
  });
}

/** Coverage of multi-week totals (the sums that lead-time demand is read from), per window length. */
export function sumCoverageRows(
  coverage: ClassCoverage | undefined,
): { weeks: number; c80: number | null; c90: number | null }[] {
  if (!coverage) return [];
  return Object.entries(coverage.sums)
    .map(([weeks, values]) => ({
      weeks: Number(weeks),
      c80: values.interval_80 ?? null,
      c90: values.interval_90 ?? null,
    }))
    .filter((row) => Number.isFinite(row.weeks))
    .sort((a, b) => a.weeks - b.weeks);
}
