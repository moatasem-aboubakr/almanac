import { useMutation } from "@tanstack/react-query";
import { useState, type SubmitEvent } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";

import { auth } from "../../api/endpoints";
import { Button } from "../../components/Button";
import { FormError } from "../../components/Feedback";
import { TextField } from "../../components/Field";
import { useDocumentTitle } from "../../components/PageHeader";
import { useFieldErrors } from "../../lib/useFieldErrors";
import { emailProblem, PASSWORD_MIN, passwordProblem, safeNextPath } from "../../lib/validation";

export function SignUp() {
  useDocumentTitle("Create an account");
  const [params] = useSearchParams();
  const next = safeNextPath(params.get("next"));
  const navigate = useNavigate();
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const { formRef, errors, check, fromServer } = useFieldErrors();

  const register = useMutation({
    mutationFn: auth.register,
    onSuccess: (_, variables) => {
      // The address travels in router state, not the URL, so it stays out of browser history.
      void navigate(next ? `/check-email?${new URLSearchParams({ next }).toString()}` : "/check-email", {
        state: { email: variables.email },
      });
    },
    onError: fromServer,
  });

  const submit = (event: SubmitEvent) => {
    event.preventDefault();
    const ok = check({
      display_name: name.trim()
        ? name.trim().length > 100
          ? "Use at most 100 characters."
          : null
        : "Enter your name.",
      email: emailProblem(email),
      password: passwordProblem(password, email),
    });
    if (ok) register.mutate({ display_name: name.trim(), email: email.trim(), password });
  };

  const hasFieldErrors = Object.keys(errors).length > 0;

  return (
    <>
      <h1 className="auth__title">Create an account</h1>
      <p className="auth__lead">Free for up to 200 SKUs. No card needed.</p>
      <form ref={formRef} className="form" onSubmit={submit} noValidate>
        <FormError error={hasFieldErrors ? null : register.error} />
        <TextField
          label="Your name"
          name="display_name"
          autoComplete="name"
          value={name}
          error={errors.display_name}
          onChange={(event) => setName(event.target.value)}
        />
        <TextField
          label="Work email"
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
          autoComplete="new-password"
          help={`At least ${PASSWORD_MIN} characters. A short sentence is easy to remember and hard to guess.`}
          value={password}
          error={errors.password}
          onChange={(event) => setPassword(event.target.value)}
        />
        <Button type="submit" variant="primary" block pending={register.isPending}>
          {register.isPending ? "Creating account…" : "Create account"}
        </Button>
      </form>
      <p className="auth__footer">
        Already have an account?{" "}
        <Link to={next ? `/sign-in?next=${encodeURIComponent(next)}` : "/sign-in"}>Sign in</Link>
      </p>
    </>
  );
}
