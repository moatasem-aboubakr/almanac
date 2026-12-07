import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { keys } from "../api/queries";
import type { Session } from "../api/types";
import { renderRoutes, testQueryClient } from "../test/utils";
import { AppLayout } from "./AppLayout";

const session: Session = {
  user: {
    id: "u1",
    email: "ada@example.com",
    display_name: "Ada",
    mfa_enabled: false,
    recovery_codes_remaining: 0,
  },
  organizations: [{ slug: "acme", name: "Acme", role: "owner", plan: "free" }],
  csrf_token: "token",
};

function renderLayout() {
  const queryClient = testQueryClient();
  queryClient.setQueryData(keys.session, session);
  return renderRoutes([{ path: "/o/:slug", element: <AppLayout /> }], "/o/acme", queryClient);
}

describe("AppLayout menus", () => {
  // WCAG 2.5.3 (label in name): speech users say what they see, so the accessible name must contain it.
  it("names the organization switcher with its visible text plus context", async () => {
    renderLayout();
    const button = await screen.findByRole("button", {
      name: "Organization: Acme, Owner · Free plan. Switch organization",
    });
    expect(button).not.toHaveAttribute("aria-label");
    expect(button).toHaveTextContent("Acme");
    expect(button).toHaveTextContent("Owner · Free plan");
  });

  it("names the account menu with the visible name and email", async () => {
    renderLayout();
    const button = await screen.findByRole("button", { name: "Account: Ada, ada@example.com" });
    expect(button).not.toHaveAttribute("aria-label");
  });
});
