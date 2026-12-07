import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { keys } from "../../api/queries";
import type { Organization } from "../../api/types";
import { mockFetch, renderRoutes, testQueryClient } from "../../test/utils";
import { ApiKeysSettings } from "./ApiKeys";

const ORG: Organization = {
  id: "o1",
  slug: "acme",
  name: "Acme",
  plan: "team",
  billing_status: "active",
  role: "owner",
  permissions: ["read", "write_data", "manage_members"],
  default_service_level: 0.95,
  default_lead_time_weeks: 2,
  default_review_period_weeks: 1,
  forecast_horizon_weeks: 12,
  currency: "EUR",
  limits: { max_skus: 1000, runs_per_month: 100, max_members: 10, max_api_keys: 5 },
  usage: { skus: 0, runs_this_month: 0, members: 1, pending_invitations: 0, api_keys: 0 },
  created_at: "2024-01-01T00:00:00Z",
};

const SECRET = "alm_live_0123456789abcdefSECRET";

function cachedSecrets(queryClient: ReturnType<typeof testQueryClient>): string[] {
  return queryClient
    .getMutationCache()
    .getAll()
    .map((mutation) => JSON.stringify(mutation.state))
    .filter((state) => state.includes(SECRET));
}

describe("API keys", () => {
  it("forgets the new key's secret once the panel is dismissed", async () => {
    mockFetch({
      "GET /orgs/acme": { body: ORG },
      "GET /orgs/acme/api-keys": { body: [] },
      "POST /orgs/acme/api-keys": {
        status: 201,
        body: {
          id: "k1",
          name: "Nightly sync",
          prefix: "alm_live_0123",
          scope: "read",
          created_at: "2024-01-01T00:00:00Z",
          last_used_at: null,
          expires_at: null,
          revoked_at: null,
          secret: SECRET,
        },
      },
    });
    const queryClient = testQueryClient();
    queryClient.setQueryData(keys.org("acme"), ORG);
    renderRoutes(
      [{ path: "/o/:slug/settings/api-keys", element: <ApiKeysSettings /> }],
      "/o/acme/settings/api-keys",
      queryClient,
    );
    const user = userEvent.setup();

    await user.type(screen.getByLabelText("Name"), "Nightly sync");
    await user.click(screen.getByRole("button", { name: "Create key" }));
    expect(await screen.findByLabelText("API key")).toHaveTextContent(SECRET);

    await user.click(screen.getByRole("button", { name: "I have stored the key" }));
    expect(screen.queryByLabelText("API key")).not.toBeInTheDocument();
    await waitFor(() => expect(cachedSecrets(queryClient)).toEqual([]));
  });
});
