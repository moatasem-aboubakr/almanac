import { afterEach, describe, expect, it, vi } from "vitest";

import { mockFetch } from "../test/utils";
import { ApiError, csrfToken, normalizeError, onSessionInterrupted, request, setCsrfToken } from "./client";

afterEach(() => {
  setCsrfToken(null);
  onSessionInterrupted(null);
  vi.unstubAllGlobals();
});

function headersOf(fetchMock: ReturnType<typeof mockFetch>, call = 0): Headers {
  const init = fetchMock.mock.calls[call]?.[1];
  return new Headers(init?.headers);
}

describe("CSRF token", () => {
  it("sends the token from the almanac_csrf cookie on writes", async () => {
    document.cookie = "almanac_csrf=cookie-token";
    const fetchMock = mockFetch({ "POST /orgs": { status: 201, body: { slug: "acme" } } });

    await request("/orgs", { method: "POST", body: { name: "Acme" } });

    expect(headersOf(fetchMock).get("X-CSRF-Token")).toBe("cookie-token");
    expect(fetchMock.mock.calls[0]?.[1]?.credentials).toBe("same-origin");
  });

  it("prefers the __Host- cookie used over HTTPS", () => {
    // Browsers (and jsdom) only accept __Host- cookies over HTTPS, so present the cookie string directly.
    vi.spyOn(document, "cookie", "get").mockReturnValue("almanac_csrf=plain; __Host-almanac_csrf=secure%3D");
    expect(csrfToken()).toBe("secure=");
  });

  it("falls back to the token returned by sign-in when no cookie is readable", async () => {
    setCsrfToken("from-login");
    const fetchMock = mockFetch({ "PATCH /account": { body: { status: "updated" } } });

    await request("/account", { method: "PATCH", body: { display_name: "Ada" } });

    expect(headersOf(fetchMock).get("X-CSRF-Token")).toBe("from-login");
  });

  it("prefers the token held from sign-in over any cookie, so a tossed cookie is not used", async () => {
    setCsrfToken("from-login");
    vi.spyOn(document, "cookie", "get").mockReturnValue("almanac_csrf=tossed; __Host-almanac_csrf=tossed");
    const fetchMock = mockFetch({ "PATCH /account": { body: { status: "updated" } } });

    await request("/account", { method: "PATCH", body: { display_name: "Ada" } });

    expect(headersOf(fetchMock).get("X-CSRF-Token")).toBe("from-login");
  });

  it("treats a malformed cookie as missing instead of failing the request", async () => {
    vi.spyOn(document, "cookie", "get").mockReturnValue("almanac_csrf=%E0");
    const fetchMock = mockFetch({ "POST /auth/login": { body: { mfa_required: false, csrf_token: "t" } } });

    await request("/auth/login", { method: "POST", body: {}, handlesAuthErrors: true });

    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(headersOf(fetchMock).has("X-CSRF-Token")).toBe(false);
  });

  it("reads only the __Host- cookie over HTTPS", () => {
    vi.stubGlobal("location", { protocol: "https:" });
    vi.spyOn(document, "cookie", "get").mockReturnValue("almanac_csrf=tossed");
    expect(csrfToken()).toBeNull();
  });

  it("does not send the token on reads", async () => {
    document.cookie = "almanac_csrf=cookie-token";
    const fetchMock = mockFetch({ "GET /orgs/acme": { body: { slug: "acme" } } });

    await request("/orgs/acme");

    expect(headersOf(fetchMock).has("X-CSRF-Token")).toBe(false);
  });
});

describe("error normalization", () => {
  it("keeps the code, message, details and request id of a contract error body", async () => {
    mockFetch({
      "POST /orgs/acme/invitations": {
        status: 403,
        body: {
          error: {
            code: "plan_limit",
            message: "The free plan allows 2 members.",
            details: { limit: 2 },
            request_id: "req-123",
          },
        },
      },
    });

    const error = await request("/orgs/acme/invitations", { method: "POST", body: {} }).catch(
      (e: unknown) => e,
    );

    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({
      status: 403,
      code: "plan_limit",
      message: "The free plan allows 2 members.",
      details: { limit: 2 },
      requestId: "req-123",
    });
  });

  it("maps validation errors in details.fields to field messages", () => {
    const error = normalizeError(
      422,
      {
        error: {
          code: "invalid_input",
          message: "Some fields are invalid.",
          details: { fields: [{ field: "email", message: "value is not a valid email address" }] },
        },
      },
      new Headers(),
    );
    expect(error.fieldErrors).toEqual({ email: "value is not a valid email address" });
  });

  it("maps a service error naming one field to that field", () => {
    const error = normalizeError(
      422,
      {
        error: {
          code: "invalid_input",
          message: "Use at least 12 characters.",
          details: { field: "password" },
        },
      },
      new Headers(),
    );
    expect(error.fieldErrors).toEqual({ password: "Use at least 12 characters." });
  });

  it("gives a status-based error with the request id header when the body is not JSON", () => {
    const error = normalizeError(
      503,
      undefined,
      new Headers({ "x-request-id": "abc12345", "retry-after": "30" }),
    );
    expect(error).toMatchObject({ code: "unavailable", status: 503, requestId: "abc12345", retryAfter: 30 });
  });

  it("does not trust unknown codes from the server", () => {
    const error = normalizeError(500, { error: { code: "<script>", message: "Boom" } }, new Headers());
    expect(error.code).toBe("internal_error");
  });

  it("treats the server's generic bad_request as a client error, not a failure on the server", () => {
    const error = normalizeError(
      400,
      { error: { code: "bad_request", message: "Bad request." } },
      new Headers(),
    );
    expect(error.code).toBe("invalid_input");
  });

  it("reports a network failure as network_error", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(() => Promise.reject(new TypeError("Failed to fetch"))),
    );
    await expect(request("/orgs/acme")).rejects.toMatchObject({ code: "network_error", status: 0 });
  });
});

describe("session interruptions", () => {
  it("reports a lost session to the handler", async () => {
    const handler = vi.fn();
    onSessionInterrupted(handler);
    mockFetch({
      "GET /orgs/acme": { status: 401, body: { error: { code: "unauthenticated", message: "Sign in." } } },
    });

    await expect(request("/orgs/acme")).rejects.toBeInstanceOf(ApiError);
    expect(handler).toHaveBeenCalledWith("unauthenticated");
  });

  it("reports a session waiting for its second factor", async () => {
    const handler = vi.fn();
    onSessionInterrupted(handler);
    mockFetch({
      "GET /orgs/acme": { status: 401, body: { error: { code: "mfa_required", message: "Code." } } },
    });

    await expect(request("/orgs/acme")).rejects.toBeInstanceOf(ApiError);
    expect(handler).toHaveBeenCalledWith("mfa_required");
  });

  it("leaves an expected 401, such as a wrong password, to the caller", async () => {
    const handler = vi.fn();
    onSessionInterrupted(handler);
    mockFetch({
      "POST /auth/login": {
        status: 401,
        body: { error: { code: "unauthenticated", message: "Wrong password." } },
      },
    });

    await expect(
      request("/auth/login", { method: "POST", body: {}, handlesAuthErrors: true }),
    ).rejects.toMatchObject({
      message: "Wrong password.",
    });
    expect(handler).not.toHaveBeenCalled();
  });
});
