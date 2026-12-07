import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState, type SubmitEvent } from "react";
import { Link, useNavigate } from "react-router";

import { orgs } from "../../api/endpoints";
import { keys } from "../../api/queries";
import { useSession } from "../../app/hooks";
import { Button } from "../../components/Button";
import { FormError } from "../../components/Feedback";
import { TextField } from "../../components/Field";
import { useDocumentTitle } from "../../components/PageHeader";
import { useFieldErrors } from "../../lib/useFieldErrors";

export function CreateOrg() {
  const session = useSession();
  const first = session.organizations.length === 0;
  useDocumentTitle(first ? "Set up your organization" : "New organization");
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [name, setName] = useState("");
  const { formRef, errors, check, fromServer } = useFieldErrors();
  const create = useMutation({
    mutationFn: orgs.create,
    onSuccess: async ({ slug }) => {
      await queryClient.invalidateQueries({ queryKey: keys.session });
      void navigate(`/o/${encodeURIComponent(slug)}/start`);
    },
    onError: fromServer,
  });

  const submit = (event: SubmitEvent) => {
    event.preventDefault();
    const trimmed = name.trim();
    const ok = check({
      name: trimmed ? (trimmed.length > 100 ? "Use at most 100 characters." : null) : "Enter a name.",
    });
    if (ok) create.mutate(trimmed);
  };

  return (
    <>
      <h1 className="auth__title">{first ? "Set up your organization" : "New organization"}</h1>
      <p className="auth__lead">
        An organization holds one catalogue, its sales history and forecasts. Invite teammates to it later.
      </p>
      <form ref={formRef} className="form" onSubmit={submit} noValidate>
        <FormError error={errors.name ? null : create.error} />
        <TextField
          label="Organization name"
          name="name"
          autoComplete="organization"
          help="Usually your store or company name. You can change it later."
          value={name}
          error={errors.name}
          onChange={(event) => setName(event.target.value)}
        />
        <div className="form-actions">
          <Button type="submit" variant="primary" pending={create.isPending}>
            {create.isPending ? "Creating…" : "Create organization"}
          </Button>
          {first ? null : <Link to="/">Cancel</Link>}
        </div>
      </form>
    </>
  );
}
