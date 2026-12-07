import { expect, test } from "@playwright/test";

import { newPerson, saveOwnerState } from "./support/accounts";
import { waitForLink } from "./support/mail";
import { OWNER_STORAGE } from "./support/paths";

/** "12% chance of running out" (or "<1%", "0.4%") as a probability. */
function riskOf(text: string): number {
  const match = /([\d.]+)%/.exec(text);
  if (!match?.[1]) throw new Error(`no percentage in ${JSON.stringify(text)}`);
  return Number(match[1]) / 100;
}

test("journey 1: sign up, verify, create an organization, forecast the demo data and read the orders", async ({
  page,
}) => {
  // Demo data loads in seconds; the forecast takes 15-60 s depending on the machine.
  test.setTimeout(240_000);
  const owner = newPerson("Ada Owner");

  await test.step("sign up", async () => {
    await page.goto("/sign-up");
    await page.getByLabel("Your name").fill(owner.name);
    await page.getByLabel("Work email").fill(owner.email);
    await page.getByLabel("Password", { exact: true }).fill(owner.password);
    await page.getByRole("button", { name: "Create account" }).click();
    await expect(page).toHaveURL(/\/check-email/);
  });

  await test.step("confirm the address with the emailed link and the password", async () => {
    await page.goto(await waitForLink(owner.email, "/verify-email"));
    // The single-use token leaves the address bar as soon as the page reads it.
    await expect(page).toHaveURL(/\/verify-email$/);
    await page.getByLabel("Password", { exact: true }).fill(owner.password);
    await page.getByRole("button", { name: "Confirm email" }).click();
    await expect(page.getByRole("heading", { name: "Email confirmed" })).toBeVisible();
    await page.getByRole("link", { name: "Sign in" }).click();
  });

  await test.step("sign in and land on onboarding", async () => {
    await page.getByLabel("Email").fill(owner.email);
    await page.getByLabel("Password", { exact: true }).fill(owner.password);
    await page.getByRole("button", { name: "Sign in" }).click();
    await expect(page).toHaveURL(/\/onboarding$/);
  });

  let slug = "";
  await test.step("create an organization", async () => {
    await page.getByLabel("Organization name").fill("Harbour Gifts");
    await page.getByRole("button", { name: "Create organization" }).click();
    await expect(page).toHaveURL(/\/o\/[^/]+\/start$/);
    slug = new URL(page.url()).pathname.split("/")[2] ?? "";
    expect(slug).toMatch(/^harbour-gifts/);
  });

  let runId = "";
  await test.step("load the demo data and start the first forecast", async () => {
    await page.getByRole("button", { name: "Load demo data" }).click();
    const start = page.getByRole("button", { name: "Start the first forecast" });
    await expect(start).toBeEnabled({ timeout: 90_000 });
    await expect(page.getByText("Loaded")).toHaveCount(2);
    await start.click();
    await expect(page).toHaveURL(/\/runs\/[0-9a-f-]+$/);
    runId = new URL(page.url()).pathname.split("/").at(-1) ?? "";
  });

  await test.step("wait for the run to succeed", async () => {
    await expect(page.getByText("Succeeded", { exact: true })).toBeVisible({ timeout: 180_000 });
    await expect(page.getByRole("heading", { name: "Provenance" })).toBeVisible();
  });

  let sku = "";
  await test.step("replenishment lists orders by risk without an order", async () => {
    await page.getByRole("link", { name: "See its orders" }).click();
    await expect(page).toHaveURL(new RegExp(`/o/${slug}/replenishment$`));
    const table = page.getByRole("table", { name: /Order recommendations/ });
    await expect(table).toBeVisible();
    await expect(table.getByRole("columnheader", { name: "Risk without an order" })).toHaveAttribute(
      "aria-sort",
      "descending",
    );
    const rows = table.locator("tbody > tr");
    expect(await rows.count()).toBeGreaterThan(5);
    const risks = (await rows.locator("td:nth-child(8)").allInnerTexts()).map(riskOf);
    expect(risks.length).toBeGreaterThan(5);
    for (let i = 1; i < risks.length; i += 1) {
      expect(risks[i], `row ${i + 1} is not riskier than row ${i}`).toBeLessThanOrEqual(risks[i - 1] ?? 1);
    }
    sku = (await rows.first().getByRole("rowheader").innerText()).trim();
    expect(sku).not.toBe("");
  });

  await test.step("a SKU page shows the fan chart", async () => {
    await page.getByRole("link", { name: sku, exact: true }).first().click();
    await expect(page).toHaveURL(new RegExp(`/skus/${encodeURIComponent(sku)}$`));
    await expect(page.getByRole("heading", { level: 1, name: sku })).toBeVisible();
    const chart = page.locator("svg.chart__svg[role='img']");
    await expect(chart).toBeVisible();
    await expect(chart.locator(".chart__band-90")).toHaveCount(1);
    await expect(chart.locator(".chart__median")).toHaveCount(1);
    await expect(chart.locator(".chart__history")).toHaveCount(1);
    await expect(page.getByRole("heading", { name: "Order recommendation" })).toBeVisible();
  });

  await page.context().storageState({ path: OWNER_STORAGE });
  saveOwnerState({ owner, slug, runId, sku });
});
