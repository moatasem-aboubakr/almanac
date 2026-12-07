import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState, type SubmitEvent } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";

import { setCsrfToken } from "../../api/client";
import { auth } from "../../api/endpoints";
import { Button } from "../../components/Button";
import { FormError, Notice } from "../../components/Feedback";
import { TextField } from "../../components/Field";
import { useDocumentTitle } from "../../components/PageHeader";
import { errorMessage, isApiError } from "../../lib/errors";
import { useFieldErrors } from "../../lib/useFieldErrors";
import { emailProblem, safeNextPath } from "../../lib/validation";

export function SignIn() {
  useDocumentTitle("Sign in");
  const [params] = useSearchParams();
  const next = safeNextPath(params.get("next"));
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const { formRef, errors, check, fromServer } = useFieldErrors();

  const login = useMutation({
    mutationFn: auth.login,
    onSuccess: (result) => {
      setCsrfToken(result.csrf_token);
      queryClient.clear();
      if (result.mfa_required) {
        void navigate(next ? `/sign-in/mfa?next=${encodeURIComponent(next)}` : "/sign-in/mfa");
      } else {
        void navigate(next ?? "/", { replace: true });
      }
    },
    onError: fromServer,
  });
  const resend = useMutation({ mutationFn: auth.resendVerification });

  const submit = (event: SubmitEvent) => {
    event.preventDefault();
    const ok = check({
      email: emailProblem(email),
      password: password ? null : "Enter your password.",
    });
    if (ok) login.mutate({ email: email.trim(), password });
  };

  const unverified = isApiError(login.error, "email_not_verified");

  return (
    <>
      <h1 className="auth__title">Sign in</h1>
      <p className="auth__lead">Plan what to reorder from forecasts you can check.</p>
      <form ref={formRef} className="form" onSubmit={submit} noValidate>
        {unverified ? (
          <div className="alert alert--warning" role="alert">
            <p>{errorMessage(login.error)}</p>
            <div className="form-actions">
              {resend.isSuccess ? (
                <p className="small">If the address has an account, a new link is on its way.</p>
              ) : (
                <Button small pending={resend.isPending} onClick={() => resend.mutate(email.trim())}>
                  {resend.isPending ? "Sending…" : "Send the link again"}
                </Button>
              )}
            </div>
          </div>
        ) : (
          <FormError error={login.error && !errors.email && !errors.password ? login.error : null} />
        )}
        {params.get("reset") === "1" ? (
          <Notice tone="success">Your password was changed. Sign in with the new one.</Notice>
        ) : null}
        <TextField
          label="Email"
          name="email"
          type="email"
          autoComplete="email"
          value={email}
          error={errors.email}
          onChange={(event) => setEmail(event.target.value)}
        />
        <TextField
          label="Password"
          name="password"
          type="password"
          autoComplete="current-password"
          value={password}
          error={errors.password}
          onChange={(event) => setPassword(event.target.value)}
        />
        <Button type="submit" variant="primary" block pending={login.isPending}>
          {login.isPending ? "Signing in…" : "Sign in"}
        </Button>
        <p className="small">
          <Link to="/forgot-password">Forgot your password?</Link>
        </p>
      </form>
      <p className="auth__footer">
        New to Almanac?{" "}
        <Link to={next ? `/sign-up?next=${encodeURIComponent(next)}` : "/sign-up"}>Create an account</Link>
      </p>
    </>
  );
}
