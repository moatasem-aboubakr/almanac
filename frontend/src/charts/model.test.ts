import { describe, expect, it } from "vitest";

import type { ForecastPoint } from "../api/types";
import { buildCalibrationModel, buildFanModel, fanPoints, nearestIndex, type Frame } from "./model";

const LEVELS = [0.05, 0.1, 0.25, 0.5, 0.75, 0.9, 0.95];
const FRAME: Frame = { width: 652, height: 300, margin: { top: 20, right: 20, bottom: 30, left: 52 } };
const PLOT_WIDTH = 580;
const PLOT_HEIGHT = 250;

function point(period: string, step: number, mean: number, spread: number): ForecastPoint {
  return {
    period,
    step,
    mean,
    quantiles: [
      mean - 2 * spread,
      mean - 1.5 * spread,
      mean - spread,
      mean,
      mean + spread,
      mean + 1.5 * spread,
      mean + 2 * spread,
    ],
  };
}

const history = [
  { period: "2026-01-05", y: 10, stockout: false },
  { period: "2026-01-12", y: 14, stockout: true },
  { period: "2026-01-19", y: 12, stockout: false },
  { period: "2026-01-26", y: 30, stockout: false },
];
const forecast = fanPoints(LEVELS, [point("2026-01-26", 1, 20, 5), point("2026-02-02", 2, 22, 10)]);

describe("fanPoints", () => {
  it("reads the median and the 50% and 90% bounds from the quantile levels", () => {
    expect(forecast[0]).toEqual({
      period: "2026-01-26",
      mean: 20,
      median: 20,
      lo50: 15,
      hi50: 25,
      lo90: 10,
      hi90: 30,
    });
  });

  it("leaves bands out when their quantiles are missing and falls back to the mean for the median", () => {
    const [only] = fanPoints([0.1, 0.9], [{ period: "2026-02-02", step: 1, mean: 7, quantiles: [2, 12] }]);
    expect(only).toMatchObject({ median: 7, lo50: null, hi50: null, lo90: null, hi90: null });
  });
});

describe("buildFanModel", () => {
  const model = buildFanModel({ history, forecast, actuals: [{ period: "2026-02-02", y: 40 }] }, FRAME);

  it("spans the time axis from the first history week to the last forecast week", () => {
    expect(model.x(new Date("2026-01-05T00:00:00Z"))).toBe(0);
    expect(model.x(new Date("2026-02-02T00:00:00Z"))).toBe(PLOT_WIDTH);
  });

  it("starts the value axis at zero and fits the highest of history, bands and actuals", () => {
    const [low, high] = model.y.domain();
    expect(low).toBe(0);
    expect(high).toBeGreaterThanOrEqual(42);
    expect(model.y(0)).toBe(PLOT_HEIGHT);
  });

  it("stops the history line at the forecast origin, the week before the first forecast week", () => {
    expect(model.origin).toBe("2026-01-19");
    expect(model.originX).toBeCloseTo(model.x(new Date("2026-01-19T00:00:00Z")));
    const historyPoints = model.points.filter((p) => p.history !== null).map((p) => p.period);
    expect(historyPoints).toEqual(["2026-01-05", "2026-01-12", "2026-01-19"]);
    expect(model.historyPath?.match(/[ML]/g)).toHaveLength(3);
  });

  it("draws both bands with the 90% band enclosing the 50% band", () => {
    expect(model.band50Path).toMatch(/^M/);
    expect(model.band90Path).toMatch(/^M/);
    const top90 = model.y(30);
    const top50 = model.y(25);
    expect(top90).toBeLessThan(top50);
    expect(model.band90Path).toContain(String(Math.round(top90 * 1000) / 1000).slice(0, 5));
  });

  it("marks stockout weeks and places sales since the forecast", () => {
    expect(model.stockouts.map((s) => s.period)).toEqual(["2026-01-12"]);
    expect(model.actuals[0]).toMatchObject({ period: "2026-02-02", cx: PLOT_WIDTH, cy: model.y(40) });
    expect(model.points.find((p) => p.period === "2026-02-02")?.actual).toBe(40);
  });

  it("produces no bands or origin without a forecast", () => {
    const empty = buildFanModel({ history, forecast: [] }, FRAME);
    expect(empty.medianPath).toBeNull();
    expect(empty.band90Path).toBeNull();
    expect(empty.originX).toBeNull();
    expect(empty.historyPath).not.toBeNull();
  });
});

describe("buildCalibrationModel", () => {
  it("puts a perfectly calibrated point on the diagonal", () => {
    const model = buildCalibrationModel(
      [{ label: "90%", series: "interval", nominal: 0.9, observed: 0.9 }],
      FRAME,
    );
    const [p] = model.points;
    const { x1, y1, x2, y2 } = model.diagonal;
    const slope = (y2 - y1) / (x2 - x1);
    expect(p!.cy).toBeCloseTo(y1 + slope * (p!.cx - x1));
  });
});

describe("nearestIndex", () => {
  it("snaps to the closest x", () => {
    expect(nearestIndex([0, 10, 20, 30], 14)).toBe(1);
    expect(nearestIndex([0, 10, 20, 30], 26)).toBe(3);
    expect(nearestIndex([0, 10, 20, 30], -5)).toBe(0);
  });
});
