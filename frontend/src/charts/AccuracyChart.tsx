import { useMemo } from "react";

import { formatNumber, formatPercent, formatWeek } from "../lib/format";
import { ChartFrame, Tooltip, XAxis, YAxis, useCursor, useElementWidth } from "./ChartFrame";
import { buildAccuracyModel, innerHeight, innerWidth, type AccuracyInput } from "./model";

const HEIGHT = 260;
const MARGIN = { top: 28, right: 16, bottom: 28, left: 52 };

function gap(row: AccuracyInput): string {
  if (row.forecast === 0) return "–";
  return formatPercent((row.actual - row.forecast) / row.forecast);
}

export function AccuracyChart({
  rows,
  title,
  description,
}: {
  rows: AccuracyInput[];
  title: string;
  description?: string;
}) {
  const [ref, width] = useElementWidth<HTMLDivElement>();
  const frame = { width, height: HEIGHT, margin: MARGIN };
  const model = useMemo(
    () => buildAccuracyModel(rows, { width, height: HEIGHT, margin: MARGIN }),
    [rows, width],
  );
  const xs = useMemo(() => model.points.map((p) => p.x), [model]);
  const cursor = useCursor(xs, MARGIN.left);
  const active = cursor.index === null ? null : (model.points[cursor.index] ?? null);
  const plotWidth = innerWidth(frame);
  const plotHeight = innerHeight(frame);
  const totalActual = rows.reduce((sum, r) => sum + r.actual, 0);
  const totalForecast = rows.reduce((sum, r) => sum + r.forecast, 0);
  const summary =
    rows.length > 0
      ? `Line chart of ${rows.length} observed weeks: total sales ${formatNumber(totalActual, 0)} units against a forecast of ${formatNumber(totalForecast, 0)} units.`
      : "Line chart with no observed weeks.";

  const legend = (
    <ul className="legend" aria-hidden="true">
      <li className="legend__item">
        <span className="legend__swatch legend__swatch--actual" />
        Actual sales
      </li>
      <li className="legend__item">
        <span className="legend__swatch legend__swatch--line legend__swatch--median" />
        Forecast
      </li>
      {model.bandPath ? (
        <li className="legend__item">
          <span className="legend__swatch legend__swatch--band-90" />
          90% range
        </li>
      ) : null}
    </ul>
  );

  const table = (
    <table className="table">
      <caption>{title}: weekly totals in units</caption>
      <thead>
        <tr>
          <th scope="col">Week</th>
          <th scope="col" className="num">
            Actual
          </th>
          <th scope="col" className="num">
            Forecast
          </th>
          <th scope="col" className="num">
            Difference
          </th>
        </tr>
      </thead>
      <tbody>
        {rows.map((r) => (
          <tr key={r.period}>
            <th scope="row">{r.period}</th>
            <td className="num">{formatNumber(r.actual)}</td>
            <td className="num">{formatNumber(r.forecast)}</td>
            <td className="num">{gap(r)}</td>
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
      announcement={
        active
          ? `${formatWeek(active.period)}: actual ${formatNumber(active.actual)}, forecast ${formatNumber(active.forecast)}`
          : ""
      }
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
              <YAxis ticks={model.yTicks} width={plotWidth} label="units per week" />
              <XAxis ticks={model.xTicks} height={plotHeight} width={plotWidth} />
              {model.bandPath ? <path className="chart__band-90" d={model.bandPath} /> : null}
              {model.forecastPath ? <path className="chart__median" d={model.forecastPath} /> : null}
              {model.actualPath ? <path className="chart__history" d={model.actualPath} /> : null}
              {model.points.map((p) => (
                <circle key={p.period} className="chart__actual" cx={p.x} cy={p.yActual} r={4} />
              ))}
              {active ? (
                <g>
                  <line className="chart__cursor" x1={active.x} x2={active.x} y1={0} y2={plotHeight} />
                  <circle className="chart__focus-dot" cx={active.x} cy={active.yForecast} r={4} />
                </g>
              ) : null}
            </g>
          </svg>
          {active ? (
            <Tooltip x={active.x} y={active.yActual} width={width} margin={MARGIN}>
              <p className="chart__tooltip-title">{formatWeek(active.period)}</p>
              <p>Actual {formatNumber(active.actual)}</p>
              <p>Forecast {formatNumber(active.forecast)}</p>
              <p>Difference {gap(active)}</p>
            </Tooltip>
          ) : null}
        </div>
      )}
    </ChartFrame>
  );
}
