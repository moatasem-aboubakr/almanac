# Threat model

Scope: the Almanac API, worker, database, blob store and web application as deployed by
`deploy/docker-compose.yml` behind a TLS-terminating reverse proxy. Method: assets and trust boundaries,
then STRIDE per boundary, with the control that addresses each threat and the residual risk.

## Assets

| Asset | Why it matters |
|---|---|
| Tenant sales history, catalogue costs and stock positions | Commercially sensitive; competitors would value it |
| Forecasts and order recommendations | Derived from the above; reveal volumes and margins |
| Credentials: password hashes, session tokens, API keys, TOTP secrets, recovery codes | Account takeover |
| Plan and billing state | Revenue; entitlement bypass |
| Audit log | Accountability after an incident |
| Service availability, worker capacity | Paying customers depend on weekly runs |

## Trust boundaries

```mermaid
flowchart LR
  subgraph internet [Internet, untrusted]
    browser[Browser]
    script[API client]
    stripe[Stripe]
  end
  subgraph edge [TLS proxy]
  end
  subgraph app [Application network]
    api[API]
    worker[Worker]
  end
  subgraph data [Data stores]
    db[(PostgreSQL)]
    blob[(Blob store)]
  end
  browser --> edge --> api
  script --> edge
  stripe --> edge
  api --> db
  worker --> db
  api --> blob
  worker --> blob
  worker --> smtp[SMTP relay]
```

1. Internet to API: every request is untrusted, including authenticated ones.
2. Uploaded files to the parser: file contents are hostile input.
3. API and worker to the database: the database enforces tenancy even if application code errs.
4. Stripe to the webhook: only signed events are trusted.
5. Worker to SMTP: outbound only; links carry single-use tokens.

## Actors

- Anonymous attacker on the internet.
- Signed-in user of organization A trying to reach organization B.
- Low-privilege member (viewer, analyst) trying to escalate within their organization.
- Holder of a leaked API key or a stolen session cookie.
- Attacker who controls a victim's mailbox for a time.
- Customer uploading malformed or malicious files, accidentally or not.
- Anyone forging billing events.

## Threats and controls

| # | STRIDE | Threat | Control | Residual risk |
|---|---|---|---|---|
| T1 | Spoofing | Password guessing and credential stuffing | argon2id hashes; per-account and per-IP rate limits stored in PostgreSQL; uniform error and timing for unknown accounts; optional TOTP | Distributed low-rate stuffing below limits; mitigated by TOTP, not eliminated |
| T2 | Spoofing | Account pre-hijacking (register a victim's email first) | Sign-in requires a verified email; verifying needs the emailed link and the account's current password (same answer for a wrong password and a bad link, rate-limited per link), so the owner's click never activates a password someone else chose; the verify page offers a password reset, which verifies the address and revokes sessions | None known |
| T3 | Spoofing | Session theft or fixation | 256-bit opaque tokens, HttpOnly, SameSite=Lax, `__Host-` prefix, idle and absolute expiry, rotation after MFA, revocation on password change | A cookie stolen from a compromised device works until expiry or revocation |
| T4 | Spoofing | TOTP code replay | Last accepted time step stored; a step is accepted once | Real-time phishing proxies (TOTP is not phishing-resistant) |
| T5 | Tampering | Cross-site request forgery | CSRF token bound to the session by HMAC, required on every unsafe method; SameSite=Lax; JSON bodies; no CORS | None known |
| T6 | Information disclosure | Cross-tenant reads (IDOR) | Organization resolved from membership; foreign organizations answer 404; PostgreSQL row-level security on every tenant table with a non-owner, non-bypass role | Bugs in policies themselves; covered by database-level tests |
| T7 | Elevation of privilege | Member escalates role or removes owners | Server-side permission checks per action; only owners manage owner and admin roles; last-owner protection | None known |
| T8 | Information disclosure | Account enumeration | Identical responses for registration, reset and resend whether or not the account exists | Timing differences in email delivery |
| T9 | Information disclosure | Tokens in logs, URLs or the job queue | Access logs record route templates, not URLs; email tokens generated at send time and stored hashed; API keys and session tokens stored as SHA-256 | Mail providers see links in transit |
| T10 | Tampering | Malicious upload: formula injection, path traversal, decompression bombs, parser exhaustion | Size limit enforced while streaming; text-only check; strict CSV parsing with row, column and field limits; filename is display-only; storage keys generated server-side and validated; exports neutralize formulas | Very large valid files consume worker time up to plan limits |
| T11 | Denial of service | Expensive forecast runs or upload floods | Plan limits on SKUs and runs per month; one active run per organization; per-organization upload rate limit; statement timeout; worker leases | A paying tenant can still use its full allowance at peak |
| T12 | Spoofing | Forged Stripe webhooks or replayed events | Signature verification with timestamp tolerance; event IDs stored for idempotency; plan changes only from verified events | Compromise of the webhook secret |
| T13 | Repudiation | Disputed destructive actions | Append-only audit log (the application role cannot update or delete it) with actor, IP and target | Database owner can still alter it. Deleting an organization (owner role, confirmed by typing its slug) deletes that organization's audit history with it: `audit_events.org_id` cascades on delete, and the cascade runs with the table owner's rights, so the missing UPDATE/DELETE grant does not stop it. Only the final `org.deleted` event (actor, slug, name; no `org_id`) remains. Ship logs off-host for stronger guarantees, and to keep a deleted organization's history |
| T14 | Information disclosure | Secrets in the repository or images | Settings from environment only; production refuses development values; secret scanning in CI | Operator mistakes in the deployment environment |
| T15 | Information disclosure | Verbose errors | Unhandled errors return a generic message with a request ID; stack traces only in logs | None known |

## Machine-learning specific threats

| # | Threat | Control | Residual risk |
|---|---|---|---|
| M1 | Cross-tenant leakage through shared models | Models are fitted per run on one organization's data only; nothing is pooled across tenants | None known |
| M2 | Data poisoning | A tenant can only influence its own forecasts; uploads are validated and cleaned, and every run reports backtest error against naive baselines so degraded forecasts are visible | A tenant can mislead itself with wrong data |
| M3 | Unsafe artifact loading | No pickled models are loaded; LightGBM models live in memory for the duration of a run; pretrained foundation-model weights are used only in the offline research code, in safetensors format with pinned SHA-256 digests | Supply-chain risk in Python dependencies; mitigated by lockfiles and dependency auditing |
| M4 | Resource exhaustion through pathological series | Per-series fallbacks, bounded sample-path counts, horizon limits (4-26 weeks), worker lease and statement timeouts | Runs on the largest plan take minutes |
| M5 | Misleading outputs presented as certain | Every forecast carries intervals with measured coverage; recommendations show their arithmetic | Users may still over-trust a single number |
| M6 | Prompt injection, LLM data leakage | Not applicable: the product uses no language model | None |

## Assumptions

- TLS terminates at a trusted reverse proxy that sets `X-Forwarded-For`, and only that proxy can reach the
  API port.
- The database and blob volume are reachable only from the application network.
- Operators keep `ALMANAC_SECRET_KEY`, `ALMANAC_ENCRYPTION_KEY`, the database passwords and the Stripe
  secrets in a secret store, and rotate them per the runbook.
