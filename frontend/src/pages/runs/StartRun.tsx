import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useNavigate } from "react-router";

import { runs } from "../../api/endpoints";
import { keys } from "../../api/queries";
import type { Organization } from "../../api/types";
import { can } from "../../app/hooks";
import { Button } from "../../components/Button";
import { ConfirmDialog } from "../../components/Dialog";
import { Notice } from "../../components/Feedback";
import { TextField } from "../../components/Field";
import { ApiError } from "../../api/client";
import { formatInteger } from "../../lib/format";

/** Which runs use up the monthly quota, as the server counts them (services/runs.py). */
export const QUOTA_RULE =
  "Every run started in the calendar month (UTC) counts, including failed and cancelled runs.";

/** A plan limit stops the run: say which, and where the plan can be changed. */
function PlanLimitNotice({ org, title, children }: { org: Organization; title: string; children: string }) {
  return (
    <Notice tone="warning" title={title}>
      <p>
        {children}{" "}
        {can(org, "manage_billing") ? (
          <Link to={`/o/${encodeURIComponent(org.slug)}/settings/billing`}>
            Change the plan in billing settings.
          </Link>
        ) : (
          "Ask an owner to change the plan."
        )}
      </p>
    </Notice>
  );
}

function toNumber(value: string): number | null {
  const parsed = Number(value.trim());
  return value.trim() && Number.isFinite(parsed) ? parsed : null;
}

export function horizonProblem(value: string): string | null {
  const n = toNumber(value);
  if (n === null || !Number.isInteger(n) || n < 4 || n > 26)
    return "Enter a whole number of weeks from 4 to 26.";
  return null;
}

export function serviceLevelProblem(value: string): string | null {
  const n = toNumber(value);
  if (n === null || n < 50 || n > 99.9) return "Enter a percentage from 50 to 99.9.";
  return null;
}

export function StartRunButton({ org }: { org: Organization }) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [open, setOpen] = useState(false);
  const [horizon, setHorizon] = useState(String(org.forecast_horizon_weeks));
  const [level, setLevel] = useState(String(Math.round(org.default_service_level * 1000) / 10));
  const [errors, setErrors] = useState<Record<string, string | null>>({});

  const start = useMutation({
    mutationFn: () =>
      runs.start(org.slug, {
        horizon_weeks: Number(horizon),
        service_level: Math.round(Number(level) * 10) / 1000,
      }),
    onSuccess: async (run) => {
      setOpen(false);
      await queryClient.invalidateQueries({ queryKey: keys.runs(org.slug) });
      await queryClient.invalidateQueries({ queryKey: keys.org(org.slug) });
      void navigate(`/o/${encodeURIComponent(org.slug)}/runs/${run.id}`);
    },
    onError: (error) => {
      if (error instanceof ApiError) {
        const fields = error.fieldErrors;
        setErrors({ horizon: fields.horizon_weeks ?? null, level: fields.service_level ?? null });
      }
    },
  });

  const confirm = () => {
    const found = { horizon: horizonProblem(horizon), level: serviceLevelProblem(level) };
    setErrors(found);
    if (!found.horizon && !found.level) start.mutate();
  };

  const runsLeft = org.limits.runs_per_month - org.usage.runs_this_month;
  const limitError =
    start.error instanceof ApiError && start.error.code === "plan_limit" ? start.error : null;

  return (
    <>
      <Button
        variant="primary"
        onClick={() => {
          start.reset();
          setErrors({});
          setOpen(true);
        }}
      >
        Start a forecast
      </Button>
      <ConfirmDialog
        open={open}
        title="Start a forecast run"
        confirmLabel="Start forecast"
        pendingLabel="Starting…"
        pending={start.isPending}
        error={errors.horizon || errors.level || limitError ? null : start.error}
        onConfirm={confirm}
        onClose={() => setOpen(false)}
      >
        <p className="muted">
          The run backtests the models on your history, forecasts every active SKU and sizes orders. It takes
          a few minutes for a few thousand SKUs.{" "}
          {runsLeft > 0
            ? `${formatInteger(runsLeft)} of ${formatInteger(org.limits.runs_per_month)} runs left this month. ${QUOTA_RULE}`
            : ""}
        </p>
        {limitError ? (
          <PlanLimitNotice org={org} title="The plan's limit is reached">
            {limitError.message}
          </PlanLimitNotice>
        ) : runsLeft <= 0 ? (
          <PlanLimitNotice org={org} title="No forecast runs left this month">
            {`All ${formatInteger(org.limits.runs_per_month)} runs of this month are used, so a new run will be refused until the 1st. ${QUOTA_RULE}`}
          </PlanLimitNotice>
        ) : null}
        <TextField
          label="Forecast horizon, weeks"
          inputMode="numeric"
          value={horizon}
          error={errors.horizon}
          help="Must cover the longest lead time plus review period."
          onChange={(event) => setHorizon(event.target.value)}
        />
        <TextField
          label="Service level, %"
          inputMode="decimal"
          value={level}
          error={errors.level}
          help="Share of order cycles that should end without running out. SKUs with their own level keep it."
          onChange={(event) => setLevel(event.target.value)}
        />
      </ConfirmDialog>
    </>
  );
}
