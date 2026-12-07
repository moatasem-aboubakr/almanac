import { useMutation } from "@tanstack/react-query";
import { useState, type SubmitEvent } from "react";
import { Link, useNavigate } from "react-router";

import { auth } from "../../api/endpoints";
import { Button } from "../../components/Button";
import { FormError } from "../../components/Feedback";
import { TextField } from "../../components/Field";
import { useDocumentTitle } from "../../components/PageHeader";
import { useFieldErrors } from "../../lib/useFieldErrors";
import { PASSWORD_MIN, passwordProblem } from "../../lib/validation";
import { useLinkToken } from "./VerifyEmail";

export function ResetPassword() {
  useDocumentTitle("Choose a new password");
  const token = useLinkToken();
  const navigate = useNavigate();
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const { formRef, errors, check, fromServer } = useFieldErrors();
  const reset = useMutation({
    mutationFn: (value: string) => auth.resetPassword(token ?? "", value),
    onSuccess: () => void navigate("/sign-in?reset=1", { replace: true }),
    onError: fromServer,
  });

  if (!token) {
    return (
      <div className="stack">
        <h1 className="auth__title">This link is incomplete</h1>
        <p>Open the link from the reset email again, or ask for a new one.</p>
        <Link to="/forgot-password">Send a new link</Link>
      </div>
    );
  }

  const submit = (event: SubmitEvent) => {
    event.preventDefault();
    const ok = check({
      password: passwordProblem(password),
      confirm: confirm === password ? null : "The passwords do not match.",
    });
    if (ok) reset.mutate(password);
  };

  return (
    <>
      <h1 className="auth__title">Choose a new password</h1>
      <p className="auth__lead">Saving a new password signs you out on every device.</p>
      <form ref={formRef} className="form" onSubmit={submit} noValidate>
        <FormError error={errors.password ? null : reset.error} />
        {reset.isError && !errors.password ? (
          <p className="small">
            <Link to="/forgot-password">Send a new link</Link>
          </p>
        ) : null}
        <TextField
          label="New password"
          type="password"
          name="password"
          autoComplete="new-password"
          help={`At least ${PASSWORD_MIN} characters.`}
          value={password}
          error={errors.password}
          onChange={(event) => setPassword(event.target.value)}
        />
        <TextField
          label="Repeat the new password"
          type="password"
          name="confirm"
          autoComplete="new-password"
          value={confirm}
          error={errors.confirm}
          onChange={(event) => setConfirm(event.target.value)}
        />
        <Button type="submit" variant="primary" block pending={reset.isPending}>
          {reset.isPending ? "Saving…" : "Save new password"}
        </Button>
      </form>
    </>
  );
}
