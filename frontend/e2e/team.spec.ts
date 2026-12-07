import { expect, test } from "@playwright/test";

import { newPerson, ownerState, registerViaApi } from "./support/accounts";
import { waitForLink } from "./support/mail";
import { OWNER_STORAGE } from "./support/paths";

test("journey 2: invite a viewer, who joins and gets a read-only workspace", async ({ browser }) => {
  const { slug, sku } = ownerState();
  const base = `/o/${slug}`;
  const viewer = newPerson("Vic Viewer");

  await test.step("the owner invites a teammate as viewer", async () => {
    const context = await browser.newContext({ storageState: OWNER_STORAGE });
    const page = await context.newPage();
    await page.goto(`${base}/settings/members`);
    await page.getByLabel("Email address").fill(viewer.email);
    await page.getByLabel("Role").selectOption("viewer");
    await page.getByRole("button", { name: "Send invitation" }).click();
    await expect(page.getByRole("status").getByText(`Invitation sent to ${viewer.email}`)).toBeVisible();
    await expect(page.getByRole("table", { name: "Waiting to be accepted" })).toContainText(viewer.email);
    await context.close();
  });

  const context = await browser.newContext();
  const page = await context.newPage();

  await test.step("the teammate creates an account, opens the invitation and accepts it", async () => {
    await registerViaApi(context.request, viewer);
    await page.goto(await waitForLink(viewer.email, "/invitations/accept"));
    await expect(page.getByRole("heading", { name: "Join Harbour Gifts" })).toBeVisible();
    await page.getByRole("link", { name: "Sign in to accept" }).click();
    await expect(page).toHaveURL(/\/sign-in\?next=/);
    await page.getByLabel("Email").fill(viewer.email);
    await page.getByLabel("Password", { exact: true }).fill(viewer.password);
    await page.getByRole("button", { name: "Sign in" }).click();
    await page.getByRole("button", { name: "Join as Viewer" }).click();
    await expect(page).toHaveURL(new RegExp(`${base}$`));
    await expect(page.getByRole("button", { name: /^Organization: Harbour Gifts/ })).toContainText("Viewer");
  });

  await test.step("the viewer can read forecasts and orders", async () => {
    await expect(page.getByRole("heading", { level: 1, name: "Overview" })).toBeVisible();
    await page.goto(`${base}/replenishment`);
    await expect(page.getByRole("table", { name: /Order recommendations/ })).toBeVisible();
    await expect(page.getByRole("button", { name: /Export purchase list/ })).toHaveCount(0);
    await page.goto(`${base}/skus/${encodeURIComponent(sku)}`);
    await expect(page.locator("svg.chart__svg[role='img']")).toBeVisible();
  });

  await test.step("but sees no upload, run or admin controls", async () => {
    await page.goto(`${base}/data`);
    await expect(page.getByText("Your role can view data but not upload it.")).toBeVisible();
    await expect(page.getByRole("heading", { name: "Upload a file" })).toHaveCount(0);
    await expect(page.locator("input[type='file']")).toHaveCount(0);

    await page.goto(`${base}/runs`);
    await expect(page.getByRole("heading", { level: 1, name: "Forecast runs" })).toBeVisible();
    await expect(page.getByRole("button", { name: "Start a forecast" })).toHaveCount(0);

    await page.goto(`${base}/start`);
    await expect(page.getByText("Your role can view forecasts but not load data.")).toBeVisible();
    await expect(page.getByRole("button", { name: "Load demo data" })).toHaveCount(0);

    await page.goto(`${base}/settings/members`);
    await expect(page.getByRole("heading", { name: "Members" })).toBeVisible();
    await expect(page.getByRole("button", { name: "Send invitation" })).toHaveCount(0);
  });

  await test.step("and the API refuses its writes", async () => {
    const csrf = (await context.cookies()).find((c) => c.name === "almanac_csrf")?.value ?? "";
    const response = await context.request.post(`/api/v1/orgs/${slug}/runs`, {
      data: {},
      headers: { "X-CSRF-Token": csrf },
    });
    expect(response.status()).toBe(403);
  });

  await context.close();
});
