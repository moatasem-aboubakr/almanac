import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useNavigate } from "react-router";

import { orgs } from "../../api/endpoints";
import { keys } from "../../api/queries";
import { can, useOrg } from "../../app/hooks";
import { Button } from "../../components/Button";
import { ConfirmDialog } from "../../components/Dialog";
import { useDocumentTitle } from "../../components/PageHeader";
import { useNotify } from "../../components/Toasts";
import { saveFile } from "../../lib/download";
import { errorMessage } from "../../lib/errors";

export function DataRightsSettings() {
  useDocumentTitle("Export and deletion");
  const org = useOrg();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const notify = useNotify();
  const [confirming, setConfirming] = useState(false);
  const exportData = useMutation({
    mutationFn: () => orgs.exportData(org.slug),
    onSuccess: (file) => {
      saveFile(file);
      notify("Export downloaded.");
    },
    onError: (error) => notify(errorMessage(error), "error"),
  });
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
              forecast runs, the active run’s forecasts and recommendations, and the audit log. Each export is
              recorded in the audit log. Up to 10 exports an hour for the organization, and 20 an hour for you
              across all your organizations.
            </p>
            <div className="form-actions">
              <Button variant="secondary" pending={exportData.isPending} onClick={() => exportData.mutate()}>
                {exportData.isPending ? "Preparing…" : "Download export (ZIP)"}
              </Button>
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
              memberships, for everyone. This cannot be undone; export the data first if you may need it. A
              paid subscription is cancelled at the same time.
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
