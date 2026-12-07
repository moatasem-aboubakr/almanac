import { NavLink, Outlet } from "react-router";

import type { Permission } from "../../api/types";
import { can, useOrg } from "../../app/hooks";
import { PageHeader } from "../../components/PageHeader";

const TABS: { to: string; label: string; needs: Permission | null; end?: boolean }[] = [
  { to: "", label: "General", needs: null, end: true },
  { to: "members", label: "Members", needs: null },
  { to: "api-keys", label: "API keys", needs: "manage_api_keys" },
  { to: "billing", label: "Billing and usage", needs: "view_billing" },
  { to: "audit", label: "Audit log", needs: "view_audit" },
  { to: "data", label: "Export and deletion", needs: "manage_settings" },
];

export function SettingsLayout() {
  const org = useOrg();
  const base = `/o/${encodeURIComponent(org.slug)}/settings`;
  const tabs = TABS.filter(
    (tab) => tab.needs === null || can(org, tab.needs) || (tab.to === "data" && can(org, "delete_org")),
  );
  return (
    <>
      <PageHeader title="Settings" description={`Planning defaults, people and access for ${org.name}.`} />
      <nav className="subnav" aria-label="Settings">
        {tabs.map((tab) => (
          <NavLink
            key={tab.label}
            className="subnav__link"
            to={tab.to ? `${base}/${tab.to}` : base}
            end={tab.end ?? false}
          >
            {tab.label}
          </NavLink>
        ))}
      </nav>
      <Outlet />
    </>
  );
}
