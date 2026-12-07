import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type SubmitEvent } from "react";

import { orgs } from "../../api/endpoints";
import { apiKeysQuery, keys } from "../../api/queries";
import type { ApiKey, ApiKeyCreated, ApiKeyScope } from "../../api/types";
import { useOrg } from "../../app/hooks";
import { Button } from "../../components/Button";
import { CopyButton } from "../../components/CopyButton";
import { ConfirmDialog } from "../../components/Dialog";
import { EmptyState, FormError, Notice, QueryError, SkeletonRows } from "../../components/Feedback";
import { SelectField, TextField } from "../../components/Field";
import { useDocumentTitle } from "../../components/PageHeader";
import { useNotify } from "../../components/Toasts";
import { formatDate, formatRelative } from "../../lib/format";
import { useFieldErrors } from "../../lib/useFieldErrors";

const EXPIRY_OPTIONS = [
  { value: "90", label: "In 90 days" },
  { value: "30", label: "In 30 days" },
  { value: "365", label: "In a year" },
  { value: "", label: "Never" },
];

function keyState(key: ApiKey): string {
  if (key.revoked_at) return `Revoked ${formatDate(key.revoked_at)}`;
  if (key.expires_at && new Date(key.expires_at).getTime() < Date.now())
    return `Expired ${formatDate(key.expires_at)}`;
  return key.expires_at ? `Expires ${formatDate(key.expires_at)}` : "Does not expire";
}

export function ApiKeysSettings() {
  useDocumentTitle("API keys");
  const org = useOrg();
  const queryClient = useQueryClient();
  const notify = useNotify();
  const list = useQuery(apiKeysQuery(org.slug));
  const [name, setName] = useState("");
  const [scope, setScope] = useState<ApiKeyScope>("read");
  const [expiry, setExpiry] = useState("90");
  const [created, setCreated] = useState<ApiKeyCreated | null>(null);
  const [revoking, setRevoking] = useState<ApiKey | null>(null);
  const { formRef, errors, check, fromServer } = useFieldErrors();

  const create = useMutation({
    // The result holds the secret: keep it in the mutation cache no longer than the panel shows it.
    gcTime: 0,
    mutationFn: () =>
      orgs.createApiKey(org.slug, {
        name: name.trim(),
        scope,
        ...(expiry ? { expires_in_days: Number(expiry) } : {}),
      }),
    onSuccess: async (key) => {
      setCreated(key);
      setName("");
      await queryClient.invalidateQueries({ queryKey: keys.apiKeys(org.slug) });
      await queryClient.invalidateQueries({ queryKey: keys.org(org.slug) });
    },
    onError: fromServer,
  });
  const dismissSecret = () => {
    setCreated(null);
    create.reset();
  };
  const revoke = useMutation({
    mutationFn: (key: ApiKey) => orgs.revokeApiKey(org.slug, key.id),
    onSuccess: async (_, key) => {
      setRevoking(null);
      if (created?.id === key.id) dismissSecret();
      await queryClient.invalidateQueries({ queryKey: keys.apiKeys(org.slug) });
      await queryClient.invalidateQueries({ queryKey: keys.org(org.slug) });
      notify(`Key “${key.name}” revoked.`);
    },
  });

  const submit = (event: SubmitEvent) => {
    event.preventDefault();
    const trimmed = name.trim();
    if (
      check({
        name: trimmed
          ? trimmed.length > 60
            ? "Use at most 60 characters."
            : null
          : "Name the key after what uses it.",
      })
    ) {
      create.mutate();
    }
  };

  const active = list.data?.filter((key) => !key.revoked_at) ?? [];

  return (
    <div className="stack stack--lg">
      {created ? (
        <section className="panel" aria-labelledby="secret-title">
          <div className="panel__header">
            <h2 className="panel__title" id="secret-title">
              Key “{created.name}” created
            </h2>
          </div>
          <div className="panel__body stack">
            <Notice tone="warning">
              Copy the key now and store it somewhere safe, such as your secrets manager. It is not shown
              again; if you lose it, revoke it and create another.
            </Notice>
            <div className="secret">
              <code className="secret__value" aria-label="API key">
                {created.secret}
              </code>
              <CopyButton value={created.secret} label="Copy key" />
            </div>
            <p className="small muted">
              Send it as <code>Authorization: Bearer {created.prefix}…</code>. Keys act for the organization,
              not for a person, and cannot manage members, keys or billing.
            </p>
            <div className="form-actions">
              <Button onClick={dismissSecret}>I have stored the key</Button>
            </div>
          </div>
        </section>
      ) : null}

      <section className="panel" aria-labelledby="new-key-title">
        <div className="panel__header">
          <h2 className="panel__title" id="new-key-title">
            New API key
          </h2>
          <span className="small muted">
            {org.usage.api_keys} of {org.limits.max_api_keys} keys on the current plan
          </span>
        </div>
        <div className="panel__body">
          <form ref={formRef} className="form form--narrow" onSubmit={submit} noValidate>
            <FormError error={errors.name ? null : create.error} />
            <TextField
              label="Name"
              value={name}
              maxLength={60}
              error={errors.name}
              help="What will use it, for example “Nightly sales sync”."
              onChange={(event) => setName(event.target.value)}
            />
            <SelectField
              label="Access"
              value={scope}
              onChange={(event) => setScope(event.target.value === "write" ? "write" : "read")}
              help={
                scope === "read"
                  ? "Reads forecasts, recommendations and data."
                  : "Also uploads data, starts runs and exports forecasts."
              }
            >
              <option value="read">Read only</option>
              <option value="write">Read and write</option>
            </SelectField>
            <SelectField label="Expires" value={expiry} onChange={(event) => setExpiry(event.target.value)}>
              {EXPIRY_OPTIONS.map((option) => (
                <option key={option.label} value={option.value}>
                  {option.label}
                </option>
              ))}
            </SelectField>
            <div className="form-actions">
              <Button type="submit" variant="primary" pending={create.isPending}>
                {create.isPending ? "Creating…" : "Create key"}
              </Button>
            </div>
          </form>
        </div>
      </section>

      <section className="panel" aria-labelledby="keys-title">
        <div className="panel__header">
          <h2 className="panel__title" id="keys-title">
            Keys
          </h2>
        </div>
        {list.isPending ? (
          <SkeletonRows rows={3} label="Loading API keys" />
        ) : list.isError ? (
          <div className="panel__body">
            <QueryError error={list.error} onRetry={() => void list.refetch()} />
          </div>
        ) : list.data.length === 0 ? (
          <EmptyState>
            No API keys yet. Create one to send sales or read forecasts from your own scripts.
          </EmptyState>
        ) : (
          <div className="table-wrap">
            <table className="table table--sticky-first">
              <thead>
                <tr>
                  <th scope="col">Name</th>
                  <th scope="col">Key</th>
                  <th scope="col">Access</th>
                  <th scope="col">Last used</th>
                  <th scope="col">Status</th>
                  <th scope="col">
                    <span className="visually-hidden">Actions</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {list.data.map((key) => (
                  <tr key={key.id}>
                    <th scope="row">{key.name}</th>
                    <td>
                      <code>{key.prefix}…</code>
                    </td>
                    <td>{key.scope === "write" ? "Read and write" : "Read only"}</td>
                    <td>{key.last_used_at ? formatRelative(key.last_used_at) : "Never"}</td>
                    <td>{keyState(key)}</td>
                    <td>
                      {key.revoked_at ? null : (
                        <Button small variant="danger" onClick={() => setRevoking(key)}>
                          Revoke<span className="visually-hidden"> {key.name}</span>
                        </Button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {active.length === 0 && list.data && list.data.length > 0 ? (
          <p className="panel__body small muted">All keys are revoked.</p>
        ) : null}
      </section>

      <ConfirmDialog
        open={revoking !== null}
        title={`Revoke “${revoking?.name ?? ""}”?`}
        confirmLabel="Revoke key"
        pendingLabel="Revoking…"
        tone="danger"
        pending={revoke.isPending}
        error={revoke.error}
        onConfirm={() => revoking && revoke.mutate(revoking)}
        onClose={() => {
          setRevoking(null);
          revoke.reset();
        }}
      >
        <p>Anything using this key stops working at once. This cannot be undone.</p>
      </ConfirmDialog>
    </div>
  );
}
