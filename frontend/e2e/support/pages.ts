import { expect, type Page } from "@playwright/test";

import { ownerState } from "./accounts";

export interface AppPage {
  name: string;
  path: string;
  /** Resolves once the page shows its data, not a loading state. */
  ready: (page: Page) => Promise<void>;
}

/** The signed-in pages the accessibility and layout journeys visit, in the organization journey 1 built. */
export function ownerPages(): Record<"overview" | "replenishment" | "sku" | "run" | "settings", AppPage> {
  const { slug, sku, runId } = ownerState();
  const base = `/o/${slug}`;
  return {
    overview: {
      name: "overview",
      path: base,
      ready: async (page) => {
        await expect(page.getByRole("heading", { level: 1, name: "Overview" })).toBeVisible();
        await expect(page.locator("svg.chart__svg").first()).toBeVisible();
      },
    },
    replenishment: {
      name: "replenishment",
      path: `${base}/replenishment`,
      ready: async (page) => {
        await expect(page.getByRole("table", { name: /Order recommendations/ })).toBeVisible();
      },
    },
    sku: {
      name: "sku-detail",
      path: `${base}/skus/${encodeURIComponent(sku)}`,
      ready: async (page) => {
        await expect(page.locator("svg.chart__svg[role='img']")).toBeVisible();
      },
    },
    run: {
      name: "run-model-card",
      path: `${base}/runs/${runId}`,
      ready: async (page) => {
        await expect(page.getByRole("heading", { name: "Provenance" })).toBeVisible();
      },
    },
    settings: {
      name: "settings",
      path: `${base}/settings`,
      ready: async (page) => {
        await expect(page.getByRole("heading", { level: 1, name: "Settings" })).toBeVisible();
        await expect(page.getByRole("button", { name: /^Save/ }).first()).toBeVisible();
      },
    },
  };
}

export async function open(page: Page, target: AppPage): Promise<void> {
  await page.goto(target.path);
  await target.ready(page);
}
