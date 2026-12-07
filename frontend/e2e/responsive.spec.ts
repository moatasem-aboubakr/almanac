import { mkdirSync } from "node:fs";
import path from "node:path";

import { expect, test, type Page } from "@playwright/test";

import { OWNER_STORAGE, SCREENSHOT_DIR } from "./support/paths";
import { open, ownerPages } from "./support/pages";

const VIEWPORTS = {
  phone: { width: 390, height: 844 },
  tablet: { width: 820, height: 1180 },
  desktop: { width: 1440, height: 900 },
} as const;

test.use({ storageState: OWNER_STORAGE });

async function horizontalOverflow(page: Page): Promise<number> {
  return page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
}

test.describe("journey 5: responsive layout", () => {
  for (const device of ["phone", "tablet"] as const) {
    test.describe(device, () => {
      test.use({ viewport: VIEWPORTS[device] });

      for (const key of ["overview", "replenishment", "sku"] as const) {
        test(`${key}: navigation collapses and nothing overflows sideways`, async ({ page }) => {
          await open(page, ownerPages()[key]);
          const menu = page.getByRole("button", { name: "Menu" });
          const nav = page.getByRole("navigation", { name: "Sections" });
          await expect(menu).toBeVisible();
          await expect(nav).toBeHidden();
          expect(await horizontalOverflow(page), "page is wider than the viewport").toBeLessThanOrEqual(0);
          // Key-value lists keep room for their values (labels wrap instead).
          const squeezed = await page.locator(".kv").evaluateAll((lists) =>
            lists.flatMap((list) =>
              Array.from(list.querySelectorAll("dd"))
                .filter((dd) => dd.getBoundingClientRect().width < list.getBoundingClientRect().width * 0.3)
                .map((dd) => dd.textContent),
            ),
          );
          expect(squeezed, "values squeezed by their labels").toEqual([]);

          await menu.click();
          await expect(nav).toBeVisible();
          await expect(page.getByRole("button", { name: "Close menu" })).toHaveAttribute(
            "aria-expanded",
            "true",
          );
          await nav.getByRole("link", { name: "Forecast runs" }).click();
          await expect(page.getByRole("heading", { level: 1, name: "Forecast runs" })).toBeVisible();
          await expect(nav).toBeHidden();
        });
      }
    });
  }

  test("desktop keeps the sidebar open", async ({ page }) => {
    await page.setViewportSize(VIEWPORTS.desktop);
    await open(page, ownerPages().overview);
    await expect(page.getByRole("navigation", { name: "Sections" })).toBeVisible();
    await expect(page.getByRole("button", { name: "Menu" })).toBeHidden();
    expect(await horizontalOverflow(page)).toBeLessThanOrEqual(0);
    // A long email address in the account menu is cut short, not drawn past the button's border.
    const account = page.getByRole("button", { name: /^Account:/ });
    expect(await account.evaluate((button) => button.scrollWidth - button.clientWidth)).toBeLessThanOrEqual(
      0,
    );
  });
});

// README screenshots: E2E_SCREENSHOTS=1 npx playwright test responsive
test.describe("screenshots for the README", () => {
  test.skip(!process.env.E2E_SCREENSHOTS, "set E2E_SCREENSHOTS=1 to refresh docs/screenshots");

  for (const device of ["desktop", "phone"] as const) {
    test(device, async ({ page }) => {
      mkdirSync(SCREENSHOT_DIR, { recursive: true });
      await page.setViewportSize(VIEWPORTS[device]);
      await page.emulateMedia({ reducedMotion: "reduce" });
      const pages = ownerPages();
      for (const key of ["overview", "replenishment", "sku", "run"] as const) {
        await open(page, pages[key]);
        if (key === "sku" && device === "phone") {
          // On a phone the order explanation comes first; show the fan chart instead.
          await page
            .locator(".chart")
            .first()
            .evaluate((chart) => {
              chart.scrollIntoView({ block: "start" });
              window.scrollBy(0, -64); // clear the sticky top bar
            });
        }
        await page.mouse.move(0, 0);
        await page.screenshot({
          path: path.join(SCREENSHOT_DIR, `${pages[key].name}-${device}.png`),
          animations: "disabled",
          caret: "hide",
        });
      }
    });
  }
});
