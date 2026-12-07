# Security policy

## Reporting a vulnerability

Please report vulnerabilities privately through GitHub's
[private vulnerability reporting](../../security/advisories/new) for this repository. Do not open a public
issue. Include the affected version or commit, steps to reproduce and the impact you expect.

You can expect an acknowledgement within five working days and a fix or mitigation plan within thirty
days for confirmed issues.

## Scope

In scope: the API, worker, web application, database migrations and the deployment files in this
repository. Out of scope: denial of service by volume, findings that require a compromised host or
database, and third-party services (Stripe, the mail relay).

## How the application is secured

The threat model, with the controls for each threat and the remaining risks, is in
[docs/security/THREAT_MODEL.md](docs/security/THREAT_MODEL.md). The results of the security review are
in [docs/security/SECURITY_REVIEW.md](docs/security/SECURITY_REVIEW.md).
