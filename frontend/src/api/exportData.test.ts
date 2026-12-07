import { afterEach, describe, expect, it } from "vitest";

import { mockFetch } from "../test/utils";
import { setCsrfToken } from "./client";
import { orgs } from "./endpoints";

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
