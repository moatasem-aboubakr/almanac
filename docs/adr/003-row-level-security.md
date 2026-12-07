# ADR 003: Tenant isolation with row-level security

## Context
Every customer's sales history is confidential. A single missing `WHERE org_id = ...` in application
code must not expose another tenant's data.

## Decision
Every tenant table carries `org_id` and a `FORCE ROW LEVEL SECURITY` policy comparing it with the
transaction-local setting `app.org_id`. The application connects as `almanac_app`, which owns no tables,
is not a superuser and lacks `BYPASSRLS`. The setting is applied by a SQLAlchemy `after_begin` hook from
the session's context, so it is present in every transaction and cannot leak across pooled connections.
Lookups that must happen before an organization is known (API keys, invitations) use narrow policies keyed
on the hash of a secret only the caller holds.

## Alternatives
- Application-level filtering only: one forgotten filter leaks data.
- Schema or database per tenant: strong isolation, but migrations, connection pools and analytics multiply
  with the tenant count.

## Consequences
Tests verify isolation directly at the database (`tests/api/test_tenancy.py`). Inserts that return
server-generated columns must also pass the SELECT policy, which shaped some model defaults (see
`AuditEvent.created_at`).
