"""Application role, grants and row-level security policies.

The application connects as ``almanac_app``. It owns nothing, cannot bypass row-level security and cannot
change or delete audit events. Deployments give the role LOGIN and a password outside of migrations, so no
credential is stored here.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-07
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "almanac_app"

PLAIN_TENANT_TABLES = (
    "uploads",
    "skus",
    "demand_daily",
    "forecast_runs",
    "run_series",
    "forecast_values",
    "recommendations",
)
READ_WRITE_TABLES = (
    "users",
    "user_recovery_codes",
    "sessions",
    "email_tokens",
    "rate_limit_counters",
    "stripe_events",
    "jobs",
    "organizations",
    "memberships",
    "invitations",
    "api_keys",
    *PLAIN_TENANT_TABLES,
)
RLS_TABLES = ("organizations", "memberships", "invitations", "api_keys", "audit_events", *PLAIN_TENANT_TABLES)

ORG = "app_org_id()"
USER = "app_user_id()"


def upgrade() -> None:
    op.execute(
        f"""
        DO $$ BEGIN
          IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '{APP_ROLE}') THEN
            CREATE ROLE {APP_ROLE} NOLOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE;
          END IF;
        END $$;
        """
    )
    op.execute(
        "CREATE FUNCTION app_org_id() RETURNS uuid LANGUAGE sql STABLE "
        "AS $$ SELECT NULLIF(current_setting('app.org_id', true), '')::uuid $$"
    )
    op.execute(
        "CREATE FUNCTION app_user_id() RETURNS uuid LANGUAGE sql STABLE "
        "AS $$ SELECT NULLIF(current_setting('app.user_id', true), '')::uuid $$"
    )

    op.execute(f"GRANT USAGE ON SCHEMA public TO {APP_ROLE}")
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {', '.join(READ_WRITE_TABLES)} TO {APP_ROLE}")
    op.execute(f"GRANT SELECT, INSERT ON audit_events TO {APP_ROLE}")
    op.execute(f"GRANT SELECT ON alembic_version TO {APP_ROLE}")
    op.execute(f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {APP_ROLE}")
    op.execute(f"GRANT EXECUTE ON FUNCTION app_org_id(), app_user_id() TO {APP_ROLE}")

    for table in RLS_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")

    for table in PLAIN_TENANT_TABLES:
        op.execute(
            f"CREATE POLICY tenant_isolation ON {table} USING (org_id = {ORG}) WITH CHECK (org_id = {ORG})"
        )

    # A user sees the organizations they belong to; changes need that organization's context.
    op.execute(
        f"""CREATE POLICY org_select ON organizations FOR SELECT USING (
              id = {ORG} OR EXISTS (
                SELECT 1 FROM memberships m WHERE m.org_id = organizations.id AND m.user_id = {USER}))"""
    )
    op.execute(f"CREATE POLICY org_insert ON organizations FOR INSERT WITH CHECK (id = {ORG})")
    op.execute(
        f"CREATE POLICY org_update ON organizations FOR UPDATE USING (id = {ORG}) WITH CHECK (id = {ORG})"
    )
    op.execute(f"CREATE POLICY org_delete ON organizations FOR DELETE USING (id = {ORG})")

    op.execute(
        f"CREATE POLICY membership_select ON memberships FOR SELECT USING (org_id = {ORG} OR user_id = {USER})"
    )
    _write_policies("memberships", "membership")

    # Invitations and API keys are found by the hash of a secret only the caller can know.
    op.execute(
        f"""CREATE POLICY invitation_select ON invitations FOR SELECT USING (
              org_id = {ORG}
              OR encode(token_hash, 'hex') = NULLIF(current_setting('app.invite_token_hash', true), ''))"""
    )
    _write_policies("invitations", "invitation")
    op.execute(
        f"""CREATE POLICY api_key_select ON api_keys FOR SELECT USING (
              org_id = {ORG}
              OR encode(key_hash, 'hex') = NULLIF(current_setting('app.api_key_hash', true), ''))"""
    )
    _write_policies("api_keys", "api_key")

    # Audit events are append-only for the application: no UPDATE or DELETE policy or grant exists.
    op.execute(
        f"""CREATE POLICY audit_select ON audit_events FOR SELECT USING (
              org_id = {ORG} OR (org_id IS NULL AND actor_user_id = {USER}))"""
    )
    op.execute(
        f"CREATE POLICY audit_insert ON audit_events FOR INSERT WITH CHECK (org_id IS NULL OR org_id = {ORG})"
    )


def _write_policies(table: str, prefix: str) -> None:
    op.execute(f"CREATE POLICY {prefix}_insert ON {table} FOR INSERT WITH CHECK (org_id = {ORG})")
    op.execute(
        f"CREATE POLICY {prefix}_update ON {table} FOR UPDATE USING (org_id = {ORG}) WITH CHECK (org_id = {ORG})"
    )
    op.execute(f"CREATE POLICY {prefix}_delete ON {table} FOR DELETE USING (org_id = {ORG})")


def downgrade() -> None:
    for table in RLS_TABLES:
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")
        op.execute(
            f"""DO $$ DECLARE p record; BEGIN
                  FOR p IN SELECT policyname FROM pg_policies WHERE tablename = '{table}' LOOP
                    EXECUTE format('DROP POLICY %I ON {table}', p.policyname);
                  END LOOP;
                END $$;"""
        )
    op.execute(f"REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {APP_ROLE}")
    op.execute(f"REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM {APP_ROLE}")
    op.execute(f"REVOKE USAGE ON SCHEMA public FROM {APP_ROLE}")
    op.execute("DROP FUNCTION app_user_id()")
    op.execute("DROP FUNCTION app_org_id()")
