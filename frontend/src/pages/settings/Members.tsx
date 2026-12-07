import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type SubmitEvent } from "react";
import { useNavigate } from "react-router";

import { orgs } from "../../api/endpoints";
import { invitationsQuery, keys, membersQuery } from "../../api/queries";
import type { InvitableRole, Member, Organization, Role } from "../../api/types";
import { can, useOrg, useSession } from "../../app/hooks";
import { Button } from "../../components/Button";
import { ConfirmDialog } from "../../components/Dialog";
import { EmptyState, FormError, QueryError, SkeletonRows } from "../../components/Feedback";
import { SelectField, TextField } from "../../components/Field";
import { useDocumentTitle } from "../../components/PageHeader";
import { useNotify } from "../../components/Toasts";
import { errorMessage } from "../../lib/errors";
import { capitalize, formatDate, formatDateTime, formatInteger, plural } from "../../lib/format";
import { useFieldErrors } from "../../lib/useFieldErrors";
import { emailProblem } from "../../lib/validation";

export const ROLE_HELP: Record<Role, string> = {
  owner: "Everything, including billing and deleting the organization",
  admin: "Members, API keys, settings, billing view and the audit log",
  analyst: "Uploads data, runs forecasts and exports",
  viewer: "Reads forecasts and recommendations",
};

/** Roles the current user may give, following the server's rule that only owners manage owners and admins. */
export function assignableRoles(org: Pick<Organization, "role">, target?: Role): Role[] {
  if (org.role === "owner") return ["owner", "admin", "analyst", "viewer"];
  if (org.role === "admin" && target !== "owner" && target !== "admin") return ["analyst", "viewer"];
  return [];
}

/** Seats in use; pending invitations hold a seat, as the server counts them against the member limit. */
export function seatsText(org: Pick<Organization, "usage" | "limits" | "plan">): string {
  const { members, pending_invitations: pending } = org.usage;
  const used =
    pending > 0 ? `${plural(members, "member")} + ${formatInteger(pending)} invited` : formatInteger(members);
  return `${used} of ${formatInteger(org.limits.max_members)} seats on the ${capitalize(org.plan)} plan`;
}

export function MembersSettings() {
  useDocumentTitle("Members");
  const org = useOrg();
  const manage = can(org, "manage_members");
  return (
    <div className="stack stack--lg">
      <MembersTable org={org} />
      {manage ? <Invitations org={org} /> : null}
    </div>
  );
}

function MembersTable({ org }: { org: Organization }) {
  const session = useSession();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const notify = useNotify();
  const members = useQuery(membersQuery(org.slug));
  const [removing, setRemoving] = useState<Member | null>(null);

  const changeRole = useMutation({
    mutationFn: ({ userId, role }: { userId: string; role: Role }) => orgs.changeRole(org.slug, userId, role),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: keys.members(org.slug) });
      notify("Role changed.");
    },
    onError: (error) => notify(errorMessage(error), "error"),
  });
  const remove = useMutation({
    mutationFn: (member: Member) => orgs.removeMember(org.slug, member.user_id),
    onSuccess: async (_, member) => {
      setRemoving(null);
      if (member.user_id === session.user.id) {
        await queryClient.invalidateQueries({ queryKey: keys.session });
        void navigate("/");
        return;
      }
      await queryClient.invalidateQueries({ queryKey: ["org", org.slug] });
      notify(`${member.display_name} was removed.`);
    },
  });

  const self = removing?.user_id === session.user.id;

  return (
    <section className="panel" aria-labelledby="members-title">
      <div className="panel__header">
        <h2 className="panel__title" id="members-title">
          Members
        </h2>
        <span className="small muted">{seatsText(org)}</span>
      </div>
      {members.isPending ? (
        <SkeletonRows rows={3} label="Loading members" />
      ) : members.isError ? (
        <div className="panel__body">
          <QueryError error={members.error} onRetry={() => void members.refetch()} />
        </div>
      ) : (
        <div className="table-wrap">
          <table className="table table--sticky-first">
            <thead>
              <tr>
                <th scope="col">Name</th>
                <th scope="col">Email</th>
                <th scope="col">Role</th>
                <th scope="col">Joined</th>
                <th scope="col">
                  <span className="visually-hidden">Actions</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {members.data.map((member) => {
                const isSelf = member.user_id === session.user.id;
                const roles = isSelf ? [] : assignableRoles(org, member.role);
                const canRemove = isSelf || roles.length > 0;
                return (
                  <tr key={member.user_id}>
                    <th scope="row">
                      {member.display_name}
                      {isSelf ? <span className="muted"> (you)</span> : null}
                    </th>
                    <td>{member.email}</td>
                    <td>
                      {roles.length > 0 ? (
                        <select
                          className="select"
                          aria-label={`Role of ${member.display_name}`}
                          value={member.role}
                          disabled={changeRole.isPending}
                          onChange={(event) =>
                            changeRole.mutate({
                              userId: member.user_id,
                              role: roles.find((r) => r === event.target.value) ?? member.role,
                            })
                          }
                        >
                          {roles.map((role) => (
                            <option key={role} value={role}>
                              {capitalize(role)}
                            </option>
                          ))}
                        </select>
                      ) : (
                        capitalize(member.role)
                      )}
                    </td>
                    <td>{formatDate(member.joined_at)}</td>
                    <td>
                      {canRemove ? (
                        <Button small variant="danger" onClick={() => setRemoving(member)}>
                          {isSelf ? "Leave" : "Remove"}
                          {isSelf ? null : <span className="visually-hidden"> {member.display_name}</span>}
                        </Button>
                      ) : null}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      <ConfirmDialog
        open={removing !== null}
        title={self ? `Leave ${org.name}?` : `Remove ${removing?.display_name ?? ""}?`}
        confirmLabel={self ? "Leave organization" : "Remove member"}
        pendingLabel={self ? "Leaving…" : "Removing…"}
        tone="danger"
        pending={remove.isPending}
        error={remove.error}
        onConfirm={() => removing && remove.mutate(removing)}
        onClose={() => {
          setRemoving(null);
          remove.reset();
        }}
      >
        <p>
          {self
            ? "You lose access to its data straight away. Someone with the admin or owner role can invite you again."
            : `${removing?.email ?? ""} loses access straight away. Their past actions stay in the audit log.`}
        </p>
      </ConfirmDialog>
    </section>
  );
}

function Invitations({ org }: { org: Organization }) {
  const queryClient = useQueryClient();
  const notify = useNotify();
  const invitations = useQuery(invitationsQuery(org.slug));
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<InvitableRole>("analyst");
  const { formRef, errors, check, fromServer } = useFieldErrors();
  const roles = assignableRoles(org).filter((r): r is InvitableRole => r !== "owner");

  const invite = useMutation({
    mutationFn: () => orgs.invite(org.slug, email.trim(), role),
    onSuccess: async (created) => {
      setEmail("");
      await queryClient.invalidateQueries({ queryKey: keys.invitations(org.slug) });
      await queryClient.invalidateQueries({ queryKey: keys.org(org.slug) });
      notify(`Invitation sent to ${created.email}.`);
    },
    onError: fromServer,
  });
  const revoke = useMutation({
    mutationFn: (id: string) => orgs.revokeInvitation(org.slug, id),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: keys.invitations(org.slug) });
      // The seat count includes pending invitations.
      await queryClient.invalidateQueries({ queryKey: keys.org(org.slug) });
      notify("Invitation withdrawn.");
    },
    onError: (error) => notify(errorMessage(error), "error"),
  });

  const submit = (event: SubmitEvent) => {
    event.preventDefault();
    if (check({ email: emailProblem(email) })) invite.mutate();
  };

  return (
    <section className="panel" aria-labelledby="invite-title">
      <div className="panel__header">
        <h2 className="panel__title" id="invite-title">
          Invitations
        </h2>
      </div>
      <div className="panel__body stack">
        <form ref={formRef} className="form form--narrow" onSubmit={submit} noValidate>
          <FormError error={errors.email ? null : invite.error} />
          <TextField
            label="Email address"
            type="email"
            autoComplete="off"
            value={email}
            error={errors.email}
            onChange={(event) => setEmail(event.target.value)}
          />
          <SelectField
            label="Role"
            value={role}
            help={ROLE_HELP[role]}
            onChange={(event) => setRole(roles.find((r) => r === event.target.value) ?? "analyst")}
          >
            {roles.map((r) => (
              <option key={r} value={r}>
                {capitalize(r)}
              </option>
            ))}
          </SelectField>
          <div className="form-actions">
            <Button type="submit" variant="primary" pending={invite.isPending}>
              {invite.isPending ? "Sending…" : "Send invitation"}
            </Button>
            <span className="small muted">The link in the email works for 7 days.</span>
          </div>
        </form>
      </div>
      {invitations.isPending ? (
        <SkeletonRows rows={2} label="Loading invitations" />
      ) : invitations.isError ? (
        <div className="panel__body">
          <QueryError error={invitations.error} onRetry={() => void invitations.refetch()} />
        </div>
      ) : invitations.data.length === 0 ? (
        <EmptyState>No invitations waiting. People you invite appear here until they join.</EmptyState>
      ) : (
        <div className="table-wrap">
          <table className="table">
            <caption>Waiting to be accepted</caption>
            <thead>
              <tr>
                <th scope="col">Email</th>
                <th scope="col">Role</th>
                <th scope="col">Sent</th>
                <th scope="col">Expires</th>
                <th scope="col">
                  <span className="visually-hidden">Actions</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {invitations.data.map((invitation) => (
                <tr key={invitation.id}>
                  <th scope="row">{invitation.email}</th>
                  <td>{capitalize(invitation.role)}</td>
                  <td>{formatDateTime(invitation.created_at)}</td>
                  <td>{formatDateTime(invitation.expires_at)}</td>
                  <td>
                    <Button
                      small
                      variant="quiet"
                      disabled={revoke.isPending}
                      onClick={() => revoke.mutate(invitation.id)}
                    >
                      Withdraw<span className="visually-hidden"> the invitation to {invitation.email}</span>
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
