import { formatInteger } from "../lib/format";
import { Button } from "./Button";

interface PaginationProps {
  page: number;
  pageSize: number;
  total: number;
  onPage: (page: number) => void;
  noun?: string;
}

export function Pagination({ page, pageSize, total, onPage, noun = "rows" }: PaginationProps) {
  const pages = Math.max(1, Math.ceil(total / pageSize));
  if (total === 0) return null;
  const first = (page - 1) * pageSize + 1;
  const last = Math.min(total, page * pageSize);
  return (
    <nav className="pagination" aria-label="Pagination">
      <span>
        {formatInteger(first)}–{formatInteger(last)} of {formatInteger(total)} {noun}
      </span>
      {pages > 1 ? (
        <span className="row">
          <Button small disabled={page <= 1} onClick={() => onPage(page - 1)}>
            Previous
          </Button>
          <span>
            Page {formatInteger(page)} of {formatInteger(pages)}
          </span>
          <Button small disabled={page >= pages} onClick={() => onPage(page + 1)}>
            Next
          </Button>
        </span>
      ) : null}
    </nav>
  );
}
