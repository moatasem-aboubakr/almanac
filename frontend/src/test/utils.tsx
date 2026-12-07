import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import type { ReactElement } from "react";
import { createMemoryRouter, RouterProvider, type RouteObject } from "react-router";
import { vi } from "vitest";

import { ToastProvider } from "../components/Toasts";

export interface MockResponse {
  status?: number;
  body?: unknown;
  headers?: Record<string, string>;
}

export function jsonResponse({ status = 200, body, headers = {} }: MockResponse): Response {
  const hasBody = body !== undefined && status !== 204;
  return new Response(hasBody ? JSON.stringify(body) : null, {
    status,
    headers: hasBody ? { "content-type": "application/json", ...headers } : headers,
  });
}

/** Replace fetch with a router keyed by "METHOD /path" (path without /api/v1 and query string). */
export function mockFetch(routes: Record<string, MockResponse | ((init: RequestInit) => MockResponse)>) {
  const fetchMock = vi.fn((input: RequestInfo | URL, init: RequestInit = {}) => {
    const url = new URL(input instanceof Request ? input.url : input, "http://localhost");
    const key = `${init.method ?? "GET"} ${url.pathname.replace(/^\/api\/v1/, "")}`;
    const route = routes[key];
    if (!route)
      return Promise.resolve(
        jsonResponse({ status: 404, body: { error: { code: "not_found", message: `No mock for ${key}` } } }),
      );
    return Promise.resolve(jsonResponse(typeof route === "function" ? route(init) : route));
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

export function testQueryClient(): QueryClient {
  return new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
}

export function renderRoutes(routes: RouteObject[], initialPath: string, queryClient = testQueryClient()) {
  const router = createMemoryRouter(routes, { initialEntries: [initialPath] });
  const view = render(
    <QueryClientProvider client={queryClient}>
      <ToastProvider>
        <RouterProvider router={router} />
      </ToastProvider>
    </QueryClientProvider>,
  );
  return { router, queryClient, ...view };
}

/** Render one element inside a router and query client, for components that link or fetch. */
export function renderPage(element: ReactElement, path = "/") {
  return renderRoutes([{ path: "*", element }], path);
}
