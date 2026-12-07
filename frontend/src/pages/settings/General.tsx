import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState, type SubmitEvent } from "react";

import { ApiError } from "../../api/client";
import { orgs } from "../../api/endpoints";
import { keys } from "../../api/queries";
import type { Organization } from "../../api/types";
import { can, useOrg } from "../../app/hooks";
import { Button } from "../../components/Button";
import { FormError, Notice } from "../../components/Feedback";
import { TextField } from "../../components/Field";
import { useDocumentTitle } from "../../components/PageHeader";
import { useNotify } from "../../components/Toasts";
import { useFieldErrors } from "../../lib/useFieldErrors";

function integerIn(value: string, min: number, max: number, unit: string): string | null {
  const n = Number(value);
  if (!value.trim() || !Number.isInteger(n) || n < min || n > max)
    return `Enter a whole number of ${unit} from ${min} to ${max}.`;
  return null;
}

interface Draft {
  name: string;
  service: string;
  lead: string;
  review: string;
  horizon: string;
  currency: string;
}

function draftOf(org: Organization): Draft {
  return {
    name: org.name,
    service: String(Math.round(org.default_service_level * 1000) / 10),
    lead: String(org.default_lead_time_weeks),
    review: String(org.default_review_period_weeks),
    horizon: String(org.forecast_horizon_weeks),
    currency: org.currency,
  };
}

const SERVER_FIELDS: Record<string, keyof Draft> = {
  name: "name",
  default_service_level: "service",
  default_lead_time_weeks: "lead",
  default_review_period_weeks: "review",
  forecast_horizon_weeks: "horizon",
  currency: "currency",
};

export function GeneralSettings() {
  useDocumentTitle("General settings");
  const org = useOrg();
  const editable = can(org, "manage_settings");
  const queryClient = useQueryClient();
  const notify = useNotify();
  const [draft, setDraft] = useState<Draft>(() => draftOf(org));
  const { formRef, errors, check } = useFieldErrors();

  const save = useMutation({
    mutationFn: () =>
      orgs.update(org.slug, {
        name: draft.name.trim(),
        default_service_level: Math.round(Number(draft.service) * 10) / 1000,
        default_lead_time_weeks: Number(draft.lead),
        default_review_period_weeks: Number(draft.review),
        forecast_horizon_weeks: Number(draft.horizon),
        currency: draft.currency.trim().toUpperCase(),
      }),
    onSuccess: async (updated) => {
      queryClient.setQueryData(keys.org(org.slug), updated);
      await queryClient.invalidateQueries({ queryKey: keys.session });
      setDraft(draftOf(updated));
      notify("Settings saved.");
    },
    onError: (error) => {
      if (error instanceof ApiError) {
        const mapped: Record<string, string> = {};
        for (const [field, message] of Object.entries(error.fieldErrors)) {
          mapped[SERVER_FIELDS[field] ?? field] = message;
        }
        check(mapped);
      }
    },
  });

  const set = (field: keyof Draft) => (event: { target: { value: string } }) =>
    setDraft((current) => ({ ...current, [field]: event.target.value }));

  const submit = (event: SubmitEvent) => {
    event.preventDefault();
    const service = Number(draft.service);
    const ok = check({
      name: draft.name.trim()
        ? draft.name.trim().length > 100
          ? "Use at most 100 characters."
          : null
        : "Enter a name.",
      service:
        !draft.service.trim() || !(service >= 50 && service <= 99.9)
          ? "Enter a percentage from 50 to 99.9."
          : null,
      lead: integerIn(draft.lead, 0, 52, "weeks"),
      review: integerIn(draft.review, 1, 12, "weeks"),
      horizon: integerIn(draft.horizon, 4, 26, "weeks"),
      currency: /^[A-Za-z]{3}$/.test(draft.currency.trim())
        ? null
        : "Enter a three-letter currency code such as USD or EUR.",
    });
    if (ok) save.mutate();
  };

  return (
    <section className="panel" aria-labelledby="general-title">
      <div className="panel__header">
        <h2 className="panel__title" id="general-title">
          General
        </h2>
      </div>
      <div className="panel__body">
        <form ref={formRef} className="form form--narrow" onSubmit={submit} noValidate>
          {editable ? null : <Notice>Only admins and owners can change these settings.</Notice>}
          <FormError error={Object.keys(errors).length ? null : save.error} />
          <fieldset className="fieldset" disabled={!editable}>
            <TextField
              label="Organization name"
              value={draft.name}
              error={errors.name}
              onChange={set("name")}
            />
            <TextField
              label="Address"
              value={org.slug}
              readOnly
              help="Used in links and the API. It does not change when the name does."
            />
          </fieldset>
          <fieldset className="fieldset" disabled={!editable}>
            <legend>Planning defaults</legend>
            <p className="small muted">Used for SKUs whose catalogue row leaves these blank.</p>
            <TextField
              label="Service level, %"
              inputMode="decimal"
              value={draft.service}
              error={errors.service}
              help="Share of order cycles that should end without running out. 95% is a common start."
              onChange={set("service")}
            />
            <TextField
              label="Lead time, weeks"
              inputMode="numeric"
              value={draft.lead}
              error={errors.lead}
              help="From placing an order to having it on the shelf."
              onChange={set("lead")}
            />
            <TextField
              label="Review period, weeks"
              inputMode="numeric"
              value={draft.review}
              error={errors.review}
              help="How often you place orders."
              onChange={set("review")}
            />
            <TextField
              label="Forecast horizon, weeks"
              inputMode="numeric"
              value={draft.horizon}
              error={errors.horizon}
              help="How far ahead each run forecasts. It must cover lead time plus review period."
              onChange={set("horizon")}
            />
            <TextField
              label="Currency"
              value={draft.currency}
              maxLength={3}
              error={errors.currency}
              help="For order values. Unit costs are read in this currency."
              onChange={set("currency")}
            />
          </fieldset>
          {editable ? (
            <div className="form-actions">
              <Button type="submit" variant="primary" pending={save.isPending}>
                {save.isPending ? "Saving…" : "Save settings"}
              </Button>
            </div>
          ) : null}
        </form>
      </div>
    </section>
  );
}
