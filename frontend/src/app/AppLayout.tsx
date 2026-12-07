import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { Link, NavLink, Outlet, useLocation, useNavigate, useParams } from "react-router";

import { auth } from "../api/endpoints";
import { setCsrfToken } from "../api/client";
import type { Session } from "../api/types";
import { useNotify } from "../components/Toasts";
import { capitalize } from "../lib/format";
import { errorMessage } from "../lib/errors";
import { Brand } from "./Brand";
import { DisclosureMenu } from "./Disclosure";
import { lastOrg } from "./guards";
import { useSession } from "./hooks";

const SECTIONS = [
  { to: "", label: "Overview", end: true },
  { to: "replenishment", label: "Replenishment", end: false },
  { to: "data", label: "Data", end: false },
  { to: "runs", label: "Forecast runs", end: false },
  { to: "monitoring", label: "Monitoring", end: false },
  { to: "settings", label: "Settings", end: false },
];

function OrgSwitcher({ session, current }: { session: Session; current: string | null }) {
  const org = session.organizations.find((o) => o.slug === current);
  return (
    <DisclosureMenu
      buttonClassName="org-switcher__button"
      // The accessible name comes from the visible text (WCAG 2.5.3, label in name), with hidden context.
      buttonContent={
        <>
          <span>
            {org ? <span className="visually-hidden">Organization:</span> : null}{" "}
            <span className="org-switcher__name">{org?.name ?? "Choose an organization"}</span>
            {org ? (
              <span className="org-switcher__meta">
                <span className="visually-hidden">,</span> {capitalize(org.role)} · {capitalize(org.plan)}{" "}
                plan
                <span className="visually-hidden">. Switch organization</span>
              </span>
            ) : null}
          </span>
          <span className="org-switcher__chevron" aria-hidden="true" />
        </>
      }
    >
      <ul className="list-plain">
        {session.organizations.map((o) => (
          <li key={o.slug}>
            <Link
              className="menu__item"
              to={`/o/${encodeURIComponent(o.slug)}`}
              aria-current={o.slug === current ? "page" : undefined}
            >
              <span>{o.name}</span>
              <span className="caption">{capitalize(o.role)}</span>
            </Link>
          </li>
        ))}
        <li className="menu__separator" aria-hidden="true" />
        <li>
          <Link className="menu__item" to="/onboarding">
            New organization
          </Link>
        </li>
      </ul>
    </DisclosureMenu>
  );
}

function AccountMenu({ session }: { session: Session }) {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const notify = useNotify();
  const signOut = useMutation({
    mutationFn: auth.logout,
    onSettled: () => {
      setCsrfToken(null);
      queryClient.clear();
      void navigate("/sign-in", { replace: true });
    },
    onError: (error) => notify(errorMessage(error), "error"),
  });
  return (
    <DisclosureMenu
      buttonClassName="org-switcher__button"
      menuClassName="menu menu--up"
      buttonContent={
        <>
          <span>
            <span className="visually-hidden">Account:</span>{" "}
            <span className="org-switcher__name">{session.user.display_name}</span>
            <span className="org-switcher__meta">
              <span className="visually-hidden">,</span> {session.user.email}
            </span>
          </span>
          <span className="org-switcher__chevron" aria-hidden="true" />
        </>
      }
    >
      <ul className="list-plain">
        <li>
          <Link className="menu__item" to="/account">
            Account and security
          </Link>
        </li>
        <li>
          <button
            type="button"
            className="menu__item"
            disabled={signOut.isPending}
            onClick={() => signOut.mutate()}
          >
            {signOut.isPending ? "Signing out…" : "Sign out"}
          </button>
        </li>
      </ul>
    </DisclosureMenu>
  );
}

export function AppLayout() {
  const session = useSession();
  const params = useParams();
  const location = useLocation();
  const current = params.slug ?? lastOrg(session);
  const [menuOpenAt, setMenuOpenAt] = useState<string | null>(null);
  const menuOpen = menuOpenAt === location.pathname;
  const main = useRef<HTMLElement>(null);
  const firstRender = useRef(true);

  useEffect(() => {
    if (firstRender.current) {
      firstRender.current = false;
      return;
    }
    main.current?.focus({ preventScroll: true });
  }, [location.pathname]);

  const base = current ? `/o/${encodeURIComponent(current)}` : null;

  return (
    <div className="app">
      <a className="skip-link" href="#main">
        Skip to main content
      </a>
      <header className="topbar">
        <Brand to={base ?? "/"} />
        <button
          type="button"
          className="btn btn--secondary"
          aria-expanded={menuOpen}
          aria-controls="sidebar"
          onClick={() => setMenuOpenAt(menuOpen ? null : location.pathname)}
        >
          {menuOpen ? "Close menu" : "Menu"}
        </button>
      </header>
      <aside className="sidebar" id="sidebar" data-open={menuOpen}>
        <div className="sidebar__brand">
          <Brand to={base ?? "/"} />
        </div>
        <OrgSwitcher session={session} current={current} />
        {base ? (
          <nav className="nav" aria-label="Sections">
            {SECTIONS.map((section) => (
              <NavLink
                key={section.label}
                to={section.to ? `${base}/${section.to}` : base}
                end={section.end}
                className="nav__link"
              >
                {section.label}
              </NavLink>
            ))}
          </nav>
        ) : (
          <p className="small muted">
            <Link to="/onboarding">Create an organization</Link> to start planning.
          </p>
        )}
        <div className="sidebar__footer">
          <AccountMenu session={session} />
        </div>
      </aside>
      <main className="main" id="main" tabIndex={-1} ref={main}>
        <div className="main__inner">
          <Outlet />
        </div>
      </main>
    </div>
  );
}
