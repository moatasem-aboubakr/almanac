import type { RunStatus, UploadStatus } from "../api/types";
import { formatPercent } from "../lib/format";

const LABELS: Record<RunStatus | UploadStatus, string> = {
  queued: "Queued",
  running: "Running",
  succeeded: "Succeeded",
  failed: "Failed",
  cancelled: "Cancelled",
  pending: "Queued",
  processing: "Checking",
  completed: "Loaded",
};

export function StatusLabel({ status }: { status: RunStatus | UploadStatus }) {
  return <span className={`status status--${status}`}>{LABELS[status]}</span>;
}

const STAGE_LABELS: Record<string, string> = {
  queued: "Waiting for a worker",
  "loading data": "Loading sales and catalogue",
  snapshot: "Saving an input snapshot",
  validate: "Checking the data",
  classify: "Classifying demand patterns",
  backtest: "Backtesting models",
  fit: "Fitting models",
  calibrate: "Calibrating ranges",
  report: "Writing the report",
  "sizing orders": "Sizing orders",
  saving: "Saving results",
  done: "Done",
  "waiting to retry": "Waiting to retry after a worker problem",
};

export function stageLabel(stage: string | null): string {
  if (!stage) return "Starting";
  return STAGE_LABELS[stage] ?? stage.charAt(0).toUpperCase() + stage.slice(1).replace(/_/g, " ");
}

export function Progress({ value, stage }: { value: number; stage: string | null }) {
  const clamped = Math.min(1, Math.max(0, value));
  const label = `${stageLabel(stage)} · ${formatPercent(clamped)}`;
  return (
    <div className="progress">
      <div
        className="progress__bar"
        role="progressbar"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={Math.round(clamped * 100)}
        aria-valuetext={label}
        aria-label="Progress"
      >
        <div className="progress__fill" style={{ width: `${clamped * 100}%` }} />
      </div>
      <span className="progress__label">{label}</span>
    </div>
  );
}
