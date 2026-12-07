import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState, type SubmitEvent } from "react";

import { account } from "../../api/endpoints";
import { keys } from "../../api/queries";
import type { MfaSetup, SessionUser } from "../../api/types";
import { Button } from "../../components/Button";
import { CopyButton } from "../../components/CopyButton";
import { ConfirmDialog } from "../../components/Dialog";
import { FormError, Notice } from "../../components/Feedback";
import { TextField } from "../../components/Field";
import { QrCode } from "../../components/QrCode";
import { useNotify } from "../../components/Toasts";
import { saveFile } from "../../lib/download";
import { plural } from "../../lib/format";
import { useFieldErrors } from "../../lib/useFieldErrors";
import { codeProblem } from "../../lib/validation";

function groupSecret(secret: string): string {
  return secret.replace(/(.{4})/g, "$1 ").trim();
}

function RecoveryCodesView({ codes, onDone }: { codes: string[]; onDone: () => void }) {
  const text = codes.join("\n");
  return (
    <div className="stack">
      <Notice tone="warning" title="Save your recovery codes">
        Each code signs you in once if you lose your phone. They are shown only now. Keep them in a password
        manager or print them.
      </Notice>
      <ul className="code-list" aria-label="Recovery codes">
        {codes.map((code) => (
          <li key={code}>{code}</li>
        ))}
      </ul>
      <div className="form-actions">
        <CopyButton value={text} label="Copy codes" />
        <Button
          small
          onClick={() =>
            saveFile({
              blob: new Blob([`${text}\n`], { type: "text/plain" }),
              filename: "almanac-recovery-codes.txt",
            })
          }
        >
          Download as text
        </Button>
        <Button small variant="primary" onClick={onDone}>
          I have saved them
        </Button>
      </div>
    </div>
  );
}

function Setup({ onEnabled }: { onEnabled: (codes: string[]) => void }) {
  const [setup, setSetup] = useState<MfaSetup | null>(null);
  const [code, setCode] = useState("");
  const { formRef, errors, check, fromServer } = useFieldErrors();
  // The TOTP seed and the recovery codes stay in the mutation cache no longer than they are shown
  // (gcTime 0 drops a mutation as soon as its component unmounts).
  const begin = useMutation({ mutationFn: account.mfaSetup, onSuccess: setSetup, gcTime: 0 });
  const enable = useMutation({
    mutationFn: () => account.mfaEnable(code.replace(/\s/g, "")),
    onSuccess: ({ recovery_codes }) => onEnabled(recovery_codes),
    onError: fromServer,
    gcTime: 0,
  });

  if (!setup) {
    return (
      <div className="stack">
        <p>
          Two-factor authentication asks for a code from an app on your phone, such as 1Password, Google
          Authenticator or Authy, each time you sign in.
        </p>
        <FormError error={begin.error} />
        <div className="form-actions">
          <Button variant="primary" pending={begin.isPending} onClick={() => begin.mutate()}>
            {begin.isPending ? "Preparing…" : "Turn on two-factor authentication"}
          </Button>
        </div>
      </div>
    );
  }

  const submit = (event: SubmitEvent) => {
    event.preventDefault();
    if (check({ code: codeProblem(code) })) enable.mutate();
  };

  return (
    <div className="stack">
      <ol className="list-bullets stack stack--sm">
        <li>Scan the code with your authenticator app, or enter the key by hand.</li>
        <li>Type the 6-digit code the app shows to finish.</li>
      </ol>
      <div className="row">
        <QrCode value={setup.otpauth_uri} label="QR code to add Almanac to your authenticator app" />
        <div className="stack stack--sm">
          <span className="small muted">Key for manual entry</span>
          <code className="secret__value">{groupSecret(setup.secret)}</code>
          <CopyButton value={setup.secret} label="Copy key" />
        </div>
      </div>
      <form ref={formRef} className="form form--narrow" onSubmit={submit} noValidate>
        <FormError error={errors.code ? null : enable.error} />
        <TextField
          label="Code from the app"
          inputMode="numeric"
          autoComplete="one-time-code"
          inputClassName="input--code"
          maxLength={8}
          value={code}
          error={errors.code}
          onChange={(event) => setCode(event.target.value)}
        />
        <div className="form-actions">
          <Button type="submit" variant="primary" pending={enable.isPending}>
            {enable.isPending ? "Checking…" : "Turn on"}
          </Button>
        </div>
      </form>
    </div>
  );
}

function Manage({ user, onCodes }: { user: SessionUser; onCodes: (codes: string[]) => void }) {
  const queryClient = useQueryClient();
  const notify = useNotify();
  const [regenCode, setRegenCode] = useState("");
  const [password, setPassword] = useState("");
  const [disableCode, setDisableCode] = useState("");
  const [confirming, setConfirming] = useState(false);
  const {
    formRef: regenForm,
    errors: regenErrors,
    check: regenCheck,
    fromServer: regenFromServer,
  } = useFieldErrors();
  const { formRef: offForm, errors: offErrors, check: offCheck } = useFieldErrors();

  const regenerate = useMutation({
    gcTime: 0,
    mutationFn: () => account.regenerateRecoveryCodes(regenCode.replace(/\s/g, "")),
    onSuccess: ({ recovery_codes }) => {
      setRegenCode("");
      onCodes(recovery_codes);
    },
    onError: regenFromServer,
  });
  const disable = useMutation({
    mutationFn: () => account.mfaDisable(password, disableCode.replace(/\s/g, "")),
    onSuccess: async () => {
      setConfirming(false);
      setPassword("");
      setDisableCode("");
      await queryClient.invalidateQueries({ queryKey: keys.session });
      notify("Two-factor authentication is off.");
    },
  });

  return (
    <div className="stack stack--lg">
      <p>
        <span className="status status--active">On</span>{" "}
        <span className="muted">
          {plural(user.recovery_codes_remaining, "unused recovery code", "unused recovery codes")} left.
        </span>
      </p>
      {user.recovery_codes_remaining <= 2 ? (
        <Notice tone="warning">You are running out of recovery codes. Create a new set below.</Notice>
      ) : null}
      <form
        ref={regenForm}
        className="form form--narrow"
        noValidate
        onSubmit={(event) => {
          event.preventDefault();
          if (regenCheck({ code: codeProblem(regenCode) })) regenerate.mutate();
        }}
      >
        <h3>New recovery codes</h3>
        <p className="small muted">Replaces all your current recovery codes.</p>
        <FormError error={regenErrors.code ? null : regenerate.error} />
        <TextField
          label="Code from your authenticator app"
          inputMode="numeric"
          autoComplete="one-time-code"
          inputClassName="input--code"
          value={regenCode}
          error={regenErrors.code}
          onChange={(event) => setRegenCode(event.target.value)}
        />
        <div className="form-actions">
          <Button type="submit" pending={regenerate.isPending}>
            {regenerate.isPending ? "Creating…" : "Create new codes"}
          </Button>
        </div>
      </form>
      <form
        ref={offForm}
        className="form form--narrow"
        noValidate
        onSubmit={(event) => {
          event.preventDefault();
          if (
            offCheck({ password: password ? null : "Enter your password.", code: codeProblem(disableCode) })
          ) {
            disable.reset();
            setConfirming(true);
          }
        }}
      >
        <h3>Turn off two-factor authentication</h3>
        <TextField
          label="Password"
          type="password"
          autoComplete="current-password"
          value={password}
          error={offErrors.password}
          onChange={(event) => setPassword(event.target.value)}
        />
        <TextField
          label="Code from your authenticator app or a recovery code"
          autoComplete="one-time-code"
          inputClassName="input--code"
          value={disableCode}
          error={offErrors.code}
          onChange={(event) => setDisableCode(event.target.value)}
        />
        <div className="form-actions">
          <Button type="submit" variant="danger">
            Turn off
          </Button>
        </div>
      </form>
      <ConfirmDialog
        open={confirming}
        title="Turn off two-factor authentication?"
        confirmLabel="Turn off"
        pendingLabel="Turning off…"
        tone="danger"
        pending={disable.isPending}
        error={disable.error}
        onConfirm={() => disable.mutate()}
        onClose={() => setConfirming(false)}
      >
        <p>Your account will be protected by your password alone, and your recovery codes stop working.</p>
      </ConfirmDialog>
    </div>
  );
}

export function TwoFactor({ user }: { user: SessionUser }) {
  const queryClient = useQueryClient();
  const [codes, setCodes] = useState<string[] | null>(null);
  const done = () => {
    setCodes(null);
    void queryClient.invalidateQueries({ queryKey: keys.session });
  };
  if (codes) return <RecoveryCodesView codes={codes} onDone={done} />;
  return user.mfa_enabled ? <Manage user={user} onCodes={setCodes} /> : <Setup onEnabled={setCodes} />;
}
