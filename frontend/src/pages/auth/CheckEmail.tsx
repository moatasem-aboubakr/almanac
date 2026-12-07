import { useMutation } from "@tanstack/react-query";
import { Link, useLocation } from "react-router";

import { auth } from "../../api/endpoints";
import { Button } from "../../components/Button";
import { FormError } from "../../components/Feedback";
import { useDocumentTitle } from "../../components/PageHeader";
import { emailProblem } from "../../lib/validation";

export function CheckEmail() {
  useDocumentTitle("Check your email");
  const state: unknown = useLocation().state;
  const email =
    typeof state === "object" && state !== null && "email" in state && typeof state.email === "string"
      ? state.email
      : "";
  const validEmail = emailProblem(email) === null;
  const resend = useMutation({ mutationFn: auth.resendVerification });

  return (
    <div className="stack">
      <h1 className="auth__title">Check your email</h1>
      <p>
        We sent a confirmation link to {validEmail ? <strong>{email}</strong> : "your address"}. Open it to
        finish creating your account. The link works for 24 hours.
      </p>
      <p className="muted small">
        Nothing there? Check the spam folder, or send the link again. If the address already has an account,
        we sent sign-in help instead.
      </p>
      <FormError error={resend.error} />
      <div role="status">
        {resend.isSuccess ? <p className="text-success">A new link is on its way.</p> : null}
      </div>
      <div className="form-actions">
        {validEmail ? (
          <Button pending={resend.isPending} disabled={resend.isSuccess} onClick={() => resend.mutate(email)}>
            {resend.isPending ? "Sending…" : "Send the link again"}
          </Button>
        ) : null}
        <Link to="/sign-in">Back to sign in</Link>
      </div>
    </div>
  );
}
