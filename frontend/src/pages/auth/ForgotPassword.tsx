import { useMutation } from "@tanstack/react-query";
import { useState, type SubmitEvent } from "react";
import { Link } from "react-router";

import { auth } from "../../api/endpoints";
import { Button } from "../../components/Button";
import { FormError } from "../../components/Feedback";
import { TextField } from "../../components/Field";
import { useDocumentTitle } from "../../components/PageHeader";
import { useFieldErrors } from "../../lib/useFieldErrors";
import { emailProblem } from "../../lib/validation";

export function ForgotPassword() {
  useDocumentTitle("Reset your password");
  const [email, setEmail] = useState("");
  const { formRef, errors, check, fromServer } = useFieldErrors();
  const forgot = useMutation({ mutationFn: auth.forgotPassword, onError: fromServer });

  const submit = (event: SubmitEvent) => {
    event.preventDefault();
    if (check({ email: emailProblem(email) })) forgot.mutate(email.trim());
  };

  if (forgot.isSuccess) {
    return (
      <div className="stack" role="status">
        <h1 className="auth__title">Check your email</h1>
        <p>
          If <strong>{email.trim()}</strong> has an Almanac account, we sent it a link to choose a new
          password. The link works for 30 minutes.
        </p>
        <Link to="/sign-in">Back to sign in</Link>
      </div>
    );
  }

  return (
    <>
      <h1 className="auth__title">Reset your password</h1>
      <p className="auth__lead">Enter the email you sign in with and we will send you a reset link.</p>
      <form ref={formRef} className="form" onSubmit={submit} noValidate>
        <FormError error={errors.email ? null : forgot.error} />
        <TextField
          label="Email"
          type="email"
          name="email"
          autoComplete="email"
          value={email}
          error={errors.email}
          onChange={(event) => setEmail(event.target.value)}
        />
        <Button type="submit" variant="primary" block pending={forgot.isPending}>
          {forgot.isPending ? "Sending…" : "Send reset link"}
        </Button>
      </form>
      <p className="auth__footer">
        <Link to="/sign-in">Back to sign in</Link>
      </p>
    </>
  );
}
