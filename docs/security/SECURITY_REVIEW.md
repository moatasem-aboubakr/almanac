# Security review

Date: 2026-12-07. Scope: the API, worker, database migrations, web application, container and CI
configuration in this repository, against the [threat model](THREAT_MODEL.md). Testing used local,
throwaway instances only; no external system was tested.

## Method

1. Six reviewers each took one attack surface: authentication and sessions; authorization and tenant
   isolation; input and file handling; business logic and billing; configuration, secrets and deployment;
   and the web client. They read the code and wrote proof-of-concept tests against a private PostgreSQL.
2. Every finding went to an independent verifier instructed to refute it from the code or by reproduction.
   36 findings were reported; 35 survived verification, 1 was refuted (an estimate of worker memory growth
   on large uploads that did not reproduce).
3. Each confirmed finding was fixed with a regression test that was shown to fail on the original code and
   pass on the fix, except four low or informational findings accepted as residual risks (below).
4. Automated checks: `ruff` with the flake8-bandit (S) rules on all Python, `mypy --strict`, `pip-audit` on
   the locked dependencies (no known vulnerabilities on 2026-12-07), `npm audit`, and gitleaks secret
   scanning in CI.

## Results

| Severity (after verification) | Confirmed | Fixed | Accepted |
|---|---|---|---|
| High | 3 | 3 | 0 |
| Medium | 5 | 5 | 0 |
| Low | 18 | 15 | 3 |
| Informational | 9 | 8 | 1 |

No Critical or High finding remains open.

### Notable findings

- **S-01 Account pre-hijacking (High).** Someone who registered a victim's address first kept their own
  password on the unverified account; when the victim later signed up and clicked the verification link,
  the attacker's password became valid on a verified account. The documented control (sign-in requires a
  verified address) did not hold because the victim performed the verification. Fix: verification now
  requires the account's current password, so only someone who controls the mailbox and knows the password
  can verify; the owner of a pre-registered address recovers it through password reset, which verifies the
  address and revokes sessions.
- **S-09 Account deletion could delete shared organizations (High).** Before deleting an account, the
  service counted each organization's owners and members, but under row-level security without that
  organization's context, so it saw only the caller's own membership and deleted organizations that had
  other members. Fix: the count runs inside each organization's context with the rows locked.
- **S-02 Second-factor brute force (High).** The attempt limit was per session, and each password sign-in
  created a new session. Fix: a per-user limit across sessions and a 10-minute lifetime for sessions
  waiting for their second factor.
- **S-19 Plan limits bypassed by concurrency (Medium).** Count-then-insert checks for runs, API keys,
  members and owners raced. Fix: a transaction-scoped advisory lock per organization around every such
  check, proven by threaded tests.
- **S-12 Memory amplification through stored upload reports (Medium).** Column headers were copied whole
  into stored reports. Fix: every user-supplied string in reports is truncated and header rows are bounded
  before parsing.
- **S-26 Unverified TLS to the mail relay (Medium).** STARTTLS did not verify the server certificate, which
  would expose reset and invitation links on a hostile network. Fix: a verifying TLS context, optional
  implicit TLS, and production refuses a non-TLS relay.

### Accepted residual risks

| ID | Risk | Why it is accepted |
|---|---|---|
| S-05 | Anyone can spend a specific account's sign-in and reset rate-limit budget, blocking that user for up to 15 minutes | Inherent to per-account throttling, which is the defence against password guessing; the window is short and the block is visible in the audit log. A CAPTCHA or proof-of-work challenge would remove it |
| S-11 | The `jobs` and `stripe_events` tables have no row-level security | They hold identifiers only, never tenant business data, and are reached only by the queue and webhook services |
| S-21 | Out-of-order Stripe subscription events inside one billing period can apply a stale plan until the next event | Stripe resends state on every change; fetching the subscription from Stripe on each event would close it at the cost of an API call per webhook |
| S-23 | Several Checkout sessions can be open at once, so an organization could start two subscriptions | Starting checkout is refused while a live subscription is linked, but two sessions opened before either completes can both be paid. Events for the second subscription are then ignored, so it grants nothing, yet it bills until cancelled in the customer portal. Detecting it in the webhook and cancelling it automatically is the planned fix |

## All findings

| ID | Severity | Area | Finding | Status |
|---|---|---|---|---|
| S-01 | High | authn-sessions | Account pre-hijacking: re-registering an existing unverified account throws away the real owner's password, and the verification link then activates the attacker's password | fixed, regression test |
| S-02 | High | authn-sessions | TOTP brute force: the MFA attempt limit is per session, and anyone with the password can open new sessions, so attempts are not capped per user | fixed, regression test |
| S-03 | Low | authn-sessions | Registration timing tells existing accounts apart from new ones (argon2 hash skipped for existing addresses) | fixed, regression test |
| S-04 | Low | authn-sessions | TOTP replay protection can be raced: totp_last_step is read and written with no row lock or conditional update | fixed, regression test |
| S-05 | Low | authn-sessions | Anyone can block a specific user's sign-in and password reset by spending the per-account rate-limit buckets | accepted residual risk |
| S-06 | Low | authn-sessions | No rate limit on TOTP checks in signed-in step-up endpoints (/account/mfa/recovery-codes, /account/mfa/disable) | fixed, regression test |
| S-07 | Low | authn-sessions | Recovery codes are only 40 bits each and stored as unsalted SHA-256 | fixed, regression test |
| S-08 | Informational | authn-sessions | Non-ASCII Unicode digits in a TOTP code cause an unhandled TypeError (500) | fixed, regression test |
| S-09 | High | authz-tenancy | Account deletion deletes shared organizations: the owner and member count runs under RLS without org context, so it only sees the caller's own membership | fixed, regression test |
| S-10 | Low | authz-tenancy | The last-owner check is an unlocked count (TOCTOU): concurrent owner demotions or removals can leave an org with zero owners | fixed, regression test |
| S-11 | Informational | authz-tenancy | Org-scoped tables jobs and stripe_events have no row-level security | accepted residual risk |
| S-12 | Medium | input-files | Column headers are copied untruncated into the stored upload error and report, so one ~32 MB upload makes every GET /uploads item about 64 MB (memory DoS on the shared API) | fixed, regression test |
| S-13 | Low | input-files | Ingest accepts numbers larger than the database columns can hold; COPY then fails, the job crashes, is retried 3 times, and the user sees only 'internal error' | fixed, regression test |
| S-14 | Low | input-files | Catalogue pack_size/moq limits allow order_value to overflow Numeric(16,2), so the org's forecast runs fail every time | fixed, regression test |
| S-15 | Informational | input-files | ILIKE search escapes % and _ but not the escape character (backslash) | fixed, regression test |
| S-16 | Informational | input-files | SKU codes and names allow invisible and bidirectional Unicode formatting characters, while upload filenames have them stripped | fixed, regression test |
| S-17 | Medium | business-billing | Account deletion counts memberships under RLS with no org context: a co-owner (or the sole owner of a shared org) deleting their account deletes the whole shared organization | duplicate of S-09, fixed |
| S-18 | Low | business-billing | Deleting an org (or an account that owns orgs) leaves its Stripe subscription active and billing, with no way left to cancel it in the app | fixed, regression test |
| S-19 | Medium | business-billing | Plan-limit and 'one run at a time' checks are unlocked count-then-insert, so concurrent requests exceed runs per month, API keys and members, and start several runs at once | fixed, regression test |
| S-20 | Low | business-billing | Plan limits are not re-checked when an invitation is accepted, so a downgraded org can grow past its member limit | fixed, regression test |
| S-21 | Low | business-billing | Out-of-order subscription events within the same billing period apply a stale plan (e.g. a business plan kept while paying for team) | accepted residual risk |
| S-22 | Low | business-billing | 'unpaid' and 'paused' subscriptions are mapped to past_due and keep the paid plan indefinitely | fixed, regression test |
| S-23 | Low | business-billing | Multiple Checkout sessions can be open at once, so an org can be charged for two subscriptions while only one is honored | accepted residual risk |
| S-24 | Informational | business-billing | Cancelling a queued run can be lost if it lands while the worker is claiming it, letting a 'cancelled' run execute next to a new run and become active | fixed, regression test |
| S-25 | Medium | business-billing | Export rate limit is per org and org creation is unlimited, so the 10-per-hour export cap can be multiplied without bound | fixed, regression test |
| S-26 | Medium | config-deploy | SMTP STARTTLS does not verify the server certificate, so a network attacker can steal SMTP credentials and password-reset/invitation tokens | fixed, regression test |
| S-27 | Low | config-deploy | 500 responses from the generic Exception handler carry no security headers (CSP, nosniff, X-Frame-Options, HSTS, X-Request-ID) | fixed, regression test |
| S-28 | Low | config-deploy | Production settings check does not require ALMANAC_METRICS_TOKEN; /metrics is unauthenticated by default | fixed, regression test |
| S-29 | Informational | config-deploy | Production gating fails open and its 'development value' detection is a 'dev' substring check that the repo's own test keys pass | fixed, regression test |
| S-30 | Low | config-deploy | CI third-party actions pinned by mutable tag, including gitleaks-action, which receives GITHUB_TOKEN and GITLEAKS_LICENSE | fixed, CI check (see below) |
| S-31 | Informational | config-deploy | ALMANAC_FORWARDED_ALLOW_IPS=* makes uvicorn take the left-most X-Forwarded-For entry from anyone who can reach port 8000 | fixed, regression test (see below) |
| S-32 | Low | frontend | Cookie tossing can break every sign-in-page request, because the SPA falls back to the unprefixed almanac_csrf cookie and decodes it without a try/catch | fixed, regression test |
| S-33 | Low | frontend | Org data export is a cookie-authenticated GET with side effects, so any site can trigger it with a top-level navigation and use up the hourly export quota | fixed, regression test |
| S-34 | Informational | frontend | Invitation token is put back into the URL and browser history after useLinkToken removes it | fixed, regression test |
| S-35 | Informational | frontend | API key secret and TOTP seed stay in the React Query mutation cache after the panel is dismissed | fixed, regression test |

Proof-of-concept code and the per-finding evidence are kept out of the repository; the regression tests in
`backend/tests` and `frontend/src` encode each fixed behaviour, with two exceptions in how the fix was
first verified:

- **S-30** is a CI configuration fix (every `uses:` in `.github/workflows` pinned to a full commit SHA),
  which no unit test can exercise. It was verified by reading the workflow when it was fixed; a later
  review found that no automated check guarded it, so the Security job now has a step, "Third-party
  actions are pinned to a commit SHA", that fails on any action referenced by tag or branch (checked
  against a copy of the workflow with gitleaks-action pinned to a tag).
- **S-31** was first fixed in documentation only (`.env.example` and DEPLOYMENT.md warn against `*`), while
  `almanac-api` still passed any value to uvicorn. A later review found that, and the fix is now in code:
  `ALMANAC_FORWARDED_ALLOW_IPS` is a validated setting (IP addresses or networks only; production refuses
  `*`), covered by `test_forwarded_allow_ips_must_be_addresses_or_networks` and
  `test_production_refuses_to_trust_forwarded_headers_from_anyone` in `backend/tests/test_config.py`.
