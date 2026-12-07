import { useMutation } from "@tanstack/react-query";
import { useEffect, useState, type SubmitEvent } from "react";
import { Link, useLocation, useNavigate, useSearchParams } from "react-router";

import { auth } from "../../api/endpoints";
import { Button } from "../../components/Button";
import { FormError } from "../../components/Feedback";
import { TextField } from "../../components/Field";
import { useDocumentTitle } from "../../components/PageHeader";
import { useFieldErrors } from "../../lib/useFieldErrors";

/** Reads the single-use token from the link once, then removes it from the address bar and history. */
export function useLinkToken(): string | null {
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const location = useLocation();
  const [token] = useState(() => params.get("token"));
  useEffect(() => {
    if (params.has("token")) void navigate(location.pathname, { replace: true });
  }, [params, navigate, location.pathname]);
  return token;
}

export function VerifyEmail() {
  useDocumentTitle("Confirm your email");
  const token = useLinkToken();
  const [password, setPassword] = useState("");
  const { formRef, errors, check, fromServer } = useFieldErrors();
  // The password proves the person with the link chose the account's password, so a link never activates
  // an account someone else registered with this address.
  const verify = useMutation({
    mutationFn: (value: string) => auth.verifyEmail(token ?? "", value),
    onError: fromServer,
  });

  if (!token) {
    return (
      <div className="stack">
        <h1 className="auth__title">This link is incomplete</h1>
        <p>Open the link from the confirmation email again, or sign in to have a new one sent.</p>
        <Link to="/sign-in">Go to sign in</Link>
      </div>
    );
  }

  if (verify.isSuccess) {
    return (
      <div className="stack">
        <h1 className="auth__title">Email confirmed</h1>
        <div className="stack" role="status">
          <p>Your email address is confirmed. Sign in to set up your organization.</p>
          <Link className="btn btn--primary" to="/sign-in">
            Sign in
          </Link>
        </div>
      </div>
    );
  }

  const submit = (event: SubmitEvent) => {
    event.preventDefault();
    const ok = check({ password: password ? null : "Enter your password." });
    if (ok) verify.mutate(password);
  };

  return (
    <>
      <h1 className="auth__title">Confirm your email</h1>
      <p className="auth__lead">Enter the password you chose to confirm your address</p>
      <form ref={formRef} className="form" onSubmit={submit} noValidate>
        <FormError error={errors.password ? null : verify.error} />
        <TextField
          label="Password"
          type="password"
          name="password"
          autoComplete="current-password"
          value={password}
          error={errors.password}
          onChange={(event) => setPassword(event.target.value)}
        />
        <Button type="submit" variant="primary" block pending={verify.isPending}>
          {verify.isPending ? "Confirming…" : "Confirm email"}
        </Button>
      </form>
      <p className="small">
        Forgot it, or did someone else sign up with your address?{" "}
        <Link to="/forgot-password">Reset your password</Link>
      </p>
      <p className="small muted">
        Links work once and expire after 24 hours. Sign in with your email and password and we will offer to
        send a new one.
      </p>
    </>
  );
}
