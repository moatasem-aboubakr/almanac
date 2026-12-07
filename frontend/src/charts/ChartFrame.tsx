import {
  useCallback,
  useEffect,
  useId,
  useRef,
  useState,
  type KeyboardEvent,
  type PointerEvent,
  type ReactNode,
  type RefObject,
} from "react";

import { Button } from "../components/Button";
import { nearestIndex, type Margin, type Tick } from "./model";

const DEFAULT_WIDTH = 720;

/** Width of the element in CSS pixels, kept current as the layout changes. */
export function useElementWidth<T extends HTMLElement>(): [RefObject<T | null>, number] {
  const ref = useRef<T>(null);
  const [width, setWidth] = useState(DEFAULT_WIDTH);
  useEffect(() => {
    const element = ref.current;
    if (!element || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver((entries) => {
      const next = entries[0]?.contentRect.width;
      if (next && next > 0) setWidth(Math.round(next));
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, []);
  return [ref, width];
}

/**
 * Keyboard and pointer cursor over a series of x positions: arrow keys, Home and End move between points,
 * the pointer snaps to the nearest one, Escape clears.
 */
export function useCursor(xs: number[], offsetLeft: number) {
  const [index, setIndex] = useState<number | null>(null);
  const count = xs.length;

  const onKeyDown = useCallback(
    (event: KeyboardEvent) => {
      if (count === 0) return;
      const last = count - 1;
      const moves: Record<string, (current: number | null) => number | null> = {
        ArrowRight: (c) => (c === null ? 0 : Math.min(last, c + 1)),
        ArrowLeft: (c) => (c === null ? last : Math.max(0, c - 1)),
        Home: () => 0,
        End: () => last,
        Escape: () => null,
      };
      const move = moves[event.key];
      if (!move) return;
      event.preventDefault();
      setIndex(move);
    },
    [count],
  );

  const onPointerMove = useCallback(
    (event: PointerEvent<SVGSVGElement>) => {
      if (count === 0) return;
      const box = event.currentTarget.getBoundingClientRect();
      setIndex(nearestIndex(xs, event.clientX - box.left - offsetLeft));
    },
    [count, xs, offsetLeft],
  );

  const clear = useCallback(() => setIndex(null), []);
  const active = index !== null && index < count ? index : null;
  return { index: active, onKeyDown, onPointerMove, onPointerLeave: clear, onBlur: clear };
}

export function XAxis({ ticks, height, width }: { ticks: Tick[]; height: number; width: number }) {
  return (
    <g className="chart__axis" transform={`translate(0,${height})`} aria-hidden="true">
      <line x1={0} x2={width} y1={0} y2={0} />
      {ticks.map((tick) => (
        <g key={tick.value} transform={`translate(${tick.position},0)`}>
          <line y1={0} y2={4} />
          <text y={16} textAnchor="middle">
            {tick.label}
          </text>
        </g>
      ))}
    </g>
  );
}

export function YAxis({ ticks, width, label }: { ticks: Tick[]; width: number; label: string }) {
  return (
    <g aria-hidden="true">
      <g className="chart__grid">
        {ticks.map((tick) => (
          <line key={tick.value} x1={0} x2={width} y1={tick.position} y2={tick.position} />
        ))}
      </g>
      <g className="chart__axis">
        {ticks.map((tick) => (
          <text key={tick.value} x={-8} y={tick.position} dy="0.32em" textAnchor="end">
            {tick.label}
          </text>
        ))}
        <text x={0} y={-12} textAnchor="start">
          {label}
        </text>
      </g>
    </g>
  );
}

export function Tooltip({
  x,
  y,
  width,
  margin,
  children,
}: {
  x: number;
  y: number;
  width: number;
  margin: Margin;
  children: ReactNode;
}) {
  const left = margin.left + x;
  const flip = left > width * 0.6;
  return (
    <div
      className="chart__tooltip"
      style={{
        left: flip ? undefined : left + 12,
        right: flip ? width - left + 12 : undefined,
        top: Math.max(0, margin.top + y - 24),
      }}
    >
      {children}
    </div>
  );
}

interface ChartFrameProps {
  title: string;
  description?: ReactNode;
  legend?: ReactNode;
  /** The chart itself; receives the id of the hint describing keyboard use. */
  children: (hintId: string) => ReactNode;
  table: ReactNode;
  /** Text read out as the keyboard cursor moves. */
  announcement: string;
  actions?: ReactNode;
}

/** A chart with its title, legend, keyboard hint and an equivalent data table behind a toggle. */
export function ChartFrame({
  title,
  description,
  legend,
  children,
  table,
  announcement,
  actions,
}: ChartFrameProps) {
  const [showTable, setShowTable] = useState(false);
  const hintId = useId();
  const tableId = useId();
  return (
    <figure className="chart">
      <div className="chart__header">
        <div className="stack stack--sm">
          <figcaption className="panel__title">{title}</figcaption>
          {description ? <p className="small muted">{description}</p> : null}
        </div>
        <div className="row">
          {actions}
          <Button
            small
            aria-expanded={showTable}
            aria-controls={tableId}
            onClick={() => setShowTable((v) => !v)}
          >
            {showTable ? "Show as chart" : "Show as table"}
          </Button>
        </div>
      </div>
      <div hidden={showTable}>
        {legend}
        <p id={hintId} className="visually-hidden">
          Use the left and right arrow keys to read the values week by week.
        </p>
        {children(hintId)}
        <p className="visually-hidden" aria-live="polite">
          {announcement}
        </p>
      </div>
      <div id={tableId} hidden={!showTable} className="table-wrap table-wrap--tall">
        {showTable ? table : null}
      </div>
    </figure>
  );
}
