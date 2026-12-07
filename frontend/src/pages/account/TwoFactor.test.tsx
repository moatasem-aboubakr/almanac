import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import type { SessionUser } from "../../api/types";
import { mockFetch, renderPage } from "../../test/utils";
import { TwoFactor } from "./TwoFactor";

const USER: SessionUser = {
  id: "u1",
  email: "ada@example.com",
  display_name: "Ada",
  mfa_enabled: false,
  recovery_codes_remaining: 0,
};
const SEED = "JBSWY3DPEHPK3PXPSEEDSEED";
const CODES = ["aaaa-bbbb-cccc", "dddd-eeee-ffff"];

describe("two-factor setup", () => {
  it("drops the TOTP seed and recovery codes from the mutation cache when they are no longer shown", async () => {
    mockFetch({
      "POST /account/mfa/setup": {
        body: { secret: SEED, otpauth_uri: `otpauth://totp/Almanac?secret=${SEED}` },
      },
      "POST /account/mfa/enable": { body: { recovery_codes: CODES } },
      "GET /auth/session": { status: 401, body: { error: { code: "unauthenticated", message: "Sign in." } } },
    });
    const { queryClient } = renderPage(<TwoFactor user={USER} />);
    const user = userEvent.setup();
    const cached = () =>
      queryClient
        .getMutationCache()
        .getAll()
        .map((mutation) => JSON.stringify(mutation.state))
        .filter((state) => state.includes(SEED) || state.includes(CODES[0] ?? ""));

    await user.click(screen.getByRole("button", { name: "Turn on two-factor authentication" }));
    await user.type(await screen.findByLabelText("Code from the app"), "123456");
    await user.click(screen.getByRole("button", { name: "Turn on" }));
    expect(await screen.findByRole("list", { name: "Recovery codes" })).toHaveTextContent(CODES[0] ?? "");
    await waitFor(() => expect(cached()).toEqual([]));

    await user.click(screen.getByRole("button", { name: "I have saved them" }));
    expect(screen.queryByRole("list", { name: "Recovery codes" })).not.toBeInTheDocument();
    expect(cached()).toEqual([]);
  });
});
