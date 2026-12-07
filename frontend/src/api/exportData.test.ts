import { afterEach, describe, expect, it } from "vitest";

import { mockFetch } from "../test/utils";
import { setCsrfToken } from "./client";
import { decisions, orgs } from "./endpoints";

afterEach(() => setCsrfToken(null));

describe("organization export", () => {
  it("is a POST with the CSRF token, so another site cannot start it with a link", async () => {
    setCsrfToken("csrf-token");
    const fetchMock = mockFetch({ "POST /orgs/acme/export": { body: {} } });

    const file = await orgs.exportData("acme");

    const init = fetchMock.mock.calls[0]?.[1];
    expect(init?.method).toBe("POST");
    expect(new Headers(init?.headers).get("X-CSRF-Token")).toBe("csrf-token");
    expect(file.filename).toBe("acme-export.zip");
  });
});

describe("CSV exports", () => {
  it.each([
    [
      "purchase list",
      "/orgs/acme/recommendations/export.csv",
      () => decisions.exportRecommendations("acme", "r1"),
    ],
    ["forecasts", "/orgs/acme/forecasts/export.csv", () => decisions.exportForecasts("acme", "r1")],
  ])("downloads the %s with a POST carrying the CSRF token", async (_, path, start) => {
    setCsrfToken("csrf-token");
    const fetchMock = mockFetch({ [`POST ${path}`]: { body: {} } });

    await start();

    const [url, init] = fetchMock.mock.calls[0] ?? [];
    expect(init?.method).toBe("POST");
    expect(new Headers(init?.headers).get("X-CSRF-Token")).toBe("csrf-token");
    expect(url).toBe(`/api/v1${path}?run=r1`);
  });
});
