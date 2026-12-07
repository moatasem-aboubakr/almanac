import { readFileSync, writeFileSync } from "node:fs";

import { expect, type APIRequestContext, type Page } from "@playwright/test";

import { waitForLink } from "./mail";
import { OWNER_STATE } from "./paths";

/** Local throwaway accounts only: the database disappears when the run ends. */
export const PASSWORD = "plenty of tea for the stockroom";

export interface Person {
  name: string;
  email: string;
  password: string;
}

/** A new person with an address no other test (or earlier run against a reused server) has taken. */
export function newPerson(name: string): Person {
  const tag = `${Date.now().toString(36)}${Math.floor(Math.random() * 1e6).toString(36)}`;
  return { name, email: `${name.toLowerCase().replace(/\W+/g, ".")}.${tag}@example.com`, password: PASSWORD };
}

/** Create and confirm an account through the API (for journeys whose subject is not sign-up itself). */
export async function registerViaApi(request: APIRequestContext, person: Person): Promise<void> {
  const register = await request.post("/api/v1/auth/register", {
    data: { email: person.email, password: person.password, display_name: person.name },
  });
  expect(register.status()).toBe(202);
  const link = await waitForLink(person.email, "/verify-email");
  const token = new URL(link, "http://localhost").searchParams.get("token");
  const verify = await request.post("/api/v1/auth/verify-email", {
    data: { token, password: person.password },
  });
  expect(verify.ok(), await verify.text()).toBe(true);
}

/** Fill in the sign-in form; the caller asserts where it leads. */
export async function signIn(page: Page, person: Person, path = "/sign-in"): Promise<void> {
  await page.goto(path);
  await page.getByLabel("Email").fill(person.email);
  await page.getByLabel("Password").fill(person.password);
  await page.getByRole("button", { name: "Sign in" }).click();
}

export async function signOut(page: Page, person: Person): Promise<void> {
  await page.getByRole("button", { name: `Account: ${person.name}` }).click();
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page).toHaveURL(/\/sign-in$/);
}

/** What the onboarding journey leaves behind for the journeys that depend on it. */
export interface OwnerState {
  owner: Person;
  slug: string;
  runId: string;
  sku: string;
}

export function saveOwnerState(state: OwnerState): void {
  writeFileSync(OWNER_STATE, JSON.stringify(state, null, 2));
}

export function ownerState(): OwnerState {
  return JSON.parse(readFileSync(OWNER_STATE, "utf8")) as OwnerState;
}
