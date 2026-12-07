import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

import { OWNER_STORAGE } from "./support/paths";
import { open, ownerPages } from "./support/pages";

const WCAG = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"];

/** Serious and critical axe violations on the current page, summarized for the failure message. */
async function seriousViolations(page: Page): Promise<string[]> {
  const results = await new AxeBuilder({ page }).withTags(WCAG).analyze();
  return results.violations
    .filter((v) => v.impact === "serious" || v.impact === "critical")
    .map(
      (v) =>
        `${v.impact ?? ""} ${v.id}: ${v.help} (${v.nodes.length}x: ${v.nodes
          .slice(0, 3)
          .map((n) => n.target.join(" "))
          .join(", ")})`,
    );
}

test.describe("journey 4: accessibility (axe, WCAG 2.2 AA)", () => {
  test("sign-in page", async ({ page }) => {
    await page.goto("/sign-in");
    await expect(page.getByRole("heading", { name: "Sign in" })).toBeVisible();
    expect(await seriousViolations(page)).toEqual([]);
  });

  test.describe("signed in", () => {
    test.use({ storageState: OWNER_STORAGE });
    for (const key of ["overview", "replenishment", "sku", "settings"] as const) {
      test(`${key} page`, async ({ page }) => {
        await open(page, ownerPages()[key]);
        expect(await seriousViolations(page)).toEqual([]);
      });
    }
  });
});
