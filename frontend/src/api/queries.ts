import { queryOptions } from "@tanstack/react-query";

import { account, data, decisions, orgs, runs, billing, auth } from "./endpoints";
import type { RecommendationQuery, Run, SkuListQuery, Upload } from "./types";

const POLL_MS = 2000;

export const keys = {
  session: ["session"] as const,
  accountSessions: ["account", "sessions"] as const,
  org: (slug: string) => ["org", slug] as const,
  members: (slug: string) => ["org", slug, "members"] as const,
  invitations: (slug: string) => ["org", slug, "invitations"] as const,
  apiKeys: (slug: string) => ["org", slug, "api-keys"] as const,
  audit: (slug: string) => ["org", slug, "audit"] as const,
  uploads: (slug: string) => ["org", slug, "uploads"] as const,
  upload: (slug: string, id: string) => ["org", slug, "uploads", id] as const,
  skus: (slug: string) => ["org", slug, "skus"] as const,
  sku: (slug: string, code: string) => ["org", slug, "sku", code] as const,
  runs: (slug: string) => ["org", slug, "runs"] as const,
  run: (slug: string, id: string) => ["org", slug, "runs", id] as const,
  recommendations: (slug: string) => ["org", slug, "recommendations"] as const,
  overview: (slug: string) => ["org", slug, "overview"] as const,
  monitoring: (slug: string) => ["org", slug, "monitoring"] as const,
  billing: (slug: string) => ["org", slug, "billing"] as const,
};

export const isRunInFlight = (run: Pick<Run, "status">) =>
  run.status === "queued" || run.status === "running";
export const isUploadInFlight = (upload: Pick<Upload, "status">) =>
  upload.status === "pending" || upload.status === "processing";

export const sessionQuery = queryOptions({
  queryKey: keys.session,
  queryFn: ({ signal }) => auth.session(signal),
  staleTime: 60_000,
  retry: false,
});

export const accountSessionsQuery = queryOptions({
  queryKey: keys.accountSessions,
  queryFn: () => account.sessions(),
});

export const orgQuery = (slug: string) =>
  queryOptions({ queryKey: keys.org(slug), queryFn: () => orgs.get(slug), staleTime: 30_000 });

export const membersQuery = (slug: string) =>
  queryOptions({ queryKey: keys.members(slug), queryFn: () => orgs.members(slug) });

export const invitationsQuery = (slug: string) =>
  queryOptions({ queryKey: keys.invitations(slug), queryFn: () => orgs.invitations(slug) });

export const apiKeysQuery = (slug: string) =>
  queryOptions({ queryKey: keys.apiKeys(slug), queryFn: () => orgs.apiKeys(slug) });

export const uploadsQuery = (slug: string, page: number) =>
  queryOptions({
    queryKey: [...keys.uploads(slug), { page }],
    queryFn: () => data.uploads(slug, page),
    refetchInterval: (query) => (query.state.data?.items.some(isUploadInFlight) ? POLL_MS : false),
  });

export const uploadQuery = (slug: string, id: string) =>
  queryOptions({
    queryKey: keys.upload(slug, id),
    queryFn: () => data.getUpload(slug, id),
    refetchInterval: (query) => (query.state.data && isUploadInFlight(query.state.data) ? POLL_MS : false),
  });

export const skusQuery = (slug: string, params: SkuListQuery) =>
  queryOptions({
    queryKey: [...keys.skus(slug), params],
    queryFn: () => data.skus(slug, params),
    placeholderData: (previous) => previous,
  });

export const skuQuery = (slug: string, code: string) =>
  queryOptions({ queryKey: keys.sku(slug, code), queryFn: () => data.sku(slug, code) });

export const runsQuery = (slug: string, page: number) =>
  queryOptions({
    queryKey: [...keys.runs(slug), "list", { page }],
    queryFn: () => runs.list(slug, page),
    refetchInterval: (query) => (query.state.data?.items.some(isRunInFlight) ? POLL_MS : false),
  });

export const runQuery = (slug: string, id: string) =>
  queryOptions({
    queryKey: keys.run(slug, id),
    queryFn: () => runs.get(slug, id),
    refetchInterval: (query) => (query.state.data && isRunInFlight(query.state.data) ? POLL_MS : false),
  });

export const recommendationsQuery = (slug: string, params: RecommendationQuery) =>
  queryOptions({
    queryKey: [...keys.recommendations(slug), params],
    queryFn: () => decisions.recommendations(slug, params),
    placeholderData: (previous) => previous,
  });

export const overviewQuery = (slug: string) =>
  queryOptions({ queryKey: keys.overview(slug), queryFn: () => decisions.overview(slug) });

export const monitoringQuery = (slug: string) =>
  queryOptions({ queryKey: keys.monitoring(slug), queryFn: () => decisions.monitoring(slug) });

export const billingQuery = (slug: string) =>
  queryOptions({ queryKey: keys.billing(slug), queryFn: () => billing.get(slug) });
