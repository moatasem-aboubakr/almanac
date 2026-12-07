import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import type { Organization } from "../../api/types";
import { testOrg } from "../../test/fixtures";
import { mockFetch, renderPage } from "../../test/utils";
import { StartRunButton } from "./StartRun";

async function openDialog(org: Organization) {
  renderPage(<StartRunButton org={org} />);
  await userEvent.setup().click(screen.getByRole("button", { name: "Start a forecast" }));
}

describe("starting a forecast run", () => {
  it("shows the runs left and which runs count", async () => {
    await openDialog(testOrg({ usage: { ...testOrg().usage, runs_this_month: 7 } }));
    expect(screen.getByText(/3 of 10 runs left this month/)).toHaveTextContent(
      "including failed and cancelled runs",
    );
  });

  it("warns when no runs are left and links owners to billing", async () => {
    await openDialog(testOrg({ usage: { ...testOrg().usage, runs_this_month: 10 } }));
    expect(screen.getByText("No forecast runs left this month")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Change the plan/ })).toHaveAttribute(
      "href",
      "/o/acme/settings/billing",
    );
  });

  it("asks others to talk to an owner", async () => {
    await openDialog(
      testOrg({
        role: "analyst",
        permissions: ["read", "write_data"],
        usage: { ...testOrg().usage, runs_this_month: 10 },
      }),
    );
    expect(screen.getByText(/Ask an owner to change the plan/)).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /Change the plan/ })).not.toBeInTheDocument();
  });

  it("turns a plan-limit refusal into a notice with the way out", async () => {
    mockFetch({
      "POST /orgs/acme/runs": {
        status: 403,
        body: {
          error: {
            code: "plan_limit",
            message: "The free plan allows 200 SKUs. Upgrade the plan to add more.",
            details: { resource: "SKUs" },
          },
        },
      },
    });
    await openDialog(testOrg());
    await userEvent.setup().click(screen.getByRole("button", { name: "Start forecast" }));
    expect(await screen.findByText("The plan's limit is reached")).toBeInTheDocument();
    expect(screen.getByText(/allows 200 SKUs/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Change the plan/ })).toBeInTheDocument();
  });
});
