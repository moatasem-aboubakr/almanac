# ADR 008: Email tokens are created by the job that sends them

## Decision
Verification, reset and invitation tokens are generated inside the email job, which stores only their
hash and sends the plaintext once. Job payloads carry IDs only.

## Consequences
Database read access (including the job queue) never yields a usable link. If sending fails, the retry
issues a new token and the unsent one is never valid in anyone's hands.
