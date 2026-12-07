import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { mockFetch, renderRoutes } from "../../test/utils";
import { VerifyEmail } from "./VerifyEmail";

function renderVerify(path = "/verify-email?token=link-token-0123456789") {
  return renderRoutes(
    [
      { path: "/verify-email", element: <VerifyEmail /> },
      { path: "/forgot-password", element: <h1>Forgot password page</h1> },
      { path: "/sign-in", element: <h1>Sign-in page</h1> },
    ],
    path,
  );
}

describe("verify email page", () => {
  it("asks for the password before confirming and sends it with the token", async () => {
    const fetchMock = mockFetch({ "POST /auth/verify-email": { body: { status: "verified" } } });
    renderVerify();
    const user = userEvent.setup();

    expect(screen.getByText("Enter the password you chose to confirm your address")).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();

    await user.click(screen.getByRole("button", { name: "Confirm email" }));
    expect(screen.getByLabelText("Password")).toHaveAccessibleDescription("Enter your password.");
    expect(fetchMock).not.toHaveBeenCalled();

    await user.type(screen.getByLabelText("Password"), "correct horse battery staple");
    await user.click(screen.getByRole("button", { name: "Confirm email" }));

    expect(await screen.findByRole("heading", { name: "Email confirmed" })).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(JSON.parse(fetchMock.mock.calls[0]?.[1]?.body as string)).toEqual({
      token: "link-token-0123456789",
      password: "correct horse battery staple",
    });
  });

  it("offers a password reset for a forgotten password or someone else's sign-up", async () => {
    mockFetch({
      "POST /auth/verify-email": {
        status: 422,
        body: {
          error: {
            code: "invalid_input",
            message: "This link is invalid or has expired, or the password is incorrect.",
          },
        },
      },
    });
    renderVerify();
    const user = userEvent.setup();

    const reset = screen.getByRole("link", { name: "Reset your password" });
    expect(reset).toHaveAttribute("href", "/forgot-password");
    expect(
      screen.getByText(/Forgot it, or did someone else sign up with your address\?/),
    ).toBeInTheDocument();

    await user.type(screen.getByLabelText("Password"), "not my password at all");
    await user.click(screen.getByRole("button", { name: "Confirm email" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("the password is incorrect");
    await user.click(screen.getByRole("link", { name: "Reset your password" }));
    await waitFor(() =>
      expect(screen.getByRole("heading", { name: "Forgot password page" })).toBeInTheDocument(),
    );
  });

  it("explains an incomplete link", () => {
    mockFetch({});
    renderVerify("/verify-email");
    expect(screen.getByRole("heading", { name: "This link is incomplete" })).toBeInTheDocument();
  });
});
