import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type SubmitEvent, type ReactNode } from "react";
import { useNavigate } from "react-router";

import { setCsrfToken } from "../../api/client";
import { account } from "../../api/endpoints";
import { accountSessionsQuery, keys } from "../../api/queries";
import type { AccountSession } from "../../api/types";
import { useSession } from "../../app/hooks";
import { Button } from "../../components/Button";
import { ConfirmDialog } from "../../components/Dialog";
import { FormError, QueryError, SkeletonRows } from "../../components/Feedback";
import { TextField } from "../../components/Field";
import { PageHeader } from "../../components/PageHeader";
import { useNotify } from "../../components/Toasts";
import { errorMessage } from "../../lib/errors";
import { formatDateTime, formatRelative } from "../../lib/format";
import { useFieldErrors } from "../../lib/useFieldErrors";
import { PASSWORD_MIN, passwordProblem } from "../../lib/validation";
import { TwoFactor } from "./TwoFactor";

export function describeAgent(agent: string | null): string {
  if (!agent) return "Unknown device";
  const browser = /Edg\//.test(agent)
    ? "Edge"
    : /Firefox\//.test(agent)
      ? "Firefox"
      : /Chrome\//.test(agent)
        ? "Chrome"
        : /Safari\//.test(agent)
          ? "Safari"
          : null;
  const system = /iPhone|iPad/.test(agent)
    ? "iOS"
    : /Android/.test(agent)
      ? "Android"
      : /Mac OS X|Macintosh/.test(agent)
        ? "macOS"
        : /Windows/.test(agent)
          ? "Windows"
          : /Linux/.test(agent)
            ? "Linux"
            : null;
  if (browser && system) return `${browser} on ${system}`;
  return browser ?? system ?? agent.slice(0, 60);
}

function Section({ id, title, children }: { id: string; title: string; children: ReactNode }) {
  return (
    <section className="panel" aria-labelledby={id}>
      <div className="panel__header">
        <h2 className="panel__title" id={id}>
          {title}
        </h2>
      </div>
      <div className="panel__body">{children}</div>
    </section>
  );
}

function Profile() {
  const session = useSession();
  const queryClient = useQueryClient();
  const notify = useNotify();
  const [name, setName] = useState(session.user.display_name);
  const { formRef, errors, check, fromServer } = useFieldErrors();
  const save = useMutation({
    mutationFn: () => account.updateProfile(name.trim()),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: keys.session });
      notify("Profile saved.");
    },
    onError: fromServer,
  });
  const submit = (event: SubmitEvent) => {
    event.preventDefault();
    const trimmed = name.trim();
    if (
      check({
        display_name: trimmed
          ? trimmed.length > 100
            ? "Use at most 100 characters."
            : null
          : "Enter your name.",
      })
    ) {
      save.mutate();
    }
  };
  return (
    <form ref={formRef} className="form form--narrow" onSubmit={submit} noValidate>
      <FormError error={errors.display_name ? null : save.error} />
      <TextField
        label="Email"
        value={session.user.email}
        readOnly
        help="Your sign-in address. It cannot be changed."
      />
      <TextField
        label="Name"
        autoComplete="name"
        value={name}
        error={errors.display_name}
        onChange={(event) => setName(event.target.value)}
      />
      <div className="form-actions">
        <Button type="submit" variant="primary" pending={save.isPending}>
          {save.isPending ? "Saving…" : "Save profile"}
        </Button>
      </div>
    </form>
  );
}

function Password() {
  const session = useSession();
  const notify = useNotify();
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [repeat, setRepeat] = useState("");
  const { formRef, errors, check, fromServer } = useFieldErrors();
  const change = useMutation({
    mutationFn: () => account.changePassword(current, next),
    onSuccess: () => {
      setCurrent("");
      setNext("");
      setRepeat("");
      notify("Password changed. Other sessions were signed out.");
    },
    onError: fromServer,
  });
  const submit = (event: SubmitEvent) => {
    event.preventDefault();
    const ok = check({
      current_password: current ? null : "Enter your current password.",
      new_password: passwordProblem(next, session.user.email),
      repeat: repeat === next ? null : "The passwords do not match.",
    });
    if (ok) change.mutate();
  };
  return (
    <form ref={formRef} className="form form--narrow" onSubmit={submit} noValidate>
      <FormError error={errors.current_password || errors.new_password ? null : change.error} />
      <TextField
        label="Current password"
        type="password"
        autoComplete="current-password"
        value={current}
        error={errors.current_password}
        onChange={(event) => setCurrent(event.target.value)}
      />
      <TextField
        label="New password"
        type="password"
        autoComplete="new-password"
        help={`At least ${PASSWORD_MIN} characters. Changing it signs out your other sessions.`}
        value={next}
        error={errors.new_password}
        onChange={(event) => setNext(event.target.value)}
      />
      <TextField
        label="Repeat the new password"
        type="password"
        autoComplete="new-password"
        value={repeat}
        error={errors.repeat}
        onChange={(event) => setRepeat(event.target.value)}
      />
      <div className="form-actions">
        <Button type="submit" variant="primary" pending={change.isPending}>
          {change.isPending ? "Changing…" : "Change password"}
        </Button>
      </div>
    </form>
  );
}

function Sessions() {
  const queryClient = useQueryClient();
  const notify = useNotify();
  const sessions = useQuery(accountSessionsQuery);
  const revoke = useMutation({
    mutationFn: (row: AccountSession) => account.revokeSession(row.id),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: keys.accountSessions });
      notify("Session signed out.");
    },
    onError: (error) => notify(errorMessage(error), "error"),
  });
  if (sessions.isPending) return <SkeletonRows rows={3} label="Loading sessions" />;
  if (sessions.isError) return <QueryError error={sessions.error} onRetry={() => void sessions.refetch()} />;
  return (
    <div className="table-wrap">
      <table className="table">
        <caption>Browsers signed in to your account. Sign out any you do not recognise.</caption>
        <thead>
          <tr>
            <th scope="col">Device</th>
            <th scope="col">IP address</th>
            <th scope="col">Signed in</th>
            <th scope="col">Last active</th>
            <th scope="col">
              <span className="visually-hidden">Actions</span>
            </th>
          </tr>
        </thead>
        <tbody>
          {sessions.data.map((row) => (
            <tr key={row.id}>
              <th scope="row">
                {describeAgent(row.user_agent)}
                {row.current ? <span className="muted"> (this browser)</span> : null}
              </th>
              <td className="mono small">{row.ip_address ?? "–"}</td>
              <td>{formatDateTime(row.created_at)}</td>
              <td>{formatRelative(row.last_seen_at)}</td>
              <td>
                {row.current ? null : (
                  <Button
                    small
                    variant="quiet"
                    disabled={revoke.isPending}
                    onClick={() => revoke.mutate(row)}
                  >
                    Sign out<span className="visually-hidden"> {describeAgent(row.user_agent)}</span>
                  </Button>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function DeleteAccount() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [password, setPassword] = useState("");
  const [confirming, setConfirming] = useState(false);
  const { formRef, errors, check } = useFieldErrors();
  const remove = useMutation({
    mutationFn: () => account.delete(password),
    onSuccess: () => {
      setCsrfToken(null);
      queryClient.clear();
      void navigate("/sign-in", { replace: true });
    },
  });
  return (
    <>
      <form
        ref={formRef}
        className="form form--narrow"
        noValidate
        onSubmit={(event) => {
          event.preventDefault();
          if (check({ password: password ? null : "Enter your password to confirm." })) {
            remove.reset();
            setConfirming(true);
          }
        }}
      >
        <p>
          Deletes your account, your sessions and your memberships. Organizations where you are the only owner
          must be deleted or handed to another owner first.
        </p>
        <TextField
          label="Password"
          type="password"
          autoComplete="current-password"
          value={password}
          error={errors.password}
          onChange={(event) => setPassword(event.target.value)}
        />
        <div className="form-actions">
          <Button type="submit" variant="danger">
            Delete my account
          </Button>
        </div>
      </form>
      <ConfirmDialog
        open={confirming}
        title="Delete your account?"
        confirmLabel="Delete account"
        pendingLabel="Deleting…"
        tone="danger"
        pending={remove.isPending}
        error={remove.error}
        onConfirm={() => remove.mutate()}
        onClose={() => setConfirming(false)}
      >
        <p>This cannot be undone. You will be signed out everywhere.</p>
      </ConfirmDialog>
    </>
  );
}

export function AccountPage() {
  const session = useSession();
  return (
    <>
      <PageHeader
        title="Account and security"
        description="Your profile, password, two-factor authentication and sessions."
      />
      <div className="stack stack--lg">
        <Section id="profile-title" title="Profile">
          <Profile />
        </Section>
        <Section id="password-title" title="Password">
          <Password />
        </Section>
        <Section id="mfa-title" title="Two-factor authentication">
          <TwoFactor user={session.user} />
        </Section>
        <Section id="sessions-title" title="Sessions">
          <Sessions />
        </Section>
        <section className="panel panel--danger" aria-labelledby="delete-account-title">
          <div className="panel__header">
            <h2 className="panel__title" id="delete-account-title">
              Delete account
            </h2>
          </div>
          <div className="panel__body">
            <DeleteAccount />
          </div>
        </section>
      </div>
    </>
  );
}
