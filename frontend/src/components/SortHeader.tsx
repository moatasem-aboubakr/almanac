import type { ReactNode } from "react";

import { cx } from "../lib/cx";

interface SortHeaderProps {
  label: ReactNode;
  /** The direction this column sorts in when selected. */
  direction: "ascending" | "descending";
  active: boolean;
  onSort: () => void;
  numeric?: boolean;
}

/** A column header that sorts the table; the active column carries aria-sort. */
export function SortHeader({ label, direction, active, onSort, numeric = false }: SortHeaderProps) {
  return (
    <th scope="col" className={cx(numeric && "num")} aria-sort={active ? direction : undefined}>
      <button type="button" className="sort-button" onClick={onSort}>
        {label}
        <span className="sort-button__indicator" aria-hidden="true">
          {active ? (direction === "ascending" ? "▲" : "▼") : ""}
        </span>
      </button>
    </th>
  );
}
