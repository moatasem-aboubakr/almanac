import { expect, test } from "@playwright/test";

import { base32Decode, hotp, totp } from "./totp";

// The SHA-1 test vectors of RFC 6238, appendix B (secret "12345678901234567890", 8 digits).
const RFC_SECRET = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ";
const VECTORS: [number, string][] = [
  [59, "94287082"],
  [1111111109, "07081804"],
  [1111111111, "14050471"],
  [1234567890, "89005924"],
  [2000000000, "69279037"],
  [20000000000, "65353130"],
];

test("base32 decodes the RFC 6238 secret", () => {
  expect(base32Decode(RFC_SECRET).toString("ascii")).toBe("12345678901234567890");
  expect(base32Decode("gezd gnbv gy3t qojq gezd gnbv gy3t qojq").toString("ascii")).toBe(
    "12345678901234567890",
  );
});

test("TOTP matches the RFC 6238 SHA-1 vectors", () => {
  for (const [seconds, code] of VECTORS) {
    expect(totp(RFC_SECRET, { now: seconds * 1000, digits: 8 })).toBe(code);
  }
});

test("HOTP matches RFC 4226 appendix D", () => {
  const key = Buffer.from("12345678901234567890");
  expect([0, 1, 2, 9].map((counter) => hotp(key, counter))).toEqual(["755224", "287082", "359152", "520489"]);
});
