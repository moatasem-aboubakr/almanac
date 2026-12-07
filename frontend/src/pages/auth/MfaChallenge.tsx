import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState, type SubmitEvent } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";

import { setCsrfToken } from "../../api/client";
import { auth } from "../../api/endpoints";
import { Button } from "../../components/Button";
import { FormError } from "../../components/Feedback";
import { TextField } from "../../components/Field";
import { useDocumentTitle } from "../../components/PageHeader";
import { isApiError } from "../../lib/errors";
import { useFieldErrors } from "../../lib/useFieldErrors";
import { codeProblem, safeNextPath } from "../../lib/validation";

export function MfaChallenge() {
  useDocumentTitle("Two-factor authentication");
  const [params] = useSearchParams();
  const next = safeNextPath(params.get("next"));
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [code, setCode] = useState("");
  const [recovery, setRecovery] = useState(false);
  const { formRef, errors, check, fromServer } = useFieldErrors();

  const verify = useMutation({
    mutationFn: auth.loginMfa,
    onSuccess: (result) => {
      setCsrfToken(result.csrf_token);
      queryClient.clear();
      void navigate(next ?? "/", { replace: true });
    },
    onError: fromServer,
  });

  const submit = (event: SubmitEvent) => {
    event.preventDefault();
    if (check({ code: codeProblem(code) })) verify.mutate(code.replace(/\s/g, ""));
  };

  const signInAgain = isApiError(verify.error, "unauthenticated");

  return (
    <>
      <h1 className="auth__title">Two-factor authentication</h1>
      <p className="auth__lead">
        {recovery
          ? "Enter one of the recovery codes you saved when you turned on two-factor authentication. Each code works once."
          : "Enter the 6-digit code from your authenticator app."}
      </p>
      <form ref={formRef} className="form" onSubmit={submit} noValidate>
        <FormError error={errors.code ? null : verify.error} />
        {signInAgain ? (
          <p className="small">
            Signed in too long ago? <Link to="/sign-in">Sign in again</Link>
          </p>
        ) : null}
        <TextField
          key={recovery ? "recovery" : "totp"}
          label={recovery ? "Recovery code" : "Authentication code"}
          name="code"
          inputMode={recovery ? "text" : "numeric"}
          autoComplete="one-time-code"
          spellCheck={false}
          inputClassName="input--code"
          maxLength={recovery ? 20 : 8}
          value={code}
          error={errors.code}
          onChange={(event) => setCode(event.target.value)}
        />
        <Button type="submit" variant="primary" block pending={verify.isPending}>
          {verify.isPending ? "Checking…" : "Continue"}
        </Button>
        <Button
          variant="quiet"
          onClick={() => {
            setRecovery((value) => !value);
            setCode("");
          }}
        >
          {recovery ? "Use your authenticator app instead" : "Use a recovery code instead"}
        </Button>
      </form>
    </>
  );
}
