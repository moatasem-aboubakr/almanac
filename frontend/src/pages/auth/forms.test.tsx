import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { mockFetch, renderRoutes } from "../../test/utils";
import { SignIn } from "./SignIn";
import { SignUp } from "./SignUp";

function renderSignIn(path = "/sign-in") {
  return renderRoutes(
    [
      { path: "/sign-in", element: <SignIn /> },
      { path: "/sign-in/mfa", element: <h1>MFA page</h1> },
      { path: "/o/:slug", element: <h1>Organization page</h1> },
      { path: "/", element: <h1>Home</h1> },
    ],
    path,
  );
}

describe("sign-in form", () => {
  it("marks empty fields invalid, explains why and focuses the first one", async () => {
    const fetchMock = mockFetch({});
    renderSignIn();
    const user = userEvent.setup();

    await user.click(screen.getByRole("button", { name: "Sign in" }));

    const email = screen.getByLabelText("Email");
    const password = screen.getByLabelText("Password");
    expect(email).toHaveAttribute("aria-invalid", "true");
    expect(email).toHaveAccessibleDescription("Enter your email address.");
    expect(password).toHaveAccessibleDescription("Enter your password.");
    expect(email).toHaveFocus();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("rejects a malformed email address before calling the API", async () => {
    const fetchMock = mockFetch({});
    renderSignIn();
    const user = userEvent.setup();

    await user.type(screen.getByLabelText("Email"), "ada.example.com");
    await user.type(screen.getByLabelText("Password"), "correct horse battery");
    await user.click(screen.getByRole("button", { name: "Sign in" }));

    expect(screen.getByLabelText("Email")).toHaveAccessibleDescription(
      "Enter an email address like name@example.com.",
    );
    expect(screen.getByLabelText("Password")).not.toHaveAttribute("aria-invalid");
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("announces a server error with its request id", async () => {
    mockFetch({
      "POST /auth/login": {
        status: 401,
        body: {
          error: {
            code: "unauthenticated",
            message: "The email or password is incorrect.",
            request_id: "r-42",
          },
        },
      },
    });
    renderSignIn();
    const user = userEvent.setup();

    await user.type(screen.getByLabelText("Email"), "ada@example.com");
    await user.type(screen.getByLabelText("Password"), "wrong password!");
    await user.click(screen.getByRole("button", { name: "Sign in" }));

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("The email or password is incorrect.");
    expect(alert).toHaveTextContent("r-42");
  });

  it("goes to the second-factor page when the account has two-factor authentication", async () => {
    mockFetch({ "POST /auth/login": { body: { mfa_required: true, csrf_token: "t" } } });
    const { router } = renderSignIn("/sign-in?next=%2Fo%2Facme");
    const user = userEvent.setup();

    await user.type(screen.getByLabelText("Email"), "ada@example.com");
    await user.type(screen.getByLabelText("Password"), "correct horse battery");
    await user.click(screen.getByRole("button", { name: "Sign in" }));

    expect(await screen.findByRole("heading", { name: "MFA page" })).toBeInTheDocument();
    expect(router.state.location.search).toBe("?next=%2Fo%2Facme");
  });

  it("goes to the requested page after signing in", async () => {
    mockFetch({ "POST /auth/login": { body: { mfa_required: false, csrf_token: "t" } } });
    renderSignIn("/sign-in?next=%2Fo%2Facme");
    const user = userEvent.setup();

    await user.type(screen.getByLabelText("Email"), "ada@example.com");
    await user.type(screen.getByLabelText("Password"), "correct horse battery");
    await user.click(screen.getByRole("button", { name: "Sign in" }));

    expect(await screen.findByRole("heading", { name: "Organization page" })).toBeInTheDocument();
  });

  it("offers to resend the confirmation link to an unverified account", async () => {
    const fetchMock = mockFetch({
      "POST /auth/login": {
        status: 403,
        body: {
          error: { code: "email_not_verified", message: "Confirm your email address before signing in." },
        },
      },
      "POST /auth/resend-verification": { status: 202, body: { status: "check_email" } },
    });
    renderSignIn();
    const user = userEvent.setup();

    await user.type(screen.getByLabelText("Email"), "ada@example.com");
    await user.type(screen.getByLabelText("Password"), "correct horse battery");
    await user.click(screen.getByRole("button", { name: "Sign in" }));
    await user.click(await screen.findByRole("button", { name: "Send the link again" }));

    expect(await screen.findByText(/a new link is on its way/i)).toBeInTheDocument();
    const resend = fetchMock.mock.calls.find(
      ([url]) => typeof url === "string" && url.includes("resend-verification"),
    );
    expect(JSON.parse(resend?.[1]?.body as string)).toEqual({ email: "ada@example.com" });
  });
});

describe("sign-up form", () => {
  function renderSignUp() {
    return renderRoutes(
      [
        { path: "/sign-up", element: <SignUp /> },
        { path: "/check-email", element: <h1>Check email page</h1> },
      ],
      "/sign-up",
    );
  }

  it("applies the password rules before submitting", async () => {
    const fetchMock = mockFetch({});
    renderSignUp();
    const user = userEvent.setup();

    await user.type(screen.getByLabelText("Your name"), "Ada");
    await user.type(screen.getByLabelText("Work email"), "ada.lovelace@example.com");
    await user.type(screen.getByLabelText("Password"), "short");
    await user.click(screen.getByRole("button", { name: "Create account" }));
    expect(screen.getByLabelText("Password")).toHaveAccessibleDescription(
      expect.stringContaining("Use at least 12 characters."),
    );

    await user.clear(screen.getByLabelText("Password"));
    await user.type(screen.getByLabelText("Password"), "aaaaaaaaaaaaaaa");
    await user.click(screen.getByRole("button", { name: "Create account" }));
    expect(screen.getByLabelText("Password")).toHaveAccessibleDescription(
      expect.stringContaining("Use a less repetitive password."),
    );

    await user.clear(screen.getByLabelText("Password"));
    await user.type(screen.getByLabelText("Password"), "I am ada.lovelace, hi");
    await user.click(screen.getByRole("button", { name: "Create account" }));
    expect(screen.getByLabelText("Password")).toHaveAccessibleDescription(
      expect.stringContaining("Do not include your email address"),
    );
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("shows a field error returned by the server next to its field", async () => {
    mockFetch({
      "POST /auth/register": {
        status: 422,
        body: {
          error: {
            code: "invalid_input",
            message: "Use a less common password.",
            details: { field: "password" },
          },
        },
      },
    });
    renderSignUp();
    const user = userEvent.setup();

    await user.type(screen.getByLabelText("Your name"), "Ada");
    await user.type(screen.getByLabelText("Work email"), "ada@example.com");
    await user.type(screen.getByLabelText("Password"), "correct horse battery");
    await user.click(screen.getByRole("button", { name: "Create account" }));

    await waitFor(() =>
      expect(screen.getByLabelText("Password")).toHaveAccessibleDescription(
        expect.stringContaining("Use a less common password."),
      ),
    );
    expect(screen.getByLabelText("Password")).toHaveFocus();
  });

  it("continues to the check-email page, keeping the address out of the URL", async () => {
    mockFetch({ "POST /auth/register": { status: 202, body: { status: "check_email" } } });
    const { router } = renderSignUp();
    const user = userEvent.setup();

    await user.type(screen.getByLabelText("Your name"), "Ada");
    await user.type(screen.getByLabelText("Work email"), "ada@example.com");
    await user.type(screen.getByLabelText("Password"), "correct horse battery");
    await user.click(screen.getByRole("button", { name: "Create account" }));

    expect(await screen.findByRole("heading", { name: "Check email page" })).toBeInTheDocument();
    expect(router.state.location.state).toEqual({ email: "ada@example.com" });
    expect(router.state.location.search).not.toContain("ada");
  });
});
