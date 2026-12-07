import type { ReactNode } from "react";

import { ApiError } from "../api/client";
import { errorMessage, requestId } from "../lib/errors";
import { Button } from "./Button";

export function RequestId({ error }: { error: unknown }) {
  const id = requestId(error);
  if (!id) return null;
  return (
    <p className="alert__meta">
      Request ID <code>{id}</code>
    </p>
  );
}

/** A form-level error, announced as soon as it appears. */
export function FormError({ error, title }: { error: unknown; title?: string }) {
  if (!error) return null;
  return (
    <div className="alert alert--error" role="alert">
      {title ? <p className="alert__title">{title}</p> : null}
      <p>{typeof error === "string" ? error : errorMessage(error)}</p>
      {typeof error === "string" ? null : <RequestId error={error} />}
    </div>
  );
}

const QUERY_ERROR_TITLES: Partial<Record<ApiError["code"], string>> = {
  not_found: "Not found",
  forbidden: "You do not have access to this",
  network_error: "Connection problem",
  unavailable: "Almanac is temporarily unavailable",
};

/** A failed load, with a way to try again. */
export function QueryError({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  const title = (error instanceof ApiError && QUERY_ERROR_TITLES[error.code]) || "This could not be loaded";
  return (
    <div className="alert alert--error" role="alert">
      <p className="alert__title">{title}</p>
      <p>{errorMessage(error)}</p>
      <RequestId error={error} />
      {onRetry ? (
        <div className="form-actions">
          <Button small onClick={onRetry}>
            Try again
          </Button>
        </div>
      ) : null}
    </div>
  );
}

export function Notice({
  tone = "info",
  title,
  children,
}: {
  tone?: "info" | "warning" | "success" | "error";
  title?: string;
  children: ReactNode;
}) {
  return (
    <div className={`alert alert--${tone}`}>
      {title ? <p className="alert__title">{title}</p> : null}
      {children}
    </div>
  );
}

export function EmptyState({ children, action }: { children: ReactNode; action?: ReactNode }) {
  return (
    <div className="empty">
      <p className="empty__message">{children}</p>
      {action}
    </div>
  );
}

export function Spinner({ label }: { label: string }) {
  return (
    <span className="spinner" role="status">
      {label}
    </span>
  );
}

export function SkeletonRows({ rows = 5, label = "Loading" }: { rows?: number; label?: string }) {
  return (
    <div className="skeleton-rows" role="status">
      <span className="visually-hidden">{label}</span>
      {Array.from({ length: rows }, (_, index) => (
        <span key={index} className="skeleton" aria-hidden="true" />
      ))}
    </div>
  );
}

export function SkeletonBlock({ label = "Loading" }: { label?: string }) {
  return (
    <div role="status">
      <span className="visually-hidden">{label}</span>
      <span className="skeleton skeleton--block" aria-hidden="true" />
    </div>
  );
}
