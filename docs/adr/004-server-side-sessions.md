# ADR 004: Opaque server-side sessions instead of JWTs

## Decision
Browser sessions are 256-bit random tokens in an HttpOnly, SameSite=Lax cookie (with the `__Host-` prefix
in production); only their SHA-256 is stored. Sessions have idle and absolute expiry, are rotated after
the second factor, and are revoked on password change or reset. Writes require a CSRF token derived by
HMAC from the session token. Machines use organization API keys.

## Alternatives
JWT access tokens: stateless, but revocation needs a denylist (state again), token theft cannot be undone
before expiry, and they invite storage in JavaScript-readable places.

## Consequences
One indexed lookup per request. Sign-out, session listing and "sign out everywhere" are exact.
