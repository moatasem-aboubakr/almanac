import { Fragment, useId, useState } from "react";
import { Link } from "react-router";

import type { Recommendation, RecommendationSort } from "../../api/types";
import { SortHeader } from "../../components/SortHeader";
import { demandClassLabel, formatCurrency, formatNumber } from "../../lib/format";
import { explain, riskLevel, riskText } from "../../lib/recommendation";

const COLUMNS = 9;

interface RecommendationTableProps {
  rows: Recommendation[];
  sort: RecommendationSort;
  onSort: (sort: RecommendationSort) => void;
  currency: string;
  skuHref: (code: string) => string;
}

export function Explanation({ rec }: { rec: Recommendation }) {
  const explanation = explain(rec);
  return (
    <div className="explain">
      <div className="stack stack--sm">
        <p>
          <strong>{explanation.headline}</strong>
        </p>
        <ul className="list-bullets stack stack--sm">
          {explanation.reasons.map((reason) => (
            <li key={reason}>{reason}</li>
          ))}
        </ul>
      </div>
      <div className="stack stack--sm">
        <table className="arithmetic">
          <caption className="visually-hidden">Arithmetic behind the order for {rec.sku}</caption>
          <tbody>
            {explanation.rows.map((row) => (
              <tr key={row.label} className={row.total ? "total" : undefined}>
                <td>{row.label}</td>
                <td className="num">{row.value}</td>
              </tr>
            ))}
          </tbody>
        </table>
        {explanation.stockAsOf ? <p className="small muted">{explanation.stockAsOf}</p> : null}
      </div>
    </div>
  );
}

/** Recommendations with server-side sorting; each row expands to show why its quantity was suggested. */
export function RecommendationTable({ rows, sort, onSort, currency, skuHref }: RecommendationTableProps) {
  const [expanded, setExpanded] = useState<ReadonlySet<string>>(new Set());
  // SKU codes come from customers' files and may hold spaces, which an id (and aria-controls) cannot.
  const idPrefix = useId();
  const toggle = (sku: string) =>
    setExpanded((current) => {
      const next = new Set(current);
      if (next.has(sku)) next.delete(sku);
      else next.add(sku);
      return next;
    });

  return (
    <table className="table table--sticky-first">
      <caption className="visually-hidden">
        Order recommendations. Select a column header to sort; expand a row to see why.
      </caption>
      <thead>
        <tr>
          <SortHeader
            label="SKU"
            direction="ascending"
            active={sort === "code"}
            onSort={() => onSort("code")}
          />
          <th scope="col">Name</th>
          <th scope="col">Demand</th>
          <th scope="col" className="num">
            Order
          </th>
          <SortHeader
            label="Order value"
            direction="descending"
            numeric
            active={sort === "value"}
            onSort={() => onSort("value")}
          />
          <th scope="col" className="num">
            Stock position
          </th>
          <th scope="col" className="num">
            Lead time
          </th>
          <SortHeader
            label="Risk without an order"
            direction="descending"
            active={sort === "urgency"}
            onSort={() => onSort("urgency")}
          />
          <th scope="col">
            <span className="visually-hidden">Explanation</span>
          </th>
        </tr>
      </thead>
      <tbody>
        {rows.map((rec, index) => {
          const open = expanded.has(rec.sku);
          const detailId = `${idPrefix}-why-${index}`;
          return (
            <Fragment key={rec.sku}>
              <tr className={open ? "is-expanded" : undefined}>
                <th scope="row">
                  <Link to={skuHref(rec.sku)}>{rec.sku}</Link>
                </th>
                <td>{rec.name ?? "–"}</td>
                <td>{demandClassLabel(rec.demand_class)}</td>
                <td className="num">{rec.order_qty > 0 ? `${formatNumber(rec.order_qty)} units` : "None"}</td>
                <td className="num">{formatCurrency(rec.order_value, currency)}</td>
                <td className="num">{formatNumber(rec.inventory_position)}</td>
                <td className="num">{rec.lead_time_weeks} wk</td>
                <td className={`risk--${riskLevel(rec.stockout_probability_without_order)}`}>
                  {riskText(rec.stockout_probability_without_order)}
                </td>
                <td>
                  <button
                    type="button"
                    className="expand-button"
                    aria-expanded={open}
                    aria-controls={detailId}
                    onClick={() => toggle(rec.sku)}
                  >
                    {open ? "Hide" : "Why?"}
                    <span className="visually-hidden"> the order for {rec.sku}</span>
                  </button>
                </td>
              </tr>
              {open ? (
                <tr className="detail-row" id={detailId}>
                  <td colSpan={COLUMNS}>
                    <Explanation rec={rec} />
                  </td>
                </tr>
              ) : null}
            </Fragment>
          );
        })}
      </tbody>
    </table>
  );
}
