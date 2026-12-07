import { useMutation } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { Link, useLocation, useNavigate, useSearchParams } from "react-router";

import { auth } from "../../api/endpoints";
import { FormError, Spinner } from "../../components/Feedback";
import { useDocumentTitle } from "../../components/PageHeader";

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
  const started = useRef(false);
  const verify = useMutation({ mutationFn: auth.verifyEmail });

  useEffect(() => {
    if (!token || started.current) return;
    started.current = true;
    verify.mutate(token);
  }, [token, verify]);

  if (!token) {
    return (
      <div className="stack">
        <h1 className="auth__title">This link is incomplete</h1>
        <p>Open the link from the confirmation email again, or sign in to have a new one sent.</p>
        <Link to="/sign-in">Go to sign in</Link>
      </div>
    );
  }

  return (
    <div className="stack">
      <h1 className="auth__title">
        {verify.isSuccess
          ? "Email confirmed"
          : verify.isError
            ? "This link did not work"
            : "Confirming your email"}
      </h1>
      {verify.isPending || verify.isIdle ? <Spinner label="Confirming your email address…" /> : null}
      {verify.isSuccess ? (
        <div className="stack" role="status">
          <p>Your email address is confirmed. Sign in to set up your organization.</p>
          <Link className="btn btn--primary" to="/sign-in">
            Sign in
          </Link>
        </div>
      ) : null}
      {verify.isError ? (
        <>
          <FormError error={verify.error} />
          <p className="small muted">
            Links work once and expire after 24 hours. Sign in with your email and password and we will offer
            to send a new one.
          </p>
          <Link to="/sign-in">Go to sign in</Link>
        </>
      ) : null}
    </div>
  );
}
