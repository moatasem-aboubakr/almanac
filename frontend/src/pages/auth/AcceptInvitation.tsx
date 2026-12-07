import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router";

import { setCsrfToken } from "../../api/client";
import { auth, invitations } from "../../api/endpoints";
import { keys, sessionQuery } from "../../api/queries";
import { Button } from "../../components/Button";
import { FormError, Notice, Spinner } from "../../components/Feedback";
import { useDocumentTitle } from "../../components/PageHeader";
import { capitalize, formatDateTime } from "../../lib/format";
import { useLinkToken } from "./VerifyEmail";

/** Where sign-in and sign-up return to: this page without the token. */
const HERE = "/invitations/accept";

/** The invitation being accepted, kept in memory (never in the address bar or history) while the invitee
 * signs in or creates an account in this tab. */
const pending: { token: string | null } = { token: null };

export function AcceptInvitation() {
  useDocumentTitle("Join an organization");
  const linkToken = useLinkToken();
  const [token] = useState(() => linkToken ?? pending.token);
  useEffect(() => {
    pending.token = token;
  }, [token]);
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const session = useQuery(sessionQuery);
  const preview = useQuery({
    queryKey: ["invitation", token],
    queryFn: () => invitations.preview(token ?? ""),
    enabled: token !== null,
    retry: false,
  });
  const accept = useMutation({
    mutationFn: () => invitations.accept(token ?? ""),
    onSuccess: async ({ slug }) => {
      pending.token = null;
      await queryClient.invalidateQueries({ queryKey: keys.session });
      void navigate(`/o/${encodeURIComponent(slug)}`, { replace: true });
    },
  });

  // Signed in as someone else: sign out here and come back to this page (the token stays in memory).
  const switchAccount = useMutation({
    mutationFn: auth.logout,
    onSettled: () => {
      setCsrfToken(null);
      queryClient.clear();
      void navigate(`/sign-in?next=${encodeURIComponent(HERE)}`, { replace: true });
    },
  });

  if (!token) {
    return (
      <div className="stack">
        <h1 className="auth__title">This link is incomplete</h1>
        <p>
          Open the invitation link from the email again, or ask the person who invited you to send a new one.
        </p>
      </div>
    );
  }

  if (preview.isPending) return <Spinner label="Checking the invitation…" />;

  if (preview.isError) {
    return (
      <div className="stack">
        <h1 className="auth__title">This invitation cannot be used</h1>
        <FormError error={preview.error} />
        <p className="muted small">
          Invitations work once and expire after 7 days. Ask the person who invited you to send a new one.
        </p>
      </div>
    );
  }

  const invite = preview.data;
  const user = session.data?.user;
  const next = encodeURIComponent(HERE);

  return (
    <div className="stack">
      <h1 className="auth__title">Join {invite.org_name}</h1>
      <p>
        You are invited to join <strong>{invite.org_name}</strong> on Almanac as{" "}
        {invite.role === "admin" ? "an" : "a"} <strong>{invite.role}</strong>. The invitation was sent to{" "}
        <strong>{invite.email}</strong> and expires {formatDateTime(invite.expires_at)}.
      </p>
      {user ? (
        <>
          {user.email !== invite.email ? (
            <Notice tone="warning">
              You are signed in as {user.email}. The invitation was sent to {invite.email}; sign in with that
              address to accept it. This invitation is kept while you switch accounts in this tab.
            </Notice>
          ) : null}
          <FormError error={accept.error} />
          <div className="form-actions">
            {user.email !== invite.email ? (
              <Button
                variant="primary"
                pending={switchAccount.isPending}
                onClick={() => switchAccount.mutate()}
              >
                {switchAccount.isPending ? "Signing out…" : `Sign out and continue as ${invite.email}`}
              </Button>
            ) : (
              <Button variant="primary" pending={accept.isPending} onClick={() => accept.mutate()}>
                {accept.isPending ? "Joining…" : `Join as ${capitalize(invite.role)}`}
              </Button>
            )}
          </div>
        </>
      ) : (
        <>
          <p className="muted small">
            Sign in to accept. New to Almanac? Create an account with {invite.email}, confirm it, then open
            this invitation link again.
          </p>
          <div className="form-actions">
            <Link className="btn btn--primary" to={`/sign-in?next=${next}`}>
              Sign in to accept
            </Link>
            <Link className="btn btn--secondary" to={`/sign-up?next=${next}`}>
              Create an account
            </Link>
          </div>
        </>
      )}
    </div>
  );
}
