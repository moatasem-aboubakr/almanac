import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useNavigate } from "react-router";

import { API_BASE } from "../../api/client";
import { orgs } from "../../api/endpoints";
import { keys } from "../../api/queries";
import { can, useOrg } from "../../app/hooks";
import { Button } from "../../components/Button";
import { ConfirmDialog } from "../../components/Dialog";
import { useDocumentTitle } from "../../components/PageHeader";

export function DataRightsSettings() {
  useDocumentTitle("Export and deletion");
  const org = useOrg();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [confirming, setConfirming] = useState(false);
  const remove = useMutation({
    mutationFn: (typed: string) => orgs.delete(org.slug, typed),
    onSuccess: async () => {
      setConfirming(false);
      queryClient.removeQueries({ queryKey: ["org", org.slug] });
      await queryClient.invalidateQueries({ queryKey: keys.session });
      void navigate("/", { replace: true });
    },
  });

  return (
    <div className="stack stack--lg">
      {can(org, "manage_settings") ? (
        <section className="panel" aria-labelledby="export-title">
          <div className="panel__header">
            <h2 className="panel__title" id="export-title">
              Export all data
            </h2>
          </div>
          <div className="panel__body stack">
            <p>
              A ZIP file of CSV files: the organization and its members, the catalogue, daily sales, uploads,
              forecast runs, the active run’s forecasts and recommendations, and the audit log. The download
              starts straight away and is recorded in the audit log. Up to 10 exports an hour.
            </p>
            <div className="form-actions">
              <a
                className="btn btn--secondary"
                href={`${API_BASE}/orgs/${encodeURIComponent(org.slug)}/export`}
                download
              >
                Download export (ZIP)
              </a>
            </div>
          </div>
        </section>
      ) : null}
      {can(org, "delete_org") ? (
        <section className="panel panel--danger" aria-labelledby="delete-title">
          <div className="panel__header">
            <h2 className="panel__title" id="delete-title">
              Delete this organization
            </h2>
          </div>
          <div className="panel__body stack">
            <p>
              Deletes {org.name} with its sales history, catalogue, forecasts, uploaded files, API keys and
              memberships, for everyone. This cannot be undone; export the data first if you may need it.
              Cancel a paid subscription in the billing portal as well.
            </p>
            <div className="form-actions">
              <Button
                variant="danger"
                onClick={() => {
                  remove.reset();
                  setConfirming(true);
                }}
              >
                Delete organization
              </Button>
            </div>
          </div>
        </section>
      ) : null}
      <ConfirmDialog
        open={confirming}
        title={`Delete ${org.name}?`}
        confirmLabel="Delete organization for everyone"
        pendingLabel="Deleting…"
        tone="danger"
        confirmText={org.slug}
        pending={remove.isPending}
        error={remove.error}
        onConfirm={() => remove.mutate(org.slug)}
        onClose={() => setConfirming(false)}
      >
        <p>All of its data is removed permanently and every member loses access at once.</p>
      </ConfirmDialog>
    </div>
  );
}
