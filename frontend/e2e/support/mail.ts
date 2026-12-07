import { readFileSync } from "node:fs";

import { expect } from "@playwright/test";

import { OUTBOX } from "./paths";

export interface SentEmail {
  to: string;
  subject: string;
  text: string;
}

function readOutbox(): SentEmail[] {
  try {
    return JSON.parse(readFileSync(OUTBOX, "utf8")) as SentEmail[];
  } catch {
    // Not written yet, or caught between writes (the server replaces the file atomically).
    return [];
  }
}

function findLink(to: string, route: string): string | null {
  const pattern = new RegExp(`https?://\\S+${route}\\?token=[\\w-]+`, "g");
  const found = readOutbox()
    .filter((m) => m.to.toLowerCase() === to.toLowerCase())
    .flatMap((m) => m.text.match(pattern) ?? [])
    .at(-1);
  if (!found) return null;
  const url = new URL(found);
  return `${url.pathname}${url.search}`;
}

/**
 * The path and query of the newest link to `route` (for example "/verify-email") mailed to `to`, waiting for
 * the background job that sends it. Returned without the host, so it opens on the page's base URL.
 */
export async function waitForLink(to: string, route: string): Promise<string> {
  await expect
    .poll(() => findLink(to, route), { message: `an email to ${to} with a ${route} link`, timeout: 20_000 })
    .not.toBeNull();
  const link = findLink(to, route);
  if (!link) throw new Error(`no ${route} link mailed to ${to}`);
  return link;
}

/** How many messages have been sent to `to` so far. */
export function countMail(to: string): number {
  return readOutbox().filter((m) => m.to.toLowerCase() === to.toLowerCase()).length;
}
