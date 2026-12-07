import { useMemo } from "react";

import { formatNumber, formatWeek } from "../lib/format";
import { ChartFrame, Tooltip, XAxis, YAxis, useCursor, useElementWidth } from "./ChartFrame";
import {
  buildFanModel,
  innerHeight,
  innerWidth,
  type FanCursorPoint,
  type FanInput,
  type Frame,
} from "./model";

const HEIGHT = 300;
const MARGIN = { top: 28, right: 16, bottom: 28, left: 52 };

function range(lo: number | null, hi: number | null): string {
  return lo === null || hi === null ? "–" : `${formatNumber(lo)}–${formatNumber(hi)}`;
}

const MEDIAN_LABEL = "Forecast median";

const lower = (label: string) => label.charAt(0).toLowerCase() + label.slice(1);

function describePoint(point: FanCursorPoint, unit: string, lineLabel: string): string {
  const parts = [formatWeek(point.period)];
  if (point.history) {
    parts.push(
      `sold ${formatNumber(point.history.y)} ${unit}${point.history.stockout ? ", out of stock part of the week" : ""}`,
    );
  }
  if (point.forecast) {
    parts.push(`${lower(lineLabel)} ${formatNumber(point.forecast.median)} ${unit}`);
    if (point.forecast.lo90 !== null)
      parts.push(`90% range ${range(point.forecast.lo90, point.forecast.hi90)}`);
  }
  if (point.actual !== null) parts.push(`actual ${formatNumber(point.actual)} ${unit}`);
  return parts.join(", ");
}

/** A plain-language summary of the whole chart, for its accessible name. */
export function summarizeFan(input: FanInput, unit: string, lineLabel = MEDIAN_LABEL): string {
  const weeks = input.history.length;
  const forecast = input.forecast;
  const parts: string[] = [];
  if (weeks > 0) parts.push(`${weeks} weeks of sales history`);
  if (forecast.length > 0) {
    const total = forecast.reduce((sum, p) => sum + p.median, 0);
    const first = forecast[0];
    const last = forecast[forecast.length - 1];
    parts.push(
      `a ${forecast.length}-week forecast whose line (${lower(lineLabel)}) averages ${formatNumber(total / forecast.length)} ${unit} a week`,
    );
    if (first && last && first.lo90 !== null && last.hi90 !== null) {
      parts.push(
        `the 90% range runs from ${range(first.lo90, first.hi90)} in the first week to ${range(last.lo90, last.hi90)} in the last`,
      );
    }
  }
  return parts.length ? `Fan chart: ${parts.join("; ")}.` : "Fan chart with no data.";
}

interface FanChartProps {
  title: string;
  description?: string;
  input: FanInput;
  unit?: string;
  /** What the forecast line shows; the line is drawn from each point's `median`. */
  lineLabel?: string;
}

export function FanChart({
  title,
  description,
  input,
  unit = "units",
  lineLabel = MEDIAN_LABEL,
}: FanChartProps) {
  const [ref, width] = useElementWidth<HTMLDivElement>();
  const frame: Frame = { width, height: HEIGHT, margin: MARGIN };
  const model = useMemo(
    () => buildFanModel(input, { width, height: HEIGHT, margin: MARGIN }),
    [input, width],
  );
  const xs = useMemo(() => model.points.map((p) => p.x), [model]);
  const cursor = useCursor(xs, MARGIN.left);
  const active = cursor.index === null ? null : (model.points[cursor.index] ?? null);
  const plotWidth = innerWidth(frame);
  const plotHeight = innerHeight(frame);
  const hasBands = model.band90Path !== null || model.band50Path !== null;

  const legend = (
    <ul className="legend" aria-hidden="true">
      {model.historyPath ? (
        <li className="legend__item">
          <span className="legend__swatch legend__swatch--line legend__swatch--history" />
          Sales history
        </li>
      ) : null}
      {model.medianPath ? (
        <li className="legend__item">
          <span className="legend__swatch legend__swatch--line legend__swatch--median" />
          {lineLabel}
        </li>
      ) : null}
      {model.band50Path ? (
        <li className="legend__item">
          <span className="legend__swatch legend__swatch--band-50" />
          50% range
        </li>
      ) : null}
      {model.band90Path ? (
        <li className="legend__item">
          <span className="legend__swatch legend__swatch--band-90" />
          90% range
        </li>
      ) : null}
      {model.actuals.length ? (
        <li className="legend__item">
          <span className="legend__swatch legend__swatch--actual" />
          Sales since the forecast
        </li>
      ) : null}
    </ul>
  );

  const table = (
    <table className="table">
      <caption>
        {title}: weekly values in {unit}
      </caption>
      <thead>
        <tr>
          <th scope="col">Week</th>
          <th scope="col" className="num">
            Sold
          </th>
          <th scope="col" className="num">
            {lineLabel}
          </th>
          {hasBands ? (
            <>
              <th scope="col" className="num">
                50% range
              </th>
              <th scope="col" className="num">
                90% range
              </th>
            </>
          ) : null}
        </tr>
      </thead>
      <tbody>
        {model.points.map((p) => (
          <tr key={p.period}>
            <th scope="row">{p.period}</th>
            <td className="num">
              {p.history ? formatNumber(p.history.y) : p.actual !== null ? formatNumber(p.actual) : "–"}
              {p.history?.stockout ? " (stockout)" : ""}
            </td>
            <td className="num">{p.forecast ? formatNumber(p.forecast.median) : "–"}</td>
            {hasBands ? (
              <>
                <td className="num">{p.forecast ? range(p.forecast.lo50, p.forecast.hi50) : "–"}</td>
                <td className="num">{p.forecast ? range(p.forecast.lo90, p.forecast.hi90) : "–"}</td>
              </>
            ) : null}
          </tr>
        ))}
      </tbody>
    </table>
  );

  return (
    <ChartFrame
      title={title}
      description={description}
      legend={legend}
      table={table}
      announcement={active ? describePoint(active, unit, lineLabel) : ""}
    >
      {(hintId) => (
        <div className="chart__canvas" ref={ref}>
          <svg
            className="chart__svg"
            width={width}
            height={HEIGHT}
            viewBox={`0 0 ${width} ${HEIGHT}`}
            role="img"
            aria-label={summarizeFan(input, unit, lineLabel)}
            aria-describedby={hintId}
            tabIndex={0}
            onKeyDown={cursor.onKeyDown}
            onPointerMove={cursor.onPointerMove}
            onPointerLeave={cursor.onPointerLeave}
            onBlur={cursor.onBlur}
          >
            <g transform={`translate(${MARGIN.left},${MARGIN.top})`}>
              <YAxis ticks={model.yTicks} width={plotWidth} label={`${unit} per week`} />
              <XAxis ticks={model.xTicks} height={plotHeight} width={plotWidth} />
              {model.band90Path ? <path className="chart__band-90" d={model.band90Path} /> : null}
              {model.band50Path ? <path className="chart__band-50" d={model.band50Path} /> : null}
              {model.originX !== null ? (
                <g>
                  <line
                    className="chart__origin"
                    x1={model.originX}
                    x2={model.originX}
                    y1={0}
                    y2={plotHeight}
                  />
                  <text className="chart__origin-label" x={model.originX + 4} y={10}>
                    Forecast starts
                  </text>
                </g>
              ) : null}
              {model.historyPath ? <path className="chart__history" d={model.historyPath} /> : null}
              {model.medianPath ? <path className="chart__median" d={model.medianPath} /> : null}
              {model.stockouts.map((p) => (
                <rect
                  key={p.period}
                  className="chart__stockout"
                  x={p.cx - 3}
                  y={plotHeight + 2}
                  width={6}
                  height={3}
                />
              ))}
              {model.actuals.map((p) => (
                <circle key={p.period} className="chart__actual" cx={p.cx} cy={p.cy} r={4} />
              ))}
              {active ? (
                <g>
                  <line className="chart__cursor" x1={active.x} x2={active.x} y1={0} y2={plotHeight} />
                  <circle className="chart__focus-dot" cx={active.x} cy={active.y} r={4} />
                </g>
              ) : null}
            </g>
          </svg>
          {active ? (
            <Tooltip x={active.x} y={active.y} width={width} margin={MARGIN}>
              <p className="chart__tooltip-title">{formatWeek(active.period)}</p>
              {active.history ? (
                <p>
                  Sold {formatNumber(active.history.y)} {unit}
                  {active.history.stockout ? " (out of stock part of the week)" : ""}
                </p>
              ) : null}
              {active.forecast ? (
                <>
                  <p>
                    {lineLabel} {formatNumber(active.forecast.median)}
                  </p>
                  {active.forecast.lo50 !== null ? (
                    <p>50% range {range(active.forecast.lo50, active.forecast.hi50)}</p>
                  ) : null}
                  {active.forecast.lo90 !== null ? (
                    <p>90% range {range(active.forecast.lo90, active.forecast.hi90)}</p>
                  ) : null}
                </>
              ) : null}
              {active.actual !== null ? <p>Actual {formatNumber(active.actual)}</p> : null}
            </Tooltip>
          ) : null}
        </div>
      )}
    </ChartFrame>
  );
}
