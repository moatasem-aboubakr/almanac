import { useSuspenseQuery } from "@tanstack/react-query";
import { useParams } from "react-router";

import { orgQuery, sessionQuery } from "../api/queries";
import type { Organization, Permission, Session } from "../api/types";

/** The signed-in session; available on every page behind the sign-in guard. */
export function useSession(): Session {
  return useSuspenseQuery(sessionQuery).data;
}

export function useOrgSlug(): string {
  const { slug } = useParams();
  if (!slug) throw new Error("useOrgSlug must be used under /o/:slug");
  return slug;
}

/** The current organization; preloaded by the organization route. */
export function useOrg(): Organization {
  return useSuspenseQuery(orgQuery(useOrgSlug())).data;
}

export function can(org: Pick<Organization, "permissions">, permission: Permission): boolean {
  return org.permissions.includes(permission);
}
