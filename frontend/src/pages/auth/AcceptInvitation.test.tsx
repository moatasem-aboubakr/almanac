import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { mockFetch, renderRoutes } from "../../test/utils";
import { AcceptInvitation } from "./AcceptInvitation";

const PREVIEW = {
  org_name: "Corner Shop",
  role: "member",
  email: "ada@example.com",
  expires_at: "2030-01-01T00:00:00Z",
};

describe("accepting an invitation", () => {
  it("keeps the token out of the address bar while the invitee signs in", async () => {
    const previewed: string[] = [];
    mockFetch({
      "GET /auth/session": { status: 401, body: { error: { code: "unauthenticated", message: "Sign in." } } },
      "POST /invitations/preview": (init) => {
        const body = typeof init.body === "string" ? init.body : "{}";
        previewed.push((JSON.parse(body) as { token: string }).token);
        return { body: PREVIEW };
      },
    });
    const { router } = renderRoutes(
      [
        { path: "/invitations/accept", element: <AcceptInvitation /> },
        { path: "/sign-in", element: <h1>Sign-in page</h1> },
      ],
      "/invitations/accept?token=secret-invite-token",
    );
    const user = userEvent.setup();

    await screen.findByRole("heading", { name: "Join Corner Shop" });
    await waitFor(() => expect(router.state.location.search).toBe(""));
    for (const link of screen.getAllByRole("link")) {
      expect(link.getAttribute("href")).not.toContain("secret-invite-token");
    }

    await user.click(screen.getByRole("link", { name: "Sign in to accept" }));
    await screen.findByRole("heading", { name: "Sign-in page" });
    const { pathname, search } = router.state.location;
    expect(`${pathname}${search}`).toBe(`/sign-in?next=${encodeURIComponent("/invitations/accept")}`);

    // Signing in returns to the token-free address; the token is still known in memory.
    await router.navigate("/invitations/accept", { replace: true });
    await screen.findByRole("heading", { name: "Join Corner Shop" });
    expect(new Set(previewed)).toEqual(new Set(["secret-invite-token"]));
    expect(router.state.location.search).toBe("");
  });

  it("lets someone signed in with another address sign out and come back to the invitation", async () => {
    let signedIn = true;
    mockFetch({
      "GET /auth/session": () =>
        signedIn
          ? {
              body: {
                user: {
                  id: "u2",
                  email: "grace@example.com",
                  display_name: "Grace",
                  mfa_enabled: false,
                  recovery_codes_remaining: 0,
                },
                organizations: [],
                csrf_token: "csrf",
              },
            }
          : { status: 401, body: { error: { code: "unauthenticated", message: "Sign in." } } },
      "POST /auth/logout": () => {
        signedIn = false;
        return { status: 204 };
      },
      "POST /invitations/preview": { body: PREVIEW },
    });
    const { router } = renderRoutes(
      [
        { path: "/invitations/accept", element: <AcceptInvitation /> },
        { path: "/sign-in", element: <h1>Sign-in page</h1> },
      ],
      "/invitations/accept?token=other-invite-token",
    );
    const user = userEvent.setup();

    await screen.findByText(/You are signed in as grace@example.com/);
    expect(screen.queryByRole("button", { name: /Join as/ })).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Sign out and continue as ada@example.com" }));

    await screen.findByRole("heading", { name: "Sign-in page" });
    const { pathname, search } = router.state.location;
    expect(`${pathname}${search}`).toBe(`/sign-in?next=${encodeURIComponent("/invitations/accept")}`);
    expect(signedIn).toBe(false);

    // After signing in as the invited address, the invitation is still known in this tab.
    signedIn = true;
    await router.navigate("/invitations/accept", { replace: true });
    await screen.findByRole("heading", { name: "Join Corner Shop" });
  });
});
