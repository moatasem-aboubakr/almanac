import { expect, test } from "@playwright/test";

import { newPerson, registerViaApi, signIn, signOut } from "./support/accounts";
import { totp } from "./support/totp";

test("journey 3: turn on two-factor authentication, then sign-in asks for a code", async ({ page }) => {
  const person = newPerson("Tess Twofactor");
  await registerViaApi(page.request, person);

  await signIn(page, person);
  await expect(page).toHaveURL(/\/onboarding$/);

  let secret = "";
  await test.step("turn it on with a code computed from the key shown", async () => {
    await page.goto("/account");
    await page.getByRole("button", { name: "Turn on two-factor authentication" }).click();
    await expect(page.getByRole("img", { name: /QR code/ })).toBeVisible();
    secret = (await page.locator(".secret__value").innerText()).replace(/\s/g, "");
    expect(secret).toMatch(/^[A-Z2-7]{16,}$/);
    await page.getByLabel("Code from the app").fill(totp(secret));
    await page.getByRole("button", { name: "Turn on", exact: true }).click();
    const codes = page.getByRole("list", { name: "Recovery codes" }).getByRole("listitem");
    await expect(codes.first()).toBeVisible();
    expect(await codes.count()).toBeGreaterThanOrEqual(8);
    await page.getByRole("button", { name: "I have saved them" }).click();
    await expect(page.getByText("On", { exact: true })).toBeVisible();
  });

  await test.step("sign out and back in: the password alone is not enough", async () => {
    await signOut(page, person);
    await signIn(page, person);
    await expect(page).toHaveURL(/\/sign-in\/mfa$/);
    await expect(page.getByRole("heading", { name: "Two-factor authentication" })).toBeVisible();

    // Signed-in pages stay closed until the second factor is given.
    await page.goto("/account");
    await expect(page).toHaveURL(/\/sign-in\/mfa$/);

    await page.getByLabel("Authentication code").fill("000000");
    await page.getByRole("button", { name: "Continue" }).click();
    await expect(page.getByRole("alert")).toContainText("incorrect");
  });

  await test.step("a fresh code completes the sign-in", async () => {
    // Each 30-second code works once, and the step used to turn two-factor on is spent; the server also
    // accepts the next step's code, so this needs no waiting.
    await page.getByLabel("Authentication code").fill(totp(secret, { stepOffset: 1 }));
    await page.getByRole("button", { name: "Continue" }).click();
    await expect(page).toHaveURL(/\/onboarding$/);
    await page.goto("/account");
    await expect(page.getByText("On", { exact: true })).toBeVisible();
  });
});
