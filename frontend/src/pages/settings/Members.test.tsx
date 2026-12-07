import { describe, expect, it } from "vitest";

import { testOrg } from "../../test/fixtures";
import { seatsText } from "./Members";

describe("members", () => {
  it("counts pending invitations as seats, as the invite limit does", () => {
    const org = testOrg();
    expect(seatsText(testOrg({ usage: { ...org.usage, members: 1, pending_invitations: 1 } }))).toBe(
      "1 member + 1 invited of 2 seats on the Free plan",
    );
    expect(seatsText(testOrg({ usage: { ...org.usage, members: 2, pending_invitations: 0 } }))).toBe(
      "2 of 2 seats on the Free plan",
    );
  });
});
