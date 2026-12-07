import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useNavigate } from "react-router";

import { runs } from "../../api/endpoints";
import { keys } from "../../api/queries";
import type { Organization } from "../../api/types";
import { Button } from "../../components/Button";
import { ConfirmDialog } from "../../components/Dialog";
import { TextField } from "../../components/Field";
import { ApiError } from "../../api/client";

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
        error={errors.horizon || errors.level ? null : start.error}
        onConfirm={confirm}
        onClose={() => setOpen(false)}
      >
        <p className="muted">
          The run backtests the models on your history, forecasts every active SKU and sizes orders. It takes
          a few minutes for a few thousand SKUs.{" "}
          {runsLeft > 0 ? `${runsLeft} of ${org.limits.runs_per_month} runs left this month.` : ""}
        </p>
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
