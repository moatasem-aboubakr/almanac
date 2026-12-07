import { screen, waitFor } from "@testing-library/react";
import { Outlet, type RouteObject } from "react-router";
import { describe, expect, it } from "vitest";

import type { Session } from "../api/types";
import { mockFetch, renderRoutes, testQueryClient } from "../test/utils";
import { safeNextPath } from "../lib/validation";
import { guestOnly, homeRedirect, rememberOrg, requireUser } from "./guards";

const session = (organizations: Session["organizations"]): Session => ({
  user: {
    id: "u1",
    email: "ada@example.com",
    display_name: "Ada",
    mfa_enabled: false,
    recovery_codes_remaining: 0,
  },
  organizations,
  csrf_token: "token",
});

const ACME = { slug: "acme", name: "Acme", role: "owner" as const, plan: "free" as const };
const GLOBEX = { slug: "globex", name: "Globex", role: "viewer" as const, plan: "team" as const };

function routes(): RouteObject[] {
  const queryClient = testQueryClient();
  return [
    {
      loader: guestOnly(queryClient),
      children: [{ path: "/sign-in", element: <h1>Sign-in page</h1> }],
    },
    { path: "/sign-in/mfa", element: <h1>MFA page</h1> },
    {
      loader: requireUser(queryClient),
      element: <Outlet />,
      children: [
        { index: true, loader: homeRedirect(queryClient) },
        { path: "/onboarding", element: <h1>Onboarding</h1> },
        { path: "/o/:slug/*", element: <h1>Organization page</h1> },
      ],
    },
  ];
}

describe("route guards", () => {
  it("sends a signed-out visitor to sign in and remembers where they were going", async () => {
    mockFetch({
      "GET /auth/session": { status: 401, body: { error: { code: "unauthenticated", message: "Sign in." } } },
    });
    const { router } = renderRoutes(routes(), "/o/acme/replenishment?page=2");

    expect(await screen.findByRole("heading", { name: "Sign-in page" })).toBeInTheDocument();
    expect(router.state.location.pathname).toBe("/sign-in");
    expect(new URLSearchParams(router.state.location.search).get("next")).toBe(
      "/o/acme/replenishment?page=2",
    );
  });

  it("sends a session waiting for its second factor to the code page", async () => {
    mockFetch({
      "GET /auth/session": { status: 401, body: { error: { code: "mfa_required", message: "Code." } } },
    });
    renderRoutes(routes(), "/o/acme");
    expect(await screen.findByRole("heading", { name: "MFA page" })).toBeInTheDocument();
  });

  it("lets a signed-in user through", async () => {
    mockFetch({ "GET /auth/session": { body: session([ACME]) } });
    renderRoutes(routes(), "/o/acme");
    expect(await screen.findByRole("heading", { name: "Organization page" })).toBeInTheDocument();
  });

  it("sends a signed-in user away from sign-in to the requested page", async () => {
    mockFetch({ "GET /auth/session": { body: session([ACME]) } });
    const { router } = renderRoutes(routes(), "/sign-in?next=%2Fo%2Facme%2Fdata");
    await waitFor(() => expect(router.state.location.pathname).toBe("/o/acme/data"));
  });

  it("ignores a next parameter that points to another site", async () => {
    mockFetch({ "GET /auth/session": { body: session([ACME]) } });
    const { router } = renderRoutes(routes(), "/sign-in?next=%2F%2Fevil.example%2Fphish");
    await waitFor(() => expect(router.state.location.pathname).toBe("/o/acme"));
  });

  it("opens onboarding for someone without an organization", async () => {
    mockFetch({ "GET /auth/session": { body: session([]) } });
    renderRoutes(routes(), "/");
    expect(await screen.findByRole("heading", { name: "Onboarding" })).toBeInTheDocument();
  });

  it("opens the organization used last", async () => {
    rememberOrg("globex");
    mockFetch({ "GET /auth/session": { body: session([ACME, GLOBEX]) } });
    const { router } = renderRoutes(routes(), "/");
    await waitFor(() => expect(router.state.location.pathname).toBe("/o/globex"));
  });

  it("opens the first organization when the remembered one is no longer available", async () => {
    rememberOrg("deleted-org");
    mockFetch({ "GET /auth/session": { body: session([ACME, GLOBEX]) } });
    const { router } = renderRoutes(routes(), "/");
    await waitFor(() => expect(router.state.location.pathname).toBe("/o/acme"));
  });
});

describe("safeNextPath", () => {
  it.each([
    ["/o/acme", "/o/acme"],
    ["/o/acme?x=1#y", "/o/acme?x=1#y"],
    ["//evil.example", null],
    ["/\\evil.example", null],
    ["https://evil.example", null],
    ["javascript:alert(1)", null],
    ["/o/acme\n", null],
    ["", null],
    [null, null],
  ])("%j -> %j", (input, expected) => {
    expect(safeNextPath(input)).toBe(expected);
  });
});
