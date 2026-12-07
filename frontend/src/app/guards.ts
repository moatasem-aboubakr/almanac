import type { QueryClient } from "@tanstack/react-query";
import { redirect, type LoaderFunctionArgs } from "react-router";

import { ApiError, setCsrfToken } from "../api/client";
import { orgQuery, sessionQuery } from "../api/queries";
import type { Session } from "../api/types";
import { safeNextPath } from "../lib/validation";

const LAST_ORG_KEY = "almanac.lastOrg";

export type SessionState = Session | "signed-out" | "mfa-pending";

export async function loadSession(queryClient: QueryClient): Promise<SessionState> {
  try {
    const session = await queryClient.query({ ...sessionQuery, staleTime: "static" });
    setCsrfToken(session.csrf_token);
    return session;
  } catch (error) {
    if (error instanceof ApiError && error.code === "unauthenticated") return "signed-out";
    if (error instanceof ApiError && error.code === "mfa_required") return "mfa-pending";
    throw error;
  }
}

export function signInPath(next?: string): string {
  const safe = safeNextPath(next);
  return safe && safe !== "/" ? `/sign-in?next=${encodeURIComponent(safe)}` : "/sign-in";
}

function pathOf(request: Request): string {
  const url = new URL(request.url);
  return `${url.pathname}${url.search}`;
}

/** Pages behind sign-in: send visitors to sign in (and back here afterwards). */
export function requireUser(queryClient: QueryClient) {
  return async ({ request }: LoaderFunctionArgs) => {
    const state = await loadSession(queryClient);
    if (state === "signed-out") throw redirect(signInPath(pathOf(request)));
    if (state === "mfa-pending") throw redirect("/sign-in/mfa");
    return null;
  };
}

/** Sign-in and sign-up: someone already signed in goes where they were heading. */
export function guestOnly(queryClient: QueryClient) {
  return async ({ request }: LoaderFunctionArgs) => {
    let state: SessionState;
    try {
      state = await loadSession(queryClient);
    } catch {
      return null;
    }
    if (typeof state === "object") {
      throw redirect(safeNextPath(new URL(request.url).searchParams.get("next")) ?? "/");
    }
    return null;
  };
}

export function rememberOrg(slug: string): void {
  try {
    localStorage.setItem(LAST_ORG_KEY, slug);
  } catch {
    // Storage can be unavailable (private mode, quota); the home page then opens the first organization.
  }
}

export function lastOrg(session: Session): string | null {
  let stored: string | null = null;
  try {
    stored = localStorage.getItem(LAST_ORG_KEY);
  } catch {
    stored = null;
  }
  const orgs = session.organizations;
  if (stored && orgs.some((o) => o.slug === stored)) return stored;
  return orgs[0]?.slug ?? null;
}

/** The home page: the last organization used, or onboarding for someone without one. */
export function homeRedirect(queryClient: QueryClient) {
  return async () => {
    const state = await loadSession(queryClient);
    if (typeof state !== "object") throw redirect("/sign-in");
    const slug = lastOrg(state);
    throw redirect(slug ? `/o/${encodeURIComponent(slug)}` : "/onboarding");
  };
}

export function orgLoader(queryClient: QueryClient) {
  return async ({ params }: LoaderFunctionArgs) => {
    const slug = params.slug ?? "";
    await queryClient.query({ ...orgQuery(slug), staleTime: "static" });
    rememberOrg(slug);
    return null;
  };
}
