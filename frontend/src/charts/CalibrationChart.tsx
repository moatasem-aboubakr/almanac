import { useMemo } from "react";

import { formatPercent } from "../lib/format";
import { ChartFrame, Tooltip, useCursor, useElementWidth } from "./ChartFrame";
import { buildCalibrationModel, type CalibrationPoint } from "./model";

const HEIGHT = 300;
const MARGIN = { top: 24, right: 24, bottom: 40, left: 52 };

function describe(point: CalibrationPoint): string {
  const what = point.series === "interval" ? `${point.label} interval` : `${point.label} quantile`;
  return `${what}: nominal ${formatPercent(point.nominal)}, observed ${formatPercent(point.observed, 1)}`;
}

export function CalibrationChart({
  points,
  description,
}: {
  points: CalibrationPoint[];
  description?: string;
}) {
  const [ref, width] = useElementWidth<HTMLDivElement>();
  const model = useMemo(
    () => buildCalibrationModel(points, { width, height: HEIGHT, margin: MARGIN }),
    [points, width],
  );
  const ordered = useMemo(() => [...model.points].sort((a, b) => a.cx - b.cx), [model]);
  const xs = useMemo(() => ordered.map((p) => p.cx), [ordered]);
  const cursor = useCursor(xs, MARGIN.left);
  const active = cursor.index === null ? null : (ordered[cursor.index] ?? null);
  const worst = points.reduce<CalibrationPoint | null>(
    (acc, p) =>
      acc === null || Math.abs(p.observed - p.nominal) > Math.abs(acc.observed - acc.nominal) ? p : acc,
    null,
  );
  const summary = worst
    ? `Calibration chart of ${points.length} points. The largest gap is the ${describe(worst)}.`
    : "Calibration chart with no points.";
  const hasIntervals = points.some((p) => p.series === "interval");

  const legend = (
    <ul className="legend" aria-hidden="true">
      <li className="legend__item">
        <span className="legend__swatch legend__swatch--dot" />
        Quantile: share of weeks at or below it
      </li>
      {hasIntervals ? (
        <li className="legend__item">
          <span className="legend__swatch legend__swatch--square" />
          Interval: share of weeks inside it
        </li>
      ) : null}
      <li className="legend__item">
        <span className="legend__swatch legend__swatch--diagonal" />
        Perfect calibration
      </li>
    </ul>
  );

  const table = (
    <table className="table">
      <caption>Nominal against observed coverage</caption>
      <thead>
        <tr>
          <th scope="col">Level</th>
          <th scope="col" className="num">
            Nominal
          </th>
          <th scope="col" className="num">
            Observed
          </th>
          <th scope="col" className="num">
            Gap
          </th>
        </tr>
      </thead>
      <tbody>
        {points.map((p) => (
          <tr key={`${p.series}-${p.label}`}>
            <th scope="row">
              {p.label} {p.series === "interval" ? "interval" : "quantile"}
            </th>
            <td className="num">{formatPercent(p.nominal)}</td>
            <td className="num">{formatPercent(p.observed, 1)}</td>
            <td className="num">{formatPercent(p.observed - p.nominal, 1)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );

  const size = model.size;
  return (
    <ChartFrame
      title="Calibration"
      description={description}
      legend={legend}
      table={table}
      announcement={active ? describe(active) : ""}
    >
      {(hintId) => (
        <div className="chart__canvas" ref={ref}>
          <svg
            className="chart__svg"
            width={width}
            height={HEIGHT}
            viewBox={`0 0 ${width} ${HEIGHT}`}
            role="img"
            aria-label={summary}
            aria-describedby={hintId}
            tabIndex={0}
            onKeyDown={cursor.onKeyDown}
            onPointerMove={cursor.onPointerMove}
            onPointerLeave={cursor.onPointerLeave}
            onBlur={cursor.onBlur}
          >
            <g transform={`translate(${MARGIN.left},${MARGIN.top})`}>
              <g aria-hidden="true">
                <g className="chart__grid">
                  {model.ticks.map((t) => (
                    <line
                      key={`h${t.value}`}
                      x1={0}
                      x2={size}
                      y1={size - t.position}
                      y2={size - t.position}
                    />
                  ))}
                  {model.ticks.map((t) => (
                    <line key={`v${t.value}`} x1={t.position} x2={t.position} y1={0} y2={size} />
                  ))}
                </g>
                <g className="chart__axis">
                  {model.ticks.map((t) => (
                    <text key={`y${t.value}`} x={-8} y={size - t.position} dy="0.32em" textAnchor="end">
                      {t.label}
                    </text>
                  ))}
                  {model.ticks.map((t) => (
                    <text key={`x${t.value}`} x={t.position} y={size + 16} textAnchor="middle">
                      {t.label}
                    </text>
                  ))}
                  <text x={size / 2} y={size + 34} textAnchor="middle">
                    Nominal
                  </text>
                  <text x={0} y={-10}>
                    Observed
                  </text>
                </g>
                <line className="chart__diagonal" {...model.diagonal} />
              </g>
              {model.points.map((p) =>
                p.series === "interval" ? (
                  <rect
                    key={`i${p.label}`}
                    className="chart__dot--alt"
                    x={p.cx - 4}
                    y={p.cy - 4}
                    width={8}
                    height={8}
                  />
                ) : (
                  <circle key={`q${p.label}`} className="chart__dot" cx={p.cx} cy={p.cy} r={4.5} />
                ),
              )}
              {active ? <circle className="chart__focus-ring" cx={active.cx} cy={active.cy} r={8} /> : null}
            </g>
          </svg>
          {active ? (
            <Tooltip x={active.cx} y={active.cy} width={width} margin={MARGIN}>
              <p className="chart__tooltip-title">
                {active.label} {active.series === "interval" ? "interval" : "quantile"}
              </p>
              <p>Nominal {formatPercent(active.nominal)}</p>
              <p>Observed {formatPercent(active.observed, 1)}</p>
            </Tooltip>
          ) : null}
        </div>
      )}
    </ChartFrame>
  );
}
