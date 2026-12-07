import { isRouteErrorResponse, Link, useRouteError } from "react-router";

import { ApiError } from "../api/client";
import { RequestId } from "../components/Feedback";
import { useDocumentTitle } from "../components/PageHeader";
import { errorMessage } from "../lib/errors";
import { Brand } from "./Brand";

function describe(error: unknown): { title: string; message: string } {
  if (isRouteErrorResponse(error) && error.status === 404) {
    return { title: "Page not found", message: "This address does not match any page in Almanac." };
  }
  if (error instanceof ApiError && error.code === "not_found") {
    return {
      title: "Not found",
      message: "It may have been deleted, or you may not have access to it with this account.",
    };
  }
  if (error instanceof ApiError)
    return { title: "This page could not be loaded", message: errorMessage(error) };
  return {
    title: "Something went wrong",
    message:
      "The page hit an unexpected problem. Reload to try again; if it keeps happening, contact support.",
  };
}

/** Shown inside the app shell when a page or its data fails to load. */
export function PageError() {
  const error = useRouteError();
  const { title, message } = describe(error);
  useDocumentTitle(title);
  return (
    <div className="stack">
      <h1>{title}</h1>
      <p className="muted">{message}</p>
      <RequestId error={error} />
      <p>
        <Link to="/">Go to the home page</Link>
      </p>
    </div>
  );
}

/** Shown on its own when the application shell itself cannot render. */
export function RootError() {
  return (
    <div className="auth">
      <Brand />
      <main id="main" className="auth__card">
        <PageError />
      </main>
    </div>
  );
}

export function NotFound() {
  useDocumentTitle("Page not found");
  return (
    <div className="auth">
      <Brand />
      <main id="main" className="auth__card stack">
        <h1>Page not found</h1>
        <p className="muted">This address does not match any page in Almanac.</p>
        <p>
          <Link to="/">Go to the home page</Link>
        </p>
      </main>
    </div>
  );
}
